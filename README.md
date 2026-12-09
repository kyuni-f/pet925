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

入口だけここに置き、**役割の切り分けと運用手順の正本は [`docs/MANUAL.md`](docs/MANUAL.md)**、**いまの仕様要約と経緯は [`docs/PROJECT_SUMMARY.md`](docs/PROJECT_SUMMARY.md)**、**用語は [`docs/GLOSSARY.md`](docs/GLOSSARY.md)** です。

| 領域 | 主なファイル |
|---|---|
| 画面 | `index.html` / `style.css` / `main.js` / `search_worker.js` / `common.js` / `comment_logic.js` |
| 公開データ | `data/products.csv`（正本）、`data/products_auto.csv`（確認待ち）、その他マスターは `data/*.csv` |
| ビルド | `csv_to_json.py`（`npm run build`）、共通処理 `pet_utils.py` |
| 収集 | `auto_discover.py` / `auto_collect_all.py` / `collect_from_names.py` / `desc_helper.py` |
| 承認・同期 | `promote_approved_products.py` / `approve_collect_batch.py` / `sync_google_sheet.py` / `scripts/google_apps_script.gs` |
| Actions | `.github/workflows/auto_discover_publish.yml` / `approve_report_batch.yml` / `sync_google_sheet.yml` |
| テスト | `tests/`（Jest 42件・Python unittest 42件） |
| ドキュメント | `docs/MANUAL.md` / `GLOSSARY.md` / `PROJECT_SUMMARY.md` / `DEVELOPMENT_LOG.md` / `AI_INSTRUCTIONS.md` / `GOOGLE_SHEETS_SETUP.md` |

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

画像取得は **`auto_collect_all.py`**（`npm run collect` / `collect:all` / `collect:img`）の役目です。優先順は **楽天 Product Search（`r.r10s.jp`）→ Item Search（次点 `image_shops.csv`）→ Yahoo**。`csv_to_json.py`（ビルド）はネット取得せず、`images/{JAN}` のローカル参照だけです。

直し方・リンク切れ確認（`npm run check:links`）など運用手順は **[`docs/MANUAL.md`](docs/MANUAL.md) §5** を見てください。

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
- **開発コンテキストの共有**: いまの仕様要約は `docs/PROJECT_SUMMARY.md`、番号付き開発日記の全文は `docs/DEVELOPMENT_LOG.md` を参照。
- **運用マニュアル（現行仕様・運用マップ）**: 日々の管理手順は `docs/MANUAL.md` を参照。

## ✅ プロジェクトの進捗 (Status)

いまの仕様・運用フロー・経緯の要約は [`docs/PROJECT_SUMMARY.md`](docs/PROJECT_SUMMARY.md)、番号付き開発日記の全文は [`docs/DEVELOPMENT_LOG.md`](docs/DEVELOPMENT_LOG.md) を見てください。

### 主要なマイルストーン
- **基盤**: 10万件対応 Web Worker 検索 & Python ビルド
- **画像**: 楽天 Product Search API(v2) のカタログ画像を最優先
- **運用**: テーマ自動収集 → `products_auto.csv` 下書き承認 → `products.csv` 統合公開（Sheets 連携あり）
- **品質**: Jest 42件 / Python unittest 42件、Gemini 安全ガード・公式URL到達確認
- **収益**: アフィリエイト提携は停止中（ショップは検索リンク）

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
