// Claude API のクレジット（組織ごとの ID 連携）。回答・スライド・動画・仕分けが、有効期限の近い順に使う（2026-11-29 みのるん指示）。
// 新しいクレジットが付いたら1行足す。同じ組織に新しく付いたときは expires を書き換える（尽きた印は期限ごとに分かれるので古い印は効かなくなる）。
// 期限は Console の請求 → プロモーションクレジットの「有効期限」。値はどれも秘密ではない（ID 連携のルール・組織の ID）。
// デプロイ時に環境変数 CLAUDE_CREDITS へ JSON の配列で渡す。例：
//   CLAUDE_CREDITS='[{"name":"main","org":"<組織ID>","rule":"fdrl_…","svac":"svac_…","expires":"2026-12-31T09:00:00+09:00"}]'
// 未設定なら空の配列になり、Claude API を使わず Bedrock だけで動く。
type ClaudeCredit = { name: string; org: string; rule: string; svac?: string; expires?: string;
  label?: string; amount?: number; since?: string };

export const CLAUDE_CREDITS: ClaudeCredit[] = JSON.parse(process.env.CLAUDE_CREDITS ?? '[]');

// 回答・スライド・動画・仕分けへ渡す分。監視画面だけが使う表示名（label）と額面（amount）は外す
// （足しても動きは変わらないが、ほかの入れ物の環境変数が変わってデプロイの差分になるため）
export const CLAUDE_CREDITS_ENV = JSON.stringify(CLAUDE_CREDITS.map(({ label: _l, amount: _a, since: _s, ...c }) => c));
// 監視画面のクレジットの状況（infra/lambda/usage-page/credits_view.py）へ渡す分。額面は Console の請求のプロモーションクレジット
export const CLAUDE_CREDITS_VIEW_ENV = JSON.stringify(CLAUDE_CREDITS);
