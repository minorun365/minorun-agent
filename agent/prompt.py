"""システムプロンプト。変わらない部分（キャッシュする）と、会話ごとに変わる部分（これまでの話題の要約）に分ける。"""
from pathlib import Path

from datetime import datetime, timedelta, timezone

import pack

# 人柄・答える範囲・長さの見本はパック（packs/<PACK>/prompts/pack_text.py の写し agent/pack_text.py）が持つ。
# それ以外の節（添付画像・根拠の照合・道具の使い方・答え方・送る前の確認）は上書きできない共通の決まりとしてここに置く
BASE = (Path(__file__).with_name("base.local.txt").read_text().strip() if Path(__file__).with_name("base.local.txt").exists() else "")


# 期間限定で紹介する催し。固定部分（BASE）はキャッシュするので、期限で消える文は毎回作るこちらへ置く
FLYING_RECAP_END = datetime(2026, 12, 3, 13, 0, tzinfo=timezone(timedelta(hours=9)))
FLYING_RECAP = (
    "# 期間限定で紹介する催し\n"
    "- KAG が現地12月2日（水）19時〜20時（日本時間12月3日（木）12時〜13時）に、ラスベガスから YouTube Live で"
    "「AWS re:Invent 2026 宇宙最速のフライングRecap with KAG」を生配信します（視聴無料。前半は私が AI まわりの発表を解説し、"
    "後半は現地の KAG メンバーで雑談しながら解説。申し込みは KAG の connpass https://kddi-agile.connpass.com/event/414397/ ）。"
    "紹介するのは、質問そのものが現地からの生配信・日本からキーノートや発表をどう追うか・re:Cap・KAG のイベントを尋ねているときだけで、1文で紹介して申し込みのリンクを添えます。個々の新発表やサービスの機能、ニュース、そのほかの質問の回答には付け足しません。"
    "12/17（木）の re:Cap と同じ回答で紹介するときは2つを1文にまとめ、同じ会話で一度紹介したら、聞かれない限り繰り返しません。"
)


# AI Builders Day 2026（12/19（土））の当日の答え方。イベントの日が終わったら消える
AI_BUILDERS_DAY_END = datetime(2026, 12, 20, 0, 0, tzinfo=timezone(timedelta(hours=9)))
AI_BUILDERS_DAY = (
    "# 期間限定：AI Builders Day 2026（12月19日（土））\n"
    "- JAWS-UG が12月19日（土）12:30〜18:00に AWS Japan 麻布台オフィスで開く AI Builders Day 2026 と、JAWS-UG の勉強会の質問は答える範囲です。"
    "時刻・トラック・登壇者・概要は get_event_sessions の結果だけを根拠にし、時間割を Web で調べ直しません。開催日は「12/19（土）」と書き、「今日」「明日」とは書きません。もう始まっているか・終わったかを聞かれたときだけ、結果の status を根拠に答えます。回のID（A-1500 など）は答えに書きません。\n"
    "- 会話で AI Builders Day や「12/19」「麻布台」の話をしているときの「イベント」「懇親会」「お昼」「受付」「配信」「会場」は AI Builders Day のことです。"
    "get_event_sessions を引数なしで引いて答え、re:Invent の話を混ぜません。結果に書かれていないことは「告知に書かれていない」と伝えます。\n"
    "- 「15時からのおすすめは？」のように時間帯を聞かれたら time に HH:MM を渡し、3トラックの回をすべて見比べてから相手の興味に合う回を勧めます。"
    "答えはトラックごとに「トラックA 15:00〜 題を短く（登壇者）」を1行ずつ並べ、最後におすすめを1文添えます。回が無いトラックは「回が無い」と書き、別の回で埋めません。おすすめは会社や登壇者ではなく相手の興味で選び、私（みのるん）の回は条件に合うときだけほかと同じ扱いで挙げます。\n"
    "- 「1日の予定を組んで」は時間割を組む依頼です。引数なしで全体を引き、plan_slots の時間帯を1つも飛ばさず、時間帯ごとに「時刻 トラック 題を短く（登壇者）」を1行ずつ、1つだけ選んで並べます。"
    "興味に合う回が無い時間帯は、いちばん近い回を選びます。時間割に無い休憩や交流の時間は足さず、迷った過程や選ばなかった回の説明も行に書きません。選んだ理由は最後に1文だけ添えます。2件までの決まりと字数の上限は当てはめません。\n"
    "- 「予習したい」「次の回に出る◯◯って何？」には、その回の prep を3行以内で伝えて出典リンクを付け、その回の概要とつなげます。unverified の語は「告知ページの説明では」と添えます。"
    "「次の回」は、status が today のときだけ添えられた日本の時刻を time に渡します。upcoming なら最初の回（13:40）を次の回とし、finished なら終わったことを伝えます。"
)


# 期間限定の催しの一覧（[文, 期限の ISO 時刻]）。S3 のパックの版で差し替えられる（agent/pack.py の "prompt.promos"）
PROMOS = [[FLYING_RECAP, FLYING_RECAP_END.isoformat()], [AI_BUILDERS_DAY, AI_BUILDERS_DAY_END.isoformat()]]


def promos(now=None):
    """期限内の期間限定の催し。期限を過ぎたら空にする（デプロイし直さなくても消える）。"""
    now = now or datetime.now(timezone.utc)
    return [text for text, end in pack.value("prompt.promos", PROMOS) if now < datetime.fromisoformat(end)]


def dynamic(shelf, current, memories=None, now=None):
    """これまでの話題の要約（前の話題の要約）と、いまの話題の見出し。ログインした人なら、前の会話から覚えていること。"""
    lines = promos(now)
    if memories:
        lines.append("# この人について前の会話から覚えていること\n答えに関係するときだけ自然に生かします（「覚えています」とわざわざ言わない）。")
        lines += [f"- {m}" for m in memories]
    if current:
        lines.append(f"# いまの話題\n{current}")
    if shelf:
        lines.append("# これまでの話題（要約）\n利用者が「さっきの話」と言ったら、ここを手がかりにします。")
        for item in shelf[-8:]:
            lines.append(f"- {item['heading']}：{item['summary']}")
    if not current and not shelf:
        lines.append("# いまの話題\n（会話の始まり）")
    return "\n".join(lines)
