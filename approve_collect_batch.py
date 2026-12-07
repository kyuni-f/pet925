#!/usr/bin/env python3
"""
テーマ収集レポートに出た商品だけを承認（draft → ok）し、products.csv へ統合公開する。

他の確認待ち draft や、対象外の ok 行は触らない。

使い方:
  python3 approve_collect_batch.py
  python3 approve_collect_batch.py --batch-json data/last_collect_batch.json
  python3 approve_collect_batch.py --jans 4900000000001,4900000000002
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import unicodedata
from datetime import datetime, timezone

from csv_to_json import PRODUCT_CSV, PRODUCTS_AUTO_CSV, is_approved_auto_status
from pet_utils import normalize_jan
from promote_approved_products import DEFAULT_AUTO_FIELDS, promote_approved_products


DEFAULT_BATCH_JSON = os.path.join("data", "last_collect_batch.json")

# 明示的に保留・除外されている行はワンタップ公開の対象外
HELD_STATUSES = {
    "hold",
    "held",
    "skip",
    "skipped",
    "ng",
    "no",
    "保留",
    "見送り",
    "除外",
}


def _norm_status(raw):
    return unicodedata.normalize("NFKC", str(raw or "")).strip().lower()


def is_held_auto_status(raw_status):
    return _norm_status(raw_status) in HELD_STATUSES


def parse_jans_arg(raw):
    values = []
    for part in str(raw or "").replace("\n", ",").replace(" ", ",").split(","):
        jan = normalize_jan(part)
        if jan and jan != "#":
            values.append(jan)
    seen = set()
    out = []
    for jan in values:
        if jan not in seen:
            seen.add(jan)
            out.append(jan)
    return out


def extract_jans_from_batch(payload):
    if not isinstance(payload, dict):
        return []
    jans = list(payload.get("jans") or [])
    if not jans:
        for key in ("collected", "updated", "items"):
            for item in payload.get(key) or []:
                if isinstance(item, dict):
                    jans.append(item.get("jan", ""))
                else:
                    jans.append(item)
    return parse_jans_arg(",".join(str(j) for j in jans))


def load_batch_json(path):
    if not path or not os.path.exists(path):
        return None
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def build_collect_batch_payload(
    collect_summary=None,
    themes=None,
    run_id="",
    run_url="",
    created_at=None,
):
    collect_summary = collect_summary or {}
    collected = list(collect_summary.get("collected") or [])
    updated = list(collect_summary.get("updated") or [])
    items = []
    jans = []
    for kind, rows in (("collected", collected), ("updated", updated)):
        for row in rows:
            jan = normalize_jan((row or {}).get("jan", ""))
            if not jan or jan == "#":
                continue
            if jan not in jans:
                jans.append(jan)
            items.append(
                {
                    "jan": jan,
                    "name": (row or {}).get("name", ""),
                    "status": (row or {}).get("status", "draft") or "draft",
                    "kind": kind,
                }
            )
    return {
        "created_at": created_at or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "run_id": str(run_id or ""),
        "run_url": str(run_url or ""),
        "themes": list(themes or []),
        "jans": jans,
        "items": items,
        "collected_count": len(collected),
        "updated_count": len(updated),
    }


def write_collect_batch_json(path, payload):
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
        f.write("\n")
    return path


def _read_auto_rows(path):
    if not path or not os.path.exists(path) or os.path.getsize(path) == 0:
        return list(DEFAULT_AUTO_FIELDS), []
    with open(path, "r", encoding="utf-8-sig", errors="replace", newline="") as f:
        reader = csv.DictReader(f)
        fields = [c for c in (reader.fieldnames or []) if c is not None] or list(DEFAULT_AUTO_FIELDS)
        rows = []
        for row in reader:
            clean = {k: (v if v is not None else "") for k, v in row.items() if k is not None}
            if not any(str(v).strip() for v in clean.values()):
                continue
            rows.append(clean)
    return fields, rows


def _write_auto_rows(path, fieldnames, rows):
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def approve_collect_batch(
    jans=None,
    batch_json_path=None,
    products_csv=PRODUCT_CSV,
    products_auto_csv=PRODUCTS_AUTO_CSV,
    promote_summary_json_path=None,
    clear_batch_json=True,
):
    """指定JANだけ draft→ok にして、そのJANだけ promote する。"""
    requested = parse_jans_arg(",".join(jans or []))
    batch_payload = None
    resolved_batch_path = batch_json_path or DEFAULT_BATCH_JSON
    if not requested:
        batch_payload = load_batch_json(resolved_batch_path)
        requested = extract_jans_from_batch(batch_payload or {})

    if not requested:
        return {
            "requested_jans": [],
            "approved": [],
            "skipped_missing": [],
            "skipped_held": [],
            "already_approved": [],
            "promoted": [],
            "skipped_duplicates": [],
            "remaining_pending": 0,
            "total_main_products": 0,
            "changed": False,
            "error": "公開対象のJANがありません（--jans か data/last_collect_batch.json を指定してください）",
        }

    target = set(requested)
    fields, rows = _read_auto_rows(products_auto_csv)

    approved = []
    skipped_held = []
    already_approved = []
    found = set()

    for row in rows:
        jan = normalize_jan(row.get("jan", ""))
        if jan not in target:
            continue
        found.add(jan)
        name = (row.get("name") or "").strip()
        status = row.get("status", "")
        if is_approved_auto_status(status):
            already_approved.append({"jan": jan, "name": name, "status": status})
            continue
        if is_held_auto_status(status):
            skipped_held.append({"jan": jan, "name": name, "status": status})
            continue
        row["status"] = "ok"
        approved.append({"jan": jan, "name": name, "from_status": status or "draft"})

    skipped_missing = [{"jan": jan, "name": ""} for jan in requested if jan not in found]

    changed_status = bool(approved)
    if changed_status:
        _write_auto_rows(products_auto_csv, fields, rows)

    promote_jans = {item["jan"] for item in approved} | {item["jan"] for item in already_approved}

    promote_summary = {
        "promoted": [],
        "skipped_duplicates": [],
        "remaining_pending": sum(
            1
            for row in rows
            if (row.get("name") or "").strip()
            and not is_approved_auto_status(row.get("status"))
        ),
        "total_main_products": 0,
        "changed": False,
    }

    if promote_jans:
        promote_summary = promote_approved_products(
            products_csv=products_csv,
            products_auto_csv=products_auto_csv,
            summary_json_path=promote_summary_json_path,
            only_jans=promote_jans,
        )

    if clear_batch_json and os.path.exists(resolved_batch_path) and (
        approved or promote_summary.get("promoted")
    ):
        payload = batch_payload or load_batch_json(resolved_batch_path) or {}
        promoted_jans = {
            normalize_jan(r.get("jan", ""))
            for r in (promote_summary.get("promoted") or [])
        }
        remain_jans = [
            normalize_jan(j)
            for j in (payload.get("jans") or requested)
            if normalize_jan(j) not in promoted_jans and normalize_jan(j) not in ("", "#")
        ]
        payload["jans"] = remain_jans
        payload["items"] = [
            item
            for item in (payload.get("items") or [])
            if normalize_jan(item.get("jan", "")) not in promoted_jans
        ]
        payload["last_approved_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        write_collect_batch_json(resolved_batch_path, payload)

    return {
        "requested_jans": requested,
        "approved": approved,
        "skipped_missing": skipped_missing,
        "skipped_held": skipped_held,
        "already_approved": already_approved,
        "promoted": promote_summary.get("promoted") or [],
        "skipped_duplicates": promote_summary.get("skipped_duplicates") or [],
        "remaining_pending": promote_summary.get("remaining_pending", 0),
        "total_main_products": promote_summary.get("total_main_products", 0),
        "changed": bool(changed_status or promote_summary.get("changed")),
        "error": "",
    }


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="収集レポートに出たJANだけを承認して products.csv へ公開します。"
    )
    parser.add_argument("--jans", default="", help="カンマ区切りJAN（指定時はバッチJSONより優先）")
    parser.add_argument("--batch-json", default=DEFAULT_BATCH_JSON)
    parser.add_argument("--products-csv", default=PRODUCT_CSV)
    parser.add_argument("--products-auto-csv", default=PRODUCTS_AUTO_CSV)
    parser.add_argument("--promote-summary-json", default="")
    parser.add_argument(
        "--keep-batch-json",
        action="store_true",
        help="公開後も data/last_collect_batch.json を更新しない",
    )
    parser.add_argument(
        "--write-batch-from-summary",
        default="",
        help="収集サマリーJSONから data/last_collect_batch.json を書き出す（公開はしない）",
    )
    parser.add_argument("--themes-file", default="", help="--write-batch-from-summary 用テーマファイル")
    parser.add_argument("--run-id", default=os.environ.get("GITHUB_RUN_ID") or "")
    parser.add_argument("--run-url", default="")
    args = parser.parse_args(argv)

    if args.write_batch_from_summary:
        summary = load_batch_json(args.write_batch_from_summary) or {}
        themes = []
        if args.themes_file and os.path.exists(args.themes_file):
            with open(args.themes_file, "r", encoding="utf-8") as f:
                themes = [
                    line.strip()
                    for line in f
                    if line.strip() and not line.strip().startswith("#")
                ]
        run_url = args.run_url
        if not run_url:
            repo = os.environ.get("GITHUB_REPOSITORY") or ""
            server = (os.environ.get("GITHUB_SERVER_URL") or "https://github.com").rstrip("/")
            if repo and args.run_id:
                run_url = f"{server}/{repo}/actions/runs/{args.run_id}"
        payload = build_collect_batch_payload(
            collect_summary=summary,
            themes=themes,
            run_id=args.run_id,
            run_url=run_url,
        )
        write_collect_batch_json(args.batch_json, payload)
        print(
            f"バッチJSONを書き出しました: {args.batch_json} "
            f"（JAN {len(payload.get('jans') or [])}件）"
        )
        return 0

    result = approve_collect_batch(
        jans=parse_jans_arg(args.jans) or None,
        batch_json_path=args.batch_json,
        products_csv=args.products_csv,
        products_auto_csv=args.products_auto_csv,
        promote_summary_json_path=args.promote_summary_json or None,
        clear_batch_json=not args.keep_batch_json,
    )

    if result.get("error"):
        print(f"❌ {result['error']}")
        return 1

    print(
        f"対象JAN: {len(result['requested_jans'])}件 / "
        f"今回 ok 化: {len(result['approved'])}件 / "
        f"既に ok: {len(result['already_approved'])}件 / "
        f"保留スキップ: {len(result['skipped_held'])}件 / "
        f"見つからない: {len(result['skipped_missing'])}件"
    )
    if result["promoted"] or result["skipped_duplicates"]:
        print(
            f"products.csv へ {len(result['promoted'])}件を統合"
            + (
                f"（重複スキップ {len(result['skipped_duplicates'])}件）"
                if result["skipped_duplicates"]
                else ""
            )
            + f" / 公開中合計: {result['total_main_products']}件"
            + f" / 確認待ち残り: {result['remaining_pending']}件"
        )
    else:
        print("今回の統合対象はありませんでした。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
