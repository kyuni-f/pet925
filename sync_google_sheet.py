#!/usr/bin/env python3
"""
GitHub (data/products_auto.csv, data/products.csv) と Google スプレッドシート（Apps Script Webアプリ）
を双方向同期するスクリプト。

使い方:
  # GitHub -> Google スプレッドシートへ反映（テーマ収集時は未反映編集を守る merge_auto）
  python3 sync_google_sheet.py --mode push --sync-strategy merge_auto

  # GitHub -> Google スプレッドシートへ全体同期
  python3 sync_google_sheet.py --mode push --sync-strategy replace_auto

  # Google スプレッドシート -> data/products_auto.csv へ取り込み
  python3 sync_google_sheet.py --mode pull --require-config

必要な環境変数（.env または GitHub Secrets）:
  GOOGLE_SHEET_WEBHOOK_URL : Google Apps Script ウェブアプリの URL
  GOOGLE_SHEET_SYNC_TOKEN  : Apps Script の SYNC_TOKEN と一致させる合言葉
"""

import argparse
import csv
import os
import sys
import requests

from auto_collect_all import AUTO_FIELD_NAMES, FIELD_NAMES, PRODUCT_CSV, PRODUCTS_AUTO_CSV
from pet_utils import get_env_value


MAIN_DEFAULT_HEADER = list(FIELD_NAMES) + ["exclude_tags"]


def read_csv_table(path, default_header):
    """CSV を (header, rows) で読み込む。先頭0のJAN等を文字列のまま保持する。"""
    if not path or not os.path.exists(path) or os.path.getsize(path) == 0:
        return list(default_header), []

    with open(path, "r", encoding="utf-8-sig", errors="replace", newline="") as f:
        reader = csv.reader(f)
        try:
            raw_header = next(reader)
        except StopIteration:
            return list(default_header), []

        header = [str(col or "").strip() for col in raw_header]
        if not header:
            header = list(default_header)

        rows = []
        width = len(header)
        for raw_row in reader:
            if not any(str(cell or "").strip() for cell in raw_row):
                continue
            padded = [str(cell or "") for cell in raw_row[:width]]
            if len(padded) < width:
                padded.extend([""] * (width - len(padded)))
            rows.append(padded)
    return header, rows


def normalize_auto_rows(header, rows, target_fields=AUTO_FIELD_NAMES):
    """スプレッドシートから取得した表を data/products_auto.csv 用の辞書リストへ正規化する。"""
    clean_header = [str(col or "").strip() for col in (header or [])]
    required = {"status", "name", "jan"}
    missing = required - set(clean_header)
    if missing:
        raise ValueError(f"スプレッドシートの必須列が不足しています: {', '.join(sorted(missing))}")

    col_index = {col: idx for idx, col in enumerate(clean_header)}
    normalized = []
    for raw_row in rows or []:
        if not isinstance(raw_row, (list, tuple)):
            continue
        def _cell(col_name):
            idx = col_index.get(col_name)
            if idx is None or idx >= len(raw_row):
                return ""
            return str(raw_row[idx] if raw_row[idx] is not None else "").strip()

        name = _cell("name")
        if not name or name.lower() == "name" or name == "商品名":
            continue

        row_dict = {}
        for field in target_fields:
            val = _cell(field)
            if field == "status":
                val = val or "draft"
            elif field in ("amz", "rak", "yah", "a8", "img", "label", "promo", "exclude_tags", "amz_p", "yah_p", "size", "jan"):
                val = val if val != "" else "#"
            elif field == "rak_p":
                val = val if val != "" else "0"
            row_dict[field] = val
        normalized.append(row_dict)
    return normalized


def write_auto_csv(path, row_dicts, fieldnames=AUTO_FIELD_NAMES):
    """正規化済み辞書リストを UTF-8 (BOM付き) CSV として保存する。"""
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(fieldnames), extrasaction="ignore")
        writer.writeheader()
        writer.writerows(row_dicts)


def _post_gas_json(webhook_url, payload, timeout=30):
    resp = requests.post(
        webhook_url,
        json=payload,
        timeout=timeout,
        allow_redirects=True,
    )
    if resp.status_code != 200:
        raise RuntimeError(f"Google Apps Script 応答エラー: HTTP {resp.status_code}")
    try:
        data = resp.json()
    except ValueError as exc:
        snippet = (resp.text or "")[:200].replace("\n", " ")
        raise RuntimeError(f"Google Apps Script からJSON以外が返されました: {snippet}") from exc
    if not isinstance(data, dict) or not data.get("ok"):
        err = data.get("error") if isinstance(data, dict) else str(data)
        raise RuntimeError(f"Google Apps Script 同期エラー: {err or 'unknown error'}")
    return data


def push_to_sheet(
    webhook_url,
    sync_token,
    products_auto_csv=PRODUCTS_AUTO_CSV,
    products_csv=PRODUCT_CSV,
    strategy="merge_auto",
    timeout=30,
):
    auto_header, auto_rows = read_csv_table(products_auto_csv, AUTO_FIELD_NAMES)
    main_header, main_rows = read_csv_table(products_csv, MAIN_DEFAULT_HEADER)

    payload = {
        "action": "sync_from_github",
        "token": sync_token,
        "strategy": strategy,
        "products_auto_header": auto_header,
        "products_auto_rows": auto_rows,
        "products_header": main_header,
        "products_rows": main_rows,
    }
    return _post_gas_json(webhook_url, payload, timeout=timeout)


def pull_from_sheet(
    webhook_url,
    sync_token,
    products_auto_csv=PRODUCTS_AUTO_CSV,
    timeout=30,
):
    data = _post_gas_json(
        webhook_url,
        {"action": "export_auto", "token": sync_token},
        timeout=timeout,
    )
    header = data.get("header")
    rows = data.get("rows")
    if not isinstance(header, list) or not isinstance(rows, list):
        raise RuntimeError("スプレッドシート応答に header / rows が含まれていません。")

    normalized = normalize_auto_rows(header, rows, target_fields=AUTO_FIELD_NAMES)
    write_auto_csv(products_auto_csv, normalized, fieldnames=AUTO_FIELD_NAMES)
    return {
        "ok": True,
        "row_count": len(normalized),
        "output_csv": products_auto_csv,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="GitHub CSV と Google スプレッドシート（Apps Script）を同期します。"
    )
    parser.add_argument("--mode", choices=("push", "pull"), required=True)
    parser.add_argument(
        "--sync-strategy",
        choices=("merge_auto", "replace_auto"),
        default="merge_auto",
        help="push時の同期方式: merge_auto（新着のみ先頭追加・シート編集保持）または replace_auto（全体上書き）",
    )
    parser.add_argument("--products-auto-csv", default=PRODUCTS_AUTO_CSV)
    parser.add_argument("--products-csv", default=PRODUCT_CSV)
    parser.add_argument(
        "--require-config",
        action="store_true",
        help="未設定時にスキップせずエラー終了する",
    )
    args = parser.parse_args(argv)

    webhook_url = (get_env_value("GOOGLE_SHEET_WEBHOOK_URL") or "").strip()
    sync_token = (get_env_value("GOOGLE_SHEET_SYNC_TOKEN") or "").strip()

    if not webhook_url or not sync_token:
        msg = (
            "Google スプレッドシート連携が未設定です"
            "（GOOGLE_SHEET_WEBHOOK_URL / GOOGLE_SHEET_SYNC_TOKEN）。"
        )
        if args.require_config:
            print(f"エラー: {msg}", file=sys.stderr)
            print("設定手順は docs/GOOGLE_SHEETS_SETUP.md を参照してください。", file=sys.stderr)
            sys.exit(1)
        print(f"スキップ: {msg}")
        return 0

    if args.mode == "push":
        result = push_to_sheet(
            webhook_url=webhook_url,
            sync_token=sync_token,
            products_auto_csv=args.products_auto_csv,
            products_csv=args.products_csv,
            strategy=args.sync_strategy,
        )
        print(
            f"Google スプレッドシートへ同期しました (strategy={args.sync_strategy}, "
            f"auto={result.get('auto_rows', '?')}件, existing={result.get('existing_rows', '?')}件)"
        )
    else:
        result = pull_from_sheet(
            webhook_url=webhook_url,
            sync_token=sync_token,
            products_auto_csv=args.products_auto_csv,
        )
        print(
            f"Google スプレッドシートから {result['output_csv']} へ取り込みました "
            f"({result['row_count']}件)"
        )
    return 0


if __name__ == "__main__":
    main()
