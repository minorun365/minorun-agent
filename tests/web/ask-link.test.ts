import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { runInNewContext } from 'node:vm';
import test from 'node:test';

const source = readFileSync(new URL('../../web/src/main.ts', import.meta.url), 'utf8');
const cut = (from: string, to: string) => {
  const start = source.indexOf(from), end = source.indexOf(to, start);
  assert.ok(start >= 0 && end > start, from);
  return source.slice(start, end);
};
// 型注釈は TypeScript のまま実行できないので、この範囲で使っている形だけ外す
const code = (cut('const submitTyped = ', '\nfunction openCompose()') + '\n' + cut("const ask = params.get('ask')", "\nif (params.get('compose'))"))
  .replace('text: string', 'text').replace('const submitTyped', 'globalThis.press');

function open(ask: string | null, state: { busy?: boolean; typed?: string; attached?: boolean } = {}) {
  const sent: [string, string][] = [];
  let opened = 0;
  const context: Record<string, any> = {
    params: new URLSearchParams(ask === null ? '' : { ask }), busy: state.busy ?? false,
    q: { value: state.typed ?? '', maxLength: 1000 },
    openCompose() { opened++; }, growInput() {}, renderSlideChip() {},
    attached: state.attached ? {} : null, attachedDocs: [], slidesMode: false, NO_TEXT: '画像', wantsSlidesHint: () => false,
    canSend: () => !!context.q.value.trim() || !!context.attached,
    send(text: string, _el: unknown, via: string) { sent.push([text, via]); },
    setTimeout(fn: () => void) { fn(); },
  };
  runInNewContext(code, context);
  return { sent, q: context.q, opened: () => opened, press: () => context.press() };
}

test('質問入りのリンクは入力欄に入れるだけで、押すまで送らない', () => {
  const page = open('会場までの行き方は？');
  assert.equal(page.q.value, '会場までの行き方は？');
  assert.equal(page.opened(), 1);
  assert.deepEqual(page.sent, []);
  page.press();
  assert.deepEqual(page.sent, [['会場までの行き方は？', 'link']]);
});

test('書き直した質問は自由入力として送り、長すぎる質問は入力欄の上限で切る', () => {
  const page = open('あ'.repeat(1500));
  assert.equal(page.q.value.length, 1000);
  page.q.value = '別の質問';
  page.press();
  assert.deepEqual(page.sent, [['別の質問', 'typed']]);
});

test('もう質問した・書き始めた人の入力は置き換えない', () => {
  assert.equal(open('x', { typed: '書きかけ' }).q.value, '書きかけ');
  assert.equal(open('x', { busy: true }).opened(), 0);
});

test('添付を選んだ人の入力は置き換えない', () => {
  const page = open('x', { attached: true });
  assert.equal(page.q.value, '');
  assert.equal(page.opened(), 0);
});
