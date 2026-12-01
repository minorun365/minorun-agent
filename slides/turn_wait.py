"""同時に作る本数の枠（2026-12-02 みのるん決定：1人3本まで。超えた分は断らずに順番待ち）。

回数の表の「作ったスライド」の一覧（list#<持ち主>。頼んだ順に足される）で、自分より前に頼まれた分のうち、
まだ終わっていない（status.json が done・error でない）ものを数え、枠に空きができるまで待ってから作り始める。
数を足し引きするカウンターは持たない。入れ物が途中で落ちて「終わった」と書けなくても、
作り始めて WORKING 秒を過ぎた分は数えないので、枠が埋まったまま戻らないことがない。
"""

import json
import os
import time

import boto3

REGION = os.environ.get("AWS_REGION", "us-west-2")

LIMIT = 3            # 1人が同時に作る本数
WORKING = 40 * 60    # これより前に頼まれた分は、終わったと書けていなくても数えない（画面の WORKING_MINUTES と同じ）
MAX_WAIT = 25 * 60   # 待つのはここまで。1本の上限（60分）のうち、作る時間を残す
EVERY = 15           # 空きを見に行く間隔（秒）

_ddb = None


def _client():
    global _ddb
    if _ddb is None:
        _ddb = boto3.client("dynamodb", region_name=REGION)
    return _ddb


def earlier_jobs(jobs, job, now):
    """一覧（頼んだ順）のうち、自分より前に頼まれて、まだ作っている途中かもしれない番号"""
    names = [j["job"] for j in jobs]
    if job not in names:
        return []  # 一覧に載っていない（ログインで一覧が移った・運営の試し）ときは待たせない
    before = jobs[:names.index(job)]
    return [j["job"] for j in before if now - j["at"] < WORKING]


def busy_count(earlier, stage_of):
    """前の番号のうち、まだ終わっていない本数。status.json を読めないものは数えない"""
    return sum(1 for j in earlier if stage_of(j) not in (None, "done", "error"))


def _jobs(table, owner):
    item = _client().get_item(TableName=table, Key={"pk": {"S": f"list#{owner}"}}).get("Item") or {}
    return [{"job": j["M"]["job"]["S"], "at": int(j["M"]["at"]["N"])} for j in item.get("jobs", {}).get("L", [])]


def wait_for_slot(event, table, stage_of, on_wait, sleep=time.sleep, clock=time.time):
    """枠に空きができるまで待つ。待った秒数を返す。表を読めないときは待たずに作る（作れないより良い）"""
    job, owner = event.get("job"), event.get("user")
    if not (table and job and owner):
        return 0
    started = clock()
    told = False
    while True:
        try:
            earlier = earlier_jobs(_jobs(table, owner), job, clock())
        except Exception as e:
            print(json.dumps({"job": job, "turn_wait": "list_error", "reason": type(e).__name__}))
            return round(clock() - started)
        busy = busy_count(earlier, stage_of)
        if busy < LIMIT or clock() - started >= MAX_WAIT:
            waited = round(clock() - started)
            if waited:
                print(json.dumps({"job": job, "turn_wait": "done", "waited": waited, "busy": busy}))
            return waited
        if not told:
            on_wait(busy)
            print(json.dumps({"job": job, "turn_wait": "waiting", "busy": busy}))
            told = True
        sleep(EVERY)
