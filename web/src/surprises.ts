// 回答のおまけ。本人の体験は公開資料で確認した文だけを使う。
import { bookGifts, githubGifts, qiitaGifts } from './topic-gifts';
export interface Surprise { id: string; title: string; text: string; english?: string; source?: string; sourceLabel?: string; image?: string; preview?: boolean; cover?: boolean; pose: 'idea' | 'pc' }
import { gifts, decks } from './surprise-data';
export { gifts, decks };
export interface GiftState { turns: number; lastTurn: number; lastAt: number; seen: string[] }
export const freshState = (): GiftState => ({ turns: 0, lastTurn: -3, lastAt: 0, seen: [] });
export const isSupport = (id: string): boolean => id === 'support' || id === 'support-github' || id === 'support-x';
export const SUPPORT_INTERVAL = 7 * 24 * 60 * 60 * 1000;
// 支援案内には初回の強制表示を適用せず、保存不可・破損時も控える。
// 'support-x' は X のサブスクをやめて外した旧案内。表示済みの記録が残る人のために判定にだけ残す。
export function chooseSupport(state: GiftState, lastShown: number | null, now: number, random: () => number = Math.random): Surprise | undefined {
  if (lastShown === null || !Number.isFinite(lastShown) || lastShown < 0 || state.turns < 5 || state.seen.some(isSupport)) return;
  if (lastShown > 0 && now - lastShown < SUPPORT_INTERVAL) return;
  if (state.seen.length >= 3 || state.turns - state.lastTurn < 2 || (state.seen.length > 0 && now - state.lastAt < 60_000)) return;
  if (random() >= .1) return;
  return gifts['support-github'];
}
// 1会話で貼る上限。話題に合う資料を増やしたので、3枚から6枚へ増やした（11/7（土）みのるん指示）。
export const GIFT_LIMIT = 6;
export function chooseGift(state: GiftState, candidates: Surprise[], now: number, random: () => number = Math.random, chance = .6): Surprise | undefined {
  if (state.turns < 1 || state.seen.length >= GIFT_LIMIT || state.turns - state.lastTurn < 2 || (state.seen.length > 0 && now - state.lastAt < 60_000)) return;
  const available = candidates.filter(g => !state.seen.includes(g.id));
  // 初回は外れ続けても4回答目で出会える。以後は通常の抽選を続ける。
  if (!available.length || (random() >= chance && !(state.seen.length === 0 && state.turns >= 4))) return;
  return available[Math.floor(random() * available.length)];
}
// 手元確認の ?gift=ID で、話題の付箋も呼び出せるようにする。
export const findGift = (id: string): Surprise | undefined =>
  gifts[id] ?? [...decks, ...qiitaGifts, ...githubGifts, ...bookGifts].find(g => g.gift.id === id)?.gift;
export function candidatesFor(question: string, topic: string, expoDepth: number): Surprise[] {
  const context = question + ' ' + topic;
  const result: Surprise[] = [];
  if (/キーノート|基調講演|通訳|レシーバー|keynote/i.test(context)) result.push(gifts.experience);
  if (/expo|展示|ブース/i.test(context) && expoDepth >= 2) result.push(gifts.english);
  if ((/(2025|去年|昨年|開発秘話)/.test(context) && /エージェント|agent/i.test(context)) || /このアプリ|このエージェント|みのるんエージェント|どうやって作/.test(context)) result.push(gifts.slide);
  for (const { gift, when } of [...decks, ...qiitaGifts, ...githubGifts, ...bookGifts]) if (when.test(context)) result.push(gift);
  // 質問に合う付箋が無い回では出さない。既定の1枚へ落とすと無関係な資料が貼られる。
  return result;
}
