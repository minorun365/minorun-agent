"""会期が終わってからの質問の候補の切り替え。値の正本は packs/<PACK>/data/after-event.json（画面の初回の候補も同じファイルを読む）。

会期中は全話題から候補を出し、from を過ぎたら、現地の話題と hide の問いを候補から外す。質問されたら答えるのは変わらない。
"""

import datetime
import json
from pathlib import Path

_DATA = json.loads(Path(__file__).with_name("after_event.json").read_text())
FROM = datetime.datetime.fromisoformat(_DATA["from"])
TOPICS = frozenset(_DATA["topics"])
HIDE = frozenset(_DATA["hide"])
ANGLES = tuple(_DATA["angles"])


def active(now=None):
    return (now or datetime.datetime.now(datetime.timezone.utc)) >= FROM


def offered(question, topic):
    """会期後に、こちらから候補として出してよい用意した質問か"""
    return topic in TOPICS and question not in HIDE
