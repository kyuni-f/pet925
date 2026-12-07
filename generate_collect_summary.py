#!/usr/bin/env python3
"""
GitHub Actions の Job Summary ($GITHUB_STEP_SUMMARY) 向けに、
テーマ自動収集・承認公開ビルドの結果を分かりやすい Markdown で出力する。
"""

import argparse
import csv
import json
import os

from csv_to_json import (
    PRODUCT_CSV,
    PRODUCTS_AUTO_CSV,
    is_approved_auto_status,
)
from pet_utils import normalize_jan


def _clean_cell(val):
    return str(val or "").replace("\r", " ").replace("\n", " ").replace("|", "\\|").strip()


def _is_http_url(val):
    s = str(val or "").strip()
    return s.startswith("http://") or s.startswith("https://")


def _load_themes_file(path):
    if not path or not os.path.exists(path):
        return []
    themes = []
    with open(path, "r", encoding="utf-8") as f:
        for raw in f:
            line = raw.strip()
            if line and not line.startswith("#"):
                themes.append(line)
    return themes


def _load_csv_rows_with_lines(path):
    rows = []
    if not path or not os.path.exists(path) or os.path.getsize(path) == 0:
        return rows
    with open(path, "r", encoding="utf-8-sig", errors="replace", newline="") as f:
        reader = csv.DictReader(f)
        for line_num, row in enumerate(reader, start=2):
            name = (row.get("name") or "").strip()
            if not name or name.lower() == "name" or name == "商品名":
                continue
            rows.append((line_num, row))
    return rows


def _load_summary_json(path):
    if not path or not os.path.exists(path):
        return None
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def build_summary_markdown(
    mode="theme",
    themes=None,
    collect_summary=None,
    promote_summary=None,
    products_csv=PRODUCT_CSV,
    products_auto_csv=PRODUCTS_AUTO_CSV,
    repo="kyuni-f/pet925",
    branch="main",
    site_url="https://kyuni-f.github.io/pet925/",
    sheet_url="",
):
    themes = list(themes or [])
    collect_summary = collect_summary or {}
    promote_summary = promote_summary or {}

    main_rows = _load_csv_rows_with_lines(products_csv)
    auto_rows = _load_csv_rows_with_lines(products_auto_csv)
    auto_line_by_jan = {}
    pending_auto_rows = []
    unpromoted_ok_rows = []

    for line_num, row in auto_rows:
        jan = normalize_jan(row.get("jan", ""))
        if jan and jan != "#":
            auto_line_by_jan[jan] = line_num
        if is_approved_auto_status(row.get("status")):
            unpromoted_ok_rows.append((line_num, row))
        else:
            pending_auto_rows.append((line_num, row))

    published_total = len(main_rows)
    repo_base = f"https://github.com/{repo}"
    auto_blob_url = f"{repo_base}/blob/{branch}/data/products_auto.csv"
    auto_edit_url = f"{repo_base}/edit/{branch}/data/products_auto.csv"
    main_blob_url = f"{repo_base}/blob/{branch}/data/products.csv"
    approve_workflow_url = f"{repo_base}/actions/workflows/approve_report_batch.yml"

    collected = list(collect_summary.get("collected") or [])
    updated = list(collect_summary.get("updated") or [])
    promoted = list(promote_summary.get("promoted") or [])
    skipped_dups = list(promote_summary.get("skipped_duplicates") or [])
    reviews = list(collect_summary.get("reviews") or [])
    reviews_by_jan = {}
    for rev in reviews:
        rjan = normalize_jan(rev.get("jan", ""))
        if rjan:
            reviews_by_jan.setdefault(rjan, []).extend(rev.get("notes") or [])

    report_jans = []
    for item in collected + updated:
        jan = normalize_jan(item.get("jan", ""))
        if jan and jan != "#" and jan not in report_jans:
            report_jans.append(jan)

    lines = []
    if mode == "theme":
        lines.append("## テーマ自動収集レポート（下書き保存）")
    else:
        lines.append("## 商品データ統合・公開レポート")
    lines.append("")

    # ── 全体サマリー表 ──
    lines.append("| 項目 | 内容 |")
    lines.append("|---|---|")
    if mode == "theme":
        theme_text = " / ".join(_clean_cell(t) for t in themes) if themes else "（テーマ入力なし）"
        lines.append(f"| 処理したテーマ | {theme_text} |")
        lines.append(
            f"| 今回の収集結果 | 新規 **{len(collected)}件**（`draft` として `products_auto.csv` に保存・まだ非公開）"
            + (f" / 更新 {len(updated)}件" if updated else "")
            + " |"
        )
        if collect_summary.get("gemini_max_calls"):
            lines.append(
                f"| Gemini API 呼び出し | {collect_summary.get('gemini_calls', 0)} / "
                f"{collect_summary.get('gemini_max_calls')}回 |"
            )
    else:
        if promoted or skipped_dups:
            lines.append(
                f"| `products.csv` へ今回統合・公開 | **{len(promoted)}件**"
                + (f"（重複スキップ {len(skipped_dups)}件）" if skipped_dups else "")
                + " |"
            )
    lines.append(
        f"| 確認待ち（`data/products_auto.csv` の残り） | **{len(pending_auto_rows)}件**"
        + (f"（未統合 `ok` {len(unpromoted_ok_rows)}件）" if unpromoted_ok_rows else "")
        + " |"
    )
    lines.append(
        f"| 公開中の商品総数（`data/products.csv`） | **{published_total}件** |"
    )
    lines.append("")

    # ── クイックリンク ──
    lines.append("### 確認・編集リンク")
    lines.append(f"- [data/products_auto.csv を表で確認する]({auto_blob_url})")
    lines.append(f"- [data/products_auto.csv をこのまま編集して公開する]({auto_edit_url})")
    if sheet_url:
        lines.append(f"- [Google スプレッドシートで開く]({sheet_url})")
    lines.append(f"- [公開原本 data/products.csv を見る]({main_blob_url})")
    if site_url:
        lines.append(f"- [公開サイトを開く]({site_url})")
    lines.append("")

    if mode == "theme":
        lines.append("### 問題なければこのレポート分だけ公開")
        if report_jans:
            jan_list = ", ".join(f"`{jan}`" for jan in report_jans)
            lines.append(
                f"- [**このレポート分だけ公開する**]({approve_workflow_url})"
                " → `Run workflow` を押し、JAN欄は**空のまま**で実行（最新レポートの分だけ公開。"
                " 他の下書きは残ります）"
            )
            lines.append(f"- このレポートの対象JAN: {jan_list}")
            lines.append(
                "- 古いレポートを後から公開したいときだけ、上のリンク先の JAN 欄に"
                " そのレポートのJANをカンマ区切りで入れて実行してください。"
            )
        else:
            lines.append("- 今回の追加が0件のため、ワンタップ公開の対象はありません。")
        lines.append("")
        lines.append(
            "> **公開の手順（編集が必要な場合）**: 内容を直したい行は上のリンク"
            "（または Google スプレッドシート）で修正し、公開したい行の先頭 `draft` を"
            " **`ok`** に変えて反映すると `data/products.csv` へ統合・公開されます。"
            " 問題ない行だけ先にワンタップ公開し、残りは `draft` / `hold` のまま残せます。"
        )
        lines.append("")

        # ── 今回追加された商品詳細 ──
        if collected or updated:
            lines.append(f"### 今回追加・更新された商品（{len(collected) + len(updated)}件）")
            lines.append("")
            target_items = [("新規・draft", r) for r in collected] + [("更新", r) for r in updated]
            for idx, (kind, item) in enumerate(target_items, start=1):
                jan = normalize_jan(item.get("jan", ""))
                name = _clean_cell(item.get("name", ""))
                brand = _clean_cell(item.get("brand", "")) or "（空）"
                size = _clean_cell(item.get("size", "")) or "#"
                tags = _clean_cell(item.get("tags", "")) or "（なし）"
                desc = _clean_cell(item.get("desc", ""))
                desc_len = len(str(item.get("desc") or "").strip())
                a8 = str(item.get("a8") or "").strip()
                img = str(item.get("img") or "").strip()
                status_val = _clean_cell(item.get("status", "draft")) or "draft"

                line_num = auto_line_by_jan.get(jan)
                if line_num:
                    row_link = f"[行 {line_num} を開く]({auto_blob_url}#L{line_num})"
                else:
                    row_link = f"[products_auto.csv]({auto_blob_url})"

                lines.append(f"#### {idx}. {name}")
                lines.append(
                    f"- **状態**: `{status_val}`（{kind}） / **場所**: {row_link}"
                )
                lines.append(
                    f"- **ブランド**: {brand} / **容量**: `{size}` / **JAN**: `{jan or '#'}`"
                )
                lines.append(f"- **タグ**: `{tags}`")
                lines.append(
                    f"- **説明文（{desc_len}字）**: {desc if desc else '（空）'}"
                )
                a8_text = f"[{a8}]({a8})" if _is_http_url(a8) else "なし（`#`）"
                img_text = f"[画像URLを開く]({img})" if _is_http_url(img) else "なし（`#`）"
                lines.append(f"- **公式URL (`a8`)**: {a8_text}")
                lines.append(f"- **商品画像 (`img`)**: {img_text}")

                notes = reviews_by_jan.get(jan) or []
                if notes:
                    lines.append("- **要確認メモ**:")
                    for note in notes:
                        lines.append(f"  - {_clean_cell(note)}")
                lines.append("")
        else:
            lines.append("### 今回追加された商品")
            lines.append("新規JANが0件だったため追加はありません（`data/theme_list.txt` はそのまま残しています）。")
            lines.append("")
    elif promoted:
        lines.append(f"### 今回 `data/products.csv` へ統合・公開した商品（{len(promoted)}件）")
        lines.append("")
        lines.append("| # | 商品名 | ブランド | 容量 | JAN | タグ | 公式URL |")
        lines.append("|---|---|---|---|---|---|---|")
        for idx, item in enumerate(promoted, start=1):
            name = _clean_cell(item.get("name", ""))
            brand = _clean_cell(item.get("brand", ""))
            size = _clean_cell(item.get("size", ""))
            jan = _clean_cell(item.get("jan", ""))
            tags = _clean_cell(item.get("tags", ""))
            a8 = str(item.get("a8") or "").strip()
            a8_cell = f"[公式]({a8})" if _is_http_url(a8) else "-"
            lines.append(
                f"| {idx} | {name} | {brand} | {size} | `{jan}` | `{tags}` | {a8_cell} |"
            )
        lines.append("")

    # ── 現在の確認待ち一覧 ──
    if pending_auto_rows:
        lines.append(f"### 確認待ち（未公開）の商品一覧（全{len(pending_auto_rows)}件）")
        lines.append("")
        lines.append("| 行 | status | 商品名 | ブランド | 容量 | JAN | タグ | 公式URL |")
        lines.append("|---|---|---|---|---|---|---|---|")
        for line_num, row in pending_auto_rows[:20]:
            row_link = f"[L{line_num}]({auto_blob_url}#L{line_num})"
            st = _clean_cell(row.get("status", "")) or "draft"
            name = _clean_cell(row.get("name", ""))
            brand = _clean_cell(row.get("brand", ""))
            size = _clean_cell(row.get("size", ""))
            jan = _clean_cell(row.get("jan", ""))
            tags = _clean_cell(row.get("tags", ""))
            a8 = str(row.get("a8") or "").strip()
            a8_cell = f"[公式]({a8})" if _is_http_url(a8) else "-"
            lines.append(
                f"| {row_link} | `{st}` | {name} | {brand} | {size} | `{jan}` | `{tags}` | {a8_cell} |"
            )
        if len(pending_auto_rows) > 20:
            lines.append("")
            lines.append(f"※ほか {len(pending_auto_rows) - 20}件は [data/products_auto.csv]({auto_blob_url}) で確認してください。")
        lines.append("")
    elif mode != "theme":
        lines.append("### 確認待ち（未公開）の商品")
        lines.append("確認待ちの商品はすべて処理済みです。")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description="GitHub Actions Summary 用 Markdown を生成します。")
    parser.add_argument("--mode", choices=("theme", "publish"), default="theme")
    parser.add_argument("--themes-file", default="")
    parser.add_argument("--summary-json", default="")
    parser.add_argument("--promote-json", default="")
    parser.add_argument("--products-csv", default=PRODUCT_CSV)
    parser.add_argument("--products-auto-csv", default=PRODUCTS_AUTO_CSV)
    parser.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY") or "kyuni-f/pet925")
    parser.add_argument("--branch", default="main")
    parser.add_argument("--site-url", default="https://kyuni-f.github.io/pet925/")
    parser.add_argument("--sheet-url", default=os.environ.get("GOOGLE_SHEET_URL") or "")
    args = parser.parse_args(argv)

    md = build_summary_markdown(
        mode=args.mode,
        themes=_load_themes_file(args.themes_file),
        collect_summary=_load_summary_json(args.summary_json),
        promote_summary=_load_summary_json(args.promote_json),
        products_csv=args.products_csv,
        products_auto_csv=args.products_auto_csv,
        repo=args.repo,
        branch=args.branch,
        site_url=args.site_url,
        sheet_url=args.sheet_url,
    )
    print(md, end="")


if __name__ == "__main__":
    main()
