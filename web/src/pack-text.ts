// 画面の固有の文言（英語の挨拶・時計・1日の上限の文・推したい催しの問い）。packs/build.mjs が web/src/pack-text.ts へ写す
export const GREET_EN = "Hi, I'm Minorun!<br>Ask me anything about AWS re:Invent 2026.";
// 上に出す時計（左から順に）
export const CLOCKS = [
  { ja: 'ラスベガス', en: 'Las Vegas', tz: 'America/Los_Angeles' },
  { ja: '日本', en: 'Japan', tz: 'Asia/Tokyo' },
];
export const DAILY_LIMIT_TEXT = {
  ja: '今日はたくさんお話ししたので、続きは明日にしましょう。日本時間0時（ラスベガス7時）に、またお話しできるようにしておきますね。',
  en: "We've talked a lot today, so let's continue tomorrow. I'll be ready again at midnight Japan time (7 a.m. in Las Vegas).",
};
// 特に推したい催しの問い。期間ごとに並べ、いま期限内の最初の期間から、初回の3問の2回に1回は1問を入れる。
// KAG の re:Capは事前回答のある after-recap の用意した質問。
// JAWS-UG の AI Builders Day（12/19（土）。）は道具 get_event_sessions で答える問いなので
// tool: true を付け、期限内だけ最初の質問の例の束にも入れる（web/src/starters.ts。束に入っている問いだけが出るため）
export const PUSH_PERIODS: { until: number; questions: string[]; tool?: boolean }[] = [
  {
    until: Date.parse('2026-12-17T21:00:00+09:00'),
    questions: ['KAGのre:Capでは何を話す？', 'KAGのre:Capは誰でも参加できる？', 'KAGのre:Capに懇親会はある？', 'みのるんの帰国後の登壇は？'],
  },
  {
    until: Date.parse('2026-12-20T00:00:00+09:00'),
    tool: true,
    questions: ['AI Builders Dayの受付は何時？', '12/19の15時からのおすすめは？', '12/19でMCPの話をする回は？', '12/19のDuckDBの回の予習は？', '次に行けるJAWS-UGの勉強会は？'],
  },
];
export const PUSH_RATE = 0.5;

// 会期が終わってからの見せ方。re:Invent 2026 の閉幕後に開いた画面では、
// 利用者の関心が「来年の渡航準備」「2026年の新発表」「各地の re:Cap」「12/19 の AI Builders Day」へ移ったので、
// 初回の質問の例を会期後の話題だけに絞り、下の手書きの束から1問を必ず入れる（web/src/starters.ts）。
// 手書きの問いはナレッジベースと道具（search_community_events など）で答える。
export const AFTER_EVENT = {
  from: Date.parse('2026-12-05T00:00:00-08:00'),
  // 初回の候補に残す話題（現地の移動・会場・ホテル・紛失などの束は外す）
  topics: [
    'future-invent', 'prep-approval', 'after-recap', 'community-programs', 'recent-updates', 'history-announcements',
    'tech-agents', 'tech-bedrock', 'tech-ai-work', 'tech-output', 'kag-tech', 'kag-activities',
    'about-minorun-kag', 'minorun-books', 'about-this-app',
  ],
  questions: [
    ['来年のre:Inventへ今やる準備は？', '来年に向けて取るならどのAWS資格？', '来年の参加費はいくら見込む？', 'パスポートの期限はいつ確かめる？', '来年の参加を上司にどう相談する？'],
    ['re:Invent 2026の主な発表は？', 'Amazon Ergoって何？', 'AWS Contextは何ができる？', 'DuckDBで動くAthenaは何が良い？', 'Kiro reviewerは何をしてくれる？', 'AI cost governanceって何？', '発表の日本語まとめはどこで読める？'],
    ['年末年始のre:Capイベントは？', '東京で行けるre:Capは？', 'オンラインで見られるre:Capは？', '1月にあるre:Capイベントは？', '関西で開かれるre:Capは？', 're:CapでLTするなら何を話す？'],
  ],
  questionsEn: [
    ['How should I prepare for re:Invent next year?', 'Which AWS cert should I aim for next year?', 'How much should I budget for next year?'],
    ['What were the big re:Invent 2026 launches?', 'What is Amazon Ergo?', 'What can AWS Context do?'],
    ['Are there re:Cap events I can join?', 'Any online re:Cap events?'],
    ['How was this app built?'],
  ],
};

// 最初に出す吹き出しのあいさつ。期限の早い順に並べ、いま期限内の最初の文を出す（web/src/main.ts）
export const GREET_PERIODS: { until: number; ja: string; en: string }[] = [
  {
    until: Date.parse('2026-12-05T00:00:00-08:00'),
    ja: 'こんにちは、みのるんです。<br>AWS re:Invent 2026 のことなど、気軽に聞いてくださいね！',
    en: GREET_EN,
  },
  {
    until: Infinity,
    ja: 'こんにちは、みのるんです。<br>AWS re:Inventのアップデートや、帰国後のコミュニティ勉強会のことなど何でも聞いてくださいね！',
    en: "Hi, I'm Minorun!<br>Ask me anything about AWS re:Invent updates or community meetups back home.",
  },
];
export const greetFor = (now = Date.now()) => GREET_PERIODS.find((p) => now < p.until) ?? GREET_PERIODS[GREET_PERIODS.length - 1];
