// スライド作成中に別の質問をしたとき、見出しの下に固定する進み具合の帯（2026-11-24 みのるん選定のD案）。
// 吹き出しは1つしかないので、次の質問で作成中のカードが消える。そのカードの位置から帯へ移る動きで見せ、
// 帯は status.json を3秒おきに見て進み具合を出し、できたら表紙と「開く」に変わる。
// 2026-12-02 から何本でも持てる。2本以上のときは「作成中 2・できた 1」の1行に束ね、押すと吹き出しと同じ1本1行の一覧が開く（みのるん決定）。

import { tr } from './i18n';
import { GIVE_UP_MS, stepOf, type SlidesStatus } from './slides-card';
import { VIDEO_GIVE_UP_MS, videoStep } from './video-card';
import { JobWatch, jobRow, summaryLine, tally } from './jobs';

/** 帯は幅が狭いので、スライド作成機能の detail（「書き出して余白を測っています（2回目）」など）は出さず、
 *  段階ごとの短い言葉だけにする。スマホ幅で末尾が「…」で切れないよう、日本語は9字・英語は1〜2語まで（2026-11-24 みのるん指示） */
const STRIP_LINES = [tr('記事を読んでいます', 'Reading'), tr('構成を考えています', 'Outlining'), tr('書き出しています', 'Writing'), tr('仕上げています', 'Polishing')];
export function stripLine(s: SlidesStatus | null): string {
  const n = s ? stepOf(s.stage) : -1;
  if (n === 0 && s?.kind === 'topic') return tr('出典を読んでいます', 'Reading sources');
  return n >= 0 && n < 4 ? STRIP_LINES[n] : tr('順番を待っています', 'In line');
}

export type StripKind = 'working' | 'done' | 'error';
export interface StripView { kind: StripKind; pct: number; line: string; title?: string }

/** status.json を帯の見え方へ直す。棒の長さは4段階のどこまで来たか（受付待ちでも少しは伸ばす） */
/** 解説動画（/v/<番号>/）の帯。段階の言葉は日本語9字まで */
const VIDEO_LINES = [tr('資料を読んでいます', 'Reading'), tr('台本を書いています', 'Scripting'), tr('声を録っています', 'Voicing'), tr('動画にしています', 'Rendering')];
export const isVideoBase = (base: string) => base.startsWith('/v/');
export function stripView(s: SlidesStatus | null, base = ''): StripView {
  if (isVideoBase(base)) {
    if (s?.stage === 'done') return { kind: 'done', pct: 100, line: tr('動画ができました！', 'Your video is ready!'), title: s.title };
    if (s?.stage === 'error') return { kind: 'error', pct: 0, line: tr('動画を作れませんでした', "The video couldn't be made") };
    const n = s ? videoStep(s.stage) : -1;
    return { kind: 'working', pct: n < 0 ? 6 : Math.round(((n + 0.5) / 4) * 100), line: n >= 0 && n < 4 ? VIDEO_LINES[n] : tr('順番を待っています', 'In line') };
  }
  if (s?.stage === 'done') return { kind: 'done', pct: 100, line: tr('スライドができました！', 'Your slides are ready!'), title: s.title };
  if (s?.stage === 'error') return { kind: 'error', pct: 0, line: tr('スライドを作れませんでした', "The slides couldn't be made") };
  const n = s ? stepOf(s.stage) : -1;
  return { kind: 'working', pct: n < 0 ? 6 : Math.round(((n + 0.5) / 4) * 100), line: stripLine(s) };
}

const esc = (s: string) => s.replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]!));
const OK_BASE = /^\/[sv]\/[A-Za-z0-9]{8,32}\/$/;

/** 束ねた帯の棒の長さ：作成中の分の平均（できた分は満タンとして数える） */
export function batchPct(views: StripView[]): number {
  return views.length ? Math.round(views.reduce((a, v) => a + (v.kind === 'working' ? v.pct : 100), 0) / views.length) : 0;
}

export class SlidesStrip {
  readonly el: HTMLElement;
  private watch: JobWatch | null = null;
  private started = 0;
  private kind: StripKind | '' = '';
  private open = false;
  constructor(host: HTMLElement, private onChange: () => void, private onOpen: (base: string) => void, private fetcher: typeof fetch = fetch.bind(window)) {
    this.el = document.createElement('div');
    this.el.className = 'slides-strip';
    this.el.hidden = true;
    this.el.setAttribute('role', 'status');
    host.appendChild(this.el);
  }

  get visible() { return !this.el.hidden; }
  get working() { return this.visible && this.kind === 'working'; }
  /** 帯に載っている番号（1本のときの互換） */
  get base() { return this.watch?.bases[0] ?? ''; }
  get bases() { return this.watch?.bases ?? []; }

  /** 作成中のカードから帯へ移す。from はカードの画面上の位置（そこから帯の位置へ縮みながら動く）。
   *  すでに帯に載っている分は残し、作成中・見ていない完成品に足す（前の1本が帯から消えないように） */
  show(bases: string | string[], from?: DOMRect) {
    const add = (Array.isArray(bases) ? bases : [bases]).filter((b) => OK_BASE.test(b));
    if (!add.length) return;
    if (!this.watch || !this.visible) {
      this.watch?.stop();
      this.watch = new JobWatch(add, () => this.paint(), this.fetcher);
      this.started = Date.now(); this.open = false;
    } else {
      this.watch.add(add);
    }
    this.el.hidden = false;
    this.kind = '';
    this.paint();
    this.onChange();
    if (from && from.width && typeof this.el.animate === 'function') {
      const to = this.el.getBoundingClientRect();
      if (to.width && to.height) {
        const dx = from.left + from.width / 2 - (to.left + to.width / 2), dy = from.top + from.height / 2 - (to.top + to.height / 2);
        this.el.animate([
          { transform: `translate(${dx}px,${dy}px) scale(${from.width / to.width},${from.height / to.height})`, opacity: 0.4, borderRadius: '14px' },
          { transform: 'none', opacity: 1 },
        ], { duration: 520, easing: 'cubic-bezier(.2,.8,.2,1)' });
      }
    }
    void this.watch.tick();
  }

  hide() {
    this.watch?.stop(); this.watch = null;
    this.el.hidden = true; this.kind = ''; this.open = false;
    this.onChange();
  }

  private views(): StripView[] {
    const w = this.watch;
    if (!w) return [];
    return w.bases.map((b) => {
      let v = stripView(w.status.get(b) ?? null, b);
      if (v.kind === 'working' && Date.now() - this.started > (isVideoBase(b) ? VIDEO_GIVE_UP_MS : GIVE_UP_MS)) v = { kind: 'error', pct: 0, line: tr('時間がかかりすぎたため止めました', 'This took too long') };
      return v;
    });
  }

  private paint() {
    const w = this.watch;
    if (!w) return;
    const views = this.views();
    const n = tally(views);
    const kind: StripKind = n.working ? 'working' : n.done ? 'done' : 'error';
    const changed = kind !== this.kind;
    this.kind = kind;
    const close = `<button class="x" type="button" aria-label="${tr('閉じる', 'Close')}">×</button>`;
    if (w.bases.length === 1) {
      const base = w.bases[0], v = views[0];
      this.el.className = 'slides-strip ' + v.kind;
      if (v.kind === 'done') {
        this.el.innerHTML = `<a class="go" href="${esc(base)}" target="_blank" rel="noopener"><img src="${esc(base)}${isVideoBase(base) ? 'poster.jpg' : 'og.jpg'}" alt="" width="56" height="32"><span class="t">${esc(v.line)}</span><span class="open">${tr('開く', 'Open')}</span></a>${close}`;
        this.el.querySelector('a')!.addEventListener('click', () => { this.onOpen(base); this.hide(); });
      } else if (v.kind === 'error') {
        this.el.innerHTML = `<span class="t">${esc(v.line)}</span>${close}`;
      } else {
        this.el.innerHTML = `<span class="t">${isVideoBase(base) ? tr('動画作成中', 'Making video') : tr('スライド作成中', 'Making slides')}</span><span class="g"><i style="width:${v.pct}%"></i></span><span class="s">${esc(v.line)}</span>`;
      }
      this.el.querySelector('.x')?.addEventListener('click', () => { if (this.kind === 'done') this.onOpen(base); this.hide(); });
    } else {
      // 2本以上：1行に束ね、押すと1本1行の一覧を開く。できた分は一覧から開く
      const latest = [...w.bases].reverse().find((b, i) => views[w.bases.length - 1 - i].kind === 'done');
      this.el.className = 'slides-strip multi ' + kind + (this.open ? ' open' : '');
      const thumb = latest ? `<img src="${esc(latest)}${isVideoBase(latest) ? 'poster.jpg' : 'og.jpg'}" alt="" width="56" height="32">` : '';
      this.el.innerHTML = `<div class="row"><button class="sum" type="button" aria-expanded="${this.open}">${thumb}<span class="t">${esc(summaryLine(views))}</span>`
        + (n.working ? `<span class="g"><i style="width:${batchPct(views)}%"></i></span>` : '')
        + `<svg class="fold${this.open ? ' up' : ''}" viewBox="0 0 12 8" width="12" height="8" aria-hidden="true"><path d="M1 1.5 6 6.5 11 1.5" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg></button>${close}</div>`
        + (this.open ? `<ul class="jobs">${w.bases.map((b, i) => jobRow(b, w.status.get(b) ?? null, views[i])).join('')}</ul>` : '');
      this.el.querySelector('.sum')!.addEventListener('click', () => { this.open = !this.open; this.paint(); this.onChange(); });
      this.el.querySelectorAll<HTMLAnchorElement>('.jobs a').forEach((a) => a.addEventListener('click', () => this.onOpen(a.getAttribute('href') || '')));
      this.el.querySelector('.x')?.addEventListener('click', () => { w.bases.forEach((b, i) => { if (views[i].kind === 'done') this.onOpen(b); }); this.hide(); });
    }
    if (changed) this.onChange();
  }
}
