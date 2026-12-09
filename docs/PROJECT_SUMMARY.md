# pet925 プロジェクト・サマリー

この文書は **「いまの仕様」と「なぜそうなったか」** を短くまとめたものです。

| 知りたいこと | 見る場所 |
|---|---|
| 日々の手順（増やす・直す・公開する） | [`docs/MANUAL.md`](MANUAL.md) |
| 用語の意味 | [`docs/GLOSSARY.md`](GLOSSARY.md) |
| コマンド・構成の入口 | [`README.md`](../README.md) |
| AI に CSV／説明文を作らせるルール | [`docs/AI_INSTRUCTIONS.md`](AI_INSTRUCTIONS.md) |
| スプレッドシート導入 | [`docs/GOOGLE_SHEETS_SETUP.md`](GOOGLE_SHEETS_SETUP.md) |
| 番号付き開発日記の全文（#1〜#114） | [`docs/DEVELOPMENT_LOG.md`](DEVELOPMENT_LOG.md) |

番号付きの詳細な開発日記（#1〜#114）は、読みやすさのためにこのファイルでは時期ごとの要約に圧縮しています。**全文は [`docs/DEVELOPMENT_LOG.md`](DEVELOPMENT_LOG.md) に保存しています**（整理前の内容を削らず移したものです）。同じ内容は git 履歴の旧 `docs/PROJECT_SUMMARY.md` からも辿れます。

---

## 現行仕様と運用フロー

### サイトの目的

科学的な根拠に基づくプレミアムペットフードの選定ガイドです。大規模な商品データをブラウザ上で快適に検索できるよう、Web Worker と Python ビルドによる静的サイト構成をとっています。

### 最新の運用フロー（テーマ自動収集）

```
data/theme_list.txt にテーマを書く（件数省略時はデフォルト5件）
  → push
  → GitHub Actions（auto_discover_publish.yml）
      探索（auto_discover.py）→ 収集（auto_collect_all.py）
  → data/products_auto.csv に status=draft で下書き（未公開）
  → Actions Summary の詳細レポートで確認
  → 問題なければ
       ・「このレポート分だけ公開」（approve_report_batch.yml）
       ・または Sheets／CSV で編集して status を ok に
  → promote_approved_products.py が ok 行を data/products.csv へ統合
  → csv_to_json.py で公開用 JSON を更新 → GitHub Pages に反映
```

ローカルで JAN や商品名から増やす場合、マスター CSV の直し方、公開手順の詳細は **[`docs/MANUAL.md`](MANUAL.md)** の運用マップと日常ルートを見てください（手順の正本はそちらです）。

### 使用モデル・コスト目安

| 項目 | 現行の値 |
|---|---|
| デフォルト Gemini モデル | `gemini-3.1-flash-lite`（`GEMINI_MODEL` で上書き可） |
| 説明文・タグ・公式URLの生成 | 最大 **5商品／1回** のバッチ（`GEMINI_COPY_BATCH_SIZE`） |
| 1実行あたりの Gemini 上限 | **`GEMINI_MAX_CALLS_PER_RUN` デフォルト 10回**（到達後は呼ばず停止） |
| テーマ件数のデフォルト | **5件**（明示指定時は 1〜20） |
| 説明文の長さ | 目安 55〜65字／最終ガード 48〜72字。範囲外は通常モードで1回だけ文字数リトライ。長い場合は切り詰めて採用 |
| 月額予算アラートの目安 | Google Cloud で **500〜1,000円程度**（コード側の回数上限と二段構え） |
| Grounding（Google検索連携） | 安定運用するなら Paid Tier 推奨。上限時は通常モードへフォールバック |

クォータ超過（429）は日次・プラン上限なら待機せず次モデルへ切替。未存在モデル（404）は上限枠を消費せず除外します。詳細なガード一覧は [`docs/MANUAL.md`](MANUAL.md) の §3B を参照。

### テスト件数

| 種類 | コマンド | 件数（現行） |
|---|---|---|
| Jest（JS） | `npm test` | **42件**（2スイート：`normalize` と店員コメント） |
| Python unittest | `python3 -m unittest discover -s tests` | **42件**（Gemini ガード・JAN検証・容量抽出・下書き承認・Sheets・レポート分公開など） |

リンク切れ確認（`npm run check:links`）は任意で、ビルドや公開の必須ではありません。

### 主要ファイルと入口スクリプト

| 役割 | ファイル／コマンド |
|---|---|
| 公開商品の正本 | `data/products.csv` |
| 確認待ち（インボックス） | `data/products_auto.csv`（先頭列 `status`：`draft` / `ok` / `hold` など） |
| テーマ入力 | `data/theme_list.txt` → `npm run discover:auto` |
| JAN 収集 | `jan_list.csv` → `npm run collect` / `collect:all` |
| 商品名起点収集 | `name_list.csv` → `npm run collect:names` |
| 承認統合 | `npm run promote` / レポート分は `approve_collect_batch.py` |
| ビルド（検品・JSON化） | `npm run build`（`csv_to_json.py`。画像のネット取得はしない） |
| 説明文だけ作り直し | `npm run desc:helper` |
| 画面・検索 | `index.html` / `main.js` / `search_worker.js` / `common.js` / `comment_logic.js` |
| Actions | `auto_discover_publish.yml` / `approve_report_batch.yml` / `sync_google_sheet.yml` |

コマンド一覧の写しは [`README.md`](../README.md) にあります。CSV の列や編集の仕方は [`docs/MANUAL.md`](MANUAL.md) §4 です。

---

## 技術スタック（いま）

| 分類 | 技術・ツール | 役割 |
|---|---|---|
| Frontend | Vanilla JS / CSS / HTML | UI・フィルター・お気に入り |
| 検索 | Web Worker + 分割 JSON | 大規模データでも画面を固めない |
| キャッシュ | IndexedDB + `siteVersion` | 2回目以降の高速起動と更新検知 |
| ビルド | Python 3.10+（`csv_to_json.py`） | 検証と JSON / `data_master.js` 生成 |
| 公開 | GitHub Pages | `main` のファイルをそのまま配信（生成 JSON も Git 管理） |
| 自動運用 | GitHub Actions | テーマ下書き収集・承認公開・Sheets 同期 |
| AI | Gemini API | テーマ探索・説明文／タグ／公式URL候補・desc_helper |
| 編集補助 | Google スプレッドシート | スマホ／PC で下書き確認（サービスアカウント不要） |
| 計測 | GA4 | 検索・0件ヒットなど |
| アフィリエイト | （停止中） | ショップは検索リンクのみ |

---

## いまの設計で押さえておくこと

手順の細部は MANUAL に任せ、ここでは **判断の骨格** だけ残します。

- **集めると公開するを分ける**: Actions の新着はまず `products_auto.csv`（`draft`）。公開原本は常に `products.csv` 1本。`ok` の瞬間に引っ越し（promote）。レポート単位のワンタップ公開も用意。
- **タグの正は `products.csv` の `tags` 列**: 収集時は Gemini が `tags.csv` の許可キーから選び、プログラムが検証・動物種整合。ビルドは説明文の単語からタグを付けない／提案しない。商品名の硬い一致による確認推奨だけ、誤検知を黙らせたいときは任意列 `exclude_tags`（英語キー）を使う。
- **種類枠**: `animal` / `age` 以外のタグ枠は「種類」（デフォルト表示はお悩み）。タグ無し商品はフード扱い。
- **キーワードチップ**: カードに出す語は `keyword_chips.csv` に書いたものだけ（`aliases.csv` / `rules.csv` からは出さない。フィルターは増えない）。
- **カード飾り**: `label` は画像左上バッジ、`promo` は説明文下のオレンジ文言（絞り込みには未接続）。
- **画像取得は収集スクリプトの仕事**: 楽天 Product Search（`r.r10s.jp`）最優先 → Item Search（次点は `image_shops.csv`）→ Yahoo。ビルドは `images/{JAN}` のローカル参照だけ。
- **公式URL（`a8`）は到達確認できたメーカーページだけ**: モール・画像・静的アセット・404/410・不存在ページ・403/401/429（未確認）は不採用。生死確認は Python 標準ライブラリ（`urllib`）。既にある `a8` は上書きしない。
- **説明文の安全ガード**: 薬機法・景表法の禁止語は不採用。48〜72字の最終ガード（長い場合は切り詰め採用、短すぎる／禁止語は空欄＋要確認）。
- **商品名・容量**: 容量は商品名から外し `size` へ（画面には出ない）。同じブランド・同じ商品名でも JAN が違えば別商品としてビルドを通す。
- **ショップ検索は商品名ベース**: JAN では検索しない。括弧内説明を外し、商品名がブランドで始まっていればブランドは重ねない。
- **お気に入りは JAN 優先の ID**: localStorage。
- **店員コメント**: 結果画面は PC/スマホ共通。タグ選択に加え、検索語がタグ名なら cond 解説。専用 keyword は重ねない。検索画面は案内（両デバイス）と人気語（スマホ）。
- **問い合わせは Formspree**: 宛先メールはサイトに出さない。
- **確認レポート**: `npm run build` → `build_report.html`、`npm run check:links` → `check_links_report.html`（どちらも上書き生成・Git 管理外）。Actions Summary にも収集詳細が出る。
- **コード変更はブランチ → PR → マージ**: 本番 `main` を直接触らない（手順は MANUAL §9）。
- **原本の置き場**: ODS（`pet925_master.ods`）は `products` シートだけ。タグ・枠・ルール・コメント等は `data/*.csv` を直接編集。

---

## 開発の経緯（時期ごとの要約）

以下は重要な決定・失敗と対策・安全ガードの理由を残した要約です。番号は当時の時系列ラベルです（動かしていません）。各番号の全文は [`docs/DEVELOPMENT_LOG.md`](DEVELOPMENT_LOG.md) へ。

### A. 基盤づくり（おおむね #1〜#22）

- **データ駆動**: 編集用 CSV／ODS → ビルドで JSON → 静的配信、という三段分離を採用。
- **10万件を見据えた検索**: Web Worker・分割 JSON・重み付けスコア・Incremental Loading（20件ずつ）。UI は検索条件と結果を View 切替（`state-results`）。
- **キャッシュ**: Worker／マスター script のキャッシュバスター、のちに IndexedDB（版管理）へ。
- **安全より UX**: Base64 難読化はファイル肥大のため廃止。コピー対策はドメインロック（のちリダイレクト有効化・iframe 抜け）・canonical・コンソール警告などの多層・ソフト抑止。
- **GA4**: SPA でも `search` / `search_no_results` を送れるようにした。

### B. 収益・法務・画像パイプライン（#23〜#59）

- もしもアフィリエイト統合 → 審査・コンテンツ不足リスクを見て **提携停止**（#50）。ショップは検索リンクのみ。
- 画像は推測 URL → ビルド時 API → **収集スクリプト専任**へ役割を分離（最終的に #67 でビルドから画像取得を全廃）。
- 楽天 **Product Search API (v2)** のカタログ画像（`r.r10s.jp`）を最優先。API 経由・直リンク・紹介目的という整理で法的にも実務上許容と判断（#58〜#59）。

### C. 収集・ドキュメント・品質の整備（#60〜#99）

- JAN 収集の手順を MANUAL に固定。既存 JAN は「スキップ」ではなく **一部列上書き**（手直しした説明が再収集で戻る点に注意）——#60 の記述を #75 の三点照合で訂正。
- ショップ検索を JAN 優先から **商品名優先**へ（#61）。カバー率のため。
- `exclude_tags` 列をビルドが読むようにし、硬い一致の誤検知だけを黙らせられるようにした（#62）。
- `common.js` / `comment_logic.js` 分離、Jest＋JSDoc（オプトイン `@ts-check`）、テストは核だけ守る方針（当時19件→現在42件）。
- 問い合わせは `mailto:` 難読化では宛先が隠せないため **Formspree** へ（#76）。
- `desc_helper` で説明文だけ作り直し（再 collect による上書き事故を避ける）。
- GitHub Pages はリポジトリ直配信のため、**生成 JSON を `.gitignore` に入れない**（#81）。
- `brands.csv` 廃止（表示は `brand` 列そのもの）。タグ正本と検索別名（`aliases.csv`）を分離。種類枠（#91）と `keyword_chips.csv`。ODS は products のみ。
- 確認レポート `build_report.html` を追加し、説明文一致からのタグ提案はレポートからも切り離した（#94〜#95）。
- 店員コメントを PC でも表示、検索語→タグ解説の結線（専用 keyword と混同しない）。

### D. AI 収集の分離と安全ガード強化（#100〜#107）

- 根拠の無い説明文を埋めない／公式URL調査の経路を整理。一時 Tavily 経由も試したが、最終的に **Gemini Grounding へ統一**（#105）。
- **楽天優先で JAN を決め、Gemini 由来 JAN は楽天 API で再検証**（完全一致＋動物種・ブランド・ケア目的）。
- 犬猫の誤マッチ防止（イヌリン誤判定回避、ケア目的語一致、語句の過半数一致）。
- バッチ化・回数上限・404除外・429高速切替・文字数リトライ（薬機法・景表法の禁止語チェック維持）。モデル既定を **`gemini-3.1-flash-lite` 最優先**へ（404空振り削減）。
- 容量抽出の全角小数対応。商品名から容量を外し、同名異 JAN は警告だけで通す（#104）。公式URLから画像・静的アセットを除外。
- ブランチ＋PR 運用をドキュメントに明文化。

### E. 下書き承認制と運営向け公開導線（#108〜#114）

- テーマ件数デフォルトを **5件** に揃え、バッチ／API上限と同じ感覚で回せるようにした。
- 新着を **`products_auto.csv` 下書き**に分離し、Actions Summary に詳細レポート。
- Google スプレッドシート双方向連携（導入は専用ガイド）。
- `ok` 行の **自動統合**で公開原本を1本化。
- 説明文は長い場合 **切り詰め採用**、公式URLは **404除外**。
- **レポート分だけワンタップ公開**（他の下書きは残す）。
- 403 等のボット遮断を「ページがある」と扱わない。生死確認は **`urllib`** へ（人がブラウザで見る結果に近づける）。

---

## よく参照する学び（短く）

- **文書は三点照合**: 現行コード × MANUAL × 本サマリー。文書同士だけでは「両方古い仕様変更」を見逃す（#75）。
- **集める／検品する／公開する** をファイルとコマンドで分けると、自動化しても目視の余地が残る。
- **AIの出力は必ず既存APIやルールで検証する**（JAN・動物種・禁止語・文字数・URL到達）。それらしく埋めるより空欄＋要確認の方が安全。
- **テストは痛さと切り出しやすさで範囲を決める**。画面全体や外部API本番呼び出しはユニットの対象にしない。
- **Pages 直出し**では「生成物を Git に入れない」一般論がそのままでは通用しない。

---

## AI に渡すときの最短コンテキスト

長文のプロンプト本文は [`docs/AI_INSTRUCTIONS.md`](AI_INSTRUCTIONS.md) が正本です。相談の前置きとして必要な骨子だけここにも置きます。

- 16列 CSV（`products_auto` のみ先頭に `status`）→ `product_data.json` → Web Worker 検索。
- 公開の正は `data/products.csv`。確認待ちは `data/products_auto.csv`。
- タグは `tags.csv` の `key` のみ。収集は Gemini＋プログラム検証。ビルドは説明文からタグを提案しない。
- 公式URLは到達確認できたメーカーページだけ。不明・未確認は `#`。

---

**最終更新日**: 2026年12月9日（詳細日記を `docs/DEVELOPMENT_LOG.md` へ移設。要約の抜けを突き合わせ補完）  
**作者**: kyuni
