# Google スプレッドシート連携 セットアップガイド

自動収集された商品（`data/products_auto.csv`）を Google スプレッドシート上で確認・編集し、そのままサイトへ公開するための初期設定手順です（Google Cloud のサービスアカウント作成は不要です）。

---

## できること

- **シート分離**:
  - `products_auto` タブ：自動収集された新着商品専用（A列にプルダウン `draft` / `ok` / `hold` / `skip`・色分け付き）
  - `products_existing` タブ：既存データ（`data/products.csv`）の閲覧用一覧
  - `操作パネル` タブ：スマホアプリからもチェックボックス1タップで「GitHubへ反映（公開）」「最新データを取得」を実行可能
- **自動同期**:
  - テーマ自動収集が動くと、新着の `draft` 商品が自動で `products_auto` タブの先頭に追加されます（スプレッドシート上で編集途中の行は上書きしません）。
  - Actions の結果レポートに **「Google スプレッドシートで開く」** リンクが自動表示されます。
- **PC・スマホ両対応**:
  - **PC**: スプレッドシート上部メニュー `pet925` →「変更をサイト（GitHub）へ反映する」
  - **スマホ**: `操作パネル` タブのチェックボックスを ON にする（または GitHub の Actions → `sync_google_sheet` → Run workflow）

---

## 初期設定（初回のみ・3ステップ）

### Step 1: Google スプレッドシートにスクリプトを貼る

1. 新しい Google スプレッドシートを作成します（例：タイトル `pet925 商品管理`）。
2. 上部メニューの **「拡張機能」→「Apps Script」** を開きます。
3. 元から入っている `function myFunction() {}` をすべて消し、このリポジトリの [`scripts/google_apps_script.gs`](../scripts/google_apps_script.gs) の中身を丸ごとコピーして貼り付け、保存します。

### Step 2: Apps Script の設定とウェブアプリ公開

1. まず GitHub で専用トークン（Fine-grained PAT）を1つ発行します：
   - GitHub 右上アイコン → **Settings** → 左下 **Developer settings** → **Personal access tokens** → **Fine-grained tokens** → **Generate new token**
   - **Repository access**: `Only select repositories` → `kyuni-f/pet925` のみ選択
   - **Permissions → Repository permissions → Contents**: **`Read and write`**
   - 発行されたトークン（`github_pat_...`）を控えます。
2. Apps Script 画面の左メニュー **「プロジェクトの設定（歯車アイコン）」** → 下部の **「スクリプト プロパティ」** に以下の3つを登録します：

| プロパティ名 | 入力する値 |
|---|---|
| `SYNC_TOKEN` | 自分で決めた任意の合言葉（例：英数字20文字以上のランダム文字列） |
| `GITHUB_TOKEN` | さきほど発行した GitHub トークン（`github_pat_...`） |
| `GITHUB_REPO` | `kyuni-f/pet925` |

3. Apps Script 右上の **「デプロイ」→「新しいデプロイ」** をクリックします：
   - 種類の選択：**「ウェブアプリ」**
   - 次のユーザーとして実行：**「自分」**
   - アクセスできるユーザー：**「全員」**（※通信は `SYNC_TOKEN` で保護されます）
   - **「デプロイ」** を押し、権限承認を進めると表示される **ウェブアプリ URL**（`https://script.google.com/macros/s/.../exec`）をコピーします。
4. （スマホアプリからもチェックボックス1タップで反映したい場合のみ）Apps Script 左メニュー **「トリガー（時計アイコン）」** → **「トリガーを追加」**：
   - 実行する関数：`handleMobileControlEdit`
   - イベントのソース：`スプレッドシートから`
   - イベントの種類：**`編集時`**
   - 保存

### Step 3: GitHub リポジトリへ3つ登録する

GitHub で `kyuni-f/pet925` → **Settings** → **Secrets and variables** → **Actions** を開きます。

1. **Secrets** タブ（**New repository secret**）に2つ登録：
   - `GOOGLE_SHEET_WEBHOOK_URL`：Step 2 でコピーした **ウェブアプリ URL**
   - `GOOGLE_SHEET_SYNC_TOKEN`：Step 2 の `SYNC_TOKEN` と **同じ合言葉**
2. **Variables** タブ（**New repository variable**）に1つ登録：
   - `GOOGLE_SHEET_URL`：Step 1 で作った **Google スプレッドシートのURL**（`https://docs.google.com/spreadsheets/d/.../edit`）

---

## 動作確認

1. GitHub の **Actions** タブ → **`sync_google_sheet`** → **Run workflow** を開き、`direction` を **`push_to_sheet`** にして実行します。
2. 数十秒後に Google スプレッドシートを開くと、`products_auto`・`products_existing`・`操作パネル` の3タブが自動で作成され、データが入っていれば連携完了です。

---

## 日常の使い方

1. `data/theme_list.txt` にテーマを書いてコミットすると、自動収集された新着商品が `products_auto` タブの先頭（黄色＝`draft`）に自動で届きます。
2. Actions のサマリー画面にある **「Google スプレッドシートで開く」** からスプレッドシートを開き、内容を確認・修正します。
3. 公開してよい行の A列を **`ok`**（緑色になります）に変えます。
4. 次のいずれかで公開反映します：
   - **PC**: メニュー **`pet925` →「変更をサイト（GitHub）へ反映する」**
   - **スマホ（アプリ）**: **`操作パネル`** タブの「変更をサイト（GitHub）へ反映する」チェックボックスを ON
   - **スマホ（GitHub 画面）**: Actions → **`sync_google_sheet`** → `pull_from_sheet` を実行
5. 数十秒後、`ok` にした商品が自動で **`data/products.csv` へ統合・公開** されます。スプレッドシート側も自動で更新され、処理済みの行は `products_auto` タブから消えて `products_existing` タブ（公開中の全商品）へ移ります（`draft` や `hold` の行はそのまま残ります）。
