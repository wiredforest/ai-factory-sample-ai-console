See [factory workflow policy](factory/WORKFLOW_POLICY.md) for factory-specific shared-workflow requirements.

## ループのレビューで受け入れるときの判定と書き方

`archon-loop` のレビュアー (loop-review) への、このプロジェクトの規則。

- 受け入れる判定の名前は、マージモード (`$INPUTS.merge`) で決まる。`auto` のときだけ `merge`、それ以外 (`approve` など) のときは必ず `approved` を返す。受け入れる条件を満たしたことを「Merge の節に当たる」と読んで、モードを確かめずに `merge` を返してはいけない。判定を返す前に、マージモードの値をもう一度確かめる。
- マージモードが `auto` 以外で `approved` を返すとき:
  - PR に残すコメントは `Loop review: approved (route: <route>)` で始める。`merging` と書かない。
  - コメントの 2 行目に「**マージ可能** (レビュアーの判定。マージは所有者が行う)」と書く。
  - PR に `ready-to-merge` ラベルを付ける (`gh pr edit <PR> --add-label ready-to-merge`)。
  - マージゲートは動かず、誰もマージしない。「ゲートがマージする」と書かない。
- `sent back`・`needs owner`・`nothing` にするとき、PR に `ready-to-merge` ラベルが付いていれば外す。
