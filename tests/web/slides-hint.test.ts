import assert from 'node:assert/strict';
import test from 'node:test';
import { PLACEHOLDER, SLIDES_PLACEHOLDER, SLIDES_STARTER, slidesRequest, wantsSlidesHint, withSlidesStarter } from '../../web/src/slides-hint';

test('URLが入っていて、まだスライドを頼んでいないときだけ札を出す', () => {
  assert.equal(wantsSlidesHint('https://qiita.com/minorun365/items/abc'), true);
  assert.equal(wantsSlidesHint('これ読んで http://example.com/a'), true);
  assert.equal(wantsSlidesHint('https://qiita.com/x をスライドにして'), false);
  assert.equal(wantsSlidesHint('https://example.com/a を資料にして'), false);
  assert.equal(wantsSlidesHint('re:Inventまであと何日？'), false);
  assert.equal(wantsSlidesHint('https://'), false);
});

test('札から送る文は、URLの後ろに頼み方を足す。すでに頼んでいれば足さない', () => {
  assert.equal(slidesRequest(' https://example.com/a '), 'https://example.com/a\nこの記事をスライドにして');
  assert.equal(slidesRequest('https://example.com/a をスライドにして'), 'https://example.com/a をスライドにして');
});

test('質問候補には、ときどき最後の1つと入れ替えて混ぜる', () => {
  const list = ['a', 'b', 'c'];
  assert.deepEqual(withSlidesStarter(list, () => 0.1), ['a', 'b', SLIDES_STARTER]);
  assert.deepEqual(withSlidesStarter(list, () => 0.9), list);
  assert.deepEqual(withSlidesStarter([], () => 0), []);
  assert.deepEqual(withSlidesStarter(['a', SLIDES_STARTER], () => 0), ['a', SLIDES_STARTER]);
});

test('入力欄の薄い案内は、スマホ幅で折り返さない長さにする（折り返すと Safari のキーボード上の欄に隠れる）', () => {
  // 390px の入力欄は全角15字ほどが1行。余裕を見て12字まで
  for (const t of [PLACEHOLDER, SLIDES_PLACEHOLDER]) assert.ok(t.length <= 12, t);
});

test('回答のあとの札は候補の先頭に1つだけ置き、候補は3つまでのまま', async () => {
  const { withOfferChip, OFFER_CHIP, SLIDES_STARTER } = await import('../../web/src/slides-hint.ts');
  assert.deepEqual(withOfferChip(['a', 'b', 'c']), [OFFER_CHIP, 'a', 'b']);
  assert.deepEqual(withOfferChip(['a', SLIDES_STARTER, 'c']), [OFFER_CHIP, 'a', 'c']);
  assert.deepEqual(withOfferChip([]), [OFFER_CHIP]);
  assert.deepEqual(withOfferChip([OFFER_CHIP, 'a']), [OFFER_CHIP, 'a']);
});

test('スライドを頼んだ回のシェア文は、送ったURLや頼み方を「質問」として載せない', async () => {
  const { slidesShareText } = await import('../../web/src/slides-hint');
  const o = 'https://agent.example';
  const one = slidesShareText('https://qiita.com/minorun365/items/abc\nこの記事をスライドにして', 1, o);
  assert.equal(one, '#みのるんエージェント に記事をスライドにしてもらったよ！みんなも使ってみてね。\nhttps://agent.example/');
  assert.ok(!one.includes('qiita.com') && !one.includes('質問'));
  assert.equal(slidesShareText('https://a.example/x\nhttps://b.example/y\nスライドにして', 3, o),
    '#みのるんエージェント に記事3本をスライドにしてもらったよ！みんなも使ってみてね。\nhttps://agent.example/');
  assert.equal(slidesShareText('この回答をスライドにして', 1, o),
    '#みのるんエージェント に調べた内容をスライドにしてもらったよ！みんなも使ってみてね。\nhttps://agent.example/');
});

test('完成したスライド1本なら、スライドのページと同じ文で、そのスライドのURLをシェアする', async () => {
  const { slidesShareFor } = await import('../../web/src/slides-hint');
  const o = 'https://agent.example';
  const req = 'https://qiita.com/x\nこの記事をスライドにして';
  assert.equal(slidesShareFor(req, [{ base: '/s/abcdefgh12/', stage: 'done', kind: 'article', title: 'Strands入門' }], o),
    '#みのるんエージェント に記事「Strands入門」をスライドにしてもらったよ！みんなも使ってみてね。\nhttps://agent.example/s/abcdefgh12/');
  assert.equal(slidesShareFor('この回答をスライドにして', [{ base: '/s/abcdefgh12/', stage: 'done', kind: 'topic', title: 'バッジ受け取り' }], o),
    '#みのるんエージェント に「バッジ受け取り」を調べてもらったよ！みんなも使ってみてね。\nhttps://agent.example/s/abcdefgh12/');
  // 作成中はアプリの入口へ
  assert.ok(slidesShareFor(req, [{ base: '/s/abcdefgh12/', stage: 'writing' }], o).endsWith('\nhttps://agent.example/'));
});
