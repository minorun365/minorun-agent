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
// 特に推したい催し（KAG の re:Cap）の問い。開催日まで、初回の3問の2回に1回はここから1問を入れる
// （2026-11-24 みのるん指示「結構プッシュしたいイベント」）。問いは事前回答のある after-recap の用意した質問
export const PUSH_QUESTIONS = [
  'KAGのre:Capでは何を話す？', 'KAGのre:Capは誰でも参加できる？',
  'KAGのre:Capに懇親会はある？', 'みのるんの帰国後の登壇は？',
];
export const PUSH_UNTIL = Date.parse('2026-12-17T21:00:00+09:00');
export const PUSH_RATE = 0.5;
