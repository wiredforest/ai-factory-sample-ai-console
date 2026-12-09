# ファクトリーの運用

このアプリケーションは、リビジョンを固定した Archon SDLC のソースを使って動作します。
インストールとアップグレードの手順は [factory/MIGRATION.md](factory/MIGRATION.md) を参照してください。

すべての判定は共有ワークフローのゲートが担います。
ワークフローで定義されたゲートに応答する前に、対象の実行を識別する情報と、その実行の状態を確認してください。

プロジェクトの実行時シナリオは `harness/END-TO-END.md` にあります。
ホールドアウトのシナリオは `.factory/holdout/HOLDOUT.md` にあり、`.factory/hooks/holdout_fence.py` がアクセスを制限します。
このファイルを読めるのは holdout-writer と holdout-verifier のサブエージェントだけです。
通常のチェックは `python harness/ci.py` で実行します。

テスト後は、このアプリケーションで検証したソースの SHA、候補、実行 ID、カバレッジ、
新規環境で検証した証拠、連携に関して残っている制約をここに記録してください。

## 検証系の校正の記録

### 2026-11-22 — 初回 (issue #4 の骨組みの後)

- **検証したソース**: `9c587cfed2f6385994260effe4f3441c7b47a666` (アプリのコードは `main` の `633245f` と同じ。差分は `harness/mutations/defects.json` だけ)。ランタイムのリソースは `runtime_resource.py prepare` でこのリビジョンに結び付けた (`source_tree` `c72e4a1`、`resource_digest` `7805f76a…`)
- **ランタイムホストの設定**: リポジトリの外の非公開の場所 (`~/.factory-runtime/ai-factory-sample-ai-console/`) に置く。`include` は `app.py` と `console`、起動は issue #4 の契約表どおり (`["{python}", "app.py", "--port", "{port}"]`、`CONSOLE_DB_PATH={state}/console.sqlite3`、`CONSOLE_LLM=fake`)
- **アサーション**: 2 つ。`/health` と `/build-id` の契約、ジャーニー 1 の最初の画面 (3 つの領域があり、履歴に「会話がまだありません」が実際に表示される。`hidden` 属性や CSS で隠れたものは数えない)
- **結果** (いずれも Archon の共有ワークフローのネイティブの戻り値):

| 対照 | 候補 | 期待 | 結果 | run |
|---|---|---|---|---|
| 基準状態 | `factory-v1:cce78464…` | verified | verified (matched) | `archon-verify-runtime-suite` `cf6f7f1c…` |
| 関連する欠陥 `empty-history-message-hidden` | `factory-v1:2552bfc7…` | failed | failed (matched)。`score-runtime` で CAUGHT (runtime) | 同上 |
| 別のビルドを指す識別値 (すべて 0) | 基準状態のスロット | inconclusive | inconclusive (`target identity does not match the requested candidate`) | `archon-verify-runtime` `e4669779…` |

  スイートは `expectations_passed: true`、`baseline_verified: true`。

- **通常のチェックでの欠陥の検出** (`harness/mutations/defects.json` の 8 件を、使い捨てのコピーに 1 件ずつ入れて `python harness/ci.py`):
  - CAUGHT (unit): `health-says-not-ok`、`build-id-ignores-candidate`、`listens-on-all-interfaces`、`config-error-exits-zero`、`fake-down-rejected`、`default-llm-flipped`
  - ESCAPED: `empty-history-message-hidden`、`empty-history-message-invisible`。前者は上のランタイムの校正で捕まった。後者 (白い背景に白い文字) は、まだどの段でも試していない
- **残っている制約**:
  - アプリにはまだ状態の変化 (メッセージの送信) が無いため、アサーションは最初の画面に留まる。issue #7 (送信) が入ったら、実際の状態遷移を経るアサーションを足して、校正をやり直す
  - 検証担当はブラウザを持たず、配信された HTML を読んで判定している。`empty-history-message-invisible` のような見た目だけの欠陥は、MISSION の「ファクトリーの責任範囲外」として人のレビューが担う
  - `archon-loop` のアプリ検査は、ランタイムホストではなく `harness/RUNTIME.md` の手順でアプリを起動している。この校正が示すのは、ランタイム検証の判定が健全なことまでで、ラップのアプリ検査の判定がこれと同じ厳しさであることは示していない

### 2026-11-23 — 2 回目 (issue #7 の送信の後)

- **検証したソース**: `8d8e9f304724590f2656f04aa02ce0a54f1312f4` (アプリのコードは `main` の `a90f9df` と同じ。差分は `harness/mutations/defects.json` だけ)。リソースは `runtime_resource.py prepare` でこのリビジョンに結び付けた (`resource_digest` `38a0700b…`)
- **アサーション**: 3 つ。前回の 2 つ (契約、最初の画面) に、**状態の変化を経るもの**を足した。ブラウザで実際に入力して 2 回送り、吹き出しが 4 つ順に並ぶこと、2 回目の応答が `fake reply #2: …` であること、履歴に会話がちょうど 1 件あることを確かめる。API やデータベースで状態を作ることは禁じた
- **結果** (Archon の共有ワークフローのネイティブの戻り値):

| 対照 | 候補 | 期待 | 結果 | 落ちたアサーション |
|---|---|---|---|---|
| 基準状態 | `factory-v1:d7eaaf8c…` | verified | verified (matched) | — |
| `conversation-not-continued` (画面の JS が送るたびに新しい会話を作る) | `factory-v1:7e112e8a…` | failed | failed (matched)、`score-runtime` で CAUGHT | `two-turns-in-one-conversation` |
| `empty-history-message-hidden` (会話が無いのに空の表示を出さない) | `factory-v1:897336be…` | failed | failed (matched)、`score-runtime` で CAUGHT | `first-screen-empty-history-visible` |
| 別のビルドを指す識別値 (すべて 0) | 基準状態のスロット | inconclusive | inconclusive (`target identity does not match the requested candidate`) | — |

  スイート `archon-verify-runtime-suite` `ab4893ea…` は `expectations_passed: true`、`baseline_verified: true`。識別値の対照は `archon-verify-runtime` `cd54310e…`。検証担当は `agent-browser` で画面を操作し、スクリーンショットを 6 枚残した。基準状態では 2 回目の応答が `#2`、欠陥入りでは `#1` で履歴に会話が 2 件並ぶことを、スクリーンショットで確かめた

- **通常のチェックでの欠陥の検出** (11 件。2 件のアンカーを今のコードに合わせ、3 件を足した):
  - CAUGHT (unit): `health-says-not-ok`、`build-id-ignores-candidate`、`listens-on-all-interfaces`、`config-error-exits-zero`、`fake-down-rejected`、`default-llm-flipped`、`port-in-use-exits-zero`、`history-not-sent-to-ai`
  - ESCAPED: `empty-history-message-hidden`、`conversation-not-continued` (どちらも上のランタイムの校正で捕まった)、`empty-history-message-invisible` (見た目だけ。まだどの段でも試していない)
- **残っている制約**:
  - この WSL では `XDG_RUNTIME_DIR` (`/run/user/1000`) が存在しないため、`agent-browser` はこの変数が設定されていると起動しない。手元のシェルから校正や検証を起動するときは外すこと (スケジュール実行のサービスでは外してある)
  - 欠陥のアンカーはコードの変更で外れる (今回 2 件が外れていた)。外れた欠陥は `NOT_INJECTED` になり、何も確かめない。機能が入るたびに `run.py apply` で全件の注入を確かめる

### 2026-11-23 — 3 回目 (backlog の #4〜#12・#16・#25 がすべて入った後)

- **検証したソース**: `c2a1902f11e2bfcb4fec98f8c1ffaca23951b821` (アプリのコードは `main` の `feae431` と同じ。差分は `harness/mutations/defects.json` だけ)。リソースは `runtime_resource.py prepare` でこのリビジョンに結び付けた (`resource_digest` `380c405e…`)
- **アサーション**: 4 つ。ジャーニー 3 を画面で通すものに作り直した。ブラウザで 2 つの会話を作って読み直し、履歴が新しい順に 2 件並ぶこと、古い方を開き直すと吹き出しがちょうど 2 つ出ること、続けて送ると `fake reply #2: …` が返り、その会話が一番上に移ること、読み直して開くと 4 つ残っていることを確かめる。最初の画面のアサーションは、空の表示が**読める**こと (文字の色が背景と見分けられること) まで求めるようにした。アプリの再起動はランタイムホストの持ち分なので、ページの読み直しで代えた。API やデータベースで状態を作ることは禁じた
- **結果** (Archon の共有ワークフローのネイティブの戻り値):

| 対照 | 候補 | 期待 | 結果 | 落ちたアサーション |
|---|---|---|---|---|
| 基準状態 | `factory-v1:c8517f8a…` | verified | verified (matched) | — |
| `history-oldest-first` (画面だけが履歴を古い順に並べる) | `factory-v1:2b1bef22…` | failed | failed (matched)、`score-runtime` で CAUGHT | `two-conversations-newest-first`、`reopen-and-continue` |
| `reopen-drops-first-bubble` (開き直すと最初の吹き出しが消える) | `factory-v1:667930b8…` | failed | failed (matched)、`score-runtime` で CAUGHT | `reopen-and-continue` |
| `empty-history-message-invisible` (空の表示が背景と同じ白で読めない) | `factory-v1:c69a9ddc…` | failed | failed (matched)、`score-runtime` で CAUGHT | `first-screen-empty-history-readable` |
| 別のビルドを指す識別値 (すべて 0) | 基準状態のスロット | inconclusive | inconclusive (`target identity does not match the requested candidate`) | — |

  スイート `archon-verify-runtime-suite` `bc36f9e4…` は `expectations_passed: true`、`baseline_verified: true` (費用 $0.71)。識別値の対照は `archon-verify-runtime` `cbd0e8d5…`。検証担当は `agent-browser` で画面を操作し、スクリーンショットを 19 枚残した。基準状態の最終画面 (吹き出し 4 つ、`#2`、りんごの話が上)、欠陥入りの履歴の並び (りんごの話が上のまま)、開き直した会話 (AI の吹き出しだけ)、空の履歴 (文言が見えない) を、スクリーンショットで確かめた

- **通常のチェックでの欠陥の検出** (13 件。1 件のアンカーを今のコードに合わせ、2 件を足した):
  - CAUGHT (unit): `health-says-not-ok`、`build-id-ignores-candidate`、`listens-on-all-interfaces`、`config-error-exits-zero`、`fake-down-rejected`、`default-llm-flipped`、`port-in-use-exits-zero`、`history-not-sent-to-ai`、`empty-history-message-hidden`、`conversation-not-continued`。後ろの 2 件は前回すり抜けていたが、#25 と #11 で足されたテストがページのソースの文字列を確かめるようになり、捕まるようになった (振る舞いではなく文字列で捕まえている点に注意)
  - ESCAPED: `history-oldest-first`、`reopen-drops-first-bubble`、`empty-history-message-invisible` (3 件とも上のランタイムの校正で捕まった)
- **残っている制約**:
  - アプリの再起動を挟む手順 (ジャーニー 3 の 3・7) は、この校正では確かめていない。ラップのアプリ検査は `harness/RUNTIME.md` の手順で再起動まで行っている
  - `archon-loop` のアプリ検査は、ランタイムホストではなく `harness/RUNTIME.md` の手順でアプリを起動している。この校正が示すのは、ランタイム検証の判定が健全なことまで

### 2026-11-25 — 4 回目 (フェーズ 4〜6 の削除・本物の AI・Markdown の表示がすべて入った後)

- **検証したソース**: `5e79702e700ddb4ad9b37c73aa669b57033f917c` (アプリのコードは `main` の `dccd327` と同じ。差分は `harness/mutations/defects.json` だけ)。リソースは `runtime_resource.py prepare` でこのリビジョンに結び付けた (`source_tree` `294377d`、`resource_digest` `0a2663fe…`)
- **アサーション**: 6 つ。前回の 4 つに 2 つを足した。どれも、`harness/RUNTIME.md` の「画面を確かめる」と同じく、自分で開いたスクリーンショットを主にして同じ時点の DOM と突き合わせ、両方が一致してページのエラーが無いときだけ合格とするよう求めた
  - `delete-only-the-chosen-conversation`: りんごの話の「削除」を押し、確認のダイアログを受ける。履歴にみかんの話だけが残り、読み直しても 1 件で、開くとみかんの話の 2 つの吹き出しが出る
  - `own-text-shown-as-typed`: `**太字** と _斜体_` を送る。自分の吹き出しは記号を含めて打ったとおりの文字で、`strong`・`em` などの要素が無い。AI の吹き出し (偽の応答役が発言を繰り返す) では太字と斜体になる
- **結果** (Archon の共有ワークフローのネイティブの戻り値):

| 対照 | 候補 | 期待 | 結果 | 落ちたアサーション |
|---|---|---|---|---|
| 基準状態 | `factory-v1:0136078e…` | verified | verified (matched) | — |
| `delete-hits-another-conversation` (画面が選んだのとは別の会話を消す) | `factory-v1:f5c8788d…` | failed | failed (matched)、`score-runtime` で CAUGHT | `delete-only-the-chosen-conversation` |
| `own-text-interpreted` (自分の発言まで Markdown として解釈する) | `factory-v1:d09cfe16…` | failed | failed (matched)、`score-runtime` で CAUGHT | `own-text-shown-as-typed` |
| `reopen-drops-first-bubble` (アンカーを直した後も、開き直すと最初の吹き出しが消える) | `factory-v1:611608fb…` | failed | failed (matched)、`score-runtime` で CAUGHT | `reopen-and-continue`、`delete-only-the-chosen-conversation` |
| 別のビルドを指す識別値 (すべて 0) | 基準状態のスロット | inconclusive | inconclusive (`target identity does not match the requested candidate`) | — |

  スイート `archon-verify-runtime-suite` `5855b72a…` は `expectations_passed: true`、`baseline_verified: true` (費用 $1.02)。識別値の対照は `archon-verify-runtime` `4ef363ac…`。検証担当は `agent-browser` で画面を操作し、スクリーンショットを 36 枚残した。欠陥入りでは、確認のダイアログが「りんごの話」を名指ししたのにみかんの話が消えたこと、自分の吹き出しが `<strong>太字</strong>` になったことを、スクリーンショットと DOM の両方で示した。`reopen-drops-first-bubble` で `delete-only-the-chosen-conversation` も落ちたのは、前の手順で状態がずれたため

- **通常のチェックでの欠陥の検出** (22 件。1 件のアンカーを今のコードに合わせ、9 件を足した):
  - CAUGHT (unit): 前回からの `health-says-not-ok`、`build-id-ignores-candidate`、`listens-on-all-interfaces`、`config-error-exits-zero`、`fake-down-rejected`、`default-llm-flipped`、`port-in-use-exits-zero`、`history-not-sent-to-ai`、`empty-history-message-hidden`、`conversation-not-continued` に加え、新しい `delete-without-confirm`、`bold-shown-as-italic`、`link-made-clickable`、`sources-dropped`、`key-rejected-looks-unreachable`、`truncation-unmarked`、`model-env-ignored`
  - ESCAPED: `delete-hits-another-conversation`、`own-text-interpreted`、`history-oldest-first`、`reopen-drops-first-bubble`、`empty-history-message-invisible` (5 件とも、今回か前回までのランタイムの校正で捕まった)
  - `reopen-drops-first-bubble` は、送れなかった本文を取り戻す処理 (#48) に同じ行ができてアンカーが 2 か所に一致し、`NOT_INJECTED` になっていた。会話を開き直す処理の側だけに当たるよう、前の行を含めて一意にした
- **残っている制約**:
  - 本物の AI の受け答え (S13〜S15) は、工場では偽の応答役でしか動かさない (不変条件 4)。欠陥はユニットテストでは捕まったが、ランタイムでは確かめていない
  - 「サーバの状態が追いつく」(S11) と「別の会話を開いている間に失敗した本文を取り戻す」(S12) は、偽の応答役では起こしにくく、まだランタイムの欠陥を置いていない
  - アプリの再起動を挟む手順は、前回と同じくこの校正では確かめていない
  - `archon-loop` のアプリ検査は、ランタイムホストではなく `harness/RUNTIME.md` の手順でアプリを起動している。この校正が示すのは、ランタイム検証の判定が健全なことまで。2026-11-25 に `harness/RUNTIME.md` に入れた画面の確かめ方がラップで守られるかは、次にラップを回したときに見る

### 2026-12-09 — 5 回目 (状態のメニューを畳む #105・会話のタイトル #102・ページのエラーを出さない修正 #95・#101・#108・#110 が入った後)

- **検証したソース**: `62b2f91d4600a55aa8f226f03f89184afdaa98fd` (アプリのコードは `main` の `5673e25` と同じ。差分は `harness/mutations/defects.json` だけ)。リソースは `runtime_resource.py prepare` でこのリビジョンに結び付けた (`source_tree` `55b3bc7`、`resource_digest` `5951ceac…`)
- **アサーション**: 7 つ。前回の 6 つのうち 4 つを今の画面に合わせて書き直し、1 つを足した。判定のしかたは前回と同じで、自分で開いたスクリーンショットを主にして同じ時点の DOM と突き合わせ、両方が一致してページのエラーが無いときだけ合格とする
  - `first-screen-status-folded` (前回の最初の画面を置き換え): サーバの状態のメニューは見えず、会話の見出しに「状態」のボタン (`aria-expanded="false"`、「異常」なし) がある。`#chat` の右端が `window.innerWidth` と 2 ピクセル以内で一致し、画面の右に空きの帯が無い。履歴の「会話がまだありません」が読める
  - `status-menu-opens-and-closes` (新規): 「状態」で開くと、会話の領域の右上に重なって 3 項目 (アプリ自身・AI への接続・会話の記録) がどれも正常で並び、「再確認」がある。Esc、会話の領域の空いた所を押す、「状態」をもう一度押す、のどれでも閉じ、開いたまま読み直すと閉じた状態から始まる
  - `two-conversations-newest-first`・`reopen-and-continue`・`delete-only-the-chosen-conversation`: 履歴の会話を「会話のタイトル」(`fake title #<n>: <直前の発言>`) で見分けるようにした。続きを話すと、その会話のタイトルが `fake title #2: 続きです` に変わり、読み直しても残ることを足した
- **結果** (Archon の共有ワークフローのネイティブの戻り値):

| 対照 | 候補 | 期待 | 結果 | 落ちたアサーション |
|---|---|---|---|---|
| 基準状態 | `factory-v1:c8a380fd…` | verified | verified (matched) | — |
| `status-menu-starts-open` (ページを開くとメニューが開いている) | `factory-v1:91f141bf…` | failed | failed (matched)、`score-runtime` で CAUGHT | `first-screen-status-folded`、`status-menu-opens-and-closes` |
| `escape-keeps-menu-open` (Esc の条件は残るが閉じない) | `factory-v1:b49c4ca9…` | failed | failed (matched)、`score-runtime` で CAUGHT | `status-menu-opens-and-closes` |
| `chat-leaves-status-column` (会話の領域が右にメニューの幅の空きを残す) | `factory-v1:3fa8965b…` | failed | failed (matched)、`score-runtime` で CAUGHT | `first-screen-status-folded`、`status-menu-opens-and-closes` |
| 別のビルドを指す識別値 (すべて 0) | 基準状態のスロット | inconclusive | inconclusive (`target identity does not match the requested candidate`) | — |

  スイート `archon-verify-runtime-suite` `6864eb46…` は `expectations_passed: true`、`baseline_verified: true` (費用 $1.81)。識別値の対照は `archon-verify-runtime` `79e550f0…`。検証担当は `agent-browser` で画面を操作し、スクリーンショットを 4 ケースで計 63 枚残した。欠陥入りでは次を、スクリーンショットと DOM の値の両方で示した
  - 最初の画面でメニューが開き、`aria-expanded="true"` になっていた
  - Esc を 2 回押してもメニューが表示されたままだった
  - `#chat` の右端が 1128 で、`innerWidth` 1400 との間に 272 ピクセルの空きの帯があった。開いたメニューは会話の領域に重ならず、その帯に出た
- **通常のチェックでの欠陥の検出** (30 件。8 件を足した。今あるアンカーは 22 件とも今のコードに一意に当たった):
  - CAUGHT (unit): 前回からの 17 件に加え、`own-text-interpreted` (前回は ESCAPED。その後に足されたテストで捕まるようになった) と、新しい `closed-button-misses-abnormal-items`、`outside-click-keeps-menu-open`、`title-set-only-once`、`title-tag-left-in-reply`、`history-failure-throws`
  - ESCAPED: `delete-hits-another-conversation`、`history-oldest-first`、`reopen-drops-first-bubble`、`empty-history-message-invisible` (4 件とも前回までのランタイムの校正で捕まった) と、新しい `status-menu-starts-open`、`escape-keeps-menu-open`、`chat-leaves-status-column` (3 件とも今回のランタイムの校正で捕まった)
- **残っている制約**:
  - 閉じたボタンの「異常」(ゲート 2) は、ランタイムでは確かめていない。ランタイムホストの設定は全スロットで `CONSOLE_LLM=fake` なので、異常の状態を起こせない。この欠陥 (`closed-button-misses-abnormal-items`) はユニットテストで捕まった
  - 本物の AI の受け答え (S13〜S15) と、会話のタイトルのタグを本文から除くこと (`title-tag-left-in-reply`) は、工場では偽の応答役でしか動かさない (不変条件 4)。ユニットテストでは捕まったが、ランタイムでは確かめていない
  - 「サーバの状態が追いつく」(S11)、「別の会話を開いている間に失敗した本文を取り戻す」(S12)、失敗の経路でページのエラーを出さないこと (#95・#101・#108・#110) は、偽の応答役と通常の起動では起こしにくく、まだランタイムの欠陥を置いていない
  - 基準状態の検証担当は、削除の確認のダイアログを `agent-browser dialog accept` で受けず、JS で差し替えて文言を取り、承認した。文言は「fake title #2: 続きです」を名指ししていた。また「新しい会話」の押下に一度失敗し、削除で片付けてから手順をやり直した。どちらも判定は変えていないが、ダイアログの扱いは次の校正でも見る
  - スイートは 12-08 17:57 に始まり 12-09 09:32 に終わった。検証のノードの記録は 18:00 から 09:28 まで止まっていて、その間の進みは無かった
  - アプリの再起動を挟む手順は、前回と同じくこの校正では確かめていない
