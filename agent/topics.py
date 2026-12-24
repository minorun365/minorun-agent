"""話題の判定と要約（補助モデル Haiku 5.5）。どちらも利用者を待たせない位置で動かす。

判定：質問が届いたら回答と同時に始め、「同じ・新しい・戻る」と見出しを返す。迷ったら「同じ」。
要約：回答を返し終えた後、話題が変わっていたら前の話題を200字ほどにまとめて、これまでの話題の要約に足す。
"""
from pathlib import Path

import datetime
import json
import re
import secrets

import after_event
import boto3
import fallback
import pack
import usage

from settings import JST, MODEL_AUX, MODEL_AUX_API, REGION, bedrock_id

_bedrock = boto3.client("bedrock-runtime", region_name=REGION)


def _json_ok(text):
    try:
        json.loads(text)
        return True
    except ValueError:
        return False


def _ask(system, text, max_tokens, phase):
    # 考える分にもトークンを使うので、上限は本文の長さより十分大きくする（少ないと本文が空で返る）
    max_tokens = max(max_tokens, 2000)
    ledger = usage.CURRENT.get()
    # phase（topic・summary・suggest・research_check）は呼ぶ側が渡す。指示文は S3 の版で替わり、公開版では空にもなるので、文の一致では見分けない
    if ledger:
        ledger.begin()
    # Claude API（Max プランの API クレジット）を先に使い、使えなければ Bedrock で聞く
    model, tokens, failed = MODEL_AUX, None, False
    try:
        got = fallback.ask_text(MODEL_AUX_API, system, text, max_tokens, "low")
        if got:
            model, (out, tokens) = MODEL_AUX_API, got
            return out
        res = _bedrock.converse(
            modelId=bedrock_id(MODEL_AUX), system=[{"text": system}],
            messages=[{"role": "user", "content": [{"text": text}]}],
            inferenceConfig={"maxTokens": max_tokens},
            additionalModelRequestFields={"output_config": {"effort": "low"}},
        )
        tokens = res.get("usage")
        return "".join(b.get("text", "") for b in res["output"]["message"]["content"])
    except BaseException:
        failed = True
        raise
    finally:
        if ledger:
            ledger.end(model, phase, tokens, failed)


JUDGE = (Path(__file__).with_name("judge.local.txt").read_text().strip() if Path(__file__).with_name("judge.local.txt").exists() else "")


def judge(current, shelf, question):
    listing = "\n".join(f"{i}: {s['heading']}" for i, s in enumerate(shelf)) or "（なし）"
    text = f"いまの話題: {current or '（なし。会話の最初の質問）'}\nこれまでの話題:\n{listing}\n新しい質問: {question}"
    try:
        raw = _ask(pack.value("topics.JUDGE", JUDGE), text, 400, "topic")
        data = next(json.loads(m) for m in reversed(re.findall(r"\{[^{}]*\}", raw)) if _json_ok(m))
        if data.get("decision") not in ("same", "new", "back"):
            raise ValueError(raw)
        if not current:
            data["decision"] = "new"
        if data["decision"] == "same":
            data["heading"] = current
        if data["decision"] == "back":
            if isinstance(data.get("back_index"), int) and 0 <= data["back_index"] < len(shelf):
                data["heading"] = shelf[data["back_index"]]["heading"]
            else:
                data["decision"] = "new"
        return data
    except Exception as e:  # 判定に失敗したら同じ話題として扱う
        print(json.dumps({"topic_judge_error": type(e).__name__, "raw": (locals().get("raw") or "")[:200]}, ensure_ascii=False))
        if not current:
            return {"decision": "new", "heading": _heading(question), "back_index": None}
        return {"decision": "same", "heading": current, "back_index": None}


def _heading(question):
    q = re.sub(r"\s+", " ", question).strip()
    return q[:15]


SUMMARY_GROUNDING = (Path(__file__).with_name("summary_grounding.local.txt").read_text().strip() if Path(__file__).with_name("summary_grounding.local.txt").exists() else "")

SUMMARY = (Path(__file__).with_name("summary.local.txt").read_text().strip() if Path(__file__).with_name("summary.local.txt").exists() else "")


def summarize(heading, transcript):
    try:
        return _ask(pack.value("topics.SUMMARY", SUMMARY), f"話題: {heading}\n\n{transcript}", 1200, "summary").strip()
    except Exception as e:
        print(json.dumps({"topic_summary_error": type(e).__name__}))
        return transcript[-300:]


NEXT = (Path(__file__).with_name("next.local.txt").read_text().strip() if Path(__file__).with_name("next.local.txt").exists() else "")
NEXT_AFTER = (Path(__file__).with_name("next_after.local.txt").read_text().strip() if Path(__file__).with_name("next_after.local.txt").exists() else "")
# 3つ目の候補（別の話題）の切り口。会期後は data/after-event.json の angles を使う
ANGLES = (
    "最近のAWSサービスの更新（生成AI以外も）",
    "Jam・GameDay・チョークトークから参加目的に合うセッションを探す",
    "会期の曜日と昼前・昼食後からセッションを探す",
    "ラスベガスでの食事や移動",
    "参加者の交流やコミュニティ",
    "みのるんの技術ナレッジやこのアプリの作り",
)


def suggest_next(current, shelf, question, answer="", lang="ja"):
    """次の質問の候補を3つ（深掘り2つ＋別の話題1つ）作る。answer があれば回答で触れなかった続きを聞かせる。失敗したら空。"""
    past = "、".join(s["heading"] for s in shelf[-4:]) or "（なし）"
    text = f"いまの話題: {current or '（なし）'}\nこれまでの話題: {past}\n直前の質問: {question}"
    after = after_event.active()
    if after:
        text = f"今日: {datetime.datetime.now(JST).date().isoformat()}（日本時間）\n{text}"
    angle = secrets.choice(after_event.ANGLES if after else ANGLES)
    text += f"\n今回の別の話題の切り口: {angle}。直前やこれまでの話題と重なるなら他の話題を選ぶ。"
    if answer:
        text += f"\n直前の回答（この続きを深掘りにする）: {answer[:600]}"
    en = lang == "en"
    if en:
        # 英語の画面：候補も英語の短い問いにする（日本語の24字の代わりに60字まで）
        text += "\n利用者は英語の画面を使っている。3つとも自然な英語の短い質問（1つ60字以内）で書く。"
    try:
        raw = _ask(pack.value("topics.NEXT_AFTER", NEXT_AFTER) if after else pack.value("topics.NEXT", NEXT), text, 300, "suggest")
        # 言い直して配列を2つ続けて返すことがあるので、最後に読める配列（言い直した方）を使う
        items = next(json.loads(m) for m in reversed(re.findall(r"\[[^\[\]]*\]", raw)) if _json_ok(m))
        items = [re.sub(r"\s+", " ", str(i)).strip() for i in items if str(i).strip()]
        items = [i if i.endswith(("？", "?")) else i + ("?" if en else "？") for i in items]
        return list(dict.fromkeys(i for i in items if len(i) <= (60 if en else 24) and i != question))[:3]
    except Exception as e:
        print(json.dumps({"suggest_error": type(e).__name__, "raw": (locals().get("raw") or "")[:200]}, ensure_ascii=False))
        return []
