// 答えるモデルの切り替え（Claude ⇔ Amazon Ergo）。2026-12-02 みのるん選定のA案：見出しの下、English の隣のスイッチ。
// モデルは会話ごとに決まる（エージェントは Claude と Ergo の思考の記録を1つの会話に混ぜない）ので、
// 切り替えたら会話IDを捨てて、新しい会話で読み込み直す。状態は会話IDと同じくタブ（sessionStorage）に持つ。

const KEY = 'minorun-model';

function readErgo(): boolean {
  try { return sessionStorage.getItem(KEY) === 'ergo'; } catch { return false; }
}

export const ERGO = readErgo();

/** Ergo のスイッチを入れる・切る。新しい会話で読み込み直す */
export function switchModel(ergo: boolean) {
  try {
    if (ergo) sessionStorage.setItem(KEY, 'ergo'); else sessionStorage.removeItem(KEY);
    // 会話ID（テスト用タブの分も）を捨てる。main.ts の sessionId と同じ鍵
    sessionStorage.removeItem('minorun-session-id');
    sessionStorage.removeItem('minorun-test-session-id');
  } catch { /* 覚えられない端末では切り替えられない（読み込み直しで元に戻る） */ }
  location.reload();
}
