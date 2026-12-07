#!/usr/bin/env python3
"""
data/products_auto.csv のうち承認済み（status = ok / publish / 公開 / 承認 等）の行を
data/products.csv へ統合（引っ越し）し、products_auto.csv を確認待ち専用に保つスクリプト。

使い方:
  python3 promote_approved_products.py
  python3 promote_approved_products.py --summary-json /tmp/promote_summary.json
"""

import argparse
import csv
import json
import os

from csv_to_json import PRODUCT_CSV, PRODUCTS_AUTO_CSV, is_approved_auto_status
from pet_utils import normalize_jan


DEFAULT_MAIN_FIELDS = [
    "name", "brand", "tags", "desc", "size", "jan",
    "img", "amz", "rak", "yah", "a8", "label", "promo",
    "amz_p", "rak_p", "yah_p", "exclude_tags",
]
DEFAULT_AUTO_FIELDS = ["status"] + DEFAULT_MAIN_FIELDS


def _sort_key_products(row):
    jan = normalize_jan(row.get("jan", ""))
    if jan and jan != "#" and jan.isdigit():
        return (0, jan)
    return (1, str(row.get("name") or ""))


def _read_csv_dicts(path, default_fields):
    if not path or not os.path.exists(path) or os.path.getsize(path) == 0:
        return list(default_fields), []
    with open(path, "r", encoding="utf-8-sig", errors="replace", newline="") as f:
        reader = csv.DictReader(f)
        fields = [c for c in (reader.fieldnames or []) if c is not None] or list(default_fields)
        rows = []
        for row in reader:
            clean = {k: (v if v is not None else "") for k, v in row.items() if k is not None}
            if not any(str(v).strip() for v in clean.values()):
                continue
            rows.append(clean)
    return fields, rows


def _write_csv_dicts(path, fieldnames, rows):
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def promote_approved_products(
    products_csv=PRODUCT_CSV,
    products_auto_csv=PRODUCTS_AUTO_CSV,
    summary_json_path=None,
    only_jans=None,
):
    """products_auto.csv の承認済み行を products.csv へ移動する。

    only_jans を渡すと、その JAN だけを統合対象にする（他の ok 行は auto 側に残す）。
    """
    main_fields, main_rows = _read_csv_dicts(products_csv, DEFAULT_MAIN_FIELDS)
    auto_fields, auto_rows = _read_csv_dicts(products_auto_csv, DEFAULT_AUTO_FIELDS)

    existing_main_jans = {
        normalize_jan(r.get("jan", ""))
        for r in main_rows
        if normalize_jan(r.get("jan", "")) not in ("", "#")
    }
    only_jan_set = None
    if only_jans is not None:
        only_jan_set = {
            normalize_jan(j)
            for j in only_jans
            if normalize_jan(j) not in ("", "#")
        }

    promoted = []
    skipped_duplicates = []
    remaining_auto_rows = []

    for row in auto_rows:
        name = (row.get("name") or "").strip()
        if not name or name.lower() == "name" or name == "商品名":
            continue

        if not is_approved_auto_status(row.get("status")):
            remaining_auto_rows.append(row)
            continue

        jan = normalize_jan(row.get("jan", ""))
        if only_jan_set is not None and jan not in only_jan_set:
            remaining_auto_rows.append(row)
            continue

        if jan and jan != "#" and jan in existing_main_jans:
            skipped_duplicates.append({"jan": jan, "name": name})
            continue

        main_row = {}
        for col in main_fields:
            val = row.get(col, "")
            if val == "" and col in ("amz", "rak", "yah", "a8", "img", "label", "promo", "exclude_tags", "amz_p", "yah_p", "size", "jan"):
                val = "#"
            elif val == "" and col == "rak_p":
                val = "0"
            main_row[col] = val

        main_rows.append(main_row)
        if jan and jan != "#":
            existing_main_jans.add(jan)
        promoted.append(main_row)

    changed = bool(promoted or skipped_duplicates)
    if changed:
        main_rows.sort(key=_sort_key_products)
        _write_csv_dicts(products_csv, main_fields, main_rows)
        _write_csv_dicts(products_auto_csv, auto_fields, remaining_auto_rows)

    summary = {
        "promoted": promoted,
        "skipped_duplicates": skipped_duplicates,
        "remaining_pending": len(remaining_auto_rows),
        "total_main_products": len(main_rows),
        "changed": changed,
    }

    if summary_json_path:
        parent = os.path.dirname(os.path.abspath(summary_json_path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(summary_json_path, "w", encoding="utf-8") as f:
            json.dump(summary, f, ensure_ascii=False, indent=2)

    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="data/products_auto.csv の承認済み（ok）行を data/products.csv へ自動統合します。"
    )
    parser.add_argument("--products-csv", default=PRODUCT_CSV)
    parser.add_argument("--products-auto-csv", default=PRODUCTS_AUTO_CSV)
    parser.add_argument("--summary-json", default="")
    parser.add_argument(
        "--only-jans",
        default="",
        help="カンマ区切りJAN。指定時はそのJANの承認済み行だけを統合する",
    )
    args = parser.parse_args(argv)

    only_jans = None
    if str(args.only_jans or "").strip():
        only_jans = [
            normalize_jan(part)
            for part in str(args.only_jans).replace(" ", ",").split(",")
            if normalize_jan(part) not in ("", "#")
        ]

    result = promote_approved_products(
        products_csv=args.products_csv,
        products_auto_csv=args.products_auto_csv,
        summary_json_path=args.summary_json or None,
        only_jans=only_jans,
    )
    if result["promoted"] or result["skipped_duplicates"]:
        print(
            f"products.csv へ {len(result['promoted'])}件を統合しました"
            + (f"（重複スキップ {len(result['skipped_duplicates'])}件）" if result["skipped_duplicates"] else "")
            + f" / products.csv 合計: {result['total_main_products']}件"
            + f" / products_auto.csv 残り確認待ち: {result['remaining_pending']}件"
        )
    else:
        print(
            f"承認済み（ok）の新規統合対象はありません"
            f"（products.csv: {result['total_main_products']}件 / products_auto.csv 確認待ち: {result['remaining_pending']}件）"
        )
    return 0


if __name__ == "__main__":
    main()
