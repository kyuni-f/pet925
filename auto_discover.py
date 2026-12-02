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
from auto_collect_all import (
    WEIGHT_RE,
    _gemini_json,
    find_smallest_jan_with_gemini_grounding,
    product_image_url,
    validate_jan_with_rakuten,
)
from collect_from_names import (
    catalog_name,
    choose_smallest,
    maker_matches,
    product_jan,
    search_by_keyword,
    weight_grams,
)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
THEME_LIST = os.path.join(DATA_DIR, "theme_list.txt")
PRODUCT_CSV = os.path.join(DATA_DIR, "products.csv")
JAN_LIST = os.path.join(DATA_DIR, "jan_list.csv")
DEFAULT_THEME_LIMIT = 10
MAX_THEME_LIMIT = 20
_FULLWIDTH_DIGITS = str.maketrans("０１２３４５６７８９", "0123456789")
_MULTI_PACK_RE = re.compile(r"(?:[×xX✕]\s*\d+|\d+\s*(?:個|袋|缶|本|箱|パック)セット|まとめ買い|ケース販売|セット)")
_GENERIC_QUERY_TOKENS = {
    "犬", "犬用", "ドッグ", "ドッグフード", "猫", "猫用", "キャット", "キャットフード",
    "フード", "ドライ", "ドライフード", "ウェット", "食事療法食", "療法食", "総合栄養食",
}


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
各商品について、日本国内で流通する単品・最小容量（お試しサイズ）の13桁JANコードが検索で確認できた場合のみ jan に入れ、確認できない・不確かな場合は空文字 "" にしてください（推測・捏造は禁止）。

【テーマ】{theme}
【既存商品名（除外）】{", ".join(sorted(exclude_names)[:80]) or "なし"}

出力はJSONのみ:
{{
  "products":[
    {{"brand":"","name":"","jan":""}}
  ]
}}"""
    parsed, error = _gemini_json(
        prompt,
        use_grounding=True,
        fallback_without_grounding=True,
    )
    if not parsed:
        return [], error or "Gemini応答を読めませんでした"
    items = []
    for row in parsed.get("products") or []:
        if not isinstance(row, dict):
            continue
        brand = str(row.get("brand") or "").strip()
        name = str(row.get("name") or "").strip()
        jan = normalize_jan(row.get("jan") or "")
        if not (jan.isdigit() and len(jan) == 13):
            jan = ""
        if not name:
            continue
        if normalize_text(name) in exclude_names:
            continue
        items.append({"brand": brand, "name": name, "jan": jan})
        if len(items) >= candidate_limit:
            break
    return items, ""


def _meaningful_name_tokens(name, brand=""):
    cleaned = WEIGHT_RE.sub(" ", name or "")
    norm_brand = normalize_text(brand)
    tokens = []
    for part in re.split(r"[\s　・/／\-‐―()（）【】\[\],、]+", cleaned):
        token = normalize_text(part)
        if len(token) < 2 or token in _GENERIC_QUERY_TOKENS:
            continue
        if norm_brand and token == norm_brand:
            continue
        if token not in tokens:
            tokens.append(token)
    return tokens


def find_smallest_jan_via_rakuten(brand, name):
    """楽天 Product Search API だけで最小容量の13桁JANを探す（Gemini追加消費なし）。"""
    brand = (brand or "").strip()
    name = (name or "").strip()
    norm_brand = normalize_text(brand)
    norm_name = normalize_text(name)
    if brand and norm_brand and norm_brand not in norm_name:
        keyword = f"{brand} {name}".strip()
    else:
        keyword = name or brand

    products, err = search_by_keyword(keyword)
    if (not products) and brand and keyword != name and name:
        products, err = search_by_keyword(name)
    if err or not products:
        return "", err or "楽天で見つかりませんでした"

    picked, _reason, _ = choose_smallest(products, brand, name)
    if picked:
        jan = product_jan(picked)
        if jan:
            return jan, ""

    # choose_smallest の厳格一致で見つからない場合は、ブランド一致＋語句一致で最小容量を選ぶ
    tokens = _meaningful_name_tokens(name, brand)
    stripped_query = normalize_text(WEIGHT_RE.sub(" ", name))
    if norm_brand and stripped_query.startswith(norm_brand):
        stripped_query = stripped_query[len(norm_brand):]

    matched = []
    for product in products:
        pname = catalog_name(product)
        if not pname:
            continue
        if brand and not maker_matches(product, brand, pname):
            continue
        jan = product_jan(product)
        if not jan:
            continue
        norm_pname = normalize_text(pname)
        is_match = False
        if len(stripped_query) >= 4 and stripped_query in norm_pname:
            is_match = True
        elif tokens:
            hits = [tok for tok in tokens if tok in norm_pname]
            ratio = len(hits) / len(tokens)
            if ratio >= 0.6 and (len(hits) >= 2 or any(len(tok) >= 4 for tok in hits)):
                is_match = True
        if not is_match:
            continue
        grams = weight_grams(pname)
        is_multi = 1 if _MULTI_PACK_RE.search(pname) else 0
        has_img = 0 if product_image_url(product) else 1
        sort_grams = grams if grams is not None else float("inf")
        matched.append((is_multi, sort_grams, has_img, jan, pname))

    if matched:
        matched.sort(key=lambda item: (item[0], item[1], item[2], item[3]))
        return matched[0][3], ""
    return "", "楽天候補からJANを絞り込めませんでした"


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
            hinted_jan = product.get("jan") or ""
            candidate_names.add(normalize_text(name))
            print(f"    - [{pidx}] {brand} / {name}")

            jan = ""
            via = ""
            # 1) 初回リサーチで得たJANがあれば楽天で検証（Gemini追加消費なし）
            if hinted_jan:
                if hinted_jan in seen_jans:
                    print(f"      ⏭️ 重複JANを除外: {hinted_jan}")
                    continue
                verified, _verify_err = validate_jan_with_rakuten(brand, name, hinted_jan)
                if verified:
                    jan = hinted_jan
                    via = "初回JAN+楽天検証"

            # 2) 楽天キーワード検索で最小容量JANを特定（Gemini追加消費なし）
            if not jan:
                rak_jan, rak_err = find_smallest_jan_via_rakuten(brand, name)
                if rak_jan:
                    if rak_jan in seen_jans:
                        print(f"      ⏭️ 重複JANを除外: {rak_jan}")
                        continue
                    jan = rak_jan
                    via = "楽天検索"
                elif rak_err:
                    print(f"      [楽天検索] {rak_err}")

            # 3) 楽天だけで決まらない場合のみ Gemini Grounding にフォールバック
            if not jan:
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
                via = "Gemini補完"

            if jan in seen_jans:
                print(f"      ⏭️ 重複JANを除外: {jan}")
                continue
            seen_jans.add(jan)
            found_jans.append(jan)
            theme_added += 1
            print(f"      ✅ JAN: {jan} ({via}, {theme_added}/{target_count})")
            time.sleep(1.0)

    write_jan_list(JAN_LIST, found_jans)
    print(f"\n出力: {JAN_LIST} ({len(found_jans)}件)")


if __name__ == "__main__":
    main()
