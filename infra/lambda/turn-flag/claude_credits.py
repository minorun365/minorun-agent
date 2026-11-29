"""Claude API のクレジット（組織ごとの ID 連携）を、有効期限の近い順に使う。

環境変数 CLAUDE_CREDITS に、使えるクレジットを JSON の配列で並べる（2026-11-29 みのるん指示）。
  {"name": "team-credit", "org": "<組織ID>", "rule": "fdrl_…", "svac": "svac_…", "expires": "2026-12-15T09:00:00+09:00"}
期限を過ぎたもの・この入れ物で待っても直らない失敗を受けたもの・台帳で止めた印のあるもの（is_off）を飛ばし、
残りのうち期限の一番近いものを使う。断られたら同じ呼び出しのうちに次のクレジットへ移り、全部だめなら呼び出し側が
Bedrock で答える。CLAUDE_CREDITS が無いときは従来の CLAUDE_WIF_* を期限なしの1件として扱う。

同じ中身を agent/・slides/・video/・infra/lambda/turn-flag/ に置く（デプロイの単位が別のため）。
直したら4か所へ写し、tests/agent/test_claude_credits.py の写しの検査を通す。
"""

import datetime
import json
import os
import re

FAR = datetime.datetime.max.replace(tzinfo=datetime.timezone.utc)


def load(env=None):
    env = os.environ if env is None else env
    raw = (env.get("CLAUDE_CREDITS") or "").strip()
    if raw:
        items = json.loads(raw)
    elif env.get("CLAUDE_WIF_RULE_ID") and env.get("CLAUDE_WIF_ORGANIZATION_ID"):
        items = [{"name": "default", "org": env["CLAUDE_WIF_ORGANIZATION_ID"], "rule": env["CLAUDE_WIF_RULE_ID"],
                  "svac": env.get("CLAUDE_WIF_SERVICE_ACCOUNT_ID") or None}]
    else:
        items = []
    out = []
    for c in items:
        expires = datetime.datetime.fromisoformat(c["expires"]) if c.get("expires") else FAR
        out.append({**c, "expires_at": expires, "key": f"{c['name']}#{c.get('expires') or 'none'}"})
    return sorted(out, key=lambda c: c["expires_at"])


CREDITS = load()
DEAD = {}  # この入れ物で待っても直らない失敗を受けたクレジット（key → 理由）


def pick(is_off=None, now=None):
    """いま使うクレジット。無ければ None。is_off(credit) は台帳の止めた印を見る関数（無ければ見ない）"""
    now = now or datetime.datetime.now(datetime.timezone.utc)
    for c in CREDITS:
        if c["key"] in DEAD or now >= c["expires_at"]:
            continue
        if is_off and is_off(c):
            continue
        return c
    return None


def kill(credit, reason):
    DEAD[credit["key"]] = reason


def wif(credit):
    return {"federation_rule_id": credit["rule"], "organization_id": credit["org"],
            "service_account_id": credit.get("svac") or None}


def identity_token():
    """実行ロールの身元を示す証明書（JWT）を STS から受け取る。SDK が通行証の更新のたびに呼ぶ。"""
    import boto3
    sts = boto3.client("sts", region_name="us-east-1")  # GetWebIdentityToken は地域の窓口だけで受け付ける
    return sts.get_web_identity_token(Audience=["https://api.anthropic.com"], SigningAlgorithm="RS256",
                                      DurationSeconds=900)["WebIdentityToken"]


def credentials(credit):
    import anthropic
    return anthropic.WorkloadIdentityCredentials(identity_token_provider=identity_token, **wif(credit))


def is_out_of_credit(error):
    """クレジット切れ（402・残高不足）か"""
    import anthropic
    if not isinstance(error, anthropic.APIStatusError):
        return False
    return (error.status_code == 402 or getattr(error, "type", None) == "billing_error"
            or (error.status_code == 400 and "credit balance" in str(error).lower()))


def is_permanent(error):
    """クレジット切れ・キーの失効・ID 連携の拒否など、待っても直らない失敗か（そのクレジットは以後使わない）"""
    import anthropic
    if isinstance(error, ImportError):
        return True
    if isinstance(error, (anthropic.AuthenticationError, anthropic.PermissionDeniedError)):
        return True
    # ID 連携の交換の失敗（ルールの不一致・取り消しなど）。交換先の障害（HTTP 5xx）だけは一時的とみなす
    if isinstance(error, anthropic.WorkloadIdentityError):
        return not re.search(r"HTTP 5\d\d", str(error))
    # STS が証明書を出さない（権限・アカウント設定の取り消し）
    if type(error).__name__ == "ClientError" and "GetWebIdentityToken" in str(error):
        return True
    return is_out_of_credit(error)


def log(event, credit=None, **fields):
    print(json.dumps({"model_route": event, **({"credit": credit["name"]} if credit else {}), **fields},
                     ensure_ascii=False), flush=True)
