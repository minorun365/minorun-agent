// 最初に出す質問の例（web/src/starters.ts）の形のテスト
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { STARTERS, TOPIC_GROUPS } from '../../web/src/starters.ts';
import topics from '../../packs/minorun/knowledge/topics.json';

test('候補は550問以上（会期後は現地の話題を外すので250問以上）あり、重複しない', async () => {
  const { afterEvent } = await import('../../web/src/starters.ts');
  const min = afterEvent() ? 250 : 550;
  assert.ok(STARTERS.length >= min, `${STARTERS.length}問しかない`);
  assert.equal(new Set(STARTERS).size, STARTERS.length);
});

test('知識の全話題が初回候補に含まれる', () => {
  for (const topic of Object.keys(topics)) {
    assert.ok(TOPIC_GROUPS[topic]?.length >= 6, `${topic}の候補が不足`);
  }
});

test('すべて短い疑問文で、依頼形や崩れた語尾がない', () => {
  for (const s of STARTERS) {
    assert.match(s, /[？?]$/, s);
    assert.ok(s.length <= 22, `長すぎる: ${s}`);
    assert.doesNotMatch(s, /教えて|ですか|ますか|りる？|る？る？/, s);
  }
});

test('3問は別々の話題から選び、除いた問いは出さない', async () => {
  const { GROUPS, pickStarters } = await import('../../web/src/starters.ts');
  const topicOf = new Map(GROUPS.flatMap((g, i) => g.map((q) => [q, i] as const)));
  for (let i = 0; i < 200; i++) {
    const ex = STARTERS[i % STARTERS.length];
    const got = pickStarters(3, [ex]);
    assert.equal(got.length, 3);
    assert.equal(new Set(got.map((q) => topicOf.get(q))).size, 3, got.join(' / '));
    assert.ok(!got.includes(ex));
  }
});

test('3問のうち1問は必ず技術の話題から選ぶ', async () => {
  const { pickStarters, TECH_TOPICS } = await import('../../web/src/starters.ts');
  const tech = new Set(TECH_TOPICS.flatMap((t) => TOPIC_GROUPS[t] ?? []));
  for (let i = 0; i < 300; i++) {
    const got = pickStarters(3);
    assert.ok(got.some((q) => tech.has(q) || q.includes('更新') || q.includes('AgentCore') || q.includes('Bedrock')), got.join(' / '));
  }
});

test('推したい催しの問いは期間ごとに約半分の回に1問入り、最後の期限を過ぎたら入れる仕組みが止まる', async () => {
  const { pickStarters, PUSH_PERIODS, activePush } = await import('../../web/src/starters.ts');
  for (const period of PUSH_PERIODS) {
    // 道具で答える問いは期限内に開いた画面でだけ束に入る。期限を過ぎてからテストを流したときは数えない
    if (period.tool && Date.now() >= period.until) continue;
    for (const q of period.questions) assert.ok(STARTERS.includes(q), `用意した質問に無い: ${q}`);
    const before = period.until - 1;
    assert.equal(activePush(before), period, '期限の直前にその期間が選ばれる');
    const push = new Set(period.questions);
    let hit = 0;
    for (let i = 0; i < 1000; i++) {
      const got = pickStarters(3, [], before);
      assert.equal(got.length, 3);
      if (got.some((q) => push.has(q))) hit++;
    }
    assert.ok(hit > 430 && hit < 700, `期限の前に入った回: ${hit}/1000（${period.questions[0]}）`);
  }
  // 期間後も話題の抽選で偶然出ることはあるが、ずっと少ない
  const last = Math.max(...PUSH_PERIODS.map((p) => p.until));
  assert.equal(activePush(last + 1), undefined);
  const all = new Set(PUSH_PERIODS.flatMap((p) => p.questions));
  let after = 0;
  for (let i = 0; i < 1000; i++) if (pickStarters(3, [], last + 1).some((q) => all.has(q))) after++;
  assert.ok(after < 150, `最後の期限の後に入った回: ${after}/1000`);
});

test('会期後は現地の話題を外し、来年の準備・新発表・re:Cap の束から1問を必ず入れる', async () => {
  const { pickStarters, GROUPS, SEASON_GROUPS, afterEvent, TOPIC_GROUPS: tg } = await import('../../web/src/starters.ts');
  const { AFTER_EVENT } = await import('../../web/src/pack-text.ts');
  if (!afterEvent()) return;
  for (const g of AFTER_EVENT.questions) for (const q of g) assert.ok(STARTERS.includes(q), q);
  for (const t of ['venue-shuttle', 'lasvegas-hotel-stay', 'lost-items', 'program-parties']) {
    assert.ok(!GROUPS.includes(tg[t]), `${t} が残っている`);
  }
  assert.ok(!STARTERS.includes('re:Inventまであと何日？'));
  // 残した話題の中の現地向けの問いも出さない。hide の綴り違いで外れないよう、元の束に実在することも見る
  const all = new Set(Object.values(tg).flat());
  for (const q of AFTER_EVENT.hide) {
    assert.ok(all.has(q), `用意した質問に無い: ${q}`);
    assert.ok(!STARTERS.includes(q), `${q} が残っている`);
  }
  for (const t of AFTER_EVENT.topics) assert.ok(tg[t]?.length, `話題が無い: ${t}`);
  const season = new Set(SEASON_GROUPS.flat());
  for (let i = 0; i < 300; i++) {
    const got = pickStarters(3);
    assert.ok(got.some((q) => season.has(q)), got.join(' / '));
  }
});

test('あいさつは時期で替わり、会期後はアップデートとコミュニティ勉強会に触れる', async () => {
  const { greetFor, AFTER_EVENT } = await import('../../web/src/pack-text.ts');
  assert.match(greetFor(AFTER_EVENT.from - 1).ja, /re:Invent 2026 のことなど/);
  for (const d of ['2026-12-18T12:00:00+09:00', '2027-01-10T12:00:00+09:00']) {
    assert.match(greetFor(Date.parse(d)).ja, /アップデート.*コミュニティ勉強会/);
  }
});

test('スライドの札と入れ替わる最後の1問は、推したい問いや会期後の束の問いにしない', async () => {
  const { pickStarters, priorityFirst, SEASON_GROUPS } = await import('../../web/src/starters.ts');
  const { withSlidesStarter } = await import('../../web/src/slides-hint.ts');
  const season = new Set(SEASON_GROUPS.flat());
  if (!season.size) return;
  for (let i = 0; i < 300; i++) {
    const got = withSlidesStarter(priorityFirst(pickStarters(3)), () => 0);
    assert.ok(got.some((q) => season.has(q)), got.join(' / '));
  }
});
