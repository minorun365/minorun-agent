"""回答の不足を意味で判定し、1回の追加調査へつなぐ。"""
from pathlib import Path
import json
import logging

import pack
import topics

SEARCH_TOOLS = frozenset({
    "fetch_url",
    "search_sessions", "search_2026", "search_past", "search_web", "search_recent",
    "search_whats_new", "search_aws_blog", "get_announcements", "get_event_sessions", "search_community_events",
    "search_japanese", "search_x_users", "search_x_posts",
})



def drop_preamble(chunks, cuts):
    """検索の道具を呼ぶ前にモデルが書いた文（「調べます」の類の前置き）を落とし、最後の検索の後の文だけを残す。

    cuts は検索の道具を呼び始めた時点の chunks の長さ。最後の検索の前に文が無いとき、
    後ろに文が無いときは chunks をそのまま返す（地図・スライドの道具の前の本文は消さない）。
    """
    if not cuts:
        return chunks
    head, tail = chunks[:cuts[-1]], chunks[cuts[-1]:]
    if not "".join(head).strip() or not "".join(tail).strip():
        return chunks
    return tail


CHECK = (Path(__file__).with_name("check.local.txt").read_text().strip() if Path(__file__).with_name("check.local.txt").exists() else "")


def needed(question, answer, history, tools_used, audit=None):
    try:
        raw = topics._ask(pack.value("research.CHECK", CHECK), json.dumps({
            "question": question, "answer": answer,
            "history": history, "tools_used": tools_used,
        }, ensure_ascii=False), 800, "research_check")
        data = json.loads(raw)
        if type(data.get("needed")) is not bool:
            raise ValueError("invalid research decision")
        if audit is not None:
            audit.update(needed=data["needed"], reason=str(data.get("reason", ""))[:240], decision_status="ok")
        return data["needed"]
    except Exception as error:
        logging.warning("research_decision_failed: %s", type(error).__name__)
        # 判定障害でも既存の追加調査経路を保つ。
        fallback = "いまは情報がありません" in answer and not {"search_web", "search_recent"} & set(tools_used)
        if audit is not None:
            audit.update(needed=bool(fallback), reason="判定失敗時の既存条件", decision_status="fallback")
        return fallback
