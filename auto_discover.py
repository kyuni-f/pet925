#!/usr/bin/env python3
"""
テーマ一覧から未登録商品の最小容量JANを発見し、data/jan_list.csvへ書き出す。

使い方:
  python3 auto_discover.py
"""

import csv
import json
import os
import time
import requests

from pet_utils import normalize_jan, normalize_text, get_env_value, load_dict_rows
from auto_collect_all import find_smallest_jan_with_gemini_grounding

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
THEME_LIST = os.path.join(DATA_DIR, "theme_list.txt")
PRODUCT_CSV = os.path.join(DATA_DIR, "products.csv")
JAN_LIST = os.path.join(DATA_DIR, "jan_list.csv")
GEMINI_API_KEY = get_env_value("GEMINI_API_KEY")
GEMINI_MODEL = "gemini-2.5-flash"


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


def _extract_first_json(text):
    raw = (text or "").replace("```json", "").replace("```", "").strip()
    start = raw.find("{")
    end = raw.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        return json.loads(raw[start:end + 1])
    except (json.JSONDecodeError, ValueError):
        return None


def discover_products_by_theme(theme, exclude_names):
    if not GEMINI_API_KEY:
        return [], "GEMINI_API_KEY が未設定です"
    prompt = f"""あなたは日本国内のペットフード商品リサーチ担当です。
Google検索連携を使い、次のテーマに合う商品を最大20件挙げてください。
既存登録の商品名は候補から除外してください。

【テーマ】{theme}
【既存商品名（除外）】{", ".join(sorted(exclude_names)[:80]) or "なし"}

出力はJSONのみ:
{{
  "products":[
    {{"brand":"","name":""}}
  ]
}}"""
    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{GEMINI_MODEL}:generateContent?key={GEMINI_API_KEY}"
    )
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "tools": [{"google_search": {}}],
        "generationConfig": {"temperature": 0.2},
    }
    try:
        resp = requests.post(url, json=payload, timeout=45)
    except Exception as e:
        return [], f"Gemini通信エラー: {e}"
    if resp.status_code != 200:
        return [], f"Gemini API エラー {resp.status_code}"
    try:
        text = resp.json()["candidates"][0]["content"]["parts"][0]["text"]
    except (KeyError, IndexError, TypeError, ValueError):
        return [], "Gemini応答を読めませんでした"
    parsed = _extract_first_json(text)
    if not parsed:
        return [], "Gemini応答がJSON形式ではありません"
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
        print(f"\n[{idx}/{len(themes)}] {theme}")
        products, error = discover_products_by_theme(theme, candidate_names)
        if error:
            print(f"  ⚠️ {error}")
            continue
        if not products:
            print("  ⚠️ 候補商品が見つかりませんでした")
            continue
        print(f"  候補 {len(products)}件")
        for pidx, product in enumerate(products, start=1):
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
            print(f"      ✅ JAN: {jan}")
            time.sleep(1.5)

    write_jan_list(JAN_LIST, found_jans)
    print(f"\n出力: {JAN_LIST} ({len(found_jans)}件)")


if __name__ == "__main__":
    main()
