#!/usr/bin/env python3
"""
テーマ一覧から未登録商品の最小容量JANを発見し、data/jan_list.csvへ書き出す。

使い方:
  python3 auto_discover.py
"""

import csv
import os
import re
import time

from pet_utils import normalize_jan, normalize_text, load_dict_rows
from auto_collect_all import _gemini_json, find_smallest_jan_with_gemini_grounding

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
THEME_LIST = os.path.join(DATA_DIR, "theme_list.txt")
PRODUCT_CSV = os.path.join(DATA_DIR, "products.csv")
JAN_LIST = os.path.join(DATA_DIR, "jan_list.csv")
DEFAULT_THEME_LIMIT = 10
MAX_THEME_LIMIT = 20
_FULLWIDTH_DIGITS = str.maketrans("０１２３４５６７８９", "0123456789")


def parse_theme_limit(theme, default=DEFAULT_THEME_LIMIT, max_limit=MAX_THEME_LIMIT):
    text = (theme or "").translate(_FULLWIDTH_DIGITS)
    match = re.search(r"(\d+)\s*(?:件|商品|個|つ|点)", text)
    if not match:
        return default
    try:
        value = int(match.group(1))
    except ValueError:
        return default
    return max(1, min(value, max_limit))


def load_themes(path):
    themes = []
    if not os.path.exists(path):
        return themes
    with open(path, "r", encoding="utf-8") as f:
        for raw in f:
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            themes.append(line)
    return themes


def load_existing_products():
    existing_jans = set()
    existing_names = set()
    for row in load_dict_rows(PRODUCT_CSV):
        jan = normalize_jan(row.get("jan", ""))
        if jan.isdigit() and len(jan) == 13:
            existing_jans.add(jan)
        name = normalize_text(row.get("name", ""))
        if name:
            existing_names.add(name)
    return existing_jans, existing_names


def discover_products_by_theme(theme, exclude_names, target_count=DEFAULT_THEME_LIMIT):
    candidate_limit = min(max(target_count * 2 + 4, 8), MAX_THEME_LIMIT)
    prompt = f"""あなたは日本国内のペットフード商品リサーチ担当です。
Google検索連携を使い、次のテーマに合う日本国内で流通する定番・人気商品を最大{candidate_limit}件挙げてください（目標採用数は{target_count}件）。
既存登録の商品名は候補から除外してください。

【テーマ】{theme}
【既存商品名（除外）】{", ".join(sorted(exclude_names)[:80]) or "なし"}

出力はJSONのみ:
{{
  "products":[
    {{"brand":"","name":""}}
  ]
}}"""
    parsed, error = _gemini_json(prompt, use_grounding=True)
    if not parsed:
        return [], error or "Gemini応答を読めませんでした"
    items = []
    for row in parsed.get("products") or []:
        if not isinstance(row, dict):
            continue
        brand = str(row.get("brand") or "").strip()
        name = str(row.get("name") or "").strip()
        if not name:
            continue
        if normalize_text(name) in exclude_names:
            continue
        items.append({"brand": brand, "name": name})
        if len(items) >= candidate_limit:
            break
    return items, ""


def write_jan_list(path, jans):
    with open(path, "w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        for jan in jans:
            writer.writerow([jan])


def main():
    themes = load_themes(THEME_LIST)
    if not themes:
        print("テーマが無いため終了します。")
        write_jan_list(JAN_LIST, [])
        return

    existing_jans, existing_names = load_existing_products()
    found_jans = []
    seen_jans = set(existing_jans)
    candidate_names = set(existing_names)

    print(f"テーマ {len(themes)}件を処理します")
    for idx, theme in enumerate(themes, start=1):
        target_count = parse_theme_limit(theme)
        print(f"\n[{idx}/{len(themes)}] {theme}（目標 {target_count}件）")
        products, error = discover_products_by_theme(theme, candidate_names, target_count=target_count)
        if error:
            print(f"  ⚠️ {error}")
            continue
        if not products:
            print("  ⚠️ 候補商品が見つかりませんでした")
            continue
        print(f"  候補 {len(products)}件")
        theme_added = 0
        for pidx, product in enumerate(products, start=1):
            if theme_added >= target_count:
                print(f"  🎯 目標 {target_count}件に達したため、このテーマを終了します")
                break
            brand = product["brand"]
            name = product["name"]
            candidate_names.add(normalize_text(name))
            print(f"    - [{pidx}] {brand} / {name}")
            found = find_smallest_jan_with_gemini_grounding(
                brand,
                name,
                exclude_jans=seen_jans,
                exclude_names=candidate_names,
            )
            jan = found.get("jan") or ""
            if not jan:
                print(f"      ⚠️ JAN未特定: {found.get('reason') or '不明'}")
                continue
            if jan in seen_jans:
                print(f"      ⏭️ 重複JANを除外: {jan}")
                continue
            seen_jans.add(jan)
            found_jans.append(jan)
            theme_added += 1
            print(f"      ✅ JAN: {jan} ({theme_added}/{target_count})")
            time.sleep(1.0)

    write_jan_list(JAN_LIST, found_jans)
    print(f"\n出力: {JAN_LIST} ({len(found_jans)}件)")


if __name__ == "__main__":
    main()
