// まとめて頼んだスライド・動画（2026-12-02 みのるん決定）：1本ずつ名前で見分け、帯は「作成中 2・できた 1」に束ねる。
import assert from 'node:assert/strict';
import test from 'node:test';
import { batchTitle, jobName, jobRow, remainingLine, skippedText, summaryLine } from '../../web/src/jobs.ts';
import { batchPct, stripView } from '../../web/src/slides-strip.ts';
import { chipLabel, CHIP_LABEL } from '../../web/src/video-card.ts';
import { parseSlidesRemaining } from '../../web/src/slides-card.ts';

const S = '/s/abcdefgh1234/', V = '/v/abcdefgh5678/';

test('まとめの1行は作成中・できた・失敗の本数で言う', () => {
  const w = stripView({ stage: 'writing' }), d = stripView({ stage: 'done' }), e = stripView({ stage: 'error' });
  assert.equal(summaryLine([w, w, d]), '作成中 2・できた 1');
  assert.equal(summaryLine([d, d]), '2本できました！');
  assert.equal(summaryLine([d, e]), '1本できました（1本は作れませんでした）');
  assert.equal(summaryLine([w, e]), '作成中 1・失敗 1');
});

test('見出しは種類ごとの本数', () => {
  assert.equal(batchTitle([S, S, S]), 'スライドを3本作っています');
  assert.equal(batchTitle([V, V]), '解説動画を2本作っています');
  assert.equal(batchTitle([S, V]), 'スライド1本と動画1本を作っています');
});

test('名前は完成したら題、作成中は受付の名前、無ければ種類', () => {
  assert.equal(jobName(S, { stage: 'writing', label: 'zenn.dev の記事' }), 'zenn.dev の記事');
  assert.equal(jobName(S, { stage: 'done', label: 'zenn.dev の記事', title: 'Strands 入門' }), 'Strands 入門');
  assert.equal(jobName(V, { stage: 'voicing', name: 'keynote.pdf' }), 'keynote.pdf');
  assert.equal(jobName(S, null), 'スライド');
});

test('1行は名前を逃がし、できたら自分のサイトの表紙とリンクを出す', () => {
  const row = jobRow(S, { stage: 'writing', label: '<b>x</b>' }, stripView({ stage: 'writing' }));
  assert.ok(row.includes('&lt;b&gt;x&lt;/b&gt;') && row.includes('構成を考えています'));
  const done = jobRow(V, { stage: 'done', title: '題' }, stripView({ stage: 'done' }, V));
  assert.ok(done.includes(`href="${V}"`) && done.includes(`${V}poster.jpg`));
});

test('残り本数と札の文言', () => {
  assert.equal(remainingLine(2), '今日はあと2本作れます');
  assert.equal(remainingLine(null), '');
  assert.equal(remainingLine(0), '今日の分はこれで最後です');
  assert.equal(chipLabel(1), CHIP_LABEL);
  assert.equal(chipLabel(3), '3つの資料をそれぞれ3分の動画にする');
});

test('束ねた帯の棒はできた分を満タンとして平均する', () => {
  assert.equal(batchPct([stripView({ stage: 'done' }), stripView({ stage: 'queued' })]), 53);
});

test('先読みの返事から残り本数を読む', () => {
  assert.equal(parseSlidesRemaining('data: {"type":"slides_list","items":[],"remaining":3}\n\n'), 3);
  assert.equal(parseSlidesRemaining('data: {"type":"slides_list","items":[]}\n\n'), null);
  assert.equal(parseSlidesRemaining('data: {"type":"slides_list","items":[],"remaining":-1}\n\n'), null);
});

test('上限で作れなかった分の一言は理由ごとに言い分ける', () => {
  assert.ok(skippedText(1, 'limit').startsWith('残りの1本は今日の上限'));
  assert.ok(skippedText(2, 'guest_limit').includes('ログイン'));
  assert.ok(skippedText(1, 'busy').includes('全体の上限'));
  assert.ok(skippedText(1, 'limit', 'つ').startsWith('残りの1つ'));
});
