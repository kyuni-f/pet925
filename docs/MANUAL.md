# pet925 管理マニュアル（現行仕様）

日々の運用手順です（手順の正本はこのファイル）。言葉の意味は `docs/GLOSSARY.md`、いまの仕様要約と「なぜそう作ったか」は `docs/PROJECT_SUMMARY.md`（先頭の「現行仕様と運用フロー」）、番号付き開発日記の全文は `docs/DEVELOPMENT_LOG.md`、AI に CSV を作らせるときのルールは `docs/AI_INSTRUCTIONS.md` を見てください。

---

## 1. 運用マップ

いまの正解はこれです。**集める作業**と**サイト用データにする作業**は別です。

```mermaid
flowchart TD
  start[やりたいこと] --> add[商品を増やす]
  start --> fix[既存データを直す]
  start --> code[見た目や動きを直す]
  start --> pub[サイトに出す]

  add --> theme["data/theme_list.txt にテーマを書く"]
  add --> jan["jan_list.csv に JAN を書く"]
  add --> names["name_list.csv に brand と name を書く"]
  theme --> actions["push → Actions が探索・収集し products_auto.csv へ下書き"]
  actions --> report["Actions Summary でレポート確認"]
  report --> approve["レポート分ワンタップ公開、または Sheets/CSV で編集して ok"]
  approve --> promote["ok 行が products.csv へ自動統合・公開"]
  jan --> collect["npm run collect:all"]
  names --> collectNames["npm run collect:names"]
  collect --> csv["data/products.csv に追加または一部更新"]
  collectNames --> csv
  collectNames --> page["ブラウザで直して CSVに反映"]
  page --> csv
  csv --> review["products は ODS か CSV で目視"]

  fix --> descRewrite["説明だけ: npm run desc:helper"]
  descRewrite --> edit["products は ODS、他マスターは CSV"]
  fix --> edit
  edit --> export[CSV を data/ に置く]
  review --> export

  export --> build["npm run build または npm start"]
  build --> json["product_data.json と data_master.js が更新される"]
  json --> preview["ブラウザで Ctrl+F5"]

  code --> files["index.html / style.css / main.js などを保存"]
  files --> preview

  preview --> pub
  pub --> buildPub["npm run build & テスト確認"]
  buildPub --> git["作業用ブランチへ commit → push → PR 作成 → Merge"]
  git --> live[main 反映・GitHub Pages に公開]
  promote --> live
```

### 役割の切り分け

| 役割 | 担当 | やること | やらないこと |
|---|---|---|---|
| **テーマから未登録JANを探す** | `auto_discover.py`（`npm run discover:auto`） | `data/theme_list.txt` から候補商品を調べ、楽天優先で未登録の最小容量JANを `data/jan_list.csv` へ出力（件数省略時デフォルト5件・犬・猫誤マッチ防止・API上限ガード付き）。既存は `products.csv` と `products_auto.csv` の両方を除外 | 公開 JSON の更新はしない |
| **集める（JAN）** | `auto_collect_all.py`（`npm run collect`） | JAN から商品名・画像・説明・タグ・公式URLを取る（最大5件バッチ生成・文字数リトライ／切り詰め・API上限ガード付き）。Actions では `products_auto.csv` へ `draft` 保存 | サイト用 JSON は作らない（ローカルの `collect:all` なら続けてビルドする） |
| **集める（商品名）** | `collect_from_names.py`（`npm run collect:names`） | ブランドと商品名から JAN・画像・説明・タグを取る。確認ページで5列を直して CSV に戻せる | サイト用 JSON は作らない。見送り（JAN が無い行）はボタンでは書けない |
| **説明だけ取り直す** | `desc_helper.py`（`npm run desc:helper`） | 商品名＋任意の公式ページ事実から `desc` を生成。タグは変更しない | CSV への自動書き込み、名前・画像・タグの更新はしない |
| **承認して公開原本へ移す** | `promote_approved_products.py`（`npm run promote`）／`approve_collect_batch.py` | `products_auto.csv` の `ok` 行（またはレポート分の JAN）を `products.csv` へ統合し、確認待ちファイルから削除 | `draft`／`hold` 行は触らない |
| **検品して配る形にする** | `csv_to_json.py`（`npm run build`） | 公開原本 `products.csv` の検証、JSON / `data_master.js` の生成、`images/{JAN}` があれば採用。確認用に `build_report.html` を出力（必須タグ欠け・矛盾・商品名の硬い一致・お悩みタグなし。JAN形式などはターミナル。説明文ではタグを提案しない） | ネットから画像は取らない。`products_auto.csv` は公開対象にしない |
| **GitHub で自動収集・公開する** | `.github/workflows/auto_discover_publish.yml`／`approve_report_batch.yml` | テーマ更新で下書き収集＋Summaryレポート。`ok` 反映やレポート分承認のあと統合→公開ビルド。Sheets 設定時は同期も実行 | 新規JANが0件のときに `theme_list.txt` を消すことはしない。確認前に公開しない |
| **スマホ／PCで下書きを編集する** | Google スプレッドシート（`docs/GOOGLE_SHEETS_SETUP.md`） | `products_auto` を確認・修正し `ok` にしてサイトへ反映。既存は `products_existing` で閲覧 | サービスアカウントは不要。未設定ならスキップされる |
| **リンクの生死を見る** | `check_links.py`（`npm run check:links`） | `img` と `a8` の URL が 404 や 1px になっていないか確認。結果を `check_links_report.html` に出力 | CSV は書き換えない。ビルドにも使わない |
| **画面で探す** | `main.js` + `search_worker.js` | 検索、フィルター、お気に入り、店員コメント | マスター CSV は読まない。ビルド済み JSON を読む |

### 何を直すか早見表

| やりたいこと | 触る場所 | そのあと |
|---|---|---|
| テーマ指定で商品を自動収集し、確認後に公開する | `data/theme_list.txt` | push で Actions が下書き収集（§3B）→ Summary 確認 → レポート分公開または Sheets/CSV で `ok`。ローカル確認は `npm run discover:auto` |
| 下書きをスマホ／PCで直して公開する | Google スプレッドシートまたは `data/products_auto.csv` | 内容を直し `draft`→`ok` にして反映（§3B / `docs/GOOGLE_SHEETS_SETUP.md`） |
| 商品を増やす（JANが分かっている） | `jan_list.csv` | `npm run collect:all` → 目視 → 必要なら §9 で公開 |
| 商品を増やす（ブランドと商品名だけ） | `name_list.csv` | `npm run collect:names` → 確認ページで直して「CSVに反映」→ `npm run build` → 必要なら §9 で公開 |
| 説明文だけを作り直す | `npm run desc:helper`（商品名を貼って生成 → `desc` に貼る。`tags` は触らない） | `npm run build` |
| 画像URLだけ取り直す | `jan_list.csv` | `npm run collect:img`（名前・説明は上書きしない） |
| 説明文・タグ・画像URLを直す | `data/products.csv`（または ODS の products） | `npm run build` |
| 画像や公式ページのリンク切れを探す | `npm run check:links` | 切れた行だけ CSV を直して `npm run build` |
| ビルドやリンクチェックの確認推奨・エラーを見る | `build_report.html` / `check_links_report.html`（実行後に自動生成） | ブラウザで開いて目視。必須欠け・矛盾・硬い一致はターミナル先頭10件、JAN形式などはターミナル全件 |
| フィルターの名前を変える | `data/tags.csv` | `npm run build` |
| フィルターの枠を足す | `data/categories.csv` に行を足し、`data/tags.csv` にその所属のタグを足す | `npm run build` |
| 収集の要確認（公式ページ不明、年齢の食い違い、Geminiの失敗）を見る | `collect_review.txt`（`collect` のたびに上書き。Git管理外） | 目視。直すのは `products.csv` |
| Item Search で優先するショップを足す | `data/image_shops.csv` に行を足す（上の行ほど優先） | 次回の `collect` |
| 英語表記のブランド名や漢字の単語を、かな/カタカナ検索でもヒットさせる | `data/aliases.csv` | `npm run build` |
| カードのキーワードチップに出す語を足す（小型犬など） | `data/keyword_chips.csv` | `npm run build` |
| 店員コメントを足す／直す | `data/comments.csv` | `npm run build`。PC でも出る。改行はセルをダブルクォートで囲む。型は「説明→ポイント→注意→当サイトは」。タグ名の検索でも cond 解説が出る |
| 検索画面の「よく検索されているワード」を変える | `data/popular_searches.csv` | `npm run build` |
| 問い合わせの届き先を変える | Formspree の管理画面（サイト側は触らない） | 不要 |
| 問い合わせフォーム自体を有効化する | `.env` の `FORMSPREE_FORM_ID` | `npm run build` |
| 見た目 | `style.css` / `index.html` | 保存して Ctrl+F5 |
| シェア用の顔写真 | `og-image.jpg` | commit / push（ビルド不要） |
| 画面の動き | `main.js` | 保存して Ctrl+F5 |
| 検索の当たり方 | `search_worker.js` / `common.js` | 保存して Ctrl+F5 |
| 公開 | 変更が保存されていること | `npm run build` → テスト確認 → 作業用ブランチへ commit / push → PR 作成・マージ（§9） |

---

## 2. 日常の3ルート

### ルートA: JANが分かっている商品を増やす（推奨）

JANコードから、楽天で画像と商品名を取り、公式ページをもとに説明文とタグを付けます。JANが無く、ブランドと商品名だけあるときは、直後のルートA2です。

1. プロジェクト直下の `jan_list.csv` を、**今回処理したい JAN だけ**に書き換える（見出し行は不要）。
   ```
   4902418002415
   4902418002439
   ```
2. ターミナルで `npm run collect:all` を実行する。
3. `collect_review.txt` と、処理した JAN の行を見て、商品名・タグ・説明・画像を目視する。CSV は JAN 順に並ぶ。
4. 問題なければ §9 で公開。開発中の確認だけなら `npm start` のあとにブラウザで **Ctrl + F5**。

`npm run collect` だけだと CSV 更新までです。サイトに出す JSON は別途 `npm run build` が必要です。`collect:all` はその両方を一度にやります。

### ルートA2: ブランドと商品名から増やす

JANが手元に無いとき用です。担当は `collect_from_names.py` です。JAN からの収集（ルートA）はそのまま残しています。

1. プロジェクト直下の `name_list.csv` に、見出し付きで今回の商品だけを書く。容量は書かない。
   ```
   brand,name
   アカナ,パピー スモールブリード
   オリジン,オリジナル
   ```
2. ターミナルで `npm run collect:names` を実行する。楽天の Product Search は1商品につき1回で、その応答の JAN と画像を使う。
3. ブラウザに確認ページが開く（通常は `http://127.0.0.1:8766`）。**このページを開いているあいだは、ターミナルを閉じない。** 終わるときは `Ctrl+C`。
4. 商品名・ブランド・タグ・説明文・容量を直し、「CSVに反映」を押す。その JAN の5列だけが `data/products.csv` に戻る。画像と公式URLは変わらない。
5. サイトに出す JSON は自動では作られない。`npm run build` を実行する。公開するなら §9。

同じ JAN が既にある行は、収集の時点で名前・ブランド・タグ・説明文・画像を上書きします。確認ページには上書き前が出て、「既存の値を入れる」で入力欄に戻せます。同じ商品名で JAN が違う行は追加したまま、相手の JAN をページに出します。近い商品が無い、容量が読めない行は CSV に足さず、ページと `name_collect_review.txt` に出します。JAN が無いので「CSVに反映」では書けません。

`name_list.csv` は実行後に空になりません。残したまま再実行すると、同じ JAN は再び上書きされます。手で直した説明がある商品は、リストから外してください。

商品の原本を `pet925_master.ods` にしている場合、このあと古いシートをマクロで書き出すと、確認ページで戻した CSV が上書きされます。ODS を使うときは、直した内容をシート側にも残してください。

### ルートB: 既存データを直す

説明文だけがいまいちなときは、`collect:all` を再実行しない（名前・タグ・画像も上書きされる）。下の「説明文だけを取り直す」で新しい `desc` を作り、CSV に貼ってから次へ進む。

1. 商品行は `data/pet925_master.ods` の `products` シートを直し、付録Aのマクロで `products.csv` を書き出す。または `products.csv` を直接編集する。タグ・枠・ルール・コメントなど商品以外は、対応する `data/*.csv` を直接編集する（ODS には入っていない）。
2. `npm run build`（または監視中なら `npm start` が自動で再ビルド）。
3. ブラウザで **Ctrl + F5**（IndexedDB が古いデータを持っているため）。
4. 公開するなら §9（ビルドのあと、自分で commit / push）。

### 説明文だけを取り直す（`npm run desc:helper`）

`collect:all` の説明が薄いとき用です。Gemini は公式文を写さず、独自の60字程度を出します。`products.csv` は自動では書き換わりません。

**順番（ここを逆にすると接続拒否になります）**

1. ターミナルで `npm run desc:helper` を実行する。`.env` の `GEMINI_API_KEY` が必要です。
2. ブラウザで `http://127.0.0.1:8765` が開く。**このアドレスはツール画面であり、ブックマークレットの URL ではありません。**
3. `data/products.csv` の `name` をそのまま貼る（完全一致）。
4. 任意: 公式ページの URL を「参考 URL」に貼る。または公式ページを開いた状態でブックマークレットを押す。
5. **GENERATE DESC** → 出てきた文を `desc` 列に貼る。`tags` 列は触らない（説明文の単語からタグは付かない）。
6. ターミナルは使うあいだ開いたまま。`Ctrl+C` で止めると、また接続できなくなります。

**ブックマークレットの入れ方**

- 手軽: 起動したツール画面の「このリンクをブックマークバーへドラッグ」
- 手貼り: ブックマークを新規作成し、**URL 欄**に次を貼る（アドレスバーに貼ると Chrome が `javascript:` を消すことがあります）

```
javascript:(function(){const el=document.querySelector('main,article,[role="main"],.product,.p-product')||document.body;const text=(el.innerText||'').replace(/\s+/g,' ').trim().slice(0,1800);const helper='http://127.0.0.1:8765/';try{const u=helper+'#facts='+encodeURIComponent(text);if(u.length<7000){window.open(u,'pet925-desc');return;}}catch(e){}function done(){window.open(helper,'pet925-desc');}if(navigator.clipboard&&navigator.clipboard.writeText){navigator.clipboard.writeText(text).then(function(){alert('参考本文をコピーしました。ツールの参考本文欄に貼ってください。');done();}).catch(function(){prompt('参考本文（コピーしてツールに貼ってください）',text);done();});}else{prompt('参考本文（コピーしてツールに貼ってください）',text);done();}})();
```

押すのは **公式の商品ページ**です。ツール画面で押しても意味がありません。

「このサイトにアクセスできません」「127.0.0.1 で接続が拒否されました」は、ブックマークレットは動いているがサーバーが止まっている印です。`npm run desc:helper` を起動してから、エラー画面を再読み込みするか、公式ページでもう一度押してください。

公式ページの文は事実確認用です。転載しません。

### ルートC: 見た目やプログラムを直す

1. `index.html` / `style.css` / `*.js` を保存する。
2. ブラウザで **Ctrl + F5**。
3. 検索ロジックを触った場合は `npm test` も実行する。
4. 公開するなら §9（ビルドのあと、自分で commit / push）。

---

## 3. JANコードからの自動収集

担当は `auto_collect_all.py` です。必要な `.env` は §7 を見てください。

### 内部の順番

1. **楽天 Product Search API (v2)** … 商品名・メーカー・説明・価格・画像。透かしの少ない `r.r10s.jp` を最優先。
2. 名前は取れたが画像が無い場合、**画像だけ** Item Search → 容量違いの兄弟SKU → Yahoo の順で補完する（商品名はカタログのまま）。
3. 製品そのものが取れなければ **楽天 Item Search API**（画像ありの出品を最大10件見て `r.r10s.jp`、次に `data/image_shops.csv` の上から順のショップを優先）。
4. それでも失敗したら **Yahoo!ショッピング API**（画像にショップロゴが入ることがある）。
5. 複数商品は **最大5商品ずつバッチ化（1回の呼び出し）** し、`GEMINI_API_KEY` の **Google検索連携**でメーカー公式情報を探索・確認する。モールURLに加えて画像・静的アセットURL（`.png`/`.jpg`/`.webp`/`.svg`/`.css`/`.js` 等、大文字小文字・クエリ文字列付き・リダイレクト先の非HTML `Content-Type` を含む）も除外し、メーカー公式の商品ページURLだけを `a8` 候補にする。Google検索連携がクォータ上限に達した場合は、通常モード（検索なし・楽天情報ベース）へフォールバックし、要確認フラグを付与する。
6. **説明文の文字数対策と安全チェック**:
   - プロンプトでは **55〜65字** を目安に指示し、最終採用ガードは **48〜72字**（`DESC_MIN_LEN = 48`、`DESC_MAX_LEN = 72`）。
   - 初回生成で 48字未満 または 72字超 になった商品だけを対象に、**通常モード（検索なし）で1回だけまとめて文字数調整リトライ**を行う（呼び出し上限到達時はスキップ、リトライは最大1回）。
   - リトライ後も **薬機法・景表法チェック（禁止語ガード: `膀胱炎`、`腎臓病`、`健康寿命`、`治療`、`完治`、`必ず`、`絶対`、`圧倒的`、`高品質`、`first class`）** と 48〜72字の最終ガードを維持する。長すぎる説明文は句点で切れない場合でも **切り詰めて48〜72字に収めて採用**し、短すぎる場合のみ不採用（既存の説明文を残し `collect_review.txt` に記録）。
   - タグは `tags.csv` の許可キーから選定し、動物種整合と並び順を整える。根拠不足や不一致は `collect_review.txt` に出す。
7. 公式情報から商品名が取れれば `name` に反映する。容量は商品名から外し、`size` が空または `#` のときだけ `size` 列へ入れる（全角数字・全角ピリオド `．`/`｡`・スペース・記号直後の小数値や桁区切り `1,800g` 等も `1.8kg` / `1800g` の半角小文字へ正規化）。画面には出ない。同じブランドで同じ商品名でも、JANが違えば別商品としてビルドを通す。
8. メーカー名が取れたら `brand` 列にそのまま入れる。取れなければ空欄。
9. `data/products.csv` に **新規追加**、または **既存 JAN の一部列を更新**する。最後に JAN 順へ並べ替えて保存する。要確認は `collect_review.txt` に書く。

Gemini API の呼び出し最適化・上限ガード（`GEMINI_MAX_CALLS_PER_RUN` デフォルト10回/実行、404モデル除外、429クォータ超過時の高速切替など）の詳細は §3B を参照してください。

画像だけ直したいときは `python3 auto_collect_all.py jan_list.csv --img-only`（または `npm run collect:img`）。名前・説明・タグは上書きしません。欠けている JAN だけリストに入れて実行してください。

### 新規と更新の違い（重要）

`jan_list.csv` の JAN がすでに `products.csv` にある場合、**丸ごとスキップはしません。** 次の列だけ自動取得結果で上書きします。

- 上書きする: `name`, `brand`, `tags`, `desc`, `img`, `rak`, `rak_p`
- 空の `a8` だけ、今回確定した公式URLで埋める。すでに URL がある `a8` は残す
- 残す: `size`（空または `#` のときだけ、商品名から外した容量を入れる）, `amz`, `yah`, `label`, `promo`, `amz_p`, `yah_p`, `exclude_tags`

手で直した説明文や画像を、同じ JAN で再収集すると戻ってしまいます。再収集する前に、その JAN をリストから外してください。

### `jan_list.csv` の注意

- 実行後に自動では空になりません。**次回は新しい JAN だけに書き換える。**
- 残したままでも動きますが、既存 JAN は上書き対象になるので処理時間と意図しない更新の元になります。

### 収集後に必ず目視する理由

自動の商品名・タグ・ブランドは完璧ではありません。`pet925_master.ods` の `products` シートか `products.csv` で直してから公開してください。

公式商品ページ（`a8`）は、Gemini の Google検索連携で得た候補から採用します。モールURLや画像・静的アセットURL（`.png`/`.jpg`/`.css`/`.js` 等）を自動除外し、さらに **公式ページの生死確認は Python 標準ライブラリで行い、404/410 と不存在ページは除外**します。403 だけの応答はページがある証拠にしないので残しません。楽天APIや Gemini への通信はこれまでどおり `requests` を使います。既に入っている `a8` は上書きしません。

---

## 3A. 商品名からの自動収集

担当は `collect_from_names.py` です。手順の全体は §2 ルートA2です。必要な `.env` は §7 で、JAN 収集と同じキーです。

### 内部の順番

1. `name_list.csv` の「ブランド名＋商品名」で **楽天 Product Search API (v2)** を1回検索する。JAN では検索しない。
2. メーカーが一致し、容量を外した名前が近いヒットだけ残す。先頭の1件は採用しない。`犬・ドッグ` と `猫・キャット` は容量違いを同じ商品とみなすときだけ外す。
3. 残った中でグラム数が一番小さい製品を選ぶ。その `productCode` を JAN、同じ応答の画像 URL を `img` にする。
4. 楽天で確定できない（ヒット不足・容量判定不可）ときは、Gemini の Google検索連携で「単品最小容量の13桁JAN」を探し、その JAN を楽天APIで再照会して画像と価格を取る。
5. 画像が空のときだけ、§3 と同じ画像補完（Item Search → 兄弟SKU → Yahoo）を使う。
6. 公式ページ、説明文、タグは §3 の 5〜7 と同じ関数に渡す。`brand` 列は、リストに書いたブランド名を入れる。
7. `data/products.csv` に新規追加、または既存 JAN を §3 と同じ列だけ更新する。要確認は `name_collect_review.txt` に書く。
8. ブラウザの確認ページを開く。同じ JAN、同じ商品名、見送りを並べる。「CSVに反映」は `name` / `brand` / `tags` / `desc` / `size` だけを、その JAN の行へ書く。

`npm run collect:names` はビルドしません。サイトに出すときは、確認ページを閉じたあと `npm run build` です。

---

## 3B. テーマからの自動収集（GitHub自動運用）

`data/theme_list.txt` にテーマを書いて更新すると、リサーチ → 収集までが自動で走り、新着は **`data/products_auto.csv` の下書き（未公開）** に入ります。Actions の Summary レポートで確認し、問題なければワンタップ公開、またはスプレッドシート／CSV で直して `ok` にすると `data/products.csv` へ統合されてサイトに出ます。

### ローカルでの確認手順

1. `data/theme_list.txt` に、1行1テーマで条件を書く（例: `猫 腎臓ケア フード 5件`、`犬 皮膚ケア フード 3件`）。件数指定を省略した場合は **デフォルト5件**・上限20件（`#` 始まりの行はコメント扱い）。
2. ローカルで試すときは `npm run discover:auto`（`auto_discover.py`）を実行する。
   - Gemini（Google検索連携。上限時は通常モードへフォールバック）で、楽天カタログ照合の予備候補も含め多めに候補商品を探す（既存の `data/products.csv` と `data/products_auto.csv` にある商品名・JANは除外）。
   - **楽天優先で単品最小容量13桁JANを特定する（Gemini消費を最小化）**:
     1. 初回リサーチでJANが付いていれば楽天 Product Search API で **JAN完全一致・動物種・ブランド・ケア目的** を再検証（楽天の長文商品名でも4条件が合えば採用。Gemini追加消費なし）。
     2. 未特定なら楽天 Product Search API の段階キーワード検索で最小容量JANを特定（Gemini追加消費なし）。
     3. 楽天だけで決まらない場合のみ、呼び出し上限の範囲内で Gemini Grounding 補完へフォールバックし、見つかったJANも同じく楽天APIで4条件を再検証する。
   - 特定できた未登録JANを `data/jan_list.csv` に書き出す。
3. そのまま `python3 auto_collect_all.py data/jan_list.csv` を実行すると、楽天APIで画像・価格を取り込み、Gemini で最大5件まとめて説明文・タグ・公式URLを生成して `data/products.csv` を更新する。
4. `python3 csv_to_json.py` で公開用JSON（`product_data.json` / `product_data_*.json` / `data_master.js`）を更新する。

### 楽天フォールバック検索の犬・猫誤マッチ防止ガード

`auto_discover.py` の楽天検索では、シリーズ名だけ一致する別商品や別動物種の混入を防ぐため、次の厳格ガードを入れています。

- **対象動物種（犬・猫）の判定と除外**: テーマや候補商品名から `dog` / `cat` を判定し、逆の動物種が明記された候補（例: 猫テーマに対する高齢犬用フード）は、初回候補・楽天検索結果・楽天再検証・Gemini補完結果の各段階で除外します（「イヌリン」等の原材料名で誤って犬と判定しないよう区切り境界で判定）。
- **検索クエリの動物種維持とサニタイズ**: 広めのフォールバック検索クエリにも `猫用` / `犬用` を添え、楽天APIで 400 エラーの原因になる 1文字トークンを除去します。
- **ケア目的語の一致チェック**: 候補商品名に特定のケア目的語グループ（毛玉・腎臓・尿路・皮膚・避妊/去勢・グレインフリー・デンタル・関節・消化）が含まれる場合、楽天候補の商品名にも同グループの語が含まれることを必須にします。
- **語句一致の厳格化**: 候補に複数語がある場合はシリーズ名1語一致だけで採用せず、「2語以上かつ過半数一致」を要求します（1語のみの場合は4文字以上）。

### GitHub Actions による自動実行フロー

`.github/workflows/auto_discover_publish.yml` がリポジトリへの push（または Actions タブからの手動実行 `workflow_dispatch`）をトリガーに自動で動きます。監視対象パスは `data/theme_list.txt` / `data/products.csv` / `data/products_auto.csv` / `jan_list.csv` / `data/jan_list.csv` です。

- **`data/theme_list.txt` が更新された push（下書き収集・未公開）**:
  - `auto_discover.py` を実行して `data/jan_list.csv` を生成（既存 `data/products.csv` と `data/products_auto.csv` の両方を重複除外）
  - **新規JANが1件以上あるとき**: `auto_collect_all.py data/jan_list.csv --output data/products_auto.csv --default-status draft` を実行して、**`data/products_auto.csv` の先頭に `status = draft` で保存**し、`data/theme_list.txt` を空にして自動コミット＆push（既存 `data/products.csv` や公開サイトにはまだ反映されません）
  - **新規JANが0件のとき**: `data/theme_list.txt` は消去せず保持（原因確認や再実行をしやすくするため）
  - 実行後、`generate_collect_summary.py` が **Actions 画面の先頭（Summary）に詳細レポート**（追加された商品名・容量・JAN・タグ・説明文・公式URL・画像・要確認メモ・該当行リンク・編集画面リンク）を自動表示します。
- **`data/products_auto.csv` または `data/products.csv` が更新された push（自動統合・公開ビルド）**:
  - `promote_approved_products.py` を実行し、`data/products_auto.csv` のうち **`status` が `ok`（`publish` / `公開` / `承認` 等も可）の行だけを `data/products.csv` へ自動統合（引っ越し＆JAN順ソート）** し、`products_auto.csv` から削除して確認待ち専用に保つ（同じJANが既に `products.csv` にあれば既存側を保護して重複スキップ）
  - 続けて `csv_to_json.py` を実行し、1本化された `data/products.csv` から公開用JSON・`data_master.js` を自動コミット＆push（Google スプレッドシート連携が設定されていれば自動でシート側も最新化）

**確認と公開の手順（GitHub 画面／Google スプレッドシート／PC 共通）**:
1. リポジトリ上部の **Actions** タブを開き、一番上の `auto_discover_publish` を開く → 画面先頭の **Summary** に今回追加された商品の詳細レポートが表示されます。
2. **レポートの内容に問題がない場合**: Summary 内の **「このレポート分だけ公開する」** を開き、`Run workflow` を実行します（JAN欄は空のままでOK）。**そのレポートで追加された商品だけ**が `products.csv` へ統合・公開され、他の下書き（あとで編集予定の draft）はそのまま残ります。対象JANは `data/last_collect_batch.json` に保存されています。
3. **編集が必要な場合**: レポート内の **「Google スプレッドシートで開く」** または **「`data/products_auto.csv` をこのまま編集して公開する」** リンクを開く（PC で `data/products_auto.csv` を開いても可）。内容を確認・修正し、公開したい行の先頭 `draft` を **`ok`** に書き換えて反映（スプレッドシートならメニュー／操作パネル、GitHub 上なら **Commit changes**）。公開しない行は `draft` や `hold` のまま残すか削除します。
4. `ok` 行が `data/products.csv` へ統合・公開され、`products_auto.csv` からは消えて確認待ちだけが残ります。`auto_discover_publish`（または `approve_report_batch`）と `pages build and deployment` が両方緑チェックになれば公開サイト（`https://kyuni-f.github.io/pet925/`）に反映完了です。

**Google スプレッドシート連携（PC・スマホアプリで編集したい場合）**:
- `sync_google_sheet.py` と `scripts/google_apps_script.gs` を使うと、Google スプレッドシート上で `products_auto`（自動収集・編集用）と `products_existing`（既存閲覧用）を分けて確認・編集し、そのままサイトへ公開できます。初期設定手順は `docs/GOOGLE_SHEETS_SETUP.md` を参照してください。

### Gemini API の呼び出し最適化・安全ガード・課金設定の目安

API のクォータ消費と想定外課金を抑えるため、コード側に次の最適化・ガードを組み込んでいます。

| 仕組み | 内容 |
|---|---|
| **デフォルトモデル最優先化** | `auto_collect_all.py` / `desc_helper.py` とも **`gemini-3.1-flash-lite`** を最優先デフォルトに設定（環境変数 `GEMINI_MODEL` で上書き可）。`/v1beta/models` の取得済み候補も2回目以降で再利用し、404モデルへの空振りを防止 |
| **バッチ化** | `auto_collect_all.py` の説明文・タグ・公式URL生成を **最大5商品まとめて1回**（`GEMINI_COPY_BATCH_SIZE = 5`）に集約 |
| **楽天優先JAN特定** | `auto_discover.py` は初回JANの楽天検証→楽天検索を優先し、楽天で決まらない商品だけ Gemini 補完を使う |
| **1実行あたりの回数上限ガード** | 環境変数 `GEMINI_MAX_CALLS_PER_RUN`（**デフォルト 10回/実行**）で `auto_discover.py` / `auto_collect_all.py` / `collect_from_names.py` 共通の上限を設定。到達後はAPIを呼ばず安全に停止する |
| **404モデルの自動除外** | `/v1beta/models` の動的取得を含め、404（未存在）のモデルはフォールバック上限（最大3モデル）を消費せず記録して以降スキップ |
| **クォータ超過の高速切替＆通常モードフォールバック** | 429 のうち日次・プラン上限超過（`exceeded your current quota` 等）は15秒待機リトライせず即座に次モデルへ切替（分次レート制限 RPM 429 は待機リトライ）。Google検索連携の上限到達時は通常モード（検索なし）へフォールバックし要確認フラグを付与 |
| **文字数調整リトライは1回まで** | 説明文が 48〜72字 から外れた商品だけを対象に、通常モード（検索なし）で **1回だけまとめて** 再生成。リトライ後も長い場合は切り詰めて採用（短すぎる／禁止語は不採用）。公式URLは **404/410・不存在ページ・403等の未確認応答では除外** |

**Google Search Grounding を安定運用する場合の課金設定（Paid Tier）と予算アラート目安**:

- Google Search Grounding（Google検索連携）は無料枠（Free Tier）の日次制限が厳しくクォータ超過になりやすいため、公式URL取得を含めて安定運用したい場合は Google Cloud Billing を紐づけた **Paid Tier（従量課金）** の設定を推奨します。
- 万一の使いすぎを防ぐため、Google Cloud コンソールの「お支払い → 予算とアラート」で **月額予算アラート（目安: 月額 500円〜1,000円程度、50% / 90% / 100% 通知）** を設定し、コード側の `GEMINI_MAX_CALLS_PER_RUN`（デフォルト10回/実行）と二段構えで運用してください。

---

## 4. マスター CSV の編集

ビルドが読むのは `data/` 内の CSV です。商品表の編集用原本は `pet925_master.ods`（シートは `products` だけ）で、付録Aのマクロが `products.csv` を書き出します。`tags.csv` などそれ以外は CSV を直接編集します。`data_master.js` と `product_data*.json` は **ビルドが上書きするので手編集しない。**

不明な URL や値は `#` を入れます。

### products.csv（商品）

必須は16列。17列目 `exclude_tags` は任意です。

| 列 | 意味 |
|---|---|
| `name` | 商品名。画面表示と検索の最重要 |
| `brand` | **画面に出るブランド名そのもの**（ビルドでは変換しない）。シリーズは商品名側に残し、バッジはメーカー名にする。空欄または `#` ならバッジを出さない |
| `tags` | `tags.csv` の `key`。半角スペース区切り（例: `dog adult tear`） |
| `desc` | 説明文。検索対象 |
| `size` | 内容量。画面には出さないが検索には使う |
| `jan` | 13桁。お気に入り ID と画像キャッシュ名に使う |
| `img` | 画像 URL。`#` ならプレースホルダー |
| `amz` / `rak` / `yah` / `a8` | 各ショップや公式の URL。`#` なら商品名検索リンクを自動生成（`a8` は `#` のときボタン自体を出さない） |
| `label` | 画像左上の金色バッジ。`#` なら出さない |
| `promo` | 説明文とタグのあいだのオレンジ文言。`#` なら出さない |
| `amz_p` / `rak_p` / `yah_p` | 価格。半角数字のみ。今は非表示 |
| `exclude_tags` | 任意。商品名の硬い一致提案だけを黙らせたい `key`。例: `appetite`。日常の主経路ではない |

`img` / `amz` / `rak` / `yah` / `a8` には **URL だけ**を入れてください。広告タグの HTML を丸ごと貼ると壊れます。

### tags.csv（フィルターボタン）

| 列 | 意味 | 例 |
|---|---|---|
| `category` | グループ。今は `animal` / `age` / `cond` のみ | `cond` |
| `key` | `products.csv` の tags に書く英単語 | `gf` |
| `name` | ボタンの表示名 | `穀物不使用 (GF)` |

- **animal**: 犬・猫。単一選択
- **age**: 年齢。単一選択
- **cond**: お悩み。複数選択可

未登録の `key` を商品に書くと、ビルドがエラーで止まります。古いカテゴリ名 `pref` は使いません。

### rules.csv（検索の読みと、商品名の付け忘れ確認）

収集のタグ付けには使いません。語は検索の読みと、ビルド時に商品名へ当てる付け忘れ確認に使います。

| 列 | 例 |
|---|---|
| `tag` | `gf` |
| `keywords` | `グレインフリー 穀物不使用` |

区切りはスペース・カンマ・読点どれでも構いません。

**使われる場面は2つです（ビルド時に自動でタグを付け直すことはしません。説明文の単語でも提案しません）。**

1. `npm run build` 時、既にタグが付いている商品の検索を助ける読み・別名として（例: `digestive` タグが付いている商品は「おなか」でも検索にヒットする）
2. `build_report.html` の「商品名からの硬い一致」。商品名だけを見る。説明文は見ない。タグは付けない

タグそのもの（バッジ表示・フィルター）は常に `products.csv` の `tags` 列に書かれているものだけが使われます。ビルドは説明文の単語からタグを提案しません。自動収集時は Gemini が公式情報をもとに `tags.csv` の許可キーから選定し、プログラム側で許可キー検証・動物種整合を行います。商品名にキーワードがあるのにタグが無い場合だけ、確認推奨が出ます。誤検知を黙らせたいときだけ `exclude_tags` へ。

### image_shops.csv（Item Search の画像で優先するショップ）

楽天 Item Search が返した最大10件のうち、`r.r10s.jp` が無いときに先に選ぶショップです。ビルドは読みません。次回の `collect` で使います。

| 列 | 例 |
|---|---|
| `shop` | `higopet` |

値は楽天URLのショップIDです（`https://www.rakuten.co.jp/higopet/` の `higopet`）。上の行ほど優先です。行を足すだけで増やせます。ファイルが空、または無いときは、この優先なしで10件の中から画像を選びます。

### aliases.csv（検索専用の読み・別名）

タグとは完全に無関係に、「本文にこの文字があれば、検索窓ではこの読みでもヒットさせる」というだけの表です。ブランドバッジの表示や商品名は一切変更しません。

| 列 | 例 |
|---|---|
| `keyword` | `TripeDry` |
| `reading` | `トライプドライ` |

- `keyword`: `name` / `brand` / `desc` のいずれかに含まれているかを判定する文字列
- `reading`: 見つかった場合に検索対象へ追加する読み（スペース区切りで複数可）

例えば英語表記のブランド（`TripeDry`）はカタカナで検索されても見つかるように、漢字の成分名（`納豆菌`）はひらがな・カタカナ（`なっとうきん`/`ナットウキン`）で検索されても見つかるようにするための表です。`normalize()` はひらがな⇄カタカナの揺れは吸収しますが、漢字の読みまでは変換しないため、この表で個別に足す必要があります。

### keyword_chips.csv（カードのキーワードチップ）

カードの「キーワード」チップは、この表だけから出します。`aliases.csv` と `rules.csv` は検索用で、カードには出しません。フィルターボタンは増えません。検索の裏フィールドも足しません（名前・説明にその語があれば、今どおり検索できます）。

| 列 | 例 |
|---|---|
| `keyword` | `小型犬` |

`name` / `brand` / `desc` のいずれかに含まれていればチップになります。`超小型犬` と `小型犬` の両方に当たるときは、長い方だけ出します。行を足して `npm run build`。

### categories.csv（フィルターの枠）

| 列 | 意味 |
|---|---|
| `key` | `animal` など。`tags.csv` の所属と一致させる |
| `jp` / `en` | 見出し |
| `type` | `single` または `multi` |

`animal` / `age` は共通枠で、常に開いたまま。**それ以外**は種類枠で、同時に1つだけ開く。デフォルトはお悩み（`cond`）。どの種類枠のタグも無い商品はフードとしてお悩み側に出る。

新しい枠（ケア、お出かけなど）はここに行を足し、`tags.csv` にその所属のタグを足す。枠を出す本体は tags。categories は見出しと単一／複数。用品用の予約行 `type` は置かない。

### comments.csv（店員コメント）

検索結果上部の吹き出し本文です（PC・スマホ共通）。商品レビューではありません。ビルドは中身を検証せず、そのまま `data_master.js` の `comments` に載せます。セル内の改行は画面でも改行として出ます（ダブルクォートで囲む）。

| 列 | 意味 | 例 |
|---|---|---|
| `category` | `animal` / `cond` / `keyword` | `cond` |
| `key` | タグ ID、または検索語 | `tear` / `心臓` |
| `comment` | 本文 | （下の型を参照） |

**本文の型（cond / keyword 共通）**

1. 説明（何の話題か）
2. 🔍 ポイント（見るときの目安）
3. ⚠️ 注意点（治る保証はない・病院）
4. 当サイト（pet925）では〜（この一覧／案内の意味）。末尾に「下の一覧は人気順ではありません」

効能の断定は書かない。犬猫どちらでも読める言い方にする。

表示ロジックは `comment_logic.js` です。

- `animal` / `cond`: 選んでいるタグから最大2件（`pickStoreComments`）。cond が無ければ animal にフォールバック。検索欄がタグ名（涙やけ、穀物不使用、グレインフリーなど）を含むときも、その cond コメントを出す（ボタン未選択でも可）。
- `keyword`: 検索欄の文字に `key` が部分一致したら、上記に **追加で最大1件**（`pickKeywordComments`）。すでに cond へ紐づいた語（涙やけ・グレインフリーなど）は重ねない。
- 専用 keyword（避妊・アレルギーなど）は、`rules.csv` の別名があっても体重管理・皮膚ケアのタグ解説には吸い寄せない。グレインフリーだけは gf の別名としてタグ解説へ結ぶ。

### popular_searches.csv（検索画面のよく検索されているワード）

スマホの検索欄下の吹き出し用です。GA4 でよく検索されている語を確認し、**出してよい語だけ**このファイルに手で書きます。自動取得はありません。

| 列 | 意味 | 例 |
|---|---|---|
| `word` | 吹き出しに出す語 | `心臓` |

ビルドは検証せず、そのまま `data_master.js` の `popular_searches` に載せます。画面は起動のたびに最大3語をランダムに選び、「よく検索されているワードは〇〇、〇〇、〇〇です」と出します。行が無ければ吹き出し自体を出しません。

### 確認レポート（build_report.html）

`npm run build` を実行するたびに、プロジェクト直下に `build_report.html` ができます。必須欠け・矛盾・硬い一致はターミナルに最初の10件、JAN形式・似た商品名などのその他はターミナルに全件出ます。表の全件はレポートをブラウザで開いてください。`products.csv` や ODS は書き換えません。実行するたびに上書きされます（Git管理外）。

日常確認は次です。説明文の単語ではタグを提案しません（読み物・検索用の語が確認作業を汚さないようにするため）。各表の「カード相当」は、サイトの商品カードと同じ cond バッジと説明文です。サイトを開かなくても判断できます。JAN を ODS で検索して直してください。

| セクション | 内容 | 基準 |
|---|---|---|
| データ不備 | ビルドを止める原因（未登録タグ、列不足、JAN重複など） | エラー。1件でもあると公開できない |
| 必須タグ欠け | `dog`/`cat` または年齢タグが `tags` 列に無い | animal / age。カードの cond バッジとは別 |
| タグの矛盾 | 同時には付かないタグ（年齢が2つ以上など） | 付けるなら1つに揃える |
| 商品名からの硬い一致 | 商品名にタグ表示名または `rules.csv` の語があるのに、その cond タグが無い | 商品名だけを見る。説明文は見ない。提案タグごとに並ぶ。JAN・商品名・提案タグはODSへコピペできる |
| お悩みタグなし | cond が無い商品。当たっている `aliases.csv` の keyword と場所（名前／ブランド／説明）も出す。オレンジ行は aliases の語も無い | 説明文の手直し名簿。タグを自動では付けない。cond がある商品はタグ検索で既に当たるので出さない |

JANが13桁でない、似た商品名、`exclude_tags` の未登録は HTML に出さず、ターミナルの「その他の確認推奨」で全件見ます。

どの項目もタグを自動では付けません。付けるかどうかは必ず人（またはAI収集時のみ）が判断します。商品名ヒットの誤検知を今後出さないときだけ、任意列 `exclude_tags` にその `key` を書きます（主経路ではありません）。

---

## 5. 画像

**取得は収集スクリプトの仕事です。ビルドは取得しません。**

優先順位は §3 と同じです（楽天 v2 → 楽天 Item → Yahoo）。

ビルド（`csv_to_json.py`）がやるのは次だけです。

- `images/{13桁JAN}.jpg`（または jpeg / png / webp / gif）がプロジェクト直下の `images/` にあれば、それを `img` より優先する。

画像が `#` のままでもビルドは成功します。画面側が「No Image」の SVG を出します。

改定で楽天CDNの画像URLが死んでも、ビルドは形式（`http` で始まるか）しか見ないので気づきません。週1くらいで次を回すと切れを一覧できます。

```bash
npm run check:links
```

`img` と公式ページ（`a8`）をネットで確認します。CSV は書き換えません。`npm run build` にも入っていません。切れ（404、極小・1px画像）があると終了コード 1、ボット拒否やトップへのリダイレクトは「要確認」で止めません。画像だけ / 公式だけなら `--img-only` / `--a8-only` です。

実行後、プロジェクト直下に `check_links_report.html` ができます。ターミナルは全件表示ですが、JAN・商品名・URLを見比べながら確認したいときはこちらをブラウザで開いてください。実行するたびに上書きされます（Git管理外）。

直し方:

1. 正しい URL を `img` 列に貼る。
2. または `images/4902418002415.jpg` のように置く。
3. `npm run build`。

`collect:all` で全件取り直すと、手直しした説明文も戻ります。切れた JAN だけ直してください。廃盤かどうかは JAN からは分かりません。

画像用の旧ブックマークレット（楽天ページから画像URLを取るもの）は現行リポジトリにありません。画像の正攻法は JAN 収集か、`img` 列への URL の手貼りです。説明文取り直し用のブックマークレットは §2 の `desc:helper` を見てください。

楽天 API 経由の画像は直リンク（自サーバーへ複製しない）です。アフィリエイト提携は停止中ですが、画像の出典は楽天市場のカタログです。

---

## 6. 価格とショップリンク

- 価格列は画面に出していません。残しておいて構いませんが、半角数字のみ（カンマ禁止）。不明なら `0` または `#`。
- `amz` / `rak` / `yah` が `#` のとき、画面はその場で検索キーワードを組み立てて各モールへ飛ばします。JAN では検索しません。商品名の括弧内（例: `（おなかの健康を維持したい犬用）` と半角の `(...)`）は外します。残った商品名がブランド名で始まっていればブランドは重ねず、そうでなければ「ブランド名＋商品名」です。
- ボタン文言は「Amazonで検索」「楽天市場で検索」「Yahoo!ショッピングで検索」です。
- **アフィリエイト ID は空が正しい状態です。** `main.js` の `AFFILIATE_CONFIG` は空文字のままにしてください。公開前に「ID が入っているか」を確認する必要はありません。

---

## 7. `.env` の設定

`.env` は Git に上げません。プロジェクト直下に置き、次のキーを使います。値はここに書かないでください。

| キー | 使うとき |
|---|---|
| `RAKUTEN_APP_ID` | JAN 収集と商品名収集（必須） |
| `RAKUTEN_ACCESS_KEY` | JAN 収集と商品名収集（必須） |
| `YAHOO_CLIENT_ID` | 楽天が失敗したとき、または商品名収集でカタログ画像が空のときのフォールバック |
| `GEMINI_API_KEY` | Google検索連携つきの説明文・タグ生成、商品名起点の最小容量JAN探索、`auto_discover.py` のテーマ収集（`collect:all`、`collect:names`、`discover:auto`、`desc:helper`） |
| `GEMINI_MODEL` | （任意）使用する Gemini モデル名の上書き。未設定時のデフォルトは **`gemini-3.1-flash-lite`**（`auto_collect_all.py` / `desc_helper.py` 共通） |
| `GEMINI_MAX_CALLS_PER_RUN` | （任意）1プロセスあたりの Gemini API 呼び出し回数上限。未設定時のデフォルトは **10回/実行**（`auto_discover.py` / `auto_collect_all.py` / `collect_from_names.py` 共通の安全ガード） |
| `FORMSPREE_FORM_ID` | 利用規約モーダルの問い合わせフォーム。`https://formspree.io/f/` の後ろのID。宛先メールは Formspree 側に置く |

GitHub Actions（`.github/workflows/auto_discover_publish.yml`）を使う場合は、リポジトリの `Settings > Secrets and variables > Actions` に `GEMINI_API_KEY`、`RAKUTEN_APP_ID`、`RAKUTEN_ACCESS_KEY`、`YAHOO_CLIENT_ID` を登録しておきます。

問い合わせ文面そのものは `index.html` のモーダル内です。提携状況や免責を変えるときはそこを直接編集します。

### 問い合わせフォーム（Formspree）

免責モーダルの「画像・著作権」欄から、掲載停止の依頼を送れます。サイト上に運営者のメールアドレスは出ません。Formspree が本文を預かり、登録したアドレスへ転送します。

**有効にする手順**

1. [Formspree](https://formspree.io/) でアカウントを作り、New Form で受信したいメールアドレスを登録する（このアドレスはサイトに出ません）。
2. 発行された URL `https://formspree.io/f/xxxxxxxx` の `xxxxxxxx` を `.env` の `FORMSPREE_FORM_ID` に書く。
3. `npm run build` を実行する。初回送信時、Formspree から確認メールが届くので承認する。

**運用上の注意**

- 届き先を変えたいときは Formspree の管理画面だけ触る。サイト側のコードは不要。
- ID が空、または英数字以外だと、画面には「問い合わせフォームは準備中です。」と出て送信できない。
- 送れるのは返信先メールと本文の文字だけ。ファイル添付は無い（ウイルスファイルはフォーム経由では届かない）。
- 無料枠は月50件程度。それを超えた分は届かない。
- 本文に怪しい URL があっても、自分から開かなければ PC は感染しない。必要なら公式サイトから入り直す。
- ボット対策として、画面に見えない `_gotcha`（ハニーポット）がある。機械が埋めると送信しない。

AI に商品 CSV を手で作らせるときは、`docs/AI_INSTRUCTIONS.md` をプロンプトとして渡してください。日常の増やす作業は、JAN があるときはルートA、ブランドと商品名だけのときはルートA2です。

補助ツール:

- `npm run desc:helper` … 既存商品の説明文だけを作り直す。手順は §2「説明文だけを取り直す」（ブックマークレットあり）
- `npm run collect:names` … ブランドと商品名から収集し、確認ページで5列を直して CSV に戻す。手順は §2 ルートA2

---

## 8. 開発中の確認

```bash
npm start                                 # data/*.csv の変更を監視して自動ビルド
npm run build                             # 1回だけビルド（不備があると終了コード 1）
npm test                                  # JS（normalize と店員コメント）のユニットテスト
python3 -m unittest discover -s tests     # Python（Geminiガード・文字数リトライ・犬猫除外）のユニットテスト
```

ブラウザで見るとき:

- 反映されない → **Ctrl + F5**（IndexedDB とファイルキャッシュの両方を捨てる）
- 実行ボタンの表示:
  - 読み込み中: `データを読み込み中... 42%`
  - 準備OK: `全123件を表示`
  - 条件入力後: `45件を表示`
  - 失敗: `エラー: データの読み込みに失敗しました`
- `file://` で HTML を直接開くと Worker や計測が制限されることがあります。ローカル確認は簡易サーバー経由が安定です。

---

## 9. 公開（ブランチ・PR・マージの運用手順）

### なぜ直接 `main` を触らずブランチ＋PRを使うのか

このリポジトリでは **`main` ブランチの中身がそのまま本番（GitHub Pages・自動収集ワークフローの本番コード）** になります。

本番の `main` を直接編集して壊さないように、**コードや仕様書などの修正は必ず「作業用ブランチ（下書きレーン）」で行い、テストと差分確認を済ませてから Pull Request（PR）をマージして初めて本番（`main`）へ反映する** 運用をとります。

```
作業用ブランチ（下書きレーン）で修正・テスト
        ↓  git push & PR 作成
GitHub の PR 画面で変更内容・テスト結果を確認
        ↓  Merge pull request → Confirm merge
main ブランチ（本番）へ反映・GitHub Pages に公開
        ↓  Delete branch（任意・推奨）
使い終わった作業用ブランチを削除して整理
```

### 1) 変更前のビルドとテスト

```bash
npm run build
npm test
python3 -m unittest discover -s tests
```

データ不備があると `npm run build` の時点で止まります。通ったら **自分で** 載せるファイルを確認します。

### 2) 作業用ブランチで commit & push

```bash
git checkout -b 作業用ブランチ名     # 例: fix/update-docs
git status                          # 載せるファイルを確認（関係ない変更が混ざっていないか）
git add 載せるファイル
git commit -m "メッセージ"
git push -u origin 作業用ブランチ名
```

`git add .` で全部まとめて載せるのは避けてください。誤ったファイルも乗ります。`git push --force` も使わないでください。`npm run deploy` という別名は使いません（中身が `build` と同じだったため）。

### 3) GitHub 上での PR 確認・マージ手順（本番反映）

作業用ブランチを push（または AI エージェントが PR を作成）した時点では、まだ本番（`main`）には反映されていません。GitHub の PR ページを開き、次の手順で本番へ反映します。

1. PR ページの **Files changed** タブで変更内容に問題がないか確認する（必要ならテストやチェックが緑になっていることも確認）。
2. PR ページ下部の緑色の **`Merge pull request`** ボタンをクリックする。
3. 確認用の **`Confirm merge`** ボタンをクリックする。これで変更が `main`（本番）へ取り込まれ、GitHub Pages や自動収集ワークフローに反映されます。
4. マージ完了後に表示される **`Delete branch`** ボタンを押して、使い終わった作業用ブランチを削除して構いません（履歴は `main` 側にすべて残るため、削除しても変更内容は消えません。ブランチ一覧がすっきりします）。

> **補足**: 日常の `data/theme_list.txt` の追記や `data/products.csv` の軽い更新など、GitHub Actions（`.github/workflows/auto_discover_publish.yml`）を直接走らせたい場合は `main` への push で自動収集・ビルドが実行されます。スクリプト改修や設定・仕様書変更は必ず作業用ブランチ＋PR経由で安全に反映してください。

独自ドメインの手順は `README.md` の「カスタムドメインの導入手順」です。ドメインを変えたら `index.html` の canonical と `main.js` の `authorizedDomains` を更新します。お気に入り（localStorage）はドメインが変わると消えます。

### 公開前チェック

**データと機能**

- [ ] `npm run build` がエラーなく終わる
- [ ] （任意）`npm run check:links` で画像・公式URLの切れが無い。要確認は目視
- [ ] 実行ボタンが `全N件を表示` になり、件数が見積もりと合う（`データを読み込み中...` のままなら Worker 失敗）
- [ ] 犬 / 猫 / 涙やけなどフィルターが効く。cond は複数選択できる
- [ ] 「ニュートロ」「ねこ」「ネコ」など表記ゆれで検索できる
- [ ] 0件のとき `NO PRODUCTS FOUND` が出る
- [ ] お気に入りの追加・解除、件数、一括解除モーダル
- [ ] ショップボタンが新しいタブで開き、「○○で検索」になっている。アフィリエイト ID は空でよい
- [ ] URL が `#` の商品でも、商品名検索のページへ飛ぶ
- [ ] 画像。無い商品は No Image になる
- [ ] フッターの「プライバシーポリシー・免責事項」から問い合わせフォームが見える。ID 設定済みなら送信できる（未設定なら「準備中」）

**見た目**

- [ ] PC とスマホでカードが崩れない
- [ ] 結果画面の店員コメントが PC でも出る（タグ選択、または検索欄がタグ名のとき）。改行が潰れていない。専用 keyword（避妊など）はタグに吸い寄せられていない
- [ ] ヘッダー導入文が出ている

**健全性**

- [ ] F12 コンソールに赤いエラーが無い
- [ ] `product_data.json` の `total` が最新件数
- [ ] コンソールにコピー抑制の警告（STOP!）が出る

---

## 10. トラブルシューティング

| 症状・メッセージ | 見ること |
|---|---|
| `products.csv が見つかりません` | `data/products.csv` があるか。ファイル名末尾の空白、`products (1).csv` の混入 |
| `未登録タグ 'xxx'` | `tags.csv` に無い `key` を商品に書いている。追加するか tags 列を直す |
| `列が足りません` | 16列そろっているか。広告 HTML の貼りすぎで列が崩れていないか |
| `JANコード '…' が重複しています` | 同じ13桁が2行ある |
| `商品名 '…' が重複しています` | 同じブランド＋同じ名前で、JANも同じか片方がない。別名にするか行を削除 |
| `商品名 '…' は行 … と同じです`（警告） | 容量違いなどで名前が同じ。JANが違うのでビルドは通る |
| `JANコードが標準的な13桁ではありません`（警告） | ビルドは通るが画像キャッシュ名に使えない |
| `価格 amz_p は半角数字のみ` | カンマや「円」を消す |
| `切れがあります`（`npm run check:links`） | `img` なら URL の貼り直しか `images/{JAN}.jpg`。`a8` なら公式ページを目視。全件 `collect:all` すると説明文も戻る |
| `要確認`（`npm run check:links`） | 403 はボット拒否のことが多い。トップへ飛ばされた公式URLは改定・廃盤の手がかり（確定ではない） |
| 確認推奨・切れの全件を見たい | 必須欠け・矛盾・硬い一致と切れはレポート。JAN形式などはビルド時のターミナル全件。`build_report.html` / `check_links_report.html`（§4「確認レポート」） |
| ボタンが `データを読み込み中` のまま / `データの読み込みに失敗` | まず `npm run build`。コンソールの `Worker data load failed` は `product_data.json` が古い・無い |
| 直したのに画面が変わらない | Ctrl+F5。`npm start` が動いているか |
| 問い合わせが「準備中」のまま | `.env` の `FORMSPREE_FORM_ID` が空か、英数字以外。入れてから `npm run build` |
| 問い合わせを送っても届かない | Formspree の初回確認メールを承認したか。無料枠（月50件）を超えていないか |
| `127.0.0.1 で接続が拒否されました`（desc:helper） | `npm run desc:helper` が動いていない。先に起動する。ブックマークの URL は `http://127.0.0.1:8765` ではなく `javascript:...`（§2） |
| desc:helper で商品名が見つからない | CSV の `name` をそのまま貼る。部分一致ではない |
| CSV を上書きできない | LibreOffice を閉じる。`data/.~lock.products.csv#` を消す |
| 権限エラー（Linux） | `sudo chown $USER:$USER data/products.csv` |
| お気に入りが消えた | ドメインやブラウザを変えると localStorage は別物 |
| GA4 のリアルタイムにしか出ない | 標準レポートは 24〜48 時間遅れる |

CSV 保存時に「テキスト形式で保存しますか？」と出たら **はい** です。

---

## 11. GA4 の推奨設定

1. 「管理 > データ収集と修正 > データの保持」を **14ヶ月** にする（初期値は2ヶ月）。
2. 「管理 > データ表示 > カスタム定義」でパラメータ `item_label` を登録する。`search_no_results` などの具体的な単語が見えるようになります。

ローカル（`localhost` / `file://`）では Cookie を切っています。本番ドメインでの確認が正確です。

---

## 12. 開発環境のセットアップ

Node.js と Python 3 が必要です。

```bash
sudo apt install nodejs npm python3-requests
npm install
python3 --version
npm run build
npm test
```

Python ライブラリの入れ方の選択肢:

- 推奨（システム）: `sudo apt install python3-requests`
- 仮想環境: `python3 -m venv venv && source venv/bin/activate && pip install requests`

セットアップ後は §2 のルートAから使えます。

---

## 付録A. LibreOffice（ODS）からの CSV 書き出し

`data/pet925_master.ods` は商品表だけです。シート名は `products`。マクロは同じフォルダへ `products.csv` だけを書き出します。

`tags.csv`、`categories.csv`、`rules.csv`、`comments.csv`、`popular_searches.csv`、`aliases.csv`、`keyword_chips.csv`、`image_shops.csv` は ODS に入れていません。CSV を直接編集してください。マクロはこれらを上書きしません。

### マクロの用途

| マクロ | 用途 |
|--------|------|
| `ExportAllSheetsToCSV` | **常用**。`products` シートの商品名（A列）とタグ（C列）を確認したうえで、ODS と同じフォルダへ `products.csv` を書き出す。ツールバーに載せるのはこれ |
| `ExportCurrentSheetOnly` | 上と同じ処理を呼ぶ別名。古いボタンが残っていても `products.csv` だけが出る |
| `CheckMandatoryFields` | 商品名とタグの空欄チェック。上から呼ばれる補助関数で、単独ボタンにはしない |

`SyncBrandToMaster`（タグ列を編集すると `tags` シートへ行を足す旧マクロ）は使いません。シートの「内容が変更されたとき」に割り当てていたら外してください。

### マクロの登録

1. [ツール] > [マクロ] > [マクロを管理] > [LibreOffice Basic]
2. モジュールの中身を下のコードに差し替える（`ExportAllSheetsToCSV` / `ExportCurrentSheetOnly` / `CheckMandatoryFields`）
3. [ツール] > [カスタマイズ] > [ツールバー] から `ExportAllSheetsToCSV` をボタンにする
4. ODS は `data/` に保存する（書き出し先が同じフォルダになる）
5. `npm start` が CSV 変更を検知して再ビルドする

`products.csv` を Calc の `products` シートへ貼るとき:

1. A1 を選んで貼り付け
2. 区切りは **コンマのみ**、テキストの区切りは `"`
3. `.ods` で保存する

```basic
Sub ExportAllSheetsToCSV
    Dim oDoc As Object, oSheets As Object, oSheet As Object
    Dim sURL As String, sPath As String
    Dim args(2) As New com.sun.star.beans.PropertyValue
    Dim aParts() As String

    oDoc = ThisComponent

    If oDoc.isModified Then
        If MsgBox("ファイルに変更があります。保存してから実行しますか？", 4 + 32, "確認") = 6 Then oDoc.store()
    End If

    If (oDoc.URL = "") Then
        MsgBox "エラー: ファイルが保存されていません。" & Chr(13) & _
               "先に一度ファイルを保存してから実行してください。", 16, "実行失敗"
        Exit Sub
    End If

    aParts = Split(oDoc.URL, "/")
    aParts(UBound(aParts)) = ""
    sPath = Join(aParts, "/")

    oSheets = oDoc.Sheets
    If Not oSheets.hasByName("products") Then
        MsgBox "エラー: シート 'products' が見つかりません。", 16, "実行失敗"
        Exit Sub
    End If

    oSheet = oSheets.getByName("products")
    If Not CheckMandatoryFields(oSheet) Then
        MsgBox "products シートに不備があるため、書き出しを中断しました。", 48, "エラー"
        Exit Sub
    End If

    args(0).Name = "Overwrite"
    args(0).Value = True
    args(1).Name = "FilterName"
    args(1).Value = "Text - txt - csv (StarCalc)"
    args(2).Name = "FilterOptions"
    args(2).Value = "44,34,76,1,,0,false,true,true"

    oDoc.CurrentController.setActiveSheet(oSheet)
    sURL = sPath & "products.csv"
    oDoc.storeToURL(sURL, args)

    MsgBox "products.csv を書き出しました。", 64, "完了"
End Sub

Sub ExportCurrentSheetOnly
    ExportAllSheetsToCSV
End Sub

Function CheckMandatoryFields(oSheet As Object) As Boolean
    Dim i As Long, col As Integer
    Dim mandatoryCols As Variant

    ' A列=商品名, C列=タグ。ビルドが止めるのは商品名の空欄。タグ空欄はここで止める。
    mandatoryCols = Array(0, 2)

    i = 1
    Do
        If oSheet.getCellByPosition(0, i).String = "" Then Exit Do

        For Each col In mandatoryCols
            If oSheet.getCellByPosition(col, i).String = "" Then
                MsgBox "[products] シートの " & (i + 1) & " 行目、" & _
                       Chr(65 + col) & " 列目が空欄です。入力してください。", 16, "入力エラー"
                CheckMandatoryFields = False
                Exit Function
            End If
        Next col
        i = i + 1
        If i > 10000 Then Exit Do
    Loop
    CheckMandatoryFields = True
End Function
```
