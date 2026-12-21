# ツルカードゲーム（TSURU CARD GAME）

仲間内専用のブラウザ・トレーディングカードゲームです。

## しくみ
- `index.html` … ゲーム全体を暗号化したもの（AES-256-GCM）。入力画面とバージョン番号だけが読めます。
- `key.json` … ゲームの鍵を「あいことば」で包んだもの（PBKDF2-SHA256 30万回）。あいことばはリポジトリに保存されません。
- `cards.enc` … 仲間が作ったカード（共有カード）。ゲームと同じ鍵で暗号化されています。ページを開くと自動で読み込まれます。

## あいことばを変える
1. ページの入力画面で「あいことばを変更する（管理者用）」を押す。
2. 今のあいことばと新しいあいことばを入れ、作られた内容で `tsuru-tcg/key.json` を置き換えてコミットする。

## 作ったカードをリポジトリに保存する（保存する人だけ）
保存には GitHub のトークンが必要です（読み込むだけなら不要）。
1. GitHub の Settings → Developer settings → Personal access tokens → Fine-grained tokens → Generate new token を開く。
2. Repository access で「Only select repositories」→ `75u2u.github.io` を選ぶ（このリポジトリだけに限定するため）。
3. Permissions → Repository permissions → Contents を「Read and write」にする（`cards.enc` を書き込むため）。
4. 有効期限を決めて作成し、表示されたトークンをコピーする。
5. ゲームのカードリスト →「リポジトリの共有カード」→「GitHubトークン」に貼り付ける（その端末にだけ保存されます）。
6. 「自分のカードをリポジトリに保存」を押す。仲間の画面には1〜2分後に反映されます。
