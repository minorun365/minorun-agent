"""みのるんエージェントの Runtime（Strands Agents）。

返事は SSE で次の形を順に流す（画面はこれだけを読む）:
  {"type": "topic", "heading": "...", "changed": true}   話題が変わったとき（区切り線と見出し）
  {"type": "tool", "name": "...", "label": "..."}         ツールを使い始めたとき（「調べています」の表示）
  {"type": "text", "text": "..."}                        本文の続き
  {"type": "follow_up", "text": "..."}                   最初の回答を残したまま追加調査を案内
  {"type": "replace", "text": "..."}                     追加調査後の要約で吹き出しの本文全体を置き換える
  {"type": "map", "src": "...", "alt": "...", ...}        回答に添える地図
  {"type": "slides", "job": "...", "base": "/s/<job>/", "label": "...", "remaining": n}   受け付けたスライド作成（画面が base の status.json を見に行く。1回の質問で複数本ありうる。remaining は今日あと何本）
  {"type": "slides_skipped", "count": n, "reason": "limit|guest_limit|busy"}   何本か受け付けたあと、上限で作れなかった本数（画面がカードの下に一言出す）
  {"type": "slides_login"}   ログインなしの上限に当たった（画面がログインのボタンを出し、ログイン後に同じ頼みを送り直す）
  {"type": "slides_offer"}                               回答のあとに「この回答をスライドに」の札を出してよい（調べた説明の回答だけ）
  {"type": "slides_list", "items": [{"job", "base", "at"}], "remaining": n}  先読みの返事で、作ったスライド（新しい順）と今日あと何本
  {"type": "preview", "url": "...", "image": "...", "title": "...", "label": "..."}  紹介した本人のページの貼り紙
  {"type": "catalog_update", "at": "HH:MM", "lines": [...]}  公式カタログと照合して変わっていた分（変更が無ければ送らない）
  {"type": "suggest", "items": ["…？", ...]}             次に聞きそうな質問（深掘り2つ＋別の話題1つ。作れなければ送らない）
  {"type": "error", "message": "..."}
  {"type": "done"}
返し終えた後、話題の整理・会話の控えの保存・1問1行の記録を裏で行う。
"""
from pathlib import Path

import time

_BOOT = time.time()

import asyncio  # noqa: E402
import json
import threading

from bedrock_agentcore.runtime import BedrockAgentCoreApp, BedrockAgentCoreContext
from strands import Agent
from strands.agent.conversation_manager import SummarizingConversationManager
from strands.hooks import BeforeToolCallEvent, HookProvider, HookRegistry
from strands.models.bedrock import CacheConfig

import attachments
import catalog
import fallback
import link_check
import tighten
import link_preview
import pack
import prebaked
import prompt
import research
import slides
import store
import tls_probe  # noqa: F401  基盤の TLS の握手で警告が出ないようにする
import tools
import topics
import usage
from tool_status import knowledge_label
from settings import (MAIN_EFFORT, MAX_TOOL_CALLS, MODEL_AUX, MODEL_AUX_API, MODEL_ERGO, MODEL_MAIN, MODEL_MAIN_API, SLIDES_GUEST_DAILY, SLIDES_RUNTIME,
                      SLIDES_TABLE, SLIDES_UNLIMITED, SLIDES_USER_DAILY)

app = BedrockAgentCoreApp()

LABELS = {
    "fetch_url": "ページの本文を読んでいます",
    "make_slides": "スライドの準備をしています",
    "now": "日時を確かめています",
    "search_sessions": "公式カタログを調べています",
    "search_2026": "2026年の情報を調べています",
    "search_past": "過去の参加記を調べています",
    "search_web": "Web を調べています",
    "search_recent": "最新のニュースを調べています",
    "search_japanese": "日本語のWebを調べています",
    "search_x_users": "Xのプロフィールを調べています",
    "search_x_posts": "Xの最新投稿を調べています",
    "get_announcements": "現地からの速報を見ています",
    "get_event_sessions": "AI Builders Day の時間割を見ています",
    "search_community_events": "JAWS-UGの勉強会を探しています",
    "search_whats_new": "AWS の新着情報を調べています",
    "search_aws_blog": "AWS ブログを調べています",
    "show_map": "画像を用意しています",
}
LABELS_EN = {
    "fetch_url": "Reading the page",
    "make_slides": "Getting the slides ready",
    "now": "Checking the date and time",
    "search_sessions": "Checking the official catalog",
    "search_2026": "Checking the knowledge base",
    "search_past": "Checking past event reports",
    "search_web": "Searching the web",
    "search_recent": "Checking the latest news",
    "search_japanese": "Searching Japanese websites",
    "search_x_users": "Checking X profiles",
    "search_x_posts": "Checking recent posts on X",
    "get_announcements": "Checking updates from the venue",
    "get_event_sessions": "Checking the AI Builders Day timetable",
    "search_community_events": "Looking up JAWS-UG meetups",
    "search_whats_new": "Checking AWS What's New",
    "search_aws_blog": "Checking the AWS Blog",
    "show_map": "Getting the image ready",
}
SORRY = "いまうまく答えられませんでした。少し時間をおいて、もう一度送ってください。"
VERIFY_WAIT = 6.0
# 回答の後に次の質問の候補を待つ秒数。1秒では速い回答で候補が間に合わず出ないことがあった（11/28 の smoke で13問中4問）
SUGGEST_WAIT = 2.5
FOLLOW_UP_LEAD = "もう少し追加で調べてみますね…"
FOLLOW_UP_FAILED = "追加で調べようとしましたが、うまくいきませんでした。"
# 英語の画面（payload の lang が en）で出す文（2026-11-24）。日本語の文と同じ意味にそろえる
SORRY_EN = "I couldn't answer just now. Please wait a bit and send it again."
FOLLOW_UP_LEAD_EN = "Let me look into this a little more…"
FOLLOW_UP_FAILED_EN = "I tried to look into it further, but it didn't work out."
EMPTY_EN = "Please type a question before sending."
# 回答の言語の指定。会話の補助情報と同じ書き出しにして、要約や記録の文字起こしでは質問から外れるようにする
ANSWER_IN_ENGLISH = "\n\n[アプリが添えた会話の補助情報。利用者は英語の画面を使っている。この質問には英語で答える。固有名詞は英語の正式名で書く。出典のラベルも英語にする（例: AWS official、Qiita、X）]"
# 利用者には見せない指示（会話の履歴には残る）
FOLLOW_UP = (Path(__file__).with_name("follow_up.local.txt").read_text().strip() if Path(__file__).with_name("follow_up.local.txt").exists() else "")



UNCAPPED_TOOLS = {"make_slides"}


class ToolLimit(HookProvider):
    """1回の質問でツールを呼ぶ回数に上限を付ける。"""

    def register_hooks(self, registry: HookRegistry, **kwargs):
        registry.add_callback(BeforeToolCallEvent, self.check)

    def check(self, event: BeforeToolCallEvent):
        turn = tools.Turn.current
        if turn is None:
            return
        turn.tool_calls += 1
        turn.tools_used.append(event.tool_use["name"])
        # スライド作成は利用者が頼んだ操作そのもので、回数は make_slides が1日の本数で数えている。
        # 下調べで上限を使い切ったあとに頼まれたスライドが作れなかったため（12/3）、上限の外に置く
        if event.tool_use["name"] in UNCAPPED_TOOLS:
            return
        if turn.tool_calls > MAX_TOOL_CALLS:
            event.cancel_tool = "ツールを呼べる回数の上限に達した。ここまでに集めた情報で答える。"


def _public(d):
    """画面へ送るスライドの受付。頭に _ の付いた項目（同じ記事の二度目を見分けるためのURLなど）は送らない"""
    return {k: v for k, v in d.items() if not k.startswith("_")}


def _system(shelf, current, memories=None):
    # 先頭を毎問変えると、その後ろの会話キャッシュも無効になる。
    # 指示文は S3 のパックの版が新しければそちら（agent/pack.py）。会話の入れ物を作るときに決まり、その会話の間は変わらない
    return [{"text": pack.value("prompt.BASE", prompt.BASE)}, {"cachePoint": {"type": "default"}}]


ERGO_NOTE = "。この会話は Ergo のスイッチが入っており、回答を書いているのは Amazon Ergo（Amazon Bedrock）"


def _clock_line(ergo=False):
    """毎問の質問の末尾に添える、いまの日時の1行（now を呼ばない問いでも今日の曜日で答えられるように。12/4）。
    Ergo の会話ではその旨も添える（指示文は Claude と共通で「回答は Sonnet」と書いてあり、Ergo が自分を Sonnet と答えたため。12/4）"""
    c = tools.clock()
    return f"\n\n[アプリが添えたいまの日時：ラスベガス {c['las_vegas']}、日本 {c['japan']}、{c['conference']}{ERGO_NOTE if ergo else ''}]"


def _question_prompt(conv, question, memories):
    context = prompt.dynamic(conv.shelf, conv.current, memories)
    if context == getattr(conv, "last_context", None):
        return question + _clock_line(getattr(conv, "ergo", False))
    conv.last_context = context
    return question + _clock_line(getattr(conv, "ergo", False)) + "\n\n[アプリが添えた会話の補助情報。今回の質問は上の本文]\n" + context


def _cache():
    # ツールの定義と会話はキャッシュする。システムプロンプトは変わらない部分の後ろに自前で cachePoint を置く
    return CacheConfig(strategy="auto", system_prompt_ttl=False, tools_ttl=True)


def _model(model_id, max_tokens, effort):
    return usage.MeteredModel(model_id=model_id, max_tokens=max_tokens, cache_config=_cache(),
                              additional_request_fields={"output_config": {"effort": effort}})


def _main_model():
    """回答は Claude API（Max プランの API クレジット）を先に使い、使えなければ Bedrock で答える。"""
    make = fallback.anthropic_model(usage.MeteredAnthropicModel, MODEL_MAIN_API, 4000, MAIN_EFFORT, _cache())
    return fallback.FallbackModel(make, _model(MODEL_MAIN, 4000, MAIN_EFFORT))


def _ergo_model():
    """Ergo のスイッチを入れた会話の回答。Claude へは逃がさない（比べ比べが目的。）。
    effort は Claude 専用の指定なので渡さない。ツールの自動キャッシュも Strands が Ergo に対応していないので渡さない"""
    return usage.MeteredModel(model_id=MODEL_ERGO, max_tokens=4000)


def _aux_model():
    """会話の要約の Haiku も Claude API を先に使い、使えなければ Bedrock で要約する。"""
    make = fallback.anthropic_model(usage.MeteredAnthropicModel, MODEL_AUX_API, 2000, "low", _cache())
    return fallback.FallbackModel(make, _model(MODEL_AUX, 2000, "low"))


def _answer_models(ledger):
    """この質問の回答で実際に使ったモデル（Claude API か Bedrock か）。"""
    with ledger.condition:
        seen = [c["model"] for c in ledger.calls if c["phase"] in ("answer", "follow_up")]
    return ",".join(dict.fromkeys(seen)) or MODEL_MAIN


class Conversation:
    """1つの会話（会話ID）の状態。Runtime は会話ごとに別の入れ物なので、実際には1つだけ持つ。"""

    def __init__(self, actor, session, snapshot, ergo=False):
        state = (snapshot or {}).get("state", {})
        # 答えるモデルは会話の最初に決め、会話の途中では替えない（Claude と Ergo の思考の記録を1つの履歴に混ぜない）
        self.ergo = bool(state.get("ergo", ergo))
        self.actor = actor
        self.session = session
        self.shelf = state.get("shelf", [])
        self.current = state.get("current", "")
        self.turns = state.get("turns", 0)
        self.last_context = state.get("last_context")
        self.topic_start = state.get("topic_start", 0)
        self.last_prebaked = state.get("last_prebaked")  # 直前に事前回答で答えた用意した質問（深掘りの回答を使う鍵）
        self.lock = threading.Lock()
        self.agent = Agent(
            model=_ergo_model() if self.ergo else _main_model(),
            tools=tools.ALL,
            system_prompt=_system(self.shelf, self.current),
            messages=(snapshot or {}).get("messages", []),
            callback_handler=None,
            conversation_manager=SummarizingConversationManager(
                summary_ratio=0.3, preserve_recent_messages=10,
                summarization_agent=Agent(model=_aux_model(),
                                          system_prompt=topics.SUMMARY_GROUNDING, callback_handler=None)),
            hooks=[ToolLimit()],
            trace_attributes={"session.id": session, "user.id": actor},
        )

    def state(self):
        return {"shelf": self.shelf, "current": self.current, "turns": self.turns, "last_context": self.last_context, "topic_start": self.topic_start, "last_prebaked": self.last_prebaked, **({"ergo": True} if self.ergo else {})}


CONVERSATIONS: dict[str, Conversation] = {}


def _warm_up():
    """会話ごとに新しい入れ物が立つので、最初の質問が来る前にツールの接続と控えの読み込みを済ませる。"""
    for name, step in (("mcp", tools.mcp), ("catalog", catalog.snapshot), ("prebaked", prebaked.refresh), ("pack", pack.refresh),
                       ("claude_api", lambda: fallback.warm_up(MODEL_AUX_API))):
        try:
            step()
        except Exception as e:
            print(json.dumps({"warm_up_error": name, "detail": type(e).__name__}))


# V2 は最初の正常な ping の状態を複製する。接続・スレッドは要求が届いてから作る。


def _ergo_kw(ergo):
    """Ergo の会話のときだけ引数を足す（Claude の会話は今までと同じ呼び方のまま）"""
    return {"ergo": True} if ergo else {}


def _conversation(actor, session, anon=None, ergo=False):
    """会話を取り出す。途中でログインした人は、同じ会話のまま持ち主をログイン後の名前へ付け替える。
    （付け替えないと、控えと長期記憶がログイン前の匿名の名前の下に入り、入れ物が替わったときや次に来たときに戻せない）"""
    conv = CONVERSATIONS.get(session)
    if conv is None:
        snap = None
        # ログイン後の名前で控えが無ければ、ログイン前の匿名の名前で積んだ控えを探す
        for who in dict.fromkeys(a for a in (actor, anon) if a):
            try:
                snap = store.load_snapshot(who, session)
            except Exception as e:
                print(json.dumps({"restore_error": type(e).__name__}))
            if snap is not None:
                break
        conv = CONVERSATIONS[session] = Conversation(actor, session, snap, **_ergo_kw(ergo))
    elif conv.actor != actor:
        conv.actor = actor
    return conv


def _is_question(msg):
    return msg["role"] == "user" and any("text" in c for c in msg["content"])


def _text(msg):
    return "".join(c.get("text", "") for c in msg["content"]).split("\n\n[アプリが添えた", 1)[0]


def _fix_links(conv, text, phase):
    """回答のリンクを、指示文と会話（道具の結果を含む）にある URL と照らし合わせて直す。直したら新しい本文、無ければ None。"""
    try:
        # モデル自身の発言は数えない（書き損じた URL を「見た」ことにしてしまう）。道具の結果は user の発言に入っている
        seen = link_check.known_urls(getattr(conv.agent, "system_prompt", None) or "",
                                     [m.get("content") for m in getattr(conv.agent, "messages", []) if m.get("role") == "user"])
        out, fixed, unverified = link_check.fix(text, seen)
    except Exception as e:
        print(json.dumps({"link_check_error": type(e).__name__, "detail": str(e)[:200]}))
        return None
    if unverified:
        print(json.dumps({"link_unverified": unverified[:5], "phase": phase}, ensure_ascii=False))
    if fixed:
        print(json.dumps({"link_fixed": fixed[:5], "phase": phase}, ensure_ascii=False))
        return out
    return None


def _shorten(conv, question, text, en):
    """長すぎる回答を削る。削ったら新しい本文を返し、会話の最後の回答も同じ本文に差し替える
    （長いまま履歴に残すと、次の回答がそれを見本にしてまた長くなる）。削らなければ None。"""
    # AI Builders Day の時間割を引いた回答は、3トラックの見比べや1日の予定で行を削ると回が欠けるので削らない（2026-12-16）
    turn = tools.Turn.current
    if turn is not None and "get_event_sessions" in turn.tools_used:
        print(json.dumps({"tighten": "keep_event", "size": tighten.size(text, en)}))
        return None
    short = tighten.tighten(question, text, en)
    if short is None:
        return None
    msgs = getattr(conv.agent, "messages", [])
    last = msgs[-1] if msgs else None
    if last and last.get("role") == "assistant" and not any("toolUse" in b for b in last.get("content", [])):
        blocks = [b for b in last["content"] if "text" not in b]
        last["content"] = [{"text": short}] + blocks
    return short


def _transcript(messages):
    lines = []
    for m in messages:
        t = _text(m).strip()
        if t:
            lines.append(("利用者: " if m["role"] == "user" else "エージェント: ") + t)
    return "\n".join(lines)


def _drop_old_tools(messages, keep=2):
    """直近 keep 問より前のツールの呼び出しと結果を外し、各問を「質問＋回答の文」だけにする。
    要約で履歴を作り直すときだけ呼ぶ（毎問書き換えるとキャッシュを作り直すことになる）。"""
    starts = [i for i, m in enumerate(messages) if _is_question(m)]
    if len(starts) <= keep:
        return messages
    boundary = starts[-keep]
    out = []
    # 回答の文が無かった問（エラーなど）は、質問が続かないように短い返事を挟む
    gap = {"role": "assistant", "content": [{"text": "（この質問には回答できませんでした）"}]}
    for m in messages[:boundary] + [None]:
        if m is None or _is_question(m):
            if out and out[-1]["role"] == "user":
                out.append(gap)
            if m is not None:
                out.append(m)
            continue
        texts = [c for c in m["content"] if "text" in c]
        if m["role"] != "assistant" or not texts:
            continue
        if out and out[-1]["role"] == "assistant":
            out[-1] = {"role": "assistant", "content": out[-1]["content"] + texts}
        elif out:
            out.append({"role": "assistant", "content": texts})
    return out + messages[boundary:]


def _question_index(messages, n):
    """n 問目（0始まり）の質問の位置。"""
    return [i for i, m in enumerate(messages) if _is_question(m)][n]


def _after_answer(conv, task_id, turn_start, judged, row):
    """返し終えた後の裏の処理。終わるまで会話の鍵を持ち、次の質問はそれを待つ。"""
    ledger = row.pop("_usage")
    token = usage.CURRENT.set(ledger)
    phase_token = usage.PHASE.set("summary")
    try:
        if row.get("status") == "error":
            return
        messages = conv.agent.messages
        # 過去の検索本文は次の要約まで保持する。毎問の書換えでキャッシュを壊さない。
        decision = judged["decision"]
        # 画像のバイト列は JSON にできないので、大きさは画像を印に置き換えた写しで測る
        trim = turn_start > 24 or len(json.dumps(store.json_safe(attachments.strip(messages)), ensure_ascii=False)) > 60000
        row["context_trimmed"] = False
        if decision in ("new", "back") and turn_start > 0:
            old = messages[getattr(conv, "topic_start", 0):turn_start]
            summary = topics.summarize(conv.current, _transcript(old))
            conv.shelf = [s for s in conv.shelf if s["heading"] != conv.current]
            conv.shelf.append({"heading": conv.current, "summary": summary})
            # 短い会話は先頭を保ち、話題が変わっただけではキャッシュを作り直さない。
            conv.topic_start = turn_start
            if trim:
                conv.agent.messages = messages[turn_start:]
                conv.topic_start = 0
                conv.last_context = None
                row["context_trimmed"] = True
        elif turn_start > 0 and trim:
            # 同じ話題が長く続いたら、古い3割を要約へ置き換える（直近は残す）
            cut = next(i for i in range(int(turn_start * 0.3), turn_start + 1) if _is_question(messages[i]))
            if cut > 0:
                heading = "これまでの会話" if getattr(conv, "topic_start", 0) > 0 else conv.current
                summary = topics.summarize(heading, _transcript(messages[:cut]))
                conv.shelf.append({"heading": f"{heading}（前半）", "summary": summary})
                kept = messages[cut:]
                topic_start = max(0, getattr(conv, "topic_start", 0) - cut)
                # 残した部分も、直近2問より前の検索結果は外す。話題の始まりは何問目かで付け直す
                nth = sum(1 for m in kept[:topic_start] if _is_question(m))
                kept = _drop_old_tools(kept)
                conv.agent.messages = kept
                conv.topic_start = _question_index(kept, nth) if topic_start else 0
                conv.last_context = None
                row["context_trimmed"] = True
        if decision == "back":
            conv.current = judged["heading"] or conv.current
        elif decision == "new":
            conv.current = judged["heading"]
        conv.shelf = conv.shelf[-12:]
        conv.turns += 1
        # 控えには画像を残さない（入れ物が入れ替わった後は、印の文だけが戻る）
        store.save_snapshot(conv.actor, conv.session, attachments.strip(conv.agent.messages), conv.state())
        if row.get("user"):
            store.remember_turn(conv.actor, conv.session, row["question"], row["answer"])
    except Exception as e:
        print(json.dumps({"after_answer_error": type(e).__name__, "detail": str(e)[:300]}))
    finally:
        try:
            store.log_turn({**row, "pk": conv.session, "topic": conv.current,
                            "turn": getattr(conv, "turns", 0), "usage": ledger.snapshot()})
        except Exception as e:
            print(json.dumps({"turn_log_error": type(e).__name__}))
        usage.CURRENT.reset(token)
        usage.PHASE.reset(phase_token)
        conv.lock.release()
        app.complete_async_task(task_id)


def _tool_label(name, question, current):
    if name in ("search_2026", "search_past"):
        return knowledge_label(name, question, current or "")
    return LABELS.get(name, "調べています")


def _tool_label_en(name):
    return LABELS_EN.get(name, "Looking into it")


async def _prebaked_turn(conv, turn, pb, model_question, started, base, ledger, session):
    """用意した回答を本番と同じ速さで流し、会話の履歴・記録・裏の処理は本番と同じにする。"""
    ledger.prebaked = True
    question = pb["q"]
    turn_start = len(conv.agent.messages)
    judged = prebaked.judged(pb, conv.current)
    # 深掘りの後の候補は用意していないので、本番どおり Haiku で作る
    nexts = (asyncio.create_task(asyncio.to_thread(topics.suggest_next, conv.current, conv.shelf, question))
             if pb["kind"] == "follow" else None)
    yield {"type": "topic", "heading": judged["heading"], "changed": judged["decision"] != "same"}
    first_ms = None
    async for ev in prebaked.play(pb):
        if ev["type"] == "tool":
            turn.tools_used.append(ev["name"])
            ev = {**ev, "label": _tool_label(ev["name"], question, conv.current)}
        elif first_ms is None:
            first_ms = store.elapsed_ms(started)
        yield ev
    answer = pb["answer"]
    conv.agent.messages.extend([{"role": "user", "content": [{"text": model_question}]},
                                {"role": "assistant", "content": [{"text": answer}]}])
    shown = tools.map_payload(pb["map"]) if pb.get("map") else None
    if shown:
        yield {"type": "map", **shown}
    if nexts is None:
        items = prebaked.suggestions(pb)
    else:
        try:
            items = await asyncio.wait_for(asyncio.shield(nexts), SUGGEST_WAIT)
        except Exception:
            items = []
    if items:
        yield {"type": "suggest", "items": items}
    if not shown:
        preview = await link_preview.for_answer(answer)
        if preview:
            yield {"type": "preview", **preview}
    yield {"type": "done"}
    conv.last_prebaked = question if pb["kind"] == "first" else None
    row = {**base, "question": question, "answer": answer, "first_ms": first_ms, "total_ms": store.elapsed_ms(started),
           "tools": turn.tools_used, "catalog": None, "model": "prebaked", "effort": None, "status": "ok",
           "prebaked": pb["kind"], "_usage": ledger, "initial_answer": answer,
           "research": {"decision_status": "skipped", "outcome": "not_started", "initial_tools": list(turn.tools_used)},
           "follow_up": False}
    task_id = app.add_async_task("after_answer", {"session": session})
    threading.Thread(target=_after_answer, args=(conv, task_id, turn_start, judged, row), daemon=True).start()


@app.entrypoint
async def invoke(payload, context):
    started = time.time()
    session = getattr(context, "session_id", None) or "local"
    # ログインした人は利用者のハッシュで覚え、端末をまたいでも同じ人として扱う（長期記憶もこの名前の下に残る）
    user = str(payload.get("user") or "")[:32]
    anon = str(payload.get("anon") or "anonymous")[:64]
    ipk = str(payload.get("ipk") or "")[:16]  # 送信元IPのハッシュ（スライドの回数だけに使う）
    actor = f"user-{user}" if user else anon
    question = str(payload.get("prompt", "")).strip()[:1000]
    tid = str(payload.get("tid") or "")[:40]  # 画面が質問ごとに作る番号（回答の評価を、この行へ結び付ける）
    via = str(payload.get("via") or "")[:10]  # 質問の出どころ（typed・ai・starter・link）
    en = payload.get("lang") == "en"  # 英語の画面から来た質問（確認役は en のときだけ渡す）
    ergo = payload.get("model") == "ergo"  # 画面の Ergo のスイッチ（確認役は ergo のときだけ渡す。会話の最初の質問で決まる）
    if payload.get("warmup"):
        # ページを開いたときの先読み。入れ物が起き、会話の控えも戻しておく
        await asyncio.gather(asyncio.to_thread(_warm_up), asyncio.to_thread(_conversation, actor, session, anon, **_ergo_kw(ergo)))
        # 「作ったスライド」を返す（画面を閉じたあとでも、開き直せばたどり着ける）。ログインしていない人は匿名IDの分だけ。
        # ログインした直後は、同じブラウザで匿名で作った分をその人の一覧へ移してから返す
        guest = anon if payload.get("anon") else ""
        if user or guest:
            try:
                if user and guest:
                    await asyncio.to_thread(slides.claim, SLIDES_TABLE, guest, user)
                items = await asyncio.to_thread(slides.recent, SLIDES_TABLE, slides.owner(user, guest))
                # 今日あと何本作れるか（メニューに出す。2026-12-02）。数えない人・読めないときは付けない
                left = await asyncio.to_thread(slides.remaining, SLIDES_TABLE, user, guest, user_daily=SLIDES_USER_DAILY,
                                               guest_daily=SLIDES_GUEST_DAILY, unlimited=bool(user) and user in SLIDES_UNLIMITED)
                if items or left is not None:
                    yield {"type": "slides_list", "items": [{"job": j["job"], "base": f"/s/{j['job']}/", "at": j["at"]} for j in items],
                           **({"remaining": left} if left is not None else {})}
            except Exception as e:
                print(json.dumps({"slides_list_error": type(e).__name__}))
        yield {"type": "done"}
        return
    if ergo or getattr(CONVERSATIONS.get(session), "ergo", False):
        payload = {**payload, "image": ""}  # Ergo は画像を読めない（画面も添付を隠す）
    image_key = attachments.owned_key(str(payload.get("image") or ""), str(payload.get("anon") or ""))
    if not question and image_key:
        question = attachments.DEFAULT_QUESTION_EN if en else attachments.DEFAULT_QUESTION
    if not question:
        yield {"type": "error", "message": EMPTY_EN if en else "質問を入れてから送ってください。"}
        yield {"type": "done"}
        return
    image = None
    if image_key:
        image = await asyncio.to_thread(attachments.load, image_key)
        if image is None:
            yield {"type": "error", "message": attachments.UNREADABLE_EN if en else attachments.UNREADABLE}
            yield {"type": "done"}
            return

    # 新しい会話の指示文を S3 のパックの新しい版で組めるよう、会話を取り出す前に確かめる（1分に1回まで）
    await asyncio.to_thread(pack.refresh)
    conv = _conversation(actor, session, anon, **_ergo_kw(ergo))
    await asyncio.to_thread(conv.lock.acquire)
    handed_off = False
    ledger = usage.Ledger()
    usage_token = usage.CURRENT.set(ledger)
    try:
        turn = tools.Turn()
        turn.workload_token = BedrockAgentCoreContext.get_workload_access_token()
        turn.user = user
        turn.anon = anon if payload.get("anon") else ""
        turn.ip = ipk
        tools.Turn.current = turn
        turn_start = len(conv.agent.messages)
        memories = []
        if user:
            try:
                memories = await asyncio.to_thread(store.recall, actor, question)
            except Exception as e:
                print(json.dumps({"recall_error": type(e).__name__, "detail": str(e)[:200]}))
        previous_context = getattr(conv, "last_context", None)
        model_question = _question_prompt(conv, question, memories) + (ANSWER_IN_ENGLISH if en else "")
        # 画像つきの質問は用意した回答を使わない（同じ文でも、聞いている中身は画像で変わる）。
        # 用意した回答は日本語なので、英語の画面でも使わない
        await asyncio.to_thread(prebaked.refresh)
        pb = None if image or en or getattr(conv, "ergo", False) else prebaked.lookup(question, getattr(conv, "last_prebaked", None))
        conv.last_prebaked = None
        if pb is not None:
            base = {"anon": actor, "user": user or None, "memories": len(memories),
                    **({"tid": tid} if tid else {}), **({"via": via} if via else {})}
            async for ev in _prebaked_turn(conv, turn, pb, model_question, started, base, ledger, session):
                yield ev
            handed_off = True
            return
        judge = asyncio.create_task(asyncio.to_thread(topics.judge, conv.current, conv.shelf, question))
        nexts = asyncio.create_task(asyncio.to_thread(topics.suggest_next, conv.current, conv.shelf, question, **({"lang": "en"} if en else {})))
        topic_sent, seen_tools, first_ms, answer, failed, maps_sent, slides_sent = False, set(), None, [], False, 0, 0

        def topic_event(j):
            changed = j["decision"] != "same"
            return {"type": "topic", "heading": j["heading"], "changed": changed}

        def tool_event(use):
            name = use.get("name")
            return {"type": "tool", "name": name, "label": _tool_label_en(name) if en else _tool_label(name, question, conv.current)}

        search_cut = []  # 検索の道具を呼び始めた時点の answer の位置（その前の文は前置き）
        asked = model_question
        if image:
            # 持つ画像は最新の1枚だけ。前の画像は印の文に置き換える（毎問の入力を増やし続けない）
            conv.agent.messages = attachments.strip(conv.agent.messages)
            asked = [{"text": model_question}, attachments.block(image)]
        try:
            async for ev in conv.agent.stream_async(asked):
                if "data" in ev and ev["data"]:
                    if first_ms is None:
                        first_ms = store.elapsed_ms(started)
                    answer.append(ev["data"])
                    yield {"type": "text", "text": ev["data"]}
                use = ev.get("current_tool_use")
                if use and use.get("toolUseId") and use["toolUseId"] not in seen_tools:
                    seen_tools.add(use["toolUseId"])
                    if use.get("name") in research.SEARCH_TOOLS:
                        search_cut.append(len(answer))
                    yield tool_event(use)
                while turn.maps[maps_sent:]:
                    yield {"type": "map", **turn.maps[maps_sent]}
                    maps_sent += 1
                while turn.slides[slides_sent:]:
                    yield {"type": "slides", **_public(turn.slides[slides_sent])}
                    slides_sent += 1
                if not topic_sent and judge.done():
                    topic_sent = True
                    yield topic_event(judge.result())
        except Exception as e:
            failed = True
            print(json.dumps({"agent_error": type(e).__name__, "detail": str(e)[:300]}))
            yield {"type": "error", "message": SORRY_EN if en else SORRY}

        if not failed and not "".join(answer).strip():
            # モデルが1文字も返さずに終えた回。空の吹き出しを出さず、失敗と同じく会話から外す。
            # 残すと次の普通の質問まで空になる（11/26）
            failed = True
            print(json.dumps({"empty_answer": True}))
            yield {"type": "error", "message": SORRY_EN if en else SORRY}
        if not failed:
            kept = research.drop_preamble(answer, search_cut)
            linked = _fix_links(conv, "".join(kept), "answer")
            if linked is not None:
                kept = [linked]
            short = await asyncio.to_thread(_shorten, conv, question, "".join(kept), en)
            if short is not None:
                kept = [short]
            if kept is not answer:
                answer = kept
                yield {"type": "replace", "text": "".join(answer)}
        initial_answer = "".join(answer)
        research_audit = {"decision_status": "skipped", "outcome": "not_started",
                          "initial_tools": list(turn.tools_used)}
        # 最初の回答は残し、追加調査が最後まで成功してから要約で丸ごと置き換える
        if not failed and "".join(answer).strip() and await asyncio.to_thread(
                research.needed, question, "".join(answer),
                _transcript(conv.agent.messages[-8:]), turn.tools_used, research_audit):
            followed = True
            yield {"type": "follow_up", "text": FOLLOW_UP_LEAD_EN if en else FOLLOW_UP_LEAD}
            turn.tool_calls = min(turn.tool_calls, MAX_TOOL_CALLS - 3)
            revised, revised_cut = [], []
            follow_up_start = len(conv.agent.messages)
            follow_up_tools_start = len(turn.tools_used)
            try:
                phase_token = usage.PHASE.set("follow_up")
                async for ev in conv.agent.stream_async(FOLLOW_UP):
                    if "data" in ev and ev["data"]:
                        revised.append(ev["data"])
                    use = ev.get("current_tool_use")
                    if use and use.get("toolUseId") and use["toolUseId"] not in seen_tools:
                        seen_tools.add(use["toolUseId"])
                        if use.get("name") in research.SEARCH_TOOLS:
                            revised_cut.append(len(revised))
                        yield tool_event(use)
                revised = research.drop_preamble(revised, revised_cut)
                if not research.SEARCH_TOOLS & set(turn.tools_used[follow_up_tools_start:]):
                    raise ValueError("follow-up skipped research")
                if not "".join(revised).strip():
                    raise ValueError("empty follow-up answer")
                linked = _fix_links(conv, "".join(revised), "follow_up")
                if linked is not None:
                    revised = [linked]
                short = await asyncio.to_thread(_shorten, conv, question, "".join(revised), en)
                if short is not None:
                    revised = [short]
                answer = revised
                research_audit["outcome"] = "replaced"
                yield {"type": "replace", "text": "".join(answer)}
            except Exception as e:
                research_audit["outcome"] = "failed"
                research_audit["error_type"] = type(e).__name__
                print(json.dumps({"follow_up_error": type(e).__name__, "detail": str(e)[:300]}))
                conv.agent.messages = conv.agent.messages[:follow_up_start]
                yield {"type": "follow_up", "text": FOLLOW_UP_FAILED_EN if en else FOLLOW_UP_FAILED}
            finally:
                research_audit["follow_up_tools"] = list(turn.tools_used[follow_up_tools_start:])
                usage.PHASE.reset(phase_token)
        else:
            followed = False

        judged = await judge
        if not topic_sent:
            yield topic_event(judged)
        for m in turn.maps[maps_sent:]:
            yield {"type": "map", **m}
        for d in turn.slides[slides_sent:]:
            yield {"type": "slides", **_public(d)}
        if turn.slides and turn.slides_skipped:
            yield {"type": "slides_skipped", "count": turn.slides_skipped, "reason": turn.slides_skip_reason}
        if turn.slides_login and not failed:
            yield {"type": "slides_login"}

        catalog_state = None
        preview_task = asyncio.create_task(link_preview.for_answer(''.join(answer))) if not failed and not turn.maps and not turn.slides else None
        if turn.verify is not None and not failed:
            try:
                result = await asyncio.wait_for(asyncio.wrap_future(turn.verify), VERIFY_WAIT)
            except Exception:
                result = None
            if result:
                lines = catalog.describe(result, en=en)
                catalog_state = "changed" if lines else "verified"
                if lines:
                    yield {"type": "catalog_update", "at": result["checked_at"], "lines": lines}
            else:
                catalog_state = "unchecked"
        if not failed and SLIDES_RUNTIME and not turn.slides and slides.offer("".join(answer), turn.tools_used, research.SEARCH_TOOLS):
            yield {"type": "slides_offer"}
        if not failed:
            # 受付直後に並行して作った候補を1回だけ使う。
            try:
                items = await asyncio.wait_for(asyncio.shield(nexts), SUGGEST_WAIT)
            except Exception:
                items = []
            if items:
                yield {"type": "suggest", "items": items}
        if preview_task:
            preview = await preview_task
            if preview:
                yield {"type": "preview", **preview}
        yield {"type": "done"}

        if failed:
            # 途中で失敗した質問は会話に残さない（壊れたやり取りが次の質問に混ざらないように）
            conv.agent.messages = conv.agent.messages[:turn_start]
            conv.last_context = previous_context
        row = {"anon": actor, "user": user or None, "memories": len(memories), "question": question, "answer": "".join(answer), "first_ms": first_ms,
               "total_ms": store.elapsed_ms(started), "tools": turn.tools_used, "x_search": turn.x_usage, "catalog": catalog_state,
               "model": _answer_models(ledger), "effort": None if getattr(conv, "ergo", False) else MAIN_EFFORT, "status": "error" if failed else "ok",
               "_usage": ledger, "initial_answer": initial_answer, "research": research_audit, "follow_up": followed, **({"image_bytes": len(image)} if image else {}), **({"tid": tid} if tid else {}), **({"via": via} if via else {}), **({"lang": "en"} if en else {})}
        task_id = app.add_async_task("after_answer", {"session": session})
        threading.Thread(target=_after_answer, args=(conv, task_id, turn_start, judged, row), daemon=True).start()
        handed_off = True
    finally:
        usage.CURRENT.reset(usage_token)
        tools.Turn.current = None
        if not handed_off:
            conv.lock.release()


def _require_configuration():
    if not all((FOLLOW_UP, prompt.BASE, research.CHECK, topics.JUDGE, topics.NEXT, topics.SUMMARY, topics.SUMMARY_GROUNDING)):
        raise RuntimeError("agent の *.local.txt を設定してください")


if __name__ == "__main__":
    _require_configuration()
    # 新しい会話の最初の返事が遅いときの切り分け用に、読み込みにかかった時間を残す
    print(json.dumps({"boot": "imports_done", "seconds": round(time.time() - _BOOT, 2)}), flush=True)
    app.run()
