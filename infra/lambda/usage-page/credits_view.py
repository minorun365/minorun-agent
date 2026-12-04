"""クレジットの状況（Claude API と AWS）。要約の画面に残りと期限を出す（2026-12-02 みのるん依頼）。

- Claude API：残高を返す API が無いので、クレジットを期限の近い順に使う決まり（claude_credits）を使って概算する。
  1つ前のクレジットに尽きた印（台帳 credit#off#…）が立った時刻から、自分に印が立つまで（無ければ今）の
  Claude API の利用額を足し、額面から引く。最初のクレジットは使い始めが分からないので、印があれば $0 とだけ出す。
- AWS：Hero・Samurai などのクレジットは管理アカウントに付いているので、管理アカウントの読み取り専用ロール
  （billing:GetCredits だけ）を引き受けて GetCredits を呼ぶ。値は請求の正式な残り（remainingAmount）。
- どちらも重いので、15分おきの定期実行が計算して表へ置き、画面はそれを読む。
"""

import datetime
import json
import os
import time

import boto3

JST = datetime.timezone(datetime.timedelta(hours=9))
LEDGER_TABLE = os.environ.get("SLIDES_TABLE", "")  # 尽きた印の台帳（回数の表）
CACHE_TABLE = os.environ.get("AUDIENCE_TABLE", "minorun-agent-usage")
CACHE_KEY = {"pk": {"S": "cache#credits"}}
CACHE_FRESH = 60 * 60  # 定期実行は15分おき。止まっても1時間は前の値を出す
AWS_ROLE = os.environ.get("AWS_CREDITS_ROLE_ARN", "")
AWS_PAYER = os.environ.get("AWS_CREDITS_PAYER", "")
# AWS のクレジットの呼び名。説明文はクレジットの公式名で長いので、画面では短くする
AWS_NAMES = [("Samurai", "JAWS-UG Samurai"), ("Heroes 2026 Additional", "AWS Heroes 2026 追加"),
             ("Heroes-2025", "AWS Heroes 2025"), ("Hero 3P", "AWS Hero 3P"), ("Heroes 3P", "AWS Heroes 3P")]
# Claude のモデル代（Bedrock）に使えないもの。cost-log 11/25 の記録
NOT_FOR_CLAUDE = ("Samurai",)

_mem = {}


def claude_credits(env=None):
    env = os.environ if env is None else env
    items = json.loads(env.get("CLAUDE_CREDITS") or "[]")
    out = []
    for c in items:
        exp = datetime.datetime.fromisoformat(c["expires"]) if c.get("expires") else None
        out.append({**c, "expires_at": exp, "key": f"{c['name']}#{c.get('expires') or 'none'}"})
    return sorted(out, key=lambda c: c["expires_at"] or datetime.datetime.max.replace(tzinfo=JST))


def _off_marks(ddb):
    """credit#off#<名前>#<期限> → 印を立てた時刻"""
    if not LEDGER_TABLE:
        return {}
    out, kw = {}, {"TableName": LEDGER_TABLE, "FilterExpression": "begins_with(pk, :p)",
                   "ExpressionAttributeValues": {":p": {"S": "credit#off#"}}}
    while True:
        r = ddb.scan(**kw)
        for i in r.get("Items", []):
            if "at" in i:
                out[i["pk"]["S"][len("credit#off#"):]] = datetime.datetime.fromtimestamp(float(i["at"]["N"]), JST)
        if "LastEvaluatedKey" not in r:
            return out
        kw["ExclusiveStartKey"] = r["LastEvaluatedKey"]


def compute_claude(now, api_usd, ddb, credits=None):
    """api_usd(start, end) は Claude API で払った額（回答・スライド・動画の合計）を返す関数"""
    credits = claude_credits() if credits is None else credits
    offs = _off_marks(ddb)
    out, prev_off, current = [], None, None
    for c in credits:
        off = offs.get(c["key"])
        expired = c["expires_at"] is not None and now >= c["expires_at"]
        amount = c.get("amount")
        row = {"name": c.get("label") or c["name"], "amount": amount,
               "expires": c["expires_at"].isoformat() if c["expires_at"] else None,
               "off_at": off.isoformat() if off else None}
        if off:
            row.update(status="used_up", remaining=0.0)
        elif expired:
            row.update(status="expired", remaining=None)
        elif current is None and (c.get("since") or prev_off) is not None:
            # 使い始め：一覧に since があればそれ、無ければ1つ前のクレジットに尽きた印が立った時刻
            start = datetime.datetime.fromisoformat(c["since"]) if c.get("since") else prev_off
            used = api_usd(start, now)
            day = (now - start).total_seconds() / 86400
            per_day = used / day if day >= 0.5 else None
            remaining = max(amount - used, 0.0) if amount is not None else None
            row.update(status="active", used=used, since=start.isoformat(), remaining=remaining, per_day=per_day,
                       runs_out=(now + datetime.timedelta(days=remaining / per_day)).isoformat()
                       if per_day and remaining is not None else None)
            current = row
        elif current is None:
            # 使い始めが分からない（一番期限の近いクレジットが、まだ尽きていない）
            row.update(status="active", remaining=None)
            current = row
        else:
            row.update(status="waiting", remaining=amount)
        out.append(row)
        if off:
            prev_off = off
    return out


def _aws_name(desc):
    for key, name in AWS_NAMES:
        if key.lower() in desc.lower():
            return name
    return desc[:40]


def _billing():
    cred = boto3.client("sts").assume_role(RoleArn=AWS_ROLE, RoleSessionName="minorun-agent-credits",
                                           DurationSeconds=900)["Credentials"]
    return boto3.client("billing", region_name="us-east-1", aws_access_key_id=cred["AccessKeyId"],
                        aws_secret_access_key=cred["SecretAccessKey"], aws_session_token=cred["SessionToken"])


def compute_aws(now, billing=None):
    if billing is None:
        if not AWS_ROLE or not AWS_PAYER:
            return None
        billing = _billing()
    # 件数が少ない（全部で30件ほど）ので1回で返る。この API に続きの指定は無い
    items = billing.get_credits(accountId=AWS_PAYER, startDate=datetime.datetime(2020, 1, 1),
                                payerAccountFlag=True).get("credits", [])
    live, used_up = [], 0
    for c in items:
        end = datetime.datetime.fromisoformat(str(c["endDate"]))
        if c.get("creditType") != "Promotion" or c.get("accountId") != AWS_PAYER or end <= now:
            continue  # 試用の小さなクレジット（各アカウントに付く）と期限切れは出さない
        amount = float(c["initialAmount"]["currencyAmount"])
        remaining = float(c["remainingAmount"]["currencyAmount"])
        if remaining <= 0:
            used_up += 1
            continue
        live.append({"name": _aws_name(c.get("description", "")), "amount": amount, "remaining": remaining,
                     "estimated": float(c["estimatedAmount"]["currencyAmount"]),
                     # endDate は期限の翌日0時（UTC）なので、表示は前日の日付にする
                     "expires": (end.astimezone(datetime.timezone.utc) - datetime.timedelta(seconds=1)).date().isoformat(),
                     "claude": not any(k.lower() in c.get("description", "").lower() for k in NOT_FOR_CLAUDE)})
    live.sort(key=lambda c: c["expires"])
    for i, c in enumerate(live):
        c["status"] = "active" if i == 0 else "waiting"  # AWS は期限の近いクレジットから当てる
    return {"credits": live, "used_up": used_up}


def compute(now, api_usd, ddb):
    out = {"at": now.isoformat(timespec="minutes")}
    try:
        out["claude"] = compute_claude(now, api_usd, ddb)
    except Exception as e:
        print(json.dumps({"credits": "claude_failed", "error": type(e).__name__, "detail": str(e)[:200]}))
        out["claude"] = None
    try:
        out["aws"] = compute_aws(now)
    except Exception as e:
        print(json.dumps({"credits": "aws_failed", "error": type(e).__name__, "detail": str(e)[:200]}))
        out["aws"] = None
    return out


def save(now, api_usd, ddb):
    out = compute(now, api_usd, ddb)
    ddb.put_item(TableName=CACHE_TABLE, Item={**CACHE_KEY, "at": {"N": str(time.time())}, "v": {"S": json.dumps(out)}})
    _mem["v"] = (time.time(), out)
    return out


def load(ddb):
    """定期実行が置いた値。古い・無いときは None（画面は枠を出さない）"""
    cached = _mem.get("v")
    if cached and time.time() - cached[0] < 60:
        return cached[1]
    try:
        item = ddb.get_item(TableName=CACHE_TABLE, Key=CACHE_KEY).get("Item") or {}
        if time.time() - float(item.get("at", {}).get("N", "0")) < CACHE_FRESH:
            out = json.loads(item["v"]["S"])
            _mem["v"] = (time.time(), out)
            return out
    except Exception as e:
        print(json.dumps({"credits_cache": "unavailable", "error": type(e).__name__}))
    return None


# ---- 描画 -------------------------------------------------------------------------------------------

_WD = "月火水木金土日"


def _date(iso, time_too=False):
    if not iso:
        return ""
    if len(iso) == 10:
        t = datetime.date.fromisoformat(iso)
        return f"{t:%Y/%-m/%-d}（{_WD[t.weekday()]}）" if t.year != datetime.date.today().year else f"{t:%-m/%-d}（{_WD[t.weekday()]}）"
    t = datetime.datetime.fromisoformat(iso).astimezone(JST)
    s = f"{t:%-m/%-d}（{_WD[t.weekday()]}）"
    return s + (f"{t:%-H:%M}" if time_too else "")


def _usd(v):
    return f"${v:,.0f}"


def _row(name, amt, pct, left, right, hot=False, dim=False):
    import html
    return (f'<div class="cr-row{" dim" if dim else ""}"><div class="cr-top"><span class="cr-nm">{html.escape(name)}</span>'
            f'<span class="cr-amt">{amt}</span></div><div class="cr-bar{" hot" if hot else ""}"><i style="width:{pct:.0f}%"></i></div>'
            f'<div class="cr-sub"><span>{left}</span><span>{right}</span></div></div>')


def _claude_rows(items):
    out = []
    for c in items or []:
        amount, rem = c.get("amount"), c.get("remaining")
        right = f"期限 {_date(c.get('expires'))}"
        if c["status"] == "used_up":
            out.append(_row(c["name"], f"$0 / {_usd(amount)}" if amount else "$0", 0,
                            f"{_date(c.get('off_at'), True)} に使い切り", right, dim=True))
        elif c["status"] == "expired":
            out.append(_row(c["name"], "期限切れ", 0, "期限を過ぎました", right, dim=True))
        elif c["status"] == "active":
            if rem is None or not amount:
                out.append(_row(c["name"], "使用中", 100, "残りは Console の請求で確認", right))
                continue
            left = "使用中"
            if c.get("runs_out"):
                left += f"・{_date(c['runs_out'])}ごろ尽きる見込み"
            out.append(_row(c["name"], f"残り 約{_usd(rem)} / {_usd(amount)}", rem / amount * 100, left, right, hot=rem / amount < 0.5))
        else:
            out.append(_row(c["name"], f"{_usd(amount)} / {_usd(amount)}" if amount else "待機", 100, "待機（前のクレジットの次に使う）", right))
    return "".join(out)


def _aws_rows(aws):
    out = []
    for c in (aws or {}).get("credits", []):
        left = ("使用中" if c["status"] == "active" else "待機") + ("" if c["claude"] else "・Claude には使えない")
        out.append(_row(c["name"], f"残り {_usd(c['remaining'])} / {_usd(c['amount'])}", c["remaining"] / c["amount"] * 100,
                        left, f"期限 {_date(c['expires'])}"))
    return "".join(out)


def render(data, layout="split"):
    """要約に置く枠。data は load() の値。layout は split（左右2列）・tiles（1枚ずつの小さなカード）・narrow（幅を絞った1列）"""
    if not data:
        return ""
    claude, aws = _claude_rows(data.get("claude")), _aws_rows(data.get("aws"))
    if not claude and not aws:
        return ""
    used_up = (data.get("aws") or {}).get("used_up", 0)
    foot = (f'<p class="cr-foot">使い切った AWS のクレジット {used_up}件は出していません。Claude API は利用記録からの概算、AWS は請求の値</p>'
            if used_up else '<p class="cr-foot">Claude API は利用記録からの概算、AWS は請求の値</p>')
    aws_html = aws if data.get("aws") is not None else '<p class="cr-foot">取得できませんでした</p>'
    groups = (f'<div class="cr-group"><div class="cr-grp">Claude API（Anthropic）</div>{claude}</div>'
              f'<div class="cr-group"><div class="cr-grp">AWS（管理アカウント）</div>{aws_html}</div>')
    return (f'<div class="card credits cr-{layout}"><h2>現在のクレジット<small>{_date(data.get("at"), True)} 時点</small></h2>'
            f'<div class="cr-groups">{groups}</div>{foot}</div>')


CSS = """
.credits{margin-top:20px;padding:16px 20px}.credits h2{padding:0 0 4px;display:flex;gap:10px;align-items:baseline}.credits h2 small{font-size:12px;font-weight:400;color:var(--sub)}
.cr-grp{font-size:12.5px;color:var(--sub);font-weight:600;margin:12px 0 0}
.cr-row{padding:10px 0;border-top:1px solid var(--line)}.cr-grp+.cr-row{border-top:0}.cr-row.dim{opacity:.55}
.cr-top{display:flex;justify-content:space-between;gap:8px;align-items:baseline}.cr-nm{font-weight:600;font-size:14px}.cr-amt{font-weight:600;font-size:14px;white-space:nowrap}
.cr-bar{height:7px;background:#eef0f3;border-radius:99px;margin:7px 0 5px;overflow:hidden}.cr-bar i{display:block;height:100%;background:var(--accent);border-radius:99px}.cr-bar.hot i{background:#e07b00}
.cr-sub{display:flex;justify-content:space-between;gap:8px;color:var(--sub);font-size:12px;flex-wrap:wrap}
.cr-foot{color:var(--sub);font-size:11.5px;margin:10px 0 0}
@media(min-width:900px){
 .cr-split .cr-groups{display:grid;grid-template-columns:1fr 1fr;column-gap:40px}
 .cr-narrow{max-width:560px}
 .cr-tiles .cr-groups{display:grid;grid-template-columns:1fr 1fr;column-gap:16px}
 .cr-tiles .cr-group{display:grid;grid-template-columns:1fr 1fr;gap:12px;align-content:start}.cr-tiles .cr-grp{grid-column:1/-1}
 .cr-tiles .cr-row{border:1px solid var(--line);border-radius:10px;padding:12px}.cr-tiles .cr-top{flex-direction:column;gap:2px}.cr-tiles .cr-sub{flex-direction:column;gap:0}
}
"""
