# pet925 | Premium Pet Nutrition Guide

科学的な根拠に基づいたプレミアムペットフードの選定ガイドシステムです。
10万件規模のデータをブラウザ上で快適に検索できる、Web Worker + Pythonビルドによる高性能な静的サイトアーキテクチャを採用しています。

## 🚀 プロジェクトの目的 (Objective)
- **データ管理の効率化**: 複雑なペットフードのデータをミスなく、楽に管理する。
- **高速な検索体験**: 大規模データ（10万件〜）でもフリーズしない爆速な検索体験の実現。
- **検索精度の追求**: 商品名・ブランド・説明文の重要度に応じた「重み付けスコアリング」による並び替え。
- **パーソナライズ**: ユーザーが気になる商品を保存できる「お気に入り」機能の提供。
- **ショップ横断検索ナビ**: URL未入力でも各モールの検索結果へ自動誘導。
- **運用自動化**: AI APIを活用した商品データの自動収集・登録パイプラインの構築。
- AI（Gemini）を開発パートナーとして、爆速でコンテンツを拡充する。

## 📂 構成ファイル (Context)
### 📂 Directory Structure
- **`data/`** : `pet925_master.ods` は `products` シートだけ。マクロで `products.csv` を書き出す。それ以外のマスター（`categories.csv` / `tags.csv` / `rules.csv` / `aliases.csv` / `comments.csv` / `popular_searches.csv` / `keyword_chips.csv` / `image_shops.csv`）は CSV を直接編集する
- **`index.html`** : サイト本体（ルート配置により公開を簡素化）
- **`csv_to_json.py`** : Pythonによる統合ビルド・バリデーションスクリプト（CSV→JSON変換、データ検証、画像ローカルキャッシュ参照）。実行ごとに確認用の`build_report.html`（データ不備・必須タグ欠け・矛盾・商品名の硬い一致・お悩みタグなしを色分け表示。説明文ではタグを提案しない。Git管理外）も出力する
- **`pet_utils.py`** : `csv_to_json.py` / `auto_collect_all.py` / `collect_from_names.py` / `check_links.py` から読む共通ユーティリティ（文字列/JANコードの正規化、`.env`読み込み、CSV読み込み、楽天/Yahoo API共通定数）。JS側の`common.js`のPython版に相当
- **`search_worker.js`** : Web Workerによる非同期検索エンジン
- **`common.js`** : `main.js`と`search_worker.js`の両方から読み込まれる共通ロジック。検索キーワードの正規化`normalize()`と、種類枠の判定（`isKindCategory` / `itemMatchesKind` / 枠の並び順）
- **`comment_logic.js`** : 店員コメント（`pickStoreComments()` / `pickKeywordComments()` / 検索語→condタグ紐付け）と、検索画面のよく検索されているワード（`pickPopularSearchWords()`）の選定ロジック。DOM操作から分離し、Jestでのユニットテストを可能にしている
- **`jsconfig.json`** : エディタ上の型チェック設定。`checkJs`は全体では無効にし、ファイル先頭に`// @ts-check`があるファイル（`common.js`/`comment_logic.js`）だけがオプトインで検査される。`main.js`/`data_master.js`は`// @ts-check`を付けていないため検査対象外（ただしグローバル変数の補完・定義ジャンプのために`include`には含めている）
- **`tests/`** : ユニットテスト。JS 側は Jest（`npm test`・42件）、Python 側（Gemini 安全ガード・モデル優先順位・文字数リトライ／切り詰め・犬猫誤マッチ防止・JAN完全一致検証・容量抽出・公式URL到達確認・テーマデフォルト5件・下書き承認・Sheets同期・レポート分公開）は `tests/test_gemini_and_discover.py`（`python3 -m unittest discover -s tests`・42件）
- **`product_data.json`** : 検索エンジンが読み込む商品データベース（メタ情報）
- **`product_data_*.json`** : 商品データの分割チャンク（ビルド時に生成）
- **`desc_helper.py`** / **`desc_helper.html`** : 既存商品の説明文だけを作り直すローカルツール（`npm run desc:helper`）。説明取り直し用のブックマークレットもここ
- **`auto_collect_all.py`** : JANコードリスト（`jan_list.csv` / `data/jan_list.csv`）から楽天/Yahoo APIで画像と商品名を取り、`products.csv` を更新する。複数商品は最大5件バッチで Gemini（デフォルト `gemini-3.1-flash-lite` 最優先・`GEMINI_MODEL` で上書き可・Google検索連携／上限時は通常モードへフォールバック）に渡し、55〜65字目安（最終48〜72字ガード・範囲外のみ通常モードで1回まとめて文字数リトライ・薬機法/景表法禁止語チェック維持）の説明文とタグ・公式URL候補（モールURLおよび画像・静的アセットURLを除外）を生成する。容量抽出は全角小数・記号直後表記にも対応。`GEMINI_MAX_CALLS_PER_RUN`（デフォルト10回/実行）の上限ガード付き。食い違いと失敗は `collect_review.txt`（Git管理外）
- **`collect_from_names.py`** : ブランドと商品名（`name_list.csv`）から収集する。楽天 Product Search は1商品につき1回で、その応答の JAN と画像を使う。終わるとブラウザの確認ページが開き、「CSVに反映」で商品名・ブランド・タグ・説明文・容量だけを書き戻す（`npm run collect:names`）。ビルドはしない
- **`auto_discover.py`** : `data/theme_list.txt` のテーマ（例: 「猫 腎臓ケア フード 5件」、件数省略時はデフォルト5件）をもとに、Gemini で未登録候補を探索し（`data/products.csv` と `data/products_auto.csv` の両方を重複除外）、楽天優先のJAN特定（犬・猫誤マッチ防止・ケア目的語一致ガード付き、決まらない場合のみ Gemini Grounding 補完）で最小容量JANを `data/jan_list.csv` へ書き出す
- **`data/products_auto.csv`** : GitHub Actions のテーマ自動収集で追加された商品の確認待ち（インボックス）専用ファイル。先頭列 `status` が `draft` の間は非公開、`ok` に変更して反映すると `promote_approved_products.py` が自動で `data/products.csv` へ統合・公開し、`products_auto.csv` から移動する
- **`promote_approved_products.py`** : `data/products_auto.csv` の承認済み（`ok`）行を `data/products.csv` へ自動統合（JAN順ソート・重複保護）するスクリプト（ローカル実行は `npm run promote`）
- **`approve_collect_batch.py`** / **`data/last_collect_batch.json`** : 収集レポートに出た商品だけを公開するワンタップ用。他の下書きは残す
- **`generate_collect_summary.py`** : GitHub Actions 実行結果の Summary 画面に、追加商品の詳細（商品名・容量・JAN・タグ・説明文・公式URL・画像・要確認メモ）と該当行・編集画面リンクを出力する
- **`sync_google_sheet.py` / `scripts/google_apps_script.gs`** : Google スプレッドシートとの双方向同期（`products_auto` 編集タブ・`products_existing` 参照タブ・スマホ用 `操作パネル`）。導入手順は `docs/GOOGLE_SHEETS_SETUP.md` を参照
- **`.github/workflows/auto_discover_publish.yml`** : GitHub Actions 自動運用ワークフロー。`data/theme_list.txt` 更新 push で `auto_discover.py` → `auto_collect_all.py`（出力先 `data/products_auto.csv`・`status=draft`）→ Summary 詳細レポートを実行し、新規JANが1件以上あれば `theme_list.txt` を空にして自動コミット（0件なら保持・公開サイトはまだ変えない）。`data/products_auto.csv` / `data/products.csv` 更新 push では `promote_approved_products.py` → `csv_to_json.py`（Sheets 設定時は同期も）
- **`.github/workflows/approve_report_batch.yml`** : Summary レポート確認後に、そのレポート分のJANだけを承認・公開する手動ワークフロー（他の下書きは残す）
- **`.github/workflows/sync_google_sheet.yml`** : Google スプレッドシートとの手動同期（取り込み／押し出し）。導入は `docs/GOOGLE_SHEETS_SETUP.md`
- **`check_links.py`** : `products.csv` の画像URL（`img`）と公式ページURL（`a8`）の生死チェック（`npm run check:links`）。ビルドには使わない。実行ごとに確認用の`check_links_report.html`（Git管理外）も出力する
- **`jan_list.csv`** : `auto_collect_all.py` に読み込ませるJANコードの入力リスト（1行1コード、使い切り）
- **`name_list.csv`** : `collect_from_names.py` の入力。見出しは `brand,name`。容量は書かない。実行後は空にならない
- **`data_master.js`** : フィルターや店員コメントなどのマスタースクリプト
- **`package.json`** : プロジェクトの設定と依存関係を管理する「身分証明書」
- **`package-lock.json`** : インストールされたライブラリのバージョンを完全に固定する「検品名簿」
- **`docs/`** : `GLOSSARY.md` (用語集), `MANUAL.md` (運用手順書), `PROJECT_SUMMARY.md` (開発記録), `AI_INSTRUCTIONS.md` (AI用指示書), `GOOGLE_SHEETS_SETUP.md` (スプレッドシート導入)
- **`README.md`** : プロジェクトの全体概要（このファイル）

## 🛠 開発者コマンド
```bash
# 1. 依存関係のインストール
npm install

# 2. Pythonライブラリのインストール
sudo apt install python3-requests

# 3. ビルド（CSV → JSON + 検品）
npm run build

# 4. 開発中（CSV の変更を監視して自動ビルド）
npm start

# 5. ユニットテスト（JS / Python）
npm test
python3 -m unittest discover -s tests

# 6. 商品を増やす（JAN収集 + ビルド）
npm run collect:all

# 7. 商品を増やす（ブランドと商品名。確認ページで直してからビルド）
npm run collect:names

# 8. 既存商品の説明文だけを作り直す
npm run desc:helper

# 9. テーマからJANを自動発見（data/theme_list.txt -> data/jan_list.csv）
npm run discover:auto

# 10. 既存商品の画像URLだけ取り直す（名前・説明は触らない）
npm run collect:img

# 11. 画像URLと公式ページURLのリンク切れ確認（CSVは書き換えない）
npm run check:links

# 12. 公開（本番 main を壊さないため、作業用ブランチ → PR → マージで反映）
git checkout -b 作業用ブランチ名
git status
git add 載せるファイル
git commit -m "メッセージ"
git push -u origin 作業用ブランチ名
# GitHub の PR 画面で内容を確認し、Merge pull request → Confirm merge（完了後に Delete branch 可）
```

ビルドと公開で別名のコマンドは使いません。`python3 csv_to_json.py` は `npm run build` と同じです。CSV だけ更新したいときはマニュアルの `npm run collect`（ビルドなし）を見てください。

> **運用マップと手順の詳細**（商品の増やし方、テーマ下書き収集→確認→`ok`統合公開、Google スプレッドシート編集、Gemini 安全ガード、JAN収集、マスターCSV、ブランチ・PR・マージによる公開手順）は `docs/MANUAL.md` を参照してください。

## 🖼 画像取得の仕組み

画像取得は **`auto_collect_all.py`**（`npm run collect` / `npm run collect:all`）の役目です。JANコードから以下の優先順位でAPIを呼び出し、`img` 列に画像URLを書き込みます。

| 優先度 | 取得元 | 特徴 |
|---|---|---|
| **①** | **楽天Product Search API(v2)** （商品価格ナビAPIのマイクロサービス版） | 透かし・ロゴなしの公式カタログ画像（`r.r10s.jp`）。**最優先** |
| **①'** | 名前は取れたが画像が無いとき | 画像だけ Item Search → 容量違いの兄弟SKU → Yahoo で補完（商品名は変えない） |
| ② | 楽天Item Search API | 製品ごと取れないときのフォールバック。画像あり出品を最大10件見て `r.r10s.jp`、次に `data/image_shops.csv` の上から順のショップを優先 |
| ③ | Yahoo!ショッピングAPI | 最終フォールバック |

画像列だけ直すときは `npm run collect:img`（`--img-only`）。名前・説明は上書きしません。

ブランドと商品名から増やす `npm run collect:names` も、画像は同じ Product Search の応答から取ります。カタログ画像が空のときだけ、上の ①' 以降で補います。JAN でもう一度 Product Search はしません。

一方 **`csv_to_json.py`（ビルドスクリプト）は画像を取得しません**。純粋にCSV→JSON変換とデータ検証のみを行い、`img` 列については `images/{JANコード}.拡張子` というファイルがプロジェクト直下に手動で置かれていればそれを優先採用する「ローカルキャッシュ参照」機能のみを持ちます。

- **画像が見つからなかった場合**（`img` が `#` のまま）: フロントエンドが自動でプレースホルダー画像を表示するため、ビルドやデプロイが失敗することはありません。
- **リンク切れを探したい場合**: `npm run check:links`（`img` と公式 `a8`）。CSV は書き換えません。詳細は `docs/MANUAL.md` §5。
- **誤った画像や画像なしの商品を直したい場合**: `img` 列に正しいURLを直接貼り付けるか、`images/{JANコード}.jpg` を置いてから `npm run build` してください（詳細は `docs/MANUAL.md`）。

## 🌐 カスタムドメインの導入手順
将来的に独自ドメイン（例：www.pet925.com）を運用する際の手順です。

1. **ドメインの取得**: お名前.comやGoogle Domainsなどでドメインを購入。
2. **DNSの設定**: ドメイン管理画面で、GitHub Pagesのサーバーを指定します。
    - A レコード: GitHubのIPアドレス（185.199.108.153 等）を設定。
    - CNAME レコード: `kyuni-f.github.io` を設定。
3. **GitHubの設定**: リポジトリの [Settings] > [Pages] > [Custom domain] に購入したドメインを入力。
4. **プロジェクトファイルの更新**:
    - `index.html`: `<link rel="canonical">` のURLを新しいドメインへ書き換え。
    - `main.js`: `authorizedDomains` 配列に新しいドメインを追加。
5. **反映の確認**:
    - `npm run build` したあと、変更を commit / push。
    - 数分〜数時間後に新しいドメインでサイトにアクセスできるか確認。

> **注意**: ドメイン変更直後は、お気に入りデータ（localStorage）がリセットされます。

## 📖 AI・開発リファレンス
AI（Gemini等）を使用してデータ作成やコード修正を行う際は、以下の専用ドキュメントを参照してください。
- **用語集（初心者向け）**: プロジェクト固有の言葉と、HTML/CSS/JS/Python などの一般用語は `docs/GLOSSARY.md` を参照。
- **商品データの作成依頼**: CSVデータの生成ルールとプロンプトは `docs/AI_INSTRUCTIONS.md` を参照。
- **開発コンテキストの共有**: プロジェクトの技術スタックや設計思想をAIに伝えるためのサマリーは `docs/PROJECT_SUMMARY.md` を参照。
- **運用マニュアル（現行仕様・運用マップ）**: 日々の管理手順は `docs/MANUAL.md` を参照。

## ✅ プロジェクトの進捗 (Status)
システムの全機能実装状況や詳細な改善履歴については、PROJECT_SUMMARY.md を参照してください。

### 主要なマイルストーン
- **基盤**: 10万件対応 Web Worker 検索エンジン & Pythonビルドパイプラインの確立
- **収益化**: もしもアフィリエイト統合 (Amazon/楽天/Yahoo!)
- **UX**: モバイル最適化、お気に入り機能、GA4による検索分析
- **画像品質**: 楽天Product Search API(v2)による透かし・ロゴなしの高画質カタログ画像自動取得

## 💡 便利な小技 (Tips)
- **AIの差分適用（Apply）が失敗する場合**:
    1. ターミナルで `git checkout .` を実行して、中途半端な変更をリセットします。
    2. AIが出力したコードブロックを丸ごとコピーし、対象ファイルの内容を全選択して上書き貼り付けします。
    3. 保存後、`npm run build` を実行してバリデーションが通ることを確認します。
- **`package-lock.json` は手動で編集しない**: `npm install` 時に自動更新されます。常に Git に含めておくことで、どの環境でも全く同じように動作することを保証します。
- **GitHubで全ファイルを見る**: リポジトリ画面で `.` (ピリオド) を押すとWebエディタが起動します。
- **Linuxで隠しファイルを表示**: 
    - ターミナル: `ls -a`
    - フォルダ画面: `Ctrl + H`
- **強制リロード**: ブラウザで反映されない時は `Ctrl + F5`。
- **VS Code の更新 (Linux)**: `sudo apt update && sudo apt install code`
## ⚖️ 免責事項 (Disclaimer)
- **専門的助言の不提供**: 当サイト（pet925）に掲載されている情報は、科学的根拠に基づいた一般的なガイドラインであり、獣医学的な診断や個別のアドバイスを目的としたものではありません。フードの切り替えや健康管理については、必ずかかりつけの獣医師にご相談ください。
- **情報の正確性**: データの正確性には万全を期していますが、メーカーによる原材料・成分・価格の変更がリアルタイムに反映されない場合があります。購入の際は、必ず各ショップの販売ページをご確認ください。
- **損害への責任**: 当サイトの利用によって生じた直接的・間接的ないかなる損失や損害（健康被害、経済的損失等）についても、当サイトおよび運営者は一切の責任を負いかねます。

## 📄 ライセンス (License)
Copyright (c) 2024-2026 pet925. All Rights Reserved.  
当サイトのプログラム、テキスト、画像、および商品データの無断転載・複製・二次利用を固く禁じます。  
商用・非商用問わず、許可なくスクレイピングやミラーサイトを構築することを禁止します。
