"""長すぎる回答を、補助モデル（Haiku）で上限の長さまで削る。

回答の指示には「60〜120字・多くても150字」と書いてあるが、本番では毎回3〜4割の回答がこれを超える
（12/1 の会期1日目は 139問中52問。セッションの一覧・記事の紹介・速報で300〜470字）。
指示文を強めても10月末から直らなかったので、書き終えた回答を測り、超えたものだけ削って吹き出しを置き換える。

削った結果は機械で確かめ、だめなら元の回答のまま返す。
- 元の回答に無いリンクが増えていない（事実の付け足し・出典のすり替えを防ぐ）
- 元の回答にあったリンクを全部落としていない
- 削ったあとも上限を大きく超えていない、元より短い
翻訳・時間割・件数の指定のように、利用者が長さを求めた問いは削らない（補助モデルが KEEP を返す）。
"""
import json
import re

import topics

LINK = re.compile(r"\[([^\]\n]+)\]\((https?://[^\s)]+)\)")
URL = re.compile(r"https?://[^\s)\]]+")

LIMIT_JA = 150   # 指示文の上限（出典のラベルとURLを除いた本文）
TARGET_JA = 120  # 補助モデルへ伝える目安（字数を数えるのが苦手で、上限を伝えると上限を超えて返すため）
TRIGGER_JA = 170  # これを超えたら削る（少し超えただけの回答は待たせてまで削らない）
LIMIT_EN = 70    # 英語は語数
TARGET_EN = 55
TRIGGER_EN = 85

SYSTEM = """あなたは、スマホのチャットの吹き出しに載せる回答を短く削る編集者です。
渡された「回答」を、意味と事実を変えずに上限の長さまで削って、削った回答の本文だけを返します。

削り方：
- 最初の1文は質問への結論にします。結論に要らない前置き・言い換え・まとめ・励まし・補足の2つ目以降を落とします。
- セッション・記事・候補が3つ以上並んでいたら、質問にいちばん合う1〜2個だけ残します。
- 回答に書かれていない事実・数字・評価を足しません。言い換えで意味を変えません。日時・場所・名前・数字はそのまま写します。
- リンクは [ラベル](URL) の形のまま、残した文に付いていたものだけ残します。新しいリンクを作らず、URL を1字も変えません。ラベルが記事名のように長いときは「AWS公式ブログ」のような短い名前に置き換えてかまいません（URL はそのまま）。
- 見出し・表・「出典」の節は作りません。箇条書きは2〜3項目までなら残してかまいません。
- 回答の口調（です・ます、一人称の「私」）と言語（日本語なら日本語、英語なら英語）を保ちます。

利用者が翻訳・全文・一覧・時間割・1日の予定・件数（「5つ」など）・詳しい説明をはっきり求めている質問なら、削らずに KEEP とだけ返します。"""


# 時間割・1日の予定を組む依頼は、補助モデルに聞かずに削らない（行を削ると予定が欠ける。AI Builders Day の
# 「1日の予定を組んで」を KEEP と見なさないことがあるため、2026-12-16）
KEEP_QUESTION = re.compile(r"(1|一)日の(予定|スケジュール|回り方|過ごし方)|時間割|タイムテーブル|予定を(組|立て)|スケジュールを(組|立て)", re.I)

LABEL_CHIP = 30  # 画面は短いリンクの見出しを小さなラベルにする。これより長い見出し（記事名をまるごと入れたもの）は本文として読まれる


def _plain(text):
    # 短い見出しのリンクは数えない。長い見出しは画面で本文と同じく場所を取るので、見出しの文字は数える（URLは数えない）
    # （12/1、記事名を丸ごと見出しにした回答が334字に見えるのに、見出しを外して数えて削らなかった）
    text = LINK.sub(lambda m: m.group(1) if len(m.group(1)) > LABEL_CHIP else "", text)
    text = URL.sub("", text)
    return re.sub(r"[\s*#>`|\-]", "", text)


def size(text, en=False):
    if en:
        return len(re.findall(r"[A-Za-z0-9][A-Za-z0-9'’.\-]*", LINK.sub(r"", URL.sub("", text))))
    return len(_plain(text))


def _links(text):
    return {u.rstrip(".,;:") for _, u in LINK.findall(text)} | {u.rstrip(".,;:") for u in URL.findall(LINK.sub("", text))}


def check(original, tightened, en=False):
    """削った回答を使ってよいか。だめな理由（なければ None）。"""
    if not tightened.strip():
        return "empty"
    before, after = _links(original), _links(tightened)
    if after - before:
        return "new_link"
    if before and not after:
        return "dropped_all_links"
    limit, n = (LIMIT_EN, size(tightened, True)) if en else (LIMIT_JA, size(tightened))
    if n >= size(original, en):
        return "not_shorter"
    if n > limit * 1.07:
        return "still_long"
    return None


def needed(text, en=False):
    return size(text, en) > (TRIGGER_EN if en else TRIGGER_JA)


def tighten(question, text, en=False):
    """長すぎれば削った本文を、そのままでよければ None を返す。"""
    if not needed(text, en):
        return None
    if KEEP_QUESTION.search(question or ""):
        print(json.dumps({"tighten": "keep_schedule", "size": size(text, en)}))
        return None
    before = size(text, en)
    unit = "語" if en else "字"
    target, limit = (TARGET_EN, LIMIT_EN) if en else (TARGET_JA, LIMIT_JA)
    note = "リンクを除く語数" if en else "リンクのラベルとURLを除いた本文の字数"
    prompt = f"目安: {target}{unit}前後、{limit}{unit}を超えない（{note}）\n\n質問:\n{question}\n\n回答:\n{text}"
    out, why = "", None
    for attempt in range(2):
        try:
            out = topics._ask(SYSTEM, prompt, 2000, "tighten").strip()
        except Exception as e:
            print(json.dumps({"tighten_error": type(e).__name__, "detail": str(e)[:200]}))
            return None
        if out.upper().startswith("KEEP"):
            print(json.dumps({"tighten": "keep", "size": before}))
            return None
        why = check(text, out, en)
        if why == "still_long":
            # 長いまま返したら、何字だったかを伝えて、その版をもう1回削らせる
            prompt = (f"目安: {target}{unit}前後、{limit}{unit}を超えない（{note}）\n"
                      f"いまの版は{size(out, en)}{unit}で、まだ長すぎます。いちばん大事な1〜2文だけ残してください。\n\n"
                      f"質問:\n{question}\n\n回答:\n{out}")
        elif why == "dropped_all_links":
            prompt += "\n\n前の版はリンクを全部落としていました。残した文に付いていた [ラベル](URL) を、少なくとも1つそのまま残してください。"
        else:
            break
    if why == "still_long" and size(out, en) <= size(text, en) * 0.8:
        # 2回削っても上限を少し超えたが、元より2割以上短い。長い元の回答より削った方を出す
        why = None
    if why:
        print(json.dumps({"tighten": "rejected", "why": why, "size": before, "after": size(out, en)}))
        return None
    print(json.dumps({"tighten": "done", "size": before, "after": size(out, en)}))
    return out
