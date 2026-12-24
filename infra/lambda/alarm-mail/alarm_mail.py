"""CloudWatch アラームを、日本語の件名と短い本文のメールに直して SNS へ渡す。

アラームから SNS へ直接送ると、件名のアラーム名から日本語が落ち、本文も英語の定型文になる。
アラームを新しく作った直後（INSUFFICIENT_DATA → OK）にも「OK」のメールが届くので、ここで捨てる。
"""
import datetime as dt
import os

import boto3

JST = dt.timezone(dt.timedelta(hours=9))
APP = os.environ["APP_NAME"]
# 費用のアラームは名前が英字のままなので、件名だけ日本語にする
TITLES = {"-estimated-cost": "今日の費用が目安を超えた", "-rolling-30d-cost": "直近30日の費用が目安を超えた"}
sns = boto3.client("sns")


def _title(name):
    for suffix, title in TITLES.items():
        if name.endswith(suffix):
            return title
    return name.removeprefix(f"{APP}｜")


def _jst(timestamp):
    try:
        at = dt.datetime.strptime(timestamp, "%Y-%m-%dT%H:%M:%S.%f%z")
    except (TypeError, ValueError):
        at = dt.datetime.now(dt.timezone.utc)
    at = at.astimezone(JST)
    return f"{at:%m/%d}（{'月火水木金土日'[at.weekday()]}）{at:%H:%M}"


def compose(alarm):
    """(件名, 本文) を返す。送らなくてよい変化なら None"""
    state = alarm["state"]["value"]
    before = (alarm.get("previousState") or {}).get("value")
    title = _title(alarm["alarmName"])
    at = _jst(alarm["state"].get("timestamp"))
    if state == "ALARM":
        about = (alarm.get("configuration") or {}).get("description", "")
        return (f"{APP}｜{title}",
                f"{at} に検知しました。\n\n{about}\n\n"
                f"状況を見る：\n{os.environ['DASHBOARD_URL']}\n\n"
                f"調べるときは、Claude Code に「{APP}の『{title}』を調べて」と頼んでください。\n")
    if state == "OK" and before == "ALARM":
        return (f"{APP}｜【復旧】{title}",
                f"{at} に正常に戻りました。対応は要りません。\n\n元の知らせ：{title}\n")
    return None


def handler(event, _context):
    alarm = event["alarmData"]
    mail = compose(alarm)
    if mail is None:
        print("送らない", alarm["alarmName"], (alarm.get("previousState") or {}).get("value"), "->", alarm["state"]["value"])
        return
    # 失敗は例外のまま返し、Lambda の再試行に任せる
    sns.publish(TopicArn=os.environ["TOPIC_ARN"], Subject=mail[0][:100], Message=mail[1])
    print("送った", mail[0])
