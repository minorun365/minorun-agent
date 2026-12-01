// 1回でまとめて頼んだスライド・動画（2026-12-02 みのるん決定）。吹き出しに1本1行で並べ、上の帯と右上のメニューも同じ見え方にする。
// 1本ずつに受付の時点で名前（記事のドメイン・テーマ・資料のファイル名）が付くので、完成を待たずに見分けられる。

import { tr } from './i18n';
import { stripView, isVideoBase, type StripView } from './slides-strip';
import type { SlidesStatus } from './slides-card';

export interface JobStatus extends SlidesStatus { label?: string; name?: string }

const esc = (s: string) => s.replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]!));
export const OK_JOB_BASE = /^\/[sv]\/[A-Za-z0-9]{8,32}\/$/;

/** 1行の名前。できたら題、作成中は受付で付けた名前、無ければ種類の名前 */
export function jobName(base: string, s: JobStatus | null): string {
  const t = s?.stage === 'done' && s.title ? s.title : s?.label || s?.name || '';
  return t || (isVideoBase(base) ? tr('解説動画', 'Video') : tr('スライド', 'Slides'));
}

/** 何本が作成中・できた・作れなかったか */
export function tally(views: StripView[]) {
  return {
    working: views.filter((v) => v.kind === 'working').length,
    done: views.filter((v) => v.kind === 'done').length,
    error: views.filter((v) => v.kind === 'error').length,
  };
}

/** 上の帯と吹き出しの見出しに出す、まとめの1行（「作成中 2・できた 1」） */
export function summaryLine(views: StripView[]): string {
  const n = tally(views);
  if (!n.working) {
    if (!n.error) return tr(`${n.done}本できました！`, `${n.done} ready!`);
    return n.done ? tr(`${n.done}本できました（${n.error}本は作れませんでした）`, `${n.done} ready, ${n.error} failed`) : tr('作れませんでした', 'Failed');
  }
  const parts = [tr(`作成中 ${n.working}`, `Making ${n.working}`)];
  if (n.done) parts.push(tr(`できた ${n.done}`, `${n.done} ready`));
  if (n.error) parts.push(tr(`失敗 ${n.error}`, `${n.error} failed`));
  return parts.join(tr('・', ' · '));
}

/** 受け付けた直後の見出し。スライドと動画が混ざるときは種類ごとの本数を言う */
export function batchTitle(bases: string[]): string {
  const v = bases.filter(isVideoBase).length, s = bases.length - v;
  if (!v) return tr(`スライドを${s}本作っています`, `Making ${s} slide decks`);
  if (!s) return tr(`解説動画を${v}本作っています`, `Making ${v} videos`);
  return tr(`スライド${s}本と動画${v}本を作っています`, `Making ${s} decks and ${v} videos`);
}

/** 残り本数の一言。0本のときは「今日の分はこれで最後です」と言う（「あと0本」は読みづらいため） */
export const remainingLine = (n?: number | null) => (n == null ? '' : n === 0 ? tr('今日の分はこれで最後です', 'That was the last one for today') : tr(`今日はあと${n}本作れます`, `${n} more today`));

/** 何本か受け付けたあと、上限で作れなかった分の一言（受け付けた回は本文を描かないので、カードの下に出す） */
export function skippedText(n: number, reason: string, unit: '本' | 'つ' = '本'): string {
  if (reason === 'guest_limit') return tr(`残りの${n}${unit}は、ログインなしで作れる今日の分を超えるため作れませんでした。Google でログインすると、もっと作れます。`, `${n} more couldn't be made without logging in. Log in with Google to make more.`);
  if (reason === 'error') return tr(`残りの${n}${unit}は受け付けられませんでした。少し時間をおいて、もう一度頼んでください。`, `${n} more couldn't be accepted. Please try again in a moment.`);
  if (reason === 'busy') return tr(`残りの${n}${unit}は、今日は全体の上限に達したため作れませんでした。明日また頼めます。`, `${n} more couldn't be made: today's overall limit was reached.`);
  return tr(`残りの${n}${unit}は今日の上限を超えるため作れませんでした。明日（日本時間の0時以降）にまた頼めます。`, `${n} more couldn't be made today (daily limit). Try again tomorrow.`);
}

/** 1行の中身。できたら表紙とリンク、作成中は名前と段階、失敗は名前と「作れませんでした」 */
export function jobRow(base: string, s: JobStatus | null, v: StripView): string {
  const name = esc(jobName(base, s));
  if (v.kind === 'done') {
    const img = isVideoBase(base) ? 'poster.jpg' : 'og.jpg';
    return `<li class="done"><a href="${esc(base)}" target="_blank" rel="noopener"><img src="${esc(base)}${img}" alt="" width="64" height="36"><span class="tx"><span class="n">${name}</span></span><span class="open">${tr('開く', 'Open')}</span></a></li>`;
  }
  // 名前を1行目に、段階を2行目に置く（横に並べると狭い吹き出しで名前が切れるため）
  if (v.kind === 'error') return `<li class="error"><span class="ph"></span><span class="tx"><span class="n">${name}</span><span class="st">${tr('作れませんでした', 'Failed')}</span></span></li>`;
  return `<li class="working"><span class="ph"><i></i></span><span class="tx"><span class="n">${name}</span><span class="st">${esc(v.line)}</span></span></li>`;
}

/** 何本かの status.json を見張る。終わっていないものだけを数秒おきに読み、変わったら onChange を呼ぶ */
export class JobWatch {
  readonly status = new Map<string, JobStatus | null>();
  private started = Date.now();
  private timer = 0;
  private stopped = false;
  constructor(public bases: string[], private onChange: () => void, private fetcher: typeof fetch = fetch.bind(window)) {
    document.addEventListener('visibilitychange', this.onVisible);
  }
  view = (base: string): StripView => {
    let v = stripView(this.status.get(base) ?? null, base);
    // 作成中のまま長すぎるものは止まったとみなす（スライドのカードと同じ40分）
    if (v.kind === 'working' && Date.now() - this.started > 40 * 60_000) v = { kind: 'error', pct: 0, line: tr('時間がかかりすぎたため止めました', 'This took too long') };
    return v;
  };
  views = () => this.bases.map(this.view);
  get finished() { return this.bases.every((b) => this.view(b).kind !== 'working'); }
  add(bases: string[]) {
    const fresh = bases.filter((b) => OK_JOB_BASE.test(b) && !this.bases.includes(b));
    if (!fresh.length) return;
    this.bases = [...this.bases, ...fresh];
    this.stopped = false;
    void this.tick();
  }
  start(delay = 1500) { clearTimeout(this.timer); this.timer = window.setTimeout(() => void this.tick(), delay); }
  stop() { this.stopped = true; clearTimeout(this.timer); document.removeEventListener('visibilitychange', this.onVisible); }
  private onVisible = () => { if (document.visibilityState === 'visible' && !this.stopped && !this.finished) void this.tick(); };
  async tick() {
    clearTimeout(this.timer);
    if (this.stopped) return;
    const before = JSON.stringify(this.views());
    await Promise.all(this.bases.filter((b) => this.view(b).kind === 'working').map(async (b) => {
      try { const r = await this.fetcher(b + 'status.json', { cache: 'no-store' }); if (r.ok) this.status.set(b, await r.json() as JobStatus); } catch { /* 通信の揺れは次の回に任せる */ }
    }));
    if (JSON.stringify(this.views()) !== before) this.onChange();
    if (!this.finished && !this.stopped) this.timer = window.setTimeout(() => void this.tick(), 3000);
  }
}

/** 吹き出しのまとめのカード。見出し・目安・残り本数・1本1行の一覧。全部終わったら見出しを「◯本できました」に替える */
export function batchCard(bases: string[], onChange: () => void, remaining?: number | null, fetcher?: typeof fetch): HTMLElement {
  const fig = document.createElement('figure');
  fig.className = 'slides-card batch working';
  fig.dataset.bases = bases.join(' ');
  const hasVideo = bases.some(isVideoBase);
  const eta = hasVideo ? tr('できあがるまで10分ほどかかります', 'Takes about 10 minutes') : tr('できあがるまで5〜10分ほどかかります', 'Takes about 5–10 minutes');
  const left = remainingLine(remaining);
  const watch = new JobWatch(bases, () => paint(), fetcher);
  const paint = () => {
    const views = watch.views();
    const done = watch.finished;
    fig.className = 'slides-card batch ' + (done ? 'ready' : 'working');
    fig.innerHTML = `<p class="slides-title">${esc(done ? summaryLine(views) : batchTitle(bases))}</p>`
      + (done ? '' : `<p class="slides-eta">${eta}${left ? `<span class="left">${esc(left)}</span>` : ''}</p>`)
      + `<ul class="jobs">${bases.map((b, i) => jobRow(b, watch.status.get(b) ?? null, views[i])).join('')}</ul>`;
    fig.querySelectorAll('img').forEach((img) => img.addEventListener('load', onChange, { once: true }));
    onChange();
    if (done) watch.stop();
  };
  paint();
  watch.start();
  return fig;
}

/** 吹き出しに出ている作成中の番号（1本のカードもまとめのカードも）。次の質問で上の帯へ移す */
export function workingBases(root: ParentNode): string[] {
  const out: string[] = [];
  root.querySelectorAll<HTMLElement>('.slides-card.working').forEach((el) => {
    for (const b of (el.dataset.bases || el.dataset.base || '').split(' ')) if (OK_JOB_BASE.test(b)) out.push(b);
  });
  return out;
}
