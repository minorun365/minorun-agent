"""JAWS-UG の支部の一覧と、これから開かれる勉強会を集める（エージェントのツール search_community_events が読む）。

  python3 knowledge/tools/community_events.py collect   # 公式の一覧と各支部の connpass のフィードを取り、手元へ書き出す
  python3 knowledge/tools/community_events.py check     # 書き出した JSON の件数・日時・重複を検査する（NG なら終了コード1）
  uv run --with boto3 python knowledge/tools/community_events.py publish   # 検査を通ったものを S3 の announcements/jawsug-events.json へ置く

支部の一覧は JAWS-UG 公式サイトの「勉強会グループ一覧」（https://jaws-ug.jp/act/）が読む表をそのまま使う。
日程は各支部の公開フィード https://<支部>.connpass.com/ja.atom だけから取り、イベントページの本文は取らない（connpass が自動取得を断っているため）。
取得は1件ずつ間隔を空け、断られた支部（403・429）はその回で打ち切って7日間は取りに行かない。
1つの支部が失敗しても全体は止めず、その支部は前回の結果を残す。取得の半分以上が失敗した回は publish しない。
"""

import argparse
import datetime
import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

JST = datetime.timezone(datetime.timedelta(hours=9))
ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "packs/minorun/knowledge/work/community/jawsug-events.json"
S3_KEY = "announcements/jawsug-events.json"
# 公式サイト https://jaws-ug.jp/act/ の act.js が読む Google Apps Script（エリア別＝area、目的別＝list）
OFFICIAL = ("https://script.google.com/a/macros/desk.jaws-ug.jp/s/AKfycbzR1h8aruDo1MFQTUkv76gXKw7ZSlWV6HThmXpaWBXRg1klr2tuZYV_vwminNM3zn7k"
            "/exec?sheetName={sheet}")
UA = "minorun-agent-community-events/1.0 (+https://agent.minoruonda.com)"
INTERVAL = 2.0          # フィードを1件取るごとに空ける秒数
REFUSED_DAYS = 7        # 断られた支部を取りに行かない日数
MIN_OK_RATIO = 0.5      # これを下回る回は publish しない
ATOM = "{http://www.w3.org/2005/Atom}"

# 地域の支部が属する地方。「関西」「九州」のような問いで支部を絞るのに使う（エージェント側にも同じ表がある）
REGIONS = {
    "北海道": ["札幌", "函館"],
    "東北": ["青森", "いわて", "仙台", "秋田", "山形", "会津"],
    "関東": ["茨城", "栃木", "群馬", "彩の国埼玉", "千葉", "東京", "横浜"],
    "中部": ["新潟", "上越妙高", "富山", "金沢", "福井", "山梨", "長野", "静岡", "浜松", "磐田", "名古屋"],
    "関西": ["京都", "大阪", "神戸"],
    "中国": ["島根", "岡山", "広島"],
    "四国": ["徳島", "香川", "愛媛", "高知"],
    "九州・沖縄": ["福岡", "佐賀", "長崎", "熊本", "大分", "鹿児島", "沖縄"],
}
# 目的別の支部を興味の語で引くための語（connpass のサブドメインごと）。公式の一覧に無い語だけ足す
KEYWORDS = {
    "jawsug-ai": ["AI", "生成AI", "機械学習", "ML", "Bedrock", "エージェント"],
    "jawsug-aidlc": ["AI", "AI駆動開発", "AI-DLC", "生成AI", "開発"],
    "jawsug-bgnr": ["初心者", "入門", "はじめて", "初めて", "ビギナー"],
    "jawsug-cli": ["CLI", "コマンド", "ハンズオン"],
    "jawsug-container": ["コンテナ", "ECS", "EKS", "Fargate", "Kubernetes"],
    "jawsug-arch": ["アーキテクチャ", "設計"],
    "jawsug-sysad": ["情シス", "社内IT"],
    "jawsugdei": ["DE&I", "ダイバーシティ"],
    "jawsug-asa": ["朝会", "朝活"],
    "s-jaws": ["セキュリティ", "Security"],
    "jawsug-bigdata": ["ビッグデータ", "データ分析", "データ基盤", "Analytics"],
    "jawsug-nw": ["ネットワーク", "VPC", "NW"],
    "fin-jaws": ["金融", "FinTech"],
    "jawsug-sales": ["営業", "セールス"],
    "media-jaws": ["メディア", "動画", "放送"],
    "jawsug-sre": ["SRE", "運用", "監視", "オブザーバビリティ"],
    "jawsug-cdk": ["CDK", "IaC", "インフラのコード"],
    "jawsug-gametech": ["ゲーム", "GameTech"],
    "storage-jaws": ["ストレージ", "S3", "バックアップ"],
    "education-jaws": ["教育", "学校", "人材育成"],
    "gov-jaws": ["行政", "自治体", "公共", "ガバメントクラウド"],
    "jawsug-iot": ["IoT", "デバイス"],
    "jawsug-hpc": ["HPC", "スパコン", "計算"],
    "opsjaws": ["運用", "Ops", "監視"],
    "jawsug-cloudgirl": ["女子会", "女性"],
}


def now():
    return datetime.datetime.now(JST)


def http_get(url, timeout=20):
    """(状態コード, 本文) を返す。通信の失敗は状態コード0。"""
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/atom+xml, application/json, */*"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, b""
    except Exception:
        return 0, b""


def subdomain(url):
    """connpass のグループの URL からサブドメインを返す（connpass 以外は None）。"""
    m = re.match(r"https?://([a-z0-9-]+)\.connpass\.com/?$", (url or "").strip())
    return m.group(1) if m else None


def area_of(name):
    """「札幌支部」→（"札幌", "北海道"）。"""
    short = re.sub(r"支部$", "", name)
    region = next((r for r, names in REGIONS.items() if short in names), "")
    return short, region


def build_groups(area_rows, list_rows):
    """公式の2つの表から支部の一覧を作る。"""
    groups = []
    for row in area_rows:
        short, region = area_of(row["name"])
        groups.append({"name": row["name"], "area": short, "region": region, "theme": "",
                       "url": row["url"].strip(), "keywords": []})
    for row in list_rows:
        sub = subdomain(row["url"])
        groups.append({"name": row["name"], "area": "", "region": "", "theme": row["name"],
                       "url": row["url"].strip(), "keywords": KEYWORDS.get(sub, [])})
    return groups


def parse_when(text):
    """「開催日時: 2027/01/14 12:00 ～ 13:00」または「～ 2027/01/15 18:00」を ISO の (開始, 終了) にする。読めなければ None。"""
    m = re.search(r"開催日時:\s*(\d{4})/(\d{1,2})/(\d{1,2})\s+(\d{1,2}):(\d{2})\s*[～~〜-]\s*"
                  r"(?:(\d{4})/(\d{1,2})/(\d{1,2})\s+)?(\d{1,2}):(\d{2})", text)
    if not m:
        return None
    y, mo, d, h, mi, y2, mo2, d2, h2, mi2 = m.groups()
    try:
        start = datetime.datetime(int(y), int(mo), int(d), int(h), int(mi), tzinfo=JST)
        end_day = (int(y2), int(mo2), int(d2)) if y2 else (int(y), int(mo), int(d))
        end = datetime.datetime(*end_day, int(h2), int(mi2), tzinfo=JST)
    except ValueError:
        return None
    if end < start:   # 日付の無い終了時刻が開始より前なら、日をまたいだ催し（例 23:00 ～ 01:00）
        end += datetime.timedelta(days=1)
    return start.isoformat(), end.isoformat()


def parse_feed(body, group_name):
    """connpass の Atom フィードから催しの一覧を返す。崩れたフィードは ValueError。"""
    try:
        root = ET.fromstring(body)
    except ET.ParseError as e:
        raise ValueError(f"フィードを読めません: {e}") from e
    if root.tag != f"{ATOM}feed":
        raise ValueError("Atom のフィードではありません")
    events = []
    for entry in root.findall(f"{ATOM}entry"):
        title = (entry.findtext(f"{ATOM}title") or "").strip()
        link = entry.find(f"{ATOM}link")
        url = re.sub(r"\?.*$", "", link.get("href", "")) if link is not None else ""
        summary = html.unescape(entry.findtext(f"{ATOM}summary") or "")
        when = parse_when(summary)
        if not (title and url and when):
            continue
        pm = re.search(r"開催場所:\s*([^<\n]*)", summary)
        place = pm.group(1).strip() if pm else ""
        events.append({"title": title, "group": group_name, "starts_at": when[0], "ends_at": when[1],
                       "place": place, "online": "オンライン" in place or "online" in place.lower(), "url": url})
    return events


def load_previous(path=OUT):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return {}


def collect(fetch=http_get, sleep=time.sleep, at=None, previous=None):
    """公式の一覧と各フィードを取り、結果の dict を返す。fetch・sleep・at はテスト用に差し替える。"""
    at = at or now()
    previous = previous if previous is not None else load_previous()
    prev_groups = {g["url"]: g for g in previous.get("groups", [])}
    prev_events = previous.get("events", [])

    rows = {}
    for sheet in ("area", "list"):
        code, body = fetch(OFFICIAL.format(sheet=sheet))
        try:
            rows[sheet] = json.loads(body) if code == 200 else None
        except ValueError:
            rows[sheet] = None
        sleep(INTERVAL)
    if rows["area"] and rows["list"]:
        groups = build_groups(rows["area"], rows["list"])
        groups_source = "official"
    elif prev_groups:
        groups = [{k: v for k, v in g.items() if k not in ("status", "schedule", "refused_at")} for g in previous["groups"]]
        groups_source = "previous"
    else:
        raise RuntimeError("公式の支部一覧を取れず、前回の結果もありません")

    # 同じ connpass のグループを複数の支部が使う（東北の6支部など）ので、フィードは1回だけ取る
    by_sub = {}
    for g in groups:
        sub = subdomain(g["url"])
        if sub:
            by_sub.setdefault(sub, []).append(g)
    status, events, stop = {}, [], False
    for sub, members in by_sub.items():
        prev = prev_groups.get(members[0]["url"], {})
        refused_at = prev.get("refused_at")
        if refused_at and at - datetime.datetime.fromisoformat(refused_at) < datetime.timedelta(days=REFUSED_DAYS):
            status[sub] = ("refused", refused_at)
            continue
        if stop:
            status[sub] = ("skipped", None)
            continue
        code, body = fetch(f"https://{sub}.connpass.com/ja.atom")
        sleep(INTERVAL)
        if code in (403, 429):
            status[sub] = ("refused", at.isoformat())
            stop = code == 429   # 回数で断られたら残りも取らない
            continue
        if code != 200:
            status[sub] = ("failed", None)
            continue
        try:
            got = parse_feed(body, members[0]["name"] if len(members) == 1 else "・".join(m["name"] for m in members))
        except ValueError:
            status[sub] = ("broken", None)
            continue
        status[sub] = ("ok", None)
        events += got

    names_ok = set()
    for g in groups:
        sub = subdomain(g["url"])
        st, refused = status.get(sub, ("not_connpass", None))
        g["status"] = st
        if refused and st == "refused":
            g["refused_at"] = refused
        if st == "ok":
            names_ok.add(g["name"])
        else:
            g["schedule"] = "日程は未取得"

    # 取れなかった支部は、前回の結果のうちまだ終わっていない催しを残す
    kept = []
    for e in prev_events:
        owners = [g for g in groups if g["status"] != "ok" and g["name"] in e["group"].split("・")]
        if owners and datetime.datetime.fromisoformat(e["ends_at"]) > at:
            kept.append({**e, "stale": True})
            for g in owners:
                g["schedule"] = "前回取得した日程"
    seen, merged = set(), []
    for e in events + kept:
        if e["url"] in seen or datetime.datetime.fromisoformat(e["ends_at"]) <= at:
            continue
        seen.add(e["url"])
        merged.append(e)
    merged.sort(key=lambda e: e["starts_at"])

    attempted = [s for s, (st, r) in status.items() if st in ("ok", "failed", "broken") or (st == "refused" and r == at.isoformat())]
    ok = sum(1 for s in attempted if status[s][0] == "ok")
    return {
        "as_of": at.isoformat(timespec="seconds"),
        "source": {"groups": "https://jaws-ug.jp/act/", "groups_from": groups_source,
                   "events": "https://<支部>.connpass.com/ja.atom"},
        "fetch": {"feeds": len(by_sub), "attempted": len(attempted), "ok": ok,
                  "failed": sorted(s for s, (st, _) in status.items() if st in ("failed", "broken")),
                  "refused": sorted(s for s, (st, _) in status.items() if st == "refused"),
                  "skipped": sorted(s for s, (st, _) in status.items() if st == "skipped")},
        "groups": groups,
        "events": merged,
    }


def check(data, at=None):
    """問題の一覧を返す（空なら OK）。"""
    at = at or now()
    problems = []
    groups, events, fetch = data.get("groups", []), data.get("events", []), data.get("fetch", {})
    if len(groups) < 40:
        problems.append(f"支部が {len(groups)} 件しかありません（公式の一覧は60件超）")
    if len({g["name"] for g in groups}) != len(groups):
        problems.append("支部の名前が重複しています")
    attempted = fetch.get("attempted", 0)
    if attempted and fetch.get("ok", 0) / attempted < MIN_OK_RATIO:
        problems.append(f"フィードの取得が {fetch.get('ok', 0)}/{attempted} 件しか成功していません")
    if not attempted:
        problems.append("フィードを1件も取りに行っていません")
    urls = [e["url"] for e in events]
    if len(set(urls)) != len(urls):
        problems.append("同じ催しが重複しています")
    for e in events:
        try:
            s, t = datetime.datetime.fromisoformat(e["starts_at"]), datetime.datetime.fromisoformat(e["ends_at"])
        except (KeyError, ValueError):
            problems.append(f"日時を読めません: {e.get('title')}")
            continue
        if s.utcoffset() != datetime.timedelta(hours=9):
            problems.append(f"日本時間ではありません: {e['title']}")
        if t < s:
            problems.append(f"終わりが始まりより前です: {e['title']}")
        if t - s > datetime.timedelta(days=7):
            problems.append(f"7日を超える催しです（日時の読み違いの疑い）: {e['title']}")
        if t <= at:
            problems.append(f"終わった催しが残っています: {e['title']}")
        if not e["url"].startswith("https://"):
            problems.append(f"URL がおかしい: {e['title']}")
    return problems


def publish(data):
    """検査を通ったときだけ S3 へ置く。collect の後に終わった催しは外してから置く。"""
    at = now()
    data = {**data, "events": [e for e in data.get("events", []) if datetime.datetime.fromisoformat(e["ends_at"]) > at]}
    problems = check(data, at)
    if problems:
        raise SystemExit("publish しません:\n  " + "\n  ".join(problems))
    import boto3
    session = boto3.Session(region_name="us-west-2")
    bucket = f"minorun-agent-knowledge-{session.client('sts').get_caller_identity()['Account']}"
    session.client("s3").put_object(Bucket=bucket, Key=S3_KEY, ContentType="application/json",
                                    Body=json.dumps(data, ensure_ascii=False, indent=1).encode())
    print(f"s3://{bucket}/{S3_KEY} へ置きました（催し {len(data['events'])} 件・支部 {len(data['groups'])} 件）")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["collect", "check", "publish"])
    ap.add_argument("--out", default=str(OUT))
    args = ap.parse_args()
    path = Path(args.out)
    if args.cmd == "collect":
        data = collect(previous=load_previous(path))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=1))
        f = data["fetch"]
        print(f"{path}：支部 {len(data['groups'])} 件・催し {len(data['events'])} 件・フィード {f['ok']}/{f['attempted']} 件成功"
              + (f"・失敗 {', '.join(f['failed'])}" if f["failed"] else "")
              + (f"・断られた {', '.join(f['refused'])}" if f["refused"] else ""))
    data = load_previous(path)
    if not data:
        sys.exit(f"{path} がありません。先に collect を流してください")
    if args.cmd == "publish":
        publish(data)
        return
    problems = check(data)
    for p in problems:
        print("NG", p)
    if args.cmd == "check":
        sys.exit(1 if problems else 0)


if __name__ == "__main__":
    main()
