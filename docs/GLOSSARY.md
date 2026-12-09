# pet925 語録集

このファイルは、開発中によく出る言葉の辞書です。

- **前半**: このサイト固有の言葉（ファイル名、データの列、コマンド）
- **後半**: プログラミング一般の言葉（言語、関数、型、エラーなど）

手順の詳細は `docs/MANUAL.md`、いまの仕様要約と「なぜ」は `docs/PROJECT_SUMMARY.md`、番号付き開発日記の全文は `docs/DEVELOPMENT_LOG.md` を見てください。

---

# 前半：このプロジェクトの言葉

このサイトは、ペットフードを条件で探せる静的サイトです。人間が CSV を編集し、Python が検品して JSON にし、ブラウザが Web Worker で検索します。

## 毎日出てくる言葉

| 用語 | このプロジェクトでの意味 |
|---|---|
| **ビルド** | `npm run build`（中身は `python3 csv_to_json.py`）。CSV を検品して、サイトが読む JSON / `data_master.js` を作る作業。 |
| **デプロイ** | サイトを GitHub Pages に出すこと。専用コマンドは無い。出す前に `npm run build`。通ったら `git status` で確認し、自分で commit / push。 |
| **バリデーション** | ビルド時の検品。未登録タグ、列不足、同じJANの重複などがあると公開を止める。同じ商品名でもJANが違えば警告だけで通す。 |
| **キャッシュ** | ブラウザが古いファイルを覚えてしまうこと。直したのに画面が変わらないときは **Ctrl + F5**。 |
| **キャッシュバスティング** | `style.css?v=日付` のように URL にバージョンを付けて、古いキャッシュを使わせない仕組み。`siteVersion` がそれ。 |
| **マスターデータ** | 人間が編集する原本。商品は `pet925_master.ods`（`products` シートだけ）から出した `products.csv`。タグやコメントなどそれ以外は `data/*.csv` を直接編集する。 |
| **配信データ** | サイトが実際に読むファイル。`product_data.json`、`product_data_0.json`、`data_master.js`。手で直さない（ビルドが上書きする）。**Git には含める。** GitHub Pages がリポジトリをそのまま配信するため。 |
| **生成物** | プログラムが作るファイル。手編集しない。このサイトでは配信データがそれ。一般論では Git に入れないことも多いが、**今の公開方法では入れる。** |
| **パイプライン** | 「集める → 検品する → JSONにする → 公開する」という流れ全体。 |

よく使うコマンド:

```bash
npm start              # CSVの変更を監視して自動ビルド
npm run build          # 1回だけビルド（公開前の検品もこれ）
npm test               # テスト実行
npm run collect:all    # JANコードから商品データを自動収集してビルドまで
npm run collect:names  # ブランドと商品名から収集し、確認ページで直して CSV に戻す
npm run collect:img    # 既存商品の画像URLだけ取り直す（名前・説明は触らない）
npm run discover:auto  # テーマ一覧から未登録商品の最小容量JANを自動発見して data/jan_list.csv を作る
npm run desc:helper    # 既存商品の説明文だけを作り直す（ブラウザで商品名を貼る）
npm run check:links    # 画像URLと公式ページURLのリンク切れ確認（CSVは書き換えない）
```

## ファイルと役割

| ファイル | 一言でいうと |
|---|---|
| `index.html` | サイトの骨格。検索画面・結果画面・モーダルの HTML。 |
| `style.css` | 見た目。 |
| `main.js` | 画面の頭脳。ボタン、お気に入り、描画、GA4。 |
| `search_worker.js` | 裏方の検索エンジン。件数多くても画面を固まらせない。 |
| `common.js` | `main.js` と Worker の両方から読む共通処理。検索の `normalize()` と、種類枠の判定（`isKindCategory` / `itemMatchesKind` / 枠の並び順）。 |
| `comment_logic.js` | 店員コメントと、検索画面の「よく検索されているワード」をどれにするか決めるロジック。検索欄の語から cond タグ解説へ結ぶ処理も含む。 |
| `data_master.js` | タグ、カテゴリ、`tagKeywords`、`searchAliases`、キーワードチップ、店員コメント、よく検索されているワード、問い合わせ用の `FORMSPREE_FORM_ID`。**ビルドが生成する。手編集しない。** |
| `csv_to_json.py` | ビルド本体。CSV → JSON、検品。画像は取らない。 |
| `auto_collect_all.py` | JANから画像と商品名を取り、最大5件バッチの Gemini（Google検索連携＋通常モードフォールバック）で 55〜65字目安（最終48〜72字ガード・範囲外はリトライ後に切り詰め可・禁止語チェック付き）の説明文・タグ・公式URL候補を付ける。Actions では `products_auto.csv` へ下書き保存。公式URLは urllib で到達確認。`GEMINI_MAX_CALLS_PER_RUN`（デフォルト10回/実行）の上限ガード付き。 |
| `collect_from_names.py` | ブランドと商品名から収集する。楽天検索は1商品1回。終わると確認ページが開く。 |
| `auto_discover.py` | `data/theme_list.txt` からテーマを読み、Gemini で未登録候補を探索し、楽天優先のJAN特定（件数省略時デフォルト5件・犬・猫誤マッチ防止・ケア目的語一致ガード付き、決まらない場合のみ Gemini 補完）で最小容量JANを `data/jan_list.csv` へ出す。 |
| `.github/workflows/auto_discover_publish.yml` | GitHub Actions の自動運用定義。テーマ更新で探索→`products_auto.csv` 下書き収集＋Summaryレポート（新規JAN 0件時は `theme_list.txt` を保持・公開はしない）。`products_auto.csv` / `products.csv` 更新で `ok` 統合→公開ビルド（Sheets設定時は同期も）。 |
| `.github/workflows/approve_report_batch.yml` | Summary のレポート分だけをワンタップ公開する手動ワークフロー。他の下書きは残す。 |
| `.github/workflows/sync_google_sheet.yml` | Google スプレッドシートとの手動同期（取り込み／押し出し）。 |
| `check_links.py` | `img` と `a8` の URL が生きているか確認する。ビルドには使わない。CSV は書き換えない。 |
| `build_report.html` | `npm run build` のたびに上書きされる確認用レポート。データ不備・必須タグ欠け・タグの矛盾・商品名からの硬い一致・お悩みタグなし（aliases.csv の当たり付き）を色分けして表示。JAN形式などはターミナル。説明文の単語ではタグを提案しない。`products.csv`/ODS は書き換えない。Git管理外（`.gitignore`）。ブラウザで開く。 |
| `check_links_report.html` | `npm run check:links` のたびに上書きされる確認用レポート。切れ・要確認をJAN/商品名付きの表で表示。Git管理外（`.gitignore`）。ブラウザで開く。 |
| `desc_helper.py` | 既存商品の説明文だけを Gemini で作り直すローカルサーバー。CSV は書かない。タグは変更しない。 |
| `desc_helper.html` | その画面。説明専用フォーム。現在のタグも表示するが変更はしない。ブックマークレットのドラッグ用リンクもある。 |
| `docs/AI_INSTRUCTIONS.md` | Gemini 用の品質ルール。16列 CSV 用と、§9 の説明専用ルールがある。 |
| `pet_utils.py` | Python 側の共通道具（正規化、`.env` 読み込み）。`common.js` の Python 版。`check_links.py` からも読む。 |
| `jan_list.csv` | 「今回集めたい JAN」の入力リスト。実行後は空にならない。既存 JAN の再実行は名前・画像・説明などを上書きする。 |
| `data/jan_list.csv` | テーマ収集（`auto_discover.py`）の出力先。`auto_collect_all.py` の入力にそのまま渡す。 |
| `name_list.csv` | 商品名収集の入力。見出しは `brand,name`。容量は書かない。実行後は空にならない。 |
| `data/theme_list.txt` | テーマ収集の入力。1行に1テーマ（例: `猫 腎臓ケア フード 5件`、件数省略時はデフォルト5件）。 |
| `data/products_auto.csv` | テーマ自動収集で入った新着商品の確認待ち専用CSV。`draft` の間は非公開。確認・編集して `ok` に変えると自動で `data/products.csv` へ統合・公開され、このファイルから移動する。 |
| `promote_approved_products.py` | `data/products_auto.csv` の `ok` 行を `data/products.csv` へ統合するスクリプト。 |
| `approve_collect_batch.py` | 収集レポートに出たJANだけを `draft`→`ok` にして統合公開するスクリプト。他の下書きは残す。 |
| `data/last_collect_batch.json` | 直近のテーマ収集レポート対象JAN一覧。`approve_report_batch` のワンタップ公開が読む。 |
| `generate_collect_summary.py` | GitHub Actions の Summary 画面に、収集結果の詳細一覧と編集リンクを自動出力するスクリプト。 |
| `sync_google_sheet.py` / `scripts/google_apps_script.gs` | Google スプレッドシートとの双方向同期用。設定手順は `docs/GOOGLE_SHEETS_SETUP.md`。 |
| `name_collect_review.txt` | 商品名収集の要確認メモ。見送りや同じ JAN・同じ商品名の理由。実行のたびに上書き。Git管理外。直す場所は確認ページ。 |
| `collect_review.txt` | JAN収集の要確認メモ。公式ページを特定できない、年齢や犬猫の表示が食い違う、Geminiが失敗した、など。実行のたびに上書き。Git管理外。直す場所はテーマ収集なら `products_auto.csv`、手収集なら `products.csv`。 |
| `data/comments.csv` | 検索結果上部の店員コメント（PC/スマホ共通）。`animal` / `cond` / `keyword`。セル内改行はダブルクォートで囲むと画面でも改行。本文の型は「説明 → ポイント → 注意点 → 当サイトは」。 |
| `data/aliases.csv` | 検索専用の読み（`keyword,reading`）。バッジやフィルターには出ない。 |
| `data/image_shops.csv` | Item Search の画像で、`r.r10s.jp` の次に選ぶ楽天ショップID。上の行ほど優先。収集時だけ読む。ビルドは読まない。 |
| `data/popular_searches.csv` | 検索欄下の「よく検索されているワード」吹き出し用の語。GA4 を見て出してよい語だけ手で書く。`word` 列のみ。 |
| `.env` | APIキーなど秘密情報。Git に上げない。 |
| `package.json` | プロジェクトの身分証明書。`npm run ○○` の定義もここ。Git に含める。 |
| `package-lock.json` | 入れたライブラリの版を固定する名簿。手編集しない。Git に含める。 |
| `product_data.json` | 商品データの目次（件数・チャンク数・版）。Worker が最初に読む。ビルドが生成する。 |
| `product_data_*.json` | 商品データの分割ファイル。ビルドが生成する。`.gitignore` に入れない。 |
| `jsconfig.json` | エディタが JS の型を検査するための設定。サイト本体には含まれない。 |
| `node_modules/` | `npm install` で入る他人のライブラリ（Jest など）。何千ファイルあっても自分のコードではない。Git に入れない。中を見なくてよい。 |

データの流れ:

```
pet925_master.ods（products だけ） → products.csv
その他の data/*.csv は直接編集
        ↓  npm run build
product_data.json + data_master.js
        ↓  ブラウザが読む
検索画面（index.html + main.js + search_worker.js）
```

## データの言葉

| 用語 | 意味 |
|---|---|
| **CSV** | 表計算ソフトで開けるテキスト。1行が1商品。編集用。 |
| **JSON** | プログラムが読みやすい形。配信用。 |
| **ODS** | LibreOffice の表。`pet925_master.ods` は商品表（`products` シート）だけの原本。タグやコメントなどのマスターは入っていない。 |
| **16列** | 商品1行の必須列。`name, brand, tags, desc, size, jan, img, amz, rak, yah, a8, label, promo, amz_p, rak_p, yah_p` |
| **`#`** | 「空・不明」の印。URL が無いときなどに入れる。`brand` は空欄を使う（`#` でもバッジは出ない）。 |
| **JANコード** | バーコードの数字。商品の一意な ID。お気に入りのキーにも使う。 |
| **チャンク** | 巨大 JSON を `product_data_0.json` のように分割した塊。1ファイル最大 5000件。 |
| **名寄せ** | 同じメーカーのシリーズを、バッジではメーカー名に揃えること。表示も検索も `products.csv` の `brand` 列そのもの。 |
| **rules.csv のキーワード** | 「グレインフリー」と書いたら `gf`、などの語表。収集のタグ付けには使わない。使い道は、付いているタグの検索用の読みと、ビルドが商品名だけに当てる付け忘れ確認。説明文は見ない。タグは自動では付けない。正は `products.csv` の `tags` 列 |
| **aliases.csv（検索エイリアス）** | タグとは無関係な、検索専用の読み・別名表。`name`/`brand`/`desc` に `keyword` があれば `reading` を検索対象へ足すだけで、バッジ・商品名・フィルターには一切出てこない。英語表記のブランド（`TripeDry`→`トライプドライ`）や漢字語（`納豆菌`→`なっとうきん`）をかな・カタカナでも検索できるようにするための表。ビルドレポートの「お悩みタグなし」は、この keyword が名前・ブランド・説明のどこにあるかも出す。 |
| **keyword_chips.csv** | カードの「キーワード」チップの唯一の語表（`小型犬` など）。名前・ブランド・説明にあればチップになる。`aliases.csv` と `rules.csv` はカードに出さない。フィルターは増えない。 |
| **image_shops.csv** | Item Search が返した最大10件のうち、`r.r10s.jp` が無いときに先に選ぶショップIDの表。`shop` 列。上の行ほど優先。収集（`collect`）だけが読む。ビルドは読まない。空、またはファイルが無いときは、この優先なしで10件の中から選ぶ。 |
| **search_alias** | `aliases.csv` の判定結果として、ビルド時に商品ごとに作られる検索専用の裏フィールド。画面には出ない。 |
| **`label`** | 画像左上の金色バッジ。`#` なら出さない。例: `小分けパック`。検索・絞り込みには使わない。 |
| **`promo`** | 説明文とタグのあいだのオレンジ文言。`#` なら出さない。例: `公式サンプル有り`。検索・絞り込みには使わない。 |
| **exclude_tags** | 任意列。ビルドの「商品名からの硬い一致」提案だけを、その商品について黙らせる。説明文では提案しないので日常の主経路ではない。 |
| **追加マスター** | `data/` の CSV のうち、products / categories / tags / rules / aliases 以外。ビルドが検証せず `data_master.js` の同名変数にする。`comments.csv` と `popular_searches.csv` と `keyword_chips.csv` がそれ。 |
| **フォールバック** | 本命が失敗したときの予備。画像は 楽天v2 → 楽天Item → Yahoo の順。楽天Itemの10件は `r.r10s.jp`、次に `image_shops.csv` の上から順。 |
| **説明の取り直し** | `collect:all` の `desc` がいまいちなとき、`npm run desc:helper` で説明だけ作り、CSV に手で貼る作業。タグは変更しない。再収集は名前や画像も上書きするので使わない。 |

タグのグループ（`tags.csv`）:

- **animal** … 犬 / 猫（1つだけ選べる）。共通枠。常に開いたまま
- **age** … 子犬、成犬、シニアなど（1つだけ）。共通枠。常に開いたまま
- **cond** … 涙やけ、腎臓ケア、尿路ケア、穀物不使用など（複数選べる）。種類枠。デフォルトで開く（フード）
- **種類枠** … `animal` / `age` 以外。同時に1つだけ開く。あとから `care` / `out` を categories と tags に足せる。どの種類枠のタグも無い商品はフード

コード上の総称は `kind`（画面には出さない）。開閉と「タグ無しはフード」の判定は `common.js`。デフォルト以外の種類枠は URL の `kind` に載る。

CSV の列の意味:

- `name` 商品名 / `brand` ブランド / `tags` 絞り込み用英単語 / `desc` 説明文
- `img` 画像URL / `amz` `rak` `yah` 各モールへのリンク
- `label` 画像左上バッジ / `promo` 説明文下のオレンジ文言（どちらも `#` なら非表示。絞り込みは未接続）
- `amz_p` `rak_p` `yah_p` 価格（今は画面に出していないがデータとして残している）

## 画面・フロントエンド

| 用語 | このサイトでの意味 |
|---|---|
| **静的サイト** | サーバー側にデータベースがない。ファイルを置くだけ。公開先は **GitHub Pages**。 |
| **Vanilla JS** | React などを使わず、素の JavaScript。`main.js` がそれ。 |
| **DOM** | HTML の部品ひとつひとつ。`render()` が商品カードを DOM として作る。 |
| **View** | 画面の種類。`#view-search`（条件）と `#view-results`（一覧）。 |
| **ステート** | 今の状態。結果画面では `body` に `state-results` が付く。 |
| **フィルター** | 犬・シニア・涙やけなどの絞り込み。状態は `activeFilters`。 |
| **チップ** | 結果画面上部に出る「今選んでいる条件」の小さなラベル。 |
| **バッジ** | 商品画像左上の金色ラベル。CSV の `label`。`.featured-badge`。 |
| **プロモ文言** | カードの説明文の下に出るオレンジの一文。CSV の `promo`。`.promo-text`。cond タグ（カード下の小さなタグ）とは別。 |
| **モーダル** | 画面の上に被さる確認窓。お気に入り解除・画像拡大・利用規約（中に問い合わせフォーム）。 |
| **問い合わせフォーム** | 利用規約モーダル内の入力欄。掲載停止依頼などを Formspree 経由で送る。運営者のメールアドレスは画面に出ない。 |
| **デバウンス** | 入力のたびに検索せず、打ち終わって約 0.8秒待ってから動く。 |
| **ページネーション / Incremental Loading** | 最初は 20件だけ出し、「さらに表示」で足す。全部一気に描画しない。 |
| **CLS** | 操作した瞬間にボタンがガタつく現象。幅を固定して防いでいる。 |
| **lazy loading** | 画面外の画像は後から読む。`loading="lazy"`。 |
| **プレースホルダー** | 画像が無いときの「No Image」。外部サイトに頼らず SVG で出している。 |
| **SPAっぽい動き** | ページ全体を再読み込みせず、検索 ↔ 結果を切り替える。URL には `?q=` に加え、選んだフィルターと、デフォルト以外の種類枠（`kind`）も載る。 |
| **検索案内吹き出し** | サイト説明の直後・検索窓の前。使い方の固定文（キーワード／タグで最適な1番を探す）。PC でも出す。`index.html` の `.search-guide-teaser`。結果画面では検索 View ごと消える。 |
| **結果画面の店員吹き出し** | 検索結果上部。`comments.csv` の接客文。PC/スマホ共通。セル内改行は画面でも改行（`pre-line`）。本文は `escapeHtml` してから出す。型は「説明→ポイント→注意→当サイトは」。`.result-comment-area`。 |
| **検索ヒント吹き出し** | スマホの検索欄下。店員アイコン＋吹き出しで「よく検索されているワードは〇〇、〇〇、〇〇です」。PC では出さない。語が無ければ隠す。`.search-hint-teaser`。 |

## 検索の仕組み

| 用語 | 意味 |
|---|---|
| **Web Worker** | 別スレッドで重い計算をする仕組み。検索は `search_worker.js`、画面は `main.js`。 |
| **メインスレッド** | 画面描画担当。ここが忙しいとフリーズする。だから検索を Worker に逃がしている。 |
| **正規化 (`normalize`)** | 「ネコ」と「ねこ」、「ＮＵＴＲＯ」と「nutro」を同じとみなす前処理。`common.js`。 |
| **インデックス** | 検索用に事前につくった文字列。`_searchFullText`（全文）、`_weightedFields`（場所別）。 |
| **重み付けスコア** | ヒットした場所で点数を変える。商品名 100点、完全一致 +500、ブランド 50、タグ 20、説明文 5、検索別名（`search_alias`）5。高い順に並ぶ。 |
| **AND検索** | 入力した単語がすべて含まれる商品だけ残す。 |
| **IndexedDB** | ブラウザ内の大きめ倉庫。商品データを保存し、2回目以降は通信を減らす。 |
| **localStorage** | 小さめ倉庫。お気に入り（`pet925_favs`）を保存。ドメインが変わると消える。 |

店員コメントと検索ヒント:

- 検索案内吹き出し … 検索画面上部の固定文。JS なし（`index.html`）。PC でも出す
- 結果画面の店員吹き出し … `comments.csv`。PC/スマホ共通。改行あり。型は「説明 → 🔍ポイント → ⚠️注意点 → 当サイト（pet925）では〜」
- `pickStoreComments()` … 選んだ cond / animal タグ、または検索欄がタグ名（涙やけ、グレインフリーなど）を含むときの解説（結果画面・最大2件）
- `findCondKeysFromSearch()` … 検索欄の文字から結ぶ cond タグ ID を返す。表示名と `tagKeywords` を見る。専用 keyword（避妊など）はタグに吸い寄せない。グレインフリーは gf の別名として結ぶ
- `pickKeywordComments()` … 検索欄の言葉（「心臓」「納豆菌」「避妊」など）に応じた追加の一言（最大1件）。すでにタグ解説へ結んだ語は重ねない
- `pickPopularSearchWords()` … `popular_searches.csv` から最大3語をランダムに選ぶ（検索画面・下の吹き出し。スマホのみ）
- `formatPopularSearchHint()` … 「よく検索されているワードは〇〇、〇〇、〇〇です」の文を作る

## Git・公開・秘密情報

| 用語 | 意味 |
|---|---|
| **Git** | 変更履歴。いつ何を直したか残す。 |
| **リポジトリ** | このプロジェクト一式。今は GitHub の `kyuni-f/pet925`。 |
| **commit** | 「この時点のスナップショット」を記録すること。 |
| **push** | 手元の commit を GitHub に送る。作業用ブランチへ push した段階ではまだ本番（`main`）には反映されない。 |
| **作業用ブランチ（下書きレーン）** | 本番（`main`）を直接壊さないために作る作業用の枝。ここで修正・テストを行い、問題なければ PR を作って本番へ取り込む。 |
| **PR（Pull Request）** | 作業用ブランチの変更を本番（`main`）へ取り込むための確認依頼画面。差分やテスト結果を確認してからマージする。 |
| **マージ（Merge）** | GitHub の PR 画面で `Merge pull request` → `Confirm merge` を押し、作業用ブランチの変更を `main`（本番）へ正式に反映すること。 |
| **ブランチ削除（Delete branch）** | マージ完了後に使い終わった作業用ブランチを消して整理すること。変更履歴は `main` 側に残るため削除して問題ない。 |
| **GitHub Pages** | GitHub 上の `main` ブランチのファイルをウェブサイトとして出すサービス。**リポジトリ上の生成済み JSON / `data_master.js` をそのまま配信する**ため、生成 JSON も Git に含める。 |
| **GitHub Actions / CI** | push や手動実行をきっかけに GitHub 側で自動処理する仕組み。このリポジトリでは `.github/workflows/auto_discover_publish.yml` が `data/theme_list.txt` / `data/products.csv` 更新時の自動収集・ビルド・自動コミットを行う。 |
| **`.gitignore`** | Git に入れないファイルのリスト。今は `.env` と `node_modules` など。`*.json` や `product_data.json` は入れない（公開に必要。`package.json` まで消える）。 |
| **APIキー** | 楽天・Gemini などを使うためのパスワード相当。`.env` に置く。サイトの JS には出さない。`desc_helper` も HTML からは呼ばず、ローカル Python だけが読む。 |
| **ブックマークレット** | ブックマークバーに置く短い JavaScript。旧来の「楽天ページから CSV 1行／画像取得」用はリポジトリに無い。現行は `desc_helper` 用。**先に `npm run desc:helper` を起動**し、公式ページ上で押す。サーバーが止まっていると「接続が拒否されました」になる。手順は `docs/MANUAL.md` §2。 |
| **Formspree** | 静的サイトから問い合わせを受け、指定メールへ転送する外部サービス。宛先アドレスはサイトに出ない。無料枠は月50件程度。 |
| **`FORMSPREE_FORM_ID`** | Formspree の公開フォームID。`.env` に書き、ビルドで `data_master.js` に出る。メールアドレスそのものではない。 |
| **`mailto:`** | クリックするとメールソフトが開くリンク。宛先がブラウザに渡るので、隠したまま送る用途には使えない。このサイトでは廃止。 |
| **ハニーポット** | 人間には見えない入力欄。ボットが埋めたら送信を捨てる。このサイトでは `_gotcha`。 |
| **`_gotcha`** | Formspree 向けハニーポット欄の名前。画面外に置いてあり、人が普通に送ると空のまま。 |

## SEO・計測・収益まわり

| 用語 | 意味 |
|---|---|
| **SEO** | 検索エンジン向けの最適化。タイトル、description、canonical など。 |
| **canonical** | 「本物のURLはこちら」と検索エンジンに伝えるタグ。コピーサイト対策。 |
| **OGP** | SNS でシェアしたときのタイトル・画像。`index.html` の `og:image` など。 |
| **`og-image.jpg`** | シェア用のサイトの顔写真。商品カードの画像とは別。リポジトリ直下（1200×630）。`index.html` の `og:image` / `twitter:image` が指す。訪問者がサイトを開いてもこのファイルは読み込まれない。 |
| **JSON-LD** | 検索結果にサイト情報を出すための構造化データ。 |
| **GA4 / gtag** | Google アナリティクス。何が検索されたか、0件ヒットは何か、を見る。ブラウザからは送るだけで、人気語を画面に直接は出せない。吹き出し用の語は GA4 を見て `popular_searches.csv` に手で写す。 |
| **GA4 Data API** | GA4 の集計をプログラムで取る公式 API。認証が要る。このサイトでは使っていない（変な語がファイルに入るのを避けるため）。 |
| **Cookie** | 計測用の小さな記録。ローカルでは `cookie_domain: none` にして警告を抑えている。 |
| **アフィリエイト** | ショップへ送客して報酬を得る仕組み。**現在は全提携停止中。** ID は空。 |
| **もしもアフィリエイト** | 複数モールをまとめるゲートウェイ。コード上は `getMoshimoUrl()` が残っている。 |
| **PR表記** | 広告であることの明示。ヘッダーの `(PR)` と利用規約モーダル。 |

## 品質・開発の作法

| 用語 | 意味 |
|---|---|
| **DRY** | Don't Repeat Yourself。同じ処理を2箇所に書かない。`common.js` / `pet_utils.py` が典型。 |
| **リファクタリング** | 動きは変えず、読みやすく直すこと。 |
| **ユニットテスト** | 小さな関数単体のテスト。JS 側は `tests/` で `npm test`（Jest：`common.js` と `comment_logic.js`・42件）、Python 側は `tests/test_gemini_and_discover.py` で `python3 -m unittest discover -s tests`（Gemini 安全ガード・文字数リトライ／切り詰め・犬猫誤マッチ防止・公式URL確認・下書き承認・Sheets同期など・42件）。全ファイルには書かない。 |
| **テストスイート** | テストファイル1つ分。`npm test` の `Test Suites: 2` はファイルが2つ、という意味。 |
| **テストケース** | 個々の確認項目。JS は今42件（`normalize` 7、種類枠 5、店員コメント・よく検索されているワード 30）。Python も42件。スイート数よりこちらが「何を守っているか」。 |
| **モック** | 本物の代わりに用意する偽物（画面、API、Worker）。増やすとテスト自体が壊れやすいので、このサイトでは DOM や外部 API までモックしない。 |
| **JSDoc** | 関数の上に書くコメント。`@param` は引数、`@returns` は戻り値、`@type` は変数の型。プログラムは無視し、エディタだけが読む。 |
| **`@ts-check`** | ファイル先頭に書くと、そのファイルだけ型を検査する。今は `common.js` と `comment_logic.js`。`jsconfig.json` の `checkJs` は `false`（全体オフ、個別にオン）。 |
| **`@ts-ignore`** | 次の1行の型警告を無視する。実行は変わらない。ブラウザでは見えるが型上は見えない名前（`normalize`）に使う。 |
| **問題パネル** | Cursor 下部の「問題」タブ。型の警告が並ぶ。**ブラウザの赤いエラーではない**ので、件数があってもサイトは動くことがある。 |
| **ガードレール** | 壊れたデータを公開しない仕組み。バリデーション失敗で `sys.exit(1)`。 |
| **難読化** | 中身を読みにくくすること。#66 の文字コード配列がそれ。ボット避けにはなるが、人の目や `mailto:` では隠せない。 |
| **ReferenceError** | 「その関数/変数はまだ存在しない」エラー。読み込み順が原因になりやすい。 |
| **DX** | 開発者自身の作業しやすさ。自動ビルド、テスト、型チェックなど。 |

## 「詰まったとき」の地図

| やりたいこと | 見る場所 |
|---|---|
| タグやフィルターの名前を変えたい | `data/tags.csv` → ビルド → `data_master.js` が更新される |
| 検索の当たり方を変えたい | `search_worker.js` のスコア、`common.js` の `normalize`。種類枠の当たり方は `common.js` の `itemMatchesKind` |
| 画面の動きを変えたい | `main.js` |
| 見た目を変えたい | `style.css` / `index.html` |
| 商品を増やしたい | JAN があるときは `jan_list.csv` → `npm run collect:all`。ブランドと商品名だけのときは `name_list.csv` → `npm run collect:names`。手入力は ODS |
| 説明文だけ作り直したい | `npm run desc:helper` → `desc` 列に貼る（`tags` は触らない） → ビルド |
| 画像URLだけ取り直したい | `jan_list.csv` → `npm run collect:img`（名前・説明は触らない） |
| Item Search で優先するショップを足したい | `data/image_shops.csv` にショップIDの行を足す（上ほど優先） → 次回の `collect`。ビルド不要 |
| ビルドの確認推奨・エラーを全件見たい | `npm run build` 後に `build_report.html` をブラウザで開く。JAN形式などはターミナル全件。必須欠け等はターミナル先頭10件 |
| リンク切れ・要確認を全件見たい | `npm run check:links` 後に `check_links_report.html` をブラウザで開く |
| 公開したい | `npm run build`・テスト確認 → 作業用ブランチへ commit / push → PR 作成・マージ（`Merge pull request` → `Confirm merge`）。手順は `docs/MANUAL.md` §9 |
| SNS シェア用の画像を変えたい | リポジトリ直下の `og-image.jpg` を差し替えて commit / push |
| 問い合わせを有効にしたい / 届き先を変えたい | `.env` の `FORMSPREE_FORM_ID` と Formspree 管理画面。手順は `docs/MANUAL.md` §7 |
| エディタの「問題」がたくさん出る | 実行エラーとは限らない。`jsconfig.json` と、ファイル先頭の `// @ts-check`。用語は後半の「型チェック」 |
| JSON を `.gitignore` した方がよいか迷う | 今はしない。Pages がリポジトリをそのまま出す。`product_data.json` が無いと検索が読めない |
| 検索画面の使い方案内（サイト説明の下の吹き出し）を変えたい | `index.html` の `.search-guide-bubble`。ビルド不要 |
| 店員コメントを変えたい | `data/comments.csv` → ビルド。結果画面は PC でも出る。改行はダブルクォートで囲む。型は「説明→ポイント→注意→当サイトは」。検索語でもタグ名なら cond 解説が出る |
| 検索画面の「よく検索されているワード」を変えたい | `data/popular_searches.csv` → ビルド。スマホのみ。GA4 は見るだけ。自動出力はしない |
| カードのバッジやサンプル文言を変えたい | `data/products.csv` の `label` / `promo` → ビルド。絞り込みボタンにはまだ出ない |
| 運用の手順 | `docs/MANUAL.md` |
| 「なぜこう作ったか」／いまの仕様の要約 | `docs/PROJECT_SUMMARY.md`（先頭の「現行仕様と運用フロー」）。番号日記の全文は `docs/DEVELOPMENT_LOG.md` |

---

# 後半：プログラミングそのものの言葉

前半が「このサイトの部品名」なら、後半は「どのプログラムでも出てくる文法・道具の名前」です。できるだけ pet925 の実例で説明します。

## コンピュータと開発の基本

| 用語 | 意味 | このプロジェクトでの例 |
|---|---|---|
| **ソースコード** | 人間が書いたプログラムの本文。 | `main.js` や `csv_to_json.py` |
| **実行する** | 書いた命令をコンピュータにやらせること。 | ブラウザが JS を動かす / ターミナルで `python3` を動かす |
| **フロントエンド** | ユーザーのブラウザ側。画面・操作。 | `index.html`, `style.css`, `main.js` |
| **バックエンド** | サーバー側。このサイトは本格的なサーバーを持たず、ビルド用の Python がその役割に近い。 | `csv_to_json.py`, `auto_collect_all.py`, `collect_from_names.py`, 説明取り直し時の `desc_helper.py` |
| **クライアント** | データを「使う側」。ここではブラウザ。 | 訪問者の Chrome など |
| **サーバー** | データを「出す側」。 | GitHub Pages、楽天 API、Gemini API |
| **ライブラリ** | 他人が作った便利な部品。自分のサイト本体には混ぜないことも多い。 | Python の `requests`、テスト用の Jest |
| **フレームワーク** | アプリの骨格まで決める大きな枠。 | **このサイトは使っていない**（Vanilla JS） |
| **依存関係** | 「動かすために必要な他の部品」。 | `package.json` の `jest`、`python3-requests` |
| **ランタイム** | コードを実際に動かす環境。 | ブラウザ（JS） / Python 3 / Node.js（テスト時） |
| **エンコーディング** | 文字の保存形式。日本語は **UTF-8** が基本。 | CSV を `encoding="utf-8-sig"` で読む |
| **パス（path）** | ファイルの住所。 | `data/tags.csv`、`/home/kyuni/ドキュメント/pet925` |
| **相対パス / 絶対パス** | 今いる場所からの道筋 / ルートからの完全な住所。 | `data/tags.csv` が相対、`/home/.../pet925` が絶対 |
| **コメント** | プログラムに無視されるメモ。 | JS は `//`、Python は `#`、HTML は `<!-- -->` |
| **シンタックス（構文）** | その言語の書き方ルール。1文字違うと動かない。 | 閉じ括弧 `}` の忘れ |
| **セマンティクス** | 「書いてあることの意味」。文法は合っていても意図と違う動きをすることがある。 | |
| **バグ** | 意図しない動き。 | 検索してもヒットしない、ボタンが反応しない |
| **デバッグ** | バグの原因を探して直すこと。 | ブラウザの開発者ツール、ターミナルのエラー文 |

## このプロジェクトで使っている言語

| 言語 | 役割 | 主なファイル |
|---|---|---|
| **HTML** | ページの構造（見出し、ボタン、入力欄）。中身の骨組み。 | `index.html` |
| **CSS** | 見た目（色、余白、並び方、スマホ対応）。 | `style.css` |
| **JavaScript (JS)** | 動き（検索、お気に入り、画面切り替え）。 | `main.js`, `search_worker.js` など |
| **Python** | データの検品・変換・API収集。ブラウザでは動かない。 | `csv_to_json.py`, `auto_collect_all.py`, `collect_from_names.py` |
| **JSON** | データの保存形式（言語というよりフォーマット）。 | `product_data.json` |
| **CSV** | 表形式のテキスト。人間が編集する。 | `data/products.csv` |
| **Bash** | ターミナルで打つ命令の言語。 | `npm run build` などの裏側 |
| **Markdown** | ドキュメント用の軽いマークアップ。 | このファイル、`README.md` |

拡張子と役割の対応:

- `.html` 構造 / `.css` 見た目 / `.js` 動き
- `.py` Python / `.json` データ / `.csv` 表 / `.md` 説明文
- `.ods` 商品表（`products`）の原本。他のマスターは `.csv`

## データの種類（型）

プログラムは「どんな種類の値か」を区別します。

| 型 | 意味 | 例 |
|---|---|---|
| **文字列 (string)** | 文字の列。引用符で囲む。 | `"ニュートロ"`、`'pet925'` |
| **数値 (number)** | 計算できる数。 | `20`（PAGE_SIZE）、`100`（スコア） |
| **真偽値 (boolean)** | はい / いいえ。 | `true` / `false`。`showFavoritesOnly` |
| **配列 (array / list)** | 順番のあるリスト。 | `favorites = ['123', '456']`、Python の `tags = []` |
| **オブジェクト / 辞書 (object / dict)** | 「名前 → 値」の対応表。 | JS の `activeFilters`、Python の `config = {}` |
| **null / None** | 「値がない」。 | JS は `null`、Python は `None` |
| **undefined** | JS 特有。「まだ入っていない」。 | 変数を宣言した直後など |
| **関数 (function)** | 「後で実行できる処理のかたまり」も値として扱える。 | `normalize`、`render` |

エディタが見る型（サイトの配信ファイルには含まれない）:

| 用語 | 意味 | このプロジェクトでの例 |
|---|---|---|
| **型チェック** | 実行する前に「種類が合っているか」をエディタが見ること。動きは変わらない。 | `// @ts-check` 付きの `comment_logic.js` |
| **型注釈** | 「これは文字列の配列です」とコメントで教えること。 | `/** @type {Record<string, string[]>} */` |
| **Record** | 「キーの型 → 値の型」の対応表。 | `"cond:tear"` → `['コメントA', 'コメントB']` |
| **any** | 「何でもあり」。型検査が効かない。空の `{}` に `lookup[key]` するとこれに落ちやすい。 | |
| **チェック対象外（オプトイン）** | 全体はオフにして、検査したいファイルだけ `@ts-check` を付けるやり方。 | `jsconfig.json` の `checkJs: false` |

配列とオブジェクトの違い（超重要）:

- 配列は **順番** で取り出す → `favorites[0]`
- オブジェクトは **名前** で取り出す → `item.name`、`row["jan"]`

## 変数・関数・制御（どの言語でも同じ考え方）

| 用語 | 意味 | 実例 |
|---|---|---|
| **変数** | 値につける名札。 | `let visibleCount = 20;` |
| **定数** | 途中で入れ替えないつもりで置く変数。 | JS の `const PAGE_SIZE = 20;` |
| **代入** | `=` で右の値を左に入れる。数学の「等しい」ではない。 | `favorites = []` |
| **比較** | `===`（JS）や `==`（Python）で「同じか？」を見る。 | `filterVal === 'all'` |
| **関数** | 名前を付けた手順書。何度でも呼べる。 | `function toggleFavorite(...) { ... }` |
| **引数（パラメータ）** | 関数に渡す材料。 | `toggleFavorite(id, nameForLog, btnElement)` の3つ |
| **戻り値（return）** | 関数が出す答え。 | `normalize(str)` は整えた文字列を返す |
| **呼び出し** | 関数を実際に動かすこと。末尾の `()`。 | `render(false)` |
| **スコープ** | その変数が使える範囲。関数の中で作った変数は外から見えないことが多い。 | |
| **グローバル変数** | どこからでも見える変数。ブラウザの `<script>` 順で共有する。 | `data_master.js` の `tagMaster`、`comments`。`common.js` の `normalize` も実行時はグローバルだが、末尾の `module.exports` があると型チェックからは見えにくい |
| **条件分岐** | 「もし〜なら」。 | `if (showFavoritesOnly) { ... } else { ... }` |
| **ループ（繰り返し）** | 同じ処理を何回も。 | `for (const item of allProducts)`、Python の `for line in f:` |
| **早期リターン** | 条件を満たさなければすぐ抜ける。 | `if (!str) return "";` |
| **例外（エラー）** | 想定外が起きたときの飛び方。 | Python の `try/except`、JS の `try/catch` |

JS の変数宣言の使い分け:

- `const` … 入れ替えない（関数、設定値、配列そのものを別物にしない）
- `let` … 後から変わる（件数、タイマー、フィルター状態）
- `var` … 古い書き方。このプロジェクトでは使わない

関数の書き方（同じ意味の別表記）:

```javascript
function normalize(str) { ... }     // 普通の関数宣言
const isMulti = (cat) => ...;       // アロー関数（短い処理向き）
```

Python:

```python
def normalize_text(s):
    return ""
```

## HTML でよく見るもの

| 用語 | 意味 | 例 |
|---|---|---|
| **タグ** | `<名前>` と `</名前>` で囲む部品。 | `<header>`、`<button>`、`<input>` |
| **要素（element）** | タグとその中身ひとまとまり。 | 検索ボタン1つ |
| **属性（attribute）** | タグにつける追加情報。 | `id="search-input"`、`onclick="showResults()"` |
| **id** | ページ内で一意な名前。JS から探しやすい。 | `getElementById('product-list')` |
| **class** | 見た目やグループ分け用の名前。同じ class を何個つけてもよい。 | `class="btn-primary-action"` |
| **`<head>` / `<body>`** | 設定（タイトル、CSS、解析タグ） / 実際に見える中身。 | |
| **`<script>`** | JavaScript を読み込む。 | `main.js` の読み込み |
| **`<link>`** | CSS などをつなぐ。 | `style.css`、canonical |
| **セマンティック** | 「見た目」より「意味」が分かるタグを使うこと。 | `<header>`、`<footer>` を div の代わりに使う |

## CSS でよく見るもの

| 用語 | 意味 | 例 |
|---|---|---|
| **セレクタ** | 「どの要素にスタイルを当てるか」の指定。 | `#search-input`（id）、`.modal-overlay`（class） |
| **プロパティ** | 何を変えるか。 | `color`、`margin`、`display` |
| **値** | どれくらいか。 | `#c5a059`、`16px`、`flex` |
| **Flexbox** | 横並び・縦並びを柔軟に決めるレイアウト。 | ヘッダーやボタン列 |
| **Grid** | タイル状の格子レイアウト。 | 商品カードの並び |
| **余白: margin / padding** | 外側の空き / 内側の空き。 | |
| **メディアクエリ** | 画面幅などで見た目を切り替える。 | スマホ向け `@media` |
| **擬似クラス** | 「その要素の特定の状態」。 | `:hover`（マウスを乗せたとき）、`.active` |
| **レスポンシブ** | スマホでも PC でも使えるようにすること。 | |
| **px / rem / %** | 長さの単位。px は固定、rem は文字サイズ基準、% は親要素基準。 | |
| **z-index** | 重なりの前後。モーダルを前面に出すときに使う。 | |
| **transition / animation** | 変化を滑らかにする / 動きをつける。 | ヘッダーの伸縮、リストの fadeIn |

## JavaScript でよく見る関数・書き方

ここが画面側の「頻出フレーズ集」です。

### 探す・書き換える（DOM）

| 書き方 | 意味 |
|---|---|
| `document.getElementById('search-input')` | id で要素を1つ取る |
| `document.querySelector('.short-desc')` | CSS と同じ書き方で最初の1つを取る |
| `document.querySelectorAll('.filter-btn')` | 条件に合う要素を全部取る |
| `element.innerHTML = '...'` | 要素の中身を **HTML（タグ）として** 入れ替える。商品カードの枠向き |
| `element.textContent` | 文字だけ（タグは解釈しない）。CSV 由来の名前・説明向き。**検索は JSON 側**なので、ここを変えてもヒットは変わらない |
| `element.classList.add('active')` | class を付ける |
| `element.classList.remove('active')` | class を外す |
| `element.classList.toggle('active')` | あれば外し、なければ付ける |
| `element.setAttribute('aria-label', '...')` | 属性を書く（読み上げ用など） |
| `element.addEventListener('click', fn)` | クリックされたら関数を実行（このサイトは `onclick=` も多用） |

### 配列・オブジェクト

| 書き方 | 意味 |
|---|---|
| `array.push(x)` | 末尾に追加。お気に入り追加。 |
| `array.splice(index, 1)` | 指定位置を削除。お気に入り解除。 |
| `array.indexOf(x)` | 何番目か。無ければ `-1`。 |
| `array.includes(x)` | 入っているか。 |
| `array.forEach(fn)` | 1件ずつ処理。 |
| `array.map(fn)` | 1件ずつ変換して新しい配列を作る。 |
| `array.filter(fn)` | 条件に合うものだけ残す。 |
| `array.every(fn)` | 全部が条件を満たすか（AND の判定に使う）。 |
| `array.slice(0, n)` | 先頭 n 件を切り出す。「さらに表示」の件数制限。 |
| `array.sort(fn)` | 並び替え。スコア順。 |
| `Object.keys(obj)` | オブジェクトのキー名一覧。 |
| `Object.entries(obj)` | `[キー, 値]` のペア一覧。 |
| `JSON.parse(文字)` | JSON 文字列 → オブジェクト。お気に入り読み込み。 |
| `JSON.stringify(obj)` | オブジェクト → JSON 文字列。お気に入り保存。 |

### 文字

| 書き方 | 意味 |
|---|---|
| `str.trim()` | 前後の空白を消す |
| `str.toLowerCase()` | 小文字にする |
| `str.includes(word)` | その単語を含むか |
| `str.indexOf(word)` | 何文字目か。無ければ `-1` |
| `str.replace(a, b)` | 置き換え |
| `str.split(' ')` | 空白で分割して配列にする |
| `` `件数は ${n} 件` `` | テンプレートリテラル。変数を文字に埋め込める |

### 時間・非同期

| 書き方 | 意味 |
|---|---|
| `setTimeout(fn, 800)` | 800ミリ秒後に実行。デバウンスの本体。 |
| `clearTimeout(timer)` | 予約をキャンセル。打ち込み中は前の予約を消す。 |
| `Promise` | 「あとで結果が出る作業」の約束。IndexedDB や fetch で使う。 |
| `async / await` | Promise を「順番に待つ」書き方。 |
| `fetch(url)` | ネットからファイルを取る／送る。Worker が JSON を読むほか、問い合わせは Formspree へ `POST` する。 |
| `JSON.parse` と対で使う | `fetch` した本文をオブジェクトにする |

### 保存・ワーカー

| 書き方 | 意味 |
|---|---|
| `localStorage.getItem('pet925_favs')` | お気に入りを読む |
| `localStorage.setItem(キー, 値)` | お気に入りを書く |
| `new Worker('search_worker.js?v=...')` | 裏方スレッドを起動 |
| `worker.postMessage(data)` | メイン → Worker へ仕事を渡す |
| `self.postMessage(result)` | Worker → メインへ結果を返す |
| `importScripts('common.js')` | Worker 内で別 JS を読み込む |

### ブラウザとテスト（Node）の両用

同じ JS を、サイトでは `<script>`、テストでは `require` するときの定番です。

| 書き方 | 意味 |
|---|---|
| `typeof x !== 'undefined' ? x : []` | その名前がまだ無いか確認してから使う。テスト環境にグローバルが無くても落ちない |
| `typeof module !== 'undefined' && module.exports` | Node / Jest のときだけ書き出す。ブラウザでは `module` が無いので、この中は実行されない |
| `module.exports = { normalize }` | テストから `require('../common.js')` できるようにする。**副作用**: TypeScript はそのファイルをモジュールとみなし、中の `const` が他ファイルの型から見えなくなることがある |

### よく見る演算子

| 記号 | 意味 |
|---|---|
| `===` / `!==` | 型まで含めて同じ / 違う（JS では `==` よりこちらを使う） |
| `&&` | かつ（両方 true） |
| `\|\|` | または |
| `!` | 否定。`!isWorkerReady` は「まだ準備できていない」 |
| `?.` | オプショナルチェーン。無ければそこで止めてエラーにしない |
| `\|\| []` | 「無ければ空配列」の定番 |
| `...` | スプレッド。配列やオブジェクトを展開してコピー・結合 |
| `? :` | 三項演算子。`isFav ? '❤' : '♡'` |

## Python でよく見る関数・書き方

データ収集とビルド側の頻出フレーズです。

| 書き方 | 意味 |
|---|---|
| `import csv` | 部品を読み込む |
| `def 名前():` | 関数を定義 |
| `if __name__ == "__main__":` | 「このファイルを直接実行したときだけ」動く入口 |
| `open(path, encoding="utf-8")` | ファイルを開く |
| `with open(...) as f:` | 使い終わったら自動で閉じる。推奨の書き方 |
| `f.read()` / `f.write()` | 全部読む / 書く |
| `print("...")` | ターミナルに表示 |
| `sys.exit(1)` | 異常終了。ビルド失敗でデプロイを止める |
| `os.path.exists(path)` | ファイルがあるか |
| `os.getenv("GEMINI_API_KEY")` | 環境変数（秘密情報）を読む |
| `len(x)` | 個数・文字数 |
| `str.strip()` | 前後空白を消す |
| `str.split()` | 分割 |
| `dict.get("jan", "#")` | キーが無ければデフォルト値 |
| `list.append(x)` | 配列に追加 |
| `for k, v in dict.items():` | 辞書を1件ずつ |
| `try / except` | 失敗しても落とさず扱う |
| `requests.get(url)` / `requests.post(url)` | HTTP でデータを取る / 送る |
| `response.json()` | 応答を辞書にする |
| `time.sleep(5)` | 5秒待つ（API の再試行） |
| `re.sub(パターン, 置換, 文字)` | 正規表現で置換 |

Python と JS の対応（同じことをするとき）:

| やりたいこと | JavaScript | Python |
|---|---|---|
| 変数 | `const` / `let` | 宣言キーワードなし。`name = "a"` |
| 関数 | `function f()` / `() =>` | `def f():` |
| 辞書アクセス | `obj.key` または `obj["key"]` | `obj["key"]` または `obj.get("key")` |
| 長さ | `arr.length` | `len(arr)` |
| 何もない | `null` / `undefined` | `None` |
| 真偽 | `true` / `false` | `True` / `False`（大文字） |
| 正規化関数 | `normalize()` in `common.js` | `normalize_text()` in `pet_utils.py` |

## ブラウザと通信

| 用語 | 意味 |
|---|---|
| **URL** | ページや API の住所。`https://kyuni-f.github.io/pet925/` |
| **HTTP** | ネットでデータをやり取りする約束。 |
| **GET** | 「ください」。検索やファイル取得。 |
| **POST** | 「受け取って処理してください」。問い合わせの Formspree 送信、Gemini への文章生成依頼。 |
| **`mailto:`** | `mailto:someone@example.com` のように書くと、メールソフトが開く。宛先は必ず見える。 |
| **ステータスコード** | 結果の番号。`200` 成功、`404` 見つからない、`503` 混雑。 |
| **ヘッダー** | リクエストに添えるメモ。`User-Agent`、`Content-Type`、`Origin` など。 |
| **クエリパラメータ** | URL の `?` 以降。`?q=涙やけ` のほか、`animal` / `age` / `cond` などのフィルターと、デフォルト以外の `kind` も載る。 |
| **API** | プログラム同士の窓口。「この形式で聞けば、この形式で返す」。楽天 API、Gemini API。 |
| **JSON API** | やり取りの中身が JSON のもの。今どきの主流。 |
| **エンドポイント** | API の具体的な URL。 |
| **タイムアウト** | 待ち時間の上限。応答が来なければ失敗にする。 |
| **リトライ** | 失敗したら間を置いて再挑戦。503 のときにやっている。 |
| **CORS** | ブラウザが「別ドメインのデータを勝手に取らない」制限。 |
| **User-Agent** | 「自分はどんなソフトか」を名乗る文字列。 |
| **localhost** | 自分のパソコン自身。`127.0.0.1` と同じ。公開前の確認で使う。 |
| **`file://`** | ファイルを直接ブラウザで開いた状態。一部機能（Worker、GA）が制限されることがある。 |

## Git と npm の基本語

| 用語 | 意味 |
|---|---|
| **ワーキングツリー** | 今編集中のファイルたち。 |
| **ステージング** | 「次の commit に入れる」と印を付けた状態。`git add`。 |
| **`git add .`** | 今フォルダの変更を全部載せる。関係ない編集や誤って置いたファイルも乗るので、このサイトでは使わない。ファイルを選んで `git add` する。 |
| **force push** | `git push --force`。GitHub 側の履歴を上書きする。競合の定番対処ではない。**使わない。** 詰まったら `git pull` して中身を見て直す。 |
| **差分（diff）** | 何が変わったか。 |
| **ブランチ** | 作業の枝。本番は `main`、コードや仕様書の修正は作業用ブランチ（下書きレーン）で行い、PR をマージして `main` へ反映する。マージ後の作業用ブランチは削除してよい。 |
| **origin** | GitHub 側の別名。 |
| **コンフリクト** | 同じ場所を別々に直して衝突すること。`git push --force` では解消しない。 |
| **npm** | Node.js 用のパッケージ管理。`package.json` を読む。 |
| **`npm install`** | 依存関係を入れる。`node_modules/` ができる。 |
| **`npm test` / `npm start` / `npm run ○○`** | `package.json` の `scripts` を実行する。 |
| **Node.js** | ブラウザ以外で JS を動かす実行環境。Jest のテストで使う。 |
| **Jest** | テストを自動で走らせる道具。サイト本体には含まれない。 |

よく使う Git の意味:

- `git status` … 今なにが変わっているか（公開前はこれを見てから add する）
- `git diff` … 具体的な差分
- `git log` … これまでの commit
- `git add` / `git commit` / `git push` … 記録して送る
- `git pull` … GitHub の新しい履歴を取る。競合したら先にこれ
- `git push --force` … **使わない**

## よく見るエラーの読み方

エラー文は「落ちた場所」と「理由」が書いてあります。全部読まなくてよいので、最後の数行とファイル名を見る。

| エラー | だいたいの意味 | よくある原因 |
|---|---|---|
| **ReferenceError: xxx is not defined** | その名前がまだ無い | 読み込み順、タイプミス、ビルド前の `data_master.js` |
| **TypeError: Cannot read properties of null** | 無いものに `.` で触った | `getElementById` が失敗（id のスペルミス） |
| **SyntaxError** | 書き方が壊れている | 括弧の閉じ忘れ、カンマ不足 |
| **404** | ファイルやモデルが無い | パス間違い、ビルド漏れ。Gemini の404モデルはフォールバック枠を消費せず自動で除外・スキップされる |
| **403** | 権限がない | API キーやドメイン制限 |
| **429** | API の回数上限・クォータ超過 | Gemini の日次・プラン上限超過（`exceeded your current quota` 等）は待機せず高速で別モデルへ切替（さらに上限時は通常モードへフォールバック）。分次レート制限（RPM）は待機して再試行。Google検索連携を安定運用するには Paid Tier 設定と予算アラートを推奨（`docs/MANUAL.md` §3B） |
| **503** | 相手が混んでいる | Gemini / 楽天。収集の Gemini は 500/503 で短い待機後に再試行し、失敗した商品は既存の説明文を残す |
| **CORS error** | ブラウザが通信を止めた | ローカルの開き方、API 側の許可設定 |
| **ENOENT** | ファイルが見つからない（Python/Node） | パスや作業ディレクトリが違う |
| **Module not found** | 部品が無い | `npm install` 忘れ |
| **バリデーションエラー（ビルド）** | CSV の中身がルール違反 | 未登録タグ、列不足、重複 |
| **問題パネルの TS〜（型警告）** | エディタの型チェック。**ブラウザは落ちない** | `@ts-check` 付きファイル。空の `{}`、見えないグローバルなど |
| **Cannot find name 'xxx'** | 型の世界にその名前が無い | `normalize`（`common.js` に `module.exports` があるため） |
| **Property 'cond' does not exist on type '{}'** | 空オブジェクトにプロパティを読んだ | `let activeFilters = {}` のままだと型が空 |
| **Element implicitly has an 'any' type** | `obj[key]` のとき、`obj` に「文字列キーで触ってよい」と書いていない | `const lookup = {}` に JSDoc の `Record` が無いとき |

## 設計でよく出る言葉

コードレビューやドキュメントに出てきたら、この表を見る。

| 用語 | 意味 | このサイトでの実例 |
|---|---|---|
| **状態管理** | 「今どういう状況か」を変数で持つこと。 | `activeFilters`、`favorites`、`visibleCount` |
| **イベント** | 「クリックされた」「入力された」などのきっかけ。 | `onclick`、`oninput`、GA4 の `trackEvent` |
| **コールバック** | 「終わったら呼んでほしい関数」を渡すこと。 | `setTimeout` に渡す関数、`forEach` の中身 |
| **副作用** | 戻り値以外に、画面やファイルを変えること。 | `localStorage.setItem`、`innerHTML =` |
| **純関数** | 同じ入力なら同じ出力。外の世界を変えない。 | `normalize()` はこれに近い |
| **モジュール** | 役割ごとに分けたファイル。ブラウザではグローバル、Jest では `module.exports`、という二面がある。 | `common.js`、`comment_logic.js`、`pet_utils.py` |
| **インターフェース** | 「こう渡せばこう返る」という約束。 | Worker の `postMessage` の中身 |
| **ハードコード** | 値をコードに直書きすること。設定ファイルに出した方が変えやすい場合がある。 | |
| **マジックナンバー** | 意味の分からない数字。名前付き定数にする。 | `PAGE_SIZE = 20`、`MAX_STORE_COMMENTS = 2` |
| **オフバイワン** | 1個ずれるバグ。配列の 0 始まりが原因になりやすい。 | |
| **正規表現 (Regex)** | 文字のパターン指定。 | JAN の数字だけ残す、画像 URL の `?_ex=` を消す |
| **ハッシュ** | データを短い指紋にする。ID 生成などに使う。 | お気に入り ID（JAN が無いときの代替） |
| **キャッシュ** | 一度計算・取得した結果を再利用。 | IndexedDB、ブラウザキャッシュ |
| **スレッド** | 同時に進む作業の列。 | メインスレッドと Web Worker |
| **ブロッキング** | 重い処理で他が止まること。検索を Worker に逃がす理由。 | |
| **UX** | 使う人の気持ちよさ。 | デバウンス、モーダル、フリーズしない検索 |
| **アクセシビリティ (a11y)** | 読み上げやキーボードでも使えること。 | `aria-label` |
| **コンソール** | 開発者ツールの黒い画面。`console.log` の出力先。コピー抑制の警告もここ。 | |

## 読み方のコツ

コードを読むときは、次の順が分かりやすいです。

1. **ファイル名**で役割を当てる（画面なら `main.js`、データの検品なら `.py`）
2. **関数名**を先に眺める（`toggleFavorite` なら「お気に入りのオンオフ」）
3. **引数と return** を見る（何を受け取って何を返すか）
4. 中の `if` とループを追う
5. 分からない単語はこの語録集で引く

「全部理解してから動かす」必要はありません。動いているコードを、上の順で少しずつ読めるようになれば十分です。
