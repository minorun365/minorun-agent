"""パックの指示文を agent/pack.json へ書き出し、S3 へ置く（リファクタ段階2。Runtime 側は agent/pack.py）。

  node packs/build.mjs                       先にパックの写し（agent/pack_text.py など）を作る
  (agent/ で) uv run -q --with-requirements requirements.txt python ../knowledge/tools/pack_bundle.py build
                                             組み上がった指示文を agent/pack.json へ書く。中身が変わったときだけ built を進める
  ... pack_bundle.py check                   agent/pack.json がいまのコードと同じかだけを見る（npm test の tests/agent/test_pack.py も同じ検査）
  ... pack_bundle.py publish                 agent/pack.json を S3 へ置き、動いている Runtime に1分以内で使わせる（出し直し不要）

正本は .py のまま（指示文は packs/<PACK>/prompts/pack_text.py と agent/prompt.py・topics.py・research.py）。
ここで組み上がった文をそのまま書き出すので、Runtime が S3 の版で答えても、同じ .py で出し直したときと1字も変わらない。
"""

import datetime
import hashlib
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
AGENT = ROOT / "agent"
OUT = AGENT / "pack.json"
# 保存後の見張り（turn-flag の Lambda）も同じ版を読む。荷物は infra/lambda/turn-flag の外を読めないので写しを置く
COPIES = (ROOT / "infra" / "lambda" / "turn-flag" / "pack.json",)
PREFIX = "pack/agent/"


def values():
    """いまのコードで組み上がる指示文。キーは agent/pack.py の value() で引く名前"""
    os.environ.setdefault("AWS_REGION", "us-west-2")
    if str(AGENT) not in sys.path:
        sys.path.insert(0, str(AGENT))
    import pack_text
    import prompt
    import research
    import topics
    return {
        "prompt.BASE": prompt.BASE,
        "prompt.promos": prompt.PROMOS,
        "topics.JUDGE": topics.JUDGE,
        "topics.SUMMARY": topics.SUMMARY,
        "topics.NEXT": topics.NEXT,
        "topics.NEXT_AFTER": topics.NEXT_AFTER,
        "research.CHECK": research.CHECK,
        # 保存後の見張りが仕分けに使う答える範囲（infra/lambda/turn-flag/turn_flag.py の _system()）
        "turn_flag.SCOPE": pack_text.TURN_FLAG_SCOPE,
    }


def current():
    return json.loads(OUT.read_text()) if OUT.exists() else None


def build():
    """中身が前の agent/pack.json と同じなら built を据え置く（同じ中身で版だけ進めない）。変わったら今の時刻を built にする"""
    vals = values()
    old = current()
    if old and old.get("values") == vals:
        data, changed = old, False
    else:
        built = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        data, changed = {"built": built, "values": vals}, True
        OUT.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n")
    for copy in COPIES:
        if not copy.exists() or copy.read_bytes() != OUT.read_bytes():
            copy.write_bytes(OUT.read_bytes())
    return data, changed


def copies_match():
    return all(c.exists() and c.read_bytes() == OUT.read_bytes() for c in COPIES)


def publish(bucket=None, client=None):
    """agent/pack.json を S3 へ置く。中身を先に置いてから目印（current.json）を書き換えるので、読む側は途中の状態を見ない"""
    data = current()
    if not data or data.get("values") != values() or not copies_match():
        raise SystemExit("agent/pack.json（か turn-flag の写し）がいまのコードと違います。先に build を流してください")
    body = OUT.read_bytes()
    if client is None:
        import boto3
        profile = None if os.environ.get("AWS_ACCESS_KEY_ID") else os.environ.get("AWS_PROFILE", "sandbox")
        session = boto3.Session(profile_name=profile, region_name="us-west-2")
        client = session.client("s3")
        bucket = bucket or f"minorun-agent-knowledge-{session.client('sts').get_caller_identity()['Account']}"
    key = f"{PREFIX}{data['built'].replace(':', '')}-{hashlib.sha256(body).hexdigest()[:8]}.json"
    client.put_object(Bucket=bucket, Key=key, Body=body, ContentType="application/json")
    pointer = {"built": data["built"], "key": key, "keys": sorted(data["values"])}
    client.put_object(Bucket=bucket, Key=f"{PREFIX}current.json", Body=json.dumps(pointer).encode(),
                      ContentType="application/json", CacheControl="no-store")
    return bucket, pointer


if __name__ == "__main__":
    cmd = (sys.argv[1:] or ["check"])[0]
    if cmd == "build":
        data, changed = build()
        print(f"agent/pack.json を{'書き直しました' if changed else '据え置きました（中身が同じ）'}（built {data['built']}）")
    elif cmd == "check":
        data = current()
        ok = bool(data) and data.get("values") == values() and copies_match()
        print("agent/pack.json はいまのコードと同じです" if ok else "agent/pack.json（か turn-flag の写し）がいまのコードと違います。build を流してください")
        sys.exit(0 if ok else 1)
    elif cmd == "publish":
        bucket, pointer = publish()
        print(f"s3://{bucket}/{pointer['key']} を置きました（built {pointer['built']}）。動いている Runtime と保存後の見張りは1分以内に使い始めます")
    else:
        raise SystemExit(f"知らない指示です: {cmd}")
