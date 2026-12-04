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
    get_gemini_call_count,
    get_gemini_max_calls_per_run,
    is_gemini_call_limit_reached,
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
# 「イヌリン」等の原材料名での誤判定を避けるため、単独の「イヌ」は区切り文字または「イヌ用」等で判定する
_DOG_SPECIES_RE = re.compile(
    r"犬|ドッグ|パピー|ワンチャン|ワンコ|イヌ用|コイヌ|ケイナイン|"
    r"(?:^|[\s・/／\-‐―()（）【】\[\],、])イヌ(?:$|[\s・/／\-‐―()（）【】\[\],、])|"
    r"(?<![a-z])(?:dog|dogs|puppy|canine)(?![a-z])"
)
_CAT_SPECIES_RE = re.compile(
    r"猫|キャット|キトン|ネコ|ニャン|フィーライン|"
    r"(?<![a-z])(?:cat|cats|kitten|feline)(?![a-z])"
)
_CARE_FEATURE_GROUPS = (
    ("毛玉", "ヘアボール", "ヘアーボール"),
    ("腎臓", "リナール", "キドニー"),
    ("尿路", "尿石", "ユリナリー", "ストルバイト"),
    ("皮膚", "スキン", "ダーマ", "被毛"),
    ("避妊", "去勢", "ステアライズド"),
    ("グレインフリー", "穀物不使用", "穀類不使用"),
    ("デンタル", "歯石", "歯垢", "オーラル"),
    ("関節", "モビリティ"),
    ("消化", "胃腸", "お腹", "センシティブ"),
)


def detect_species(text):
    """テキストから対象動物種 ('dog' / 'cat' / '') を判定する。両方含む場合は '' を返す。"""
    norm = normalize_text(text)
    if not norm:
        return ""
    has_dog = bool(_DOG_SPECIES_RE.search(norm))
    has_cat = bool(_CAT_SPECIES_RE.search(norm))
    if has_dog and not has_cat:
        return "dog"
    if has_cat and not has_dog:
        return "cat"
    return ""


def resolve_target_species(theme="", name=""):
    """テーマまたは候補商品名から対象動物種 ('dog' / 'cat' / '') を決める。"""
    theme_species = detect_species(theme)
    if theme_species:
        return theme_species
    return detect_species(name)


def has_opposite_species(text, target_species):
    """target_species ('dog' or 'cat') に対して逆の動物種が明記されている場合は True。"""
    if target_species not in ("dog", "cat"):
        return False
    candidate_species = detect_species(text)
    return bool(candidate_species and candidate_species != target_species)


def _compact_norm(text):
    norm = normalize_text(text)
    return re.sub(r"[\s・/／\-‐―()（）【】\[\],、&＆]+", "", norm)


def _care_features_match(query_name, candidate_name):
    """候補商品名に明確なケア目的語がある場合、楽天候補にも同グループの語が含まれることを要求する。"""
    q_norm = normalize_text(query_name)
    c_norm = normalize_text(candidate_name)
    for group in _CARE_FEATURE_GROUPS:
        norm_group = tuple(normalize_text(term) for term in group)
        if any(term in q_norm for term in norm_group):
            if not any(term in c_norm for term in norm_group):
                return False
    return True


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
次のテーマに合う日本国内で流通する定番・人気商品を、楽天カタログ照合の予備候補も含めて必ず{candidate_limit}件前後挙げてください（最終的な採用目標は{target_count}件です。テーマ内に「3件」等の記載があっても候補リストは多めに{candidate_limit}件出力してください）。
既存登録の商品名は候補から除外してください。
name には容量（1kg、500g等）や「ドライ」「食事療法食」などの補足語を入れず、短いシリーズ名・商品名にしてください。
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
    for part in re.split(r"[\s　・/／\-‐―()（）【】\[\],、&＆]+", cleaned):
        token = normalize_text(part)
        if len(token) < 2 or token in _GENERIC_QUERY_TOKENS:
            continue
        if norm_brand and token == norm_brand:
            continue
        if token not in tokens:
            tokens.append(token)
    return tokens


def _build_rakuten_search_queries(brand, name, target_species=""):
    """楽天 Product Search API の仕様（1文字語は400・多語ANDで0件になりやすい）に合わせて検索語を段階生成する。"""
    brand = (brand or "").strip()
    cleaned_name = WEIGHT_RE.sub(" ", name or "")
    norm_brand = normalize_text(brand)
    species_kw = "猫用" if target_species == "cat" else ("犬用" if target_species == "dog" else "")

    raw_parts = []
    for part in re.split(r"[\s　()（）【】\[\],、]+", cleaned_name):
        p = part.strip()
        if len(p) < 2:
            continue
        norm_p = normalize_text(p)
        if norm_p in _GENERIC_QUERY_TOKENS:
            continue
        if norm_brand and norm_p == norm_brand:
            continue
        if p not in raw_parts:
            raw_parts.append(p)

    queries = []

    def _add(q):
        q = re.sub(r"\s+", " ", (q or "").strip())
        # 1文字トークンを除去して楽天400エラーを防ぐ
        safe_tokens = [tok for tok in q.split(" ") if len(tok) >= 2]
        if not safe_tokens:
            return
        safe_q = " ".join(safe_tokens)
        if safe_q not in queries:
            queries.append(safe_q)

    if raw_parts:
        first_three = " ".join(raw_parts[:3])
        if len(raw_parts) == 1 and species_kw:
            _add(f"{brand} {first_three} {species_kw}" if brand else f"{first_three} {species_kw}")
        _add(f"{brand} {first_three}" if brand else first_three)
        if len(raw_parts) >= 2:
            first_two = " ".join(raw_parts[:2])
            if species_kw:
                _add(f"{brand} {first_two} {species_kw}" if brand else f"{first_two} {species_kw}")
            _add(f"{brand} {first_two}" if brand else first_two)
            if brand and len(raw_parts[1]) >= 2:
                _add(f"{brand} {raw_parts[1]} {species_kw}".strip())
        # 最も特徴的な長めの語句1〜2個で再検索（別種混入を防ぐため動物種語を添える）
        by_len = sorted(raw_parts, key=len, reverse=True)
        if brand and by_len and len(by_len[0]) >= 3:
            _add(f"{brand} {by_len[0]} {species_kw}".strip())
        elif len(by_len) >= 2:
            _add(f"{by_len[0]} {by_len[1]} {species_kw}".strip())
    elif brand:
        _add(f"{brand} {species_kw}".strip())
    return queries


def find_smallest_jan_via_rakuten(brand, name, theme=""):
    """楽天 Product Search API だけで最小容量の13桁JANを探す（Gemini追加消費なし）。"""
    brand = (brand or "").strip()
    name = (name or "").strip()
    target_species = resolve_target_species(theme=theme, name=name)

    if theme and has_opposite_species(name, detect_species(theme)):
        return "", "テーマと逆の動物種の候補のため除外しました"

    queries = _build_rakuten_search_queries(brand, name, target_species=target_species)
    species_ok_products = []
    any_raw_products = False
    last_err = ""
    for qidx, keyword in enumerate(queries):
        if qidx > 0:
            time.sleep(1.2)
        products, err = search_by_keyword(keyword)
        if err:
            last_err = err
            continue
        if not products:
            continue
        any_raw_products = True
        filtered = []
        for product in products:
            pname = catalog_name(product)
            species_blob = pname if detect_species(pname) else f"{pname} {product.get('brandName') or ''}"
            if has_opposite_species(species_blob, target_species):
                continue
            filtered.append(product)
        if filtered:
            species_ok_products = filtered
            break

    if not any_raw_products:
        return "", last_err or "楽天で見つかりませんでした"
    if not species_ok_products:
        return "", "対象動物種に一致する楽天候補がありませんでした"

    picked, _reason, _ = choose_smallest(species_ok_products, brand, name)
    if picked:
        jan = product_jan(picked)
        if jan:
            return jan, ""

    # choose_smallest の厳格一致で見つからない場合は、ブランド一致＋語句一致で最小容量を選ぶ
    tokens = _meaningful_name_tokens(name, brand)
    stripped_query = _compact_norm(WEIGHT_RE.sub(" ", name))
    compact_brand = _compact_norm(brand)
    if compact_brand and stripped_query.startswith(compact_brand):
        stripped_query = stripped_query[len(compact_brand):]

    matched = []
    for product in species_ok_products:
        pname = catalog_name(product)
        if not pname:
            continue
        if brand and not maker_matches(product, brand, pname):
            continue
        jan = product_jan(product)
        if not jan:
            continue
        if not _care_features_match(name, pname):
            continue
        compact_pname = _compact_norm(pname)
        is_match = False
        if len(stripped_query) >= 4 and stripped_query in compact_pname:
            is_match = True
        elif tokens:
            compact_tokens = [_compact_norm(tok) for tok in tokens if _compact_norm(tok)]
            hits = [tok for tok in compact_tokens if tok in compact_pname]
            if len(compact_tokens) >= 2:
                ratio = len(hits) / len(compact_tokens)
                # 複数語ある場合はシリーズ名等の1語一致のみを許可せず、2語以上かつ過半数一致を要求する
                if len(hits) >= 2 and ratio >= 0.5:
                    is_match = True
            elif len(compact_tokens) == 1:
                if len(hits) == 1 and len(hits[0]) >= 4:
                    is_match = True
        if not is_match:
            continue
        grams = weight_grams(pname)
        is_multi = 1 if _MULTI_PACK_RE.search(pname) else 0
        cand_species = detect_species(pname)
        species_rank = 0 if (not target_species or cand_species == target_species) else 1
        has_img = 0 if product_image_url(product) else 1
        sort_grams = grams if grams is not None else float("inf")
        matched.append((is_multi, species_rank, sort_grams, has_img, jan, pname))

    if matched:
        matched.sort(key=lambda item: (item[0], item[1], item[2], item[3], item[4]))
        return matched[0][4], ""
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

    print(f"テーマ {len(themes)}件を処理します（Gemini API 呼び出し上限: 最大 {get_gemini_max_calls_per_run()}回/実行）")
    for idx, theme in enumerate(themes, start=1):
        if is_gemini_call_limit_reached():
            print(
                f"\n🛑 Gemini API 呼び出し上限に達したため、残りのテーマ処理を終了します "
                f"({get_gemini_call_count()}/{get_gemini_max_calls_per_run()}回)"
            )
            break
        target_count = parse_theme_limit(theme)
        theme_species = detect_species(theme)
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
            if pidx > 1:
                time.sleep(1.2)
            brand = product["brand"]
            name = product["name"]
            hinted_jan = product.get("jan") or ""
            candidate_names.add(normalize_text(name))
            print(f"    - [{pidx}] {brand} / {name}")

            target_species = resolve_target_species(theme=theme, name=name)
            if has_opposite_species(name, theme_species):
                print(f"      ⏭️ テーマと逆の動物種の候補を除外: {name}")
                continue

            jan = ""
            via = ""
            # 1) 初回リサーチで得たJANがあれば楽天で検証（Gemini追加消費なし）
            if hinted_jan:
                if hinted_jan in seen_jans:
                    print(f"      ⏭️ 重複JANを除外: {hinted_jan}")
                    continue
                verified, _verify_err = validate_jan_with_rakuten(brand, name, hinted_jan)
                if verified:
                    if has_opposite_species(verified.get("name") or "", target_species):
                        print(f"      ⏭️ 楽天検証結果が逆の動物種のため除外: {verified.get('name')}")
                    else:
                        jan = hinted_jan
                        via = "初回JAN+楽天検証"

            # 2) 楽天キーワード検索で最小容量JANを特定（Gemini追加消費なし）
            if not jan:
                rak_jan, rak_err = find_smallest_jan_via_rakuten(brand, name, theme=theme)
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
                if is_gemini_call_limit_reached():
                    print(
                        f"      🛑 Gemini API 呼び出し上限のため Gemini補完をスキップします "
                        f"({get_gemini_call_count()}/{get_gemini_max_calls_per_run()}回)"
                    )
                    continue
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
                if has_opposite_species(found.get("product_name") or "", target_species):
                    print(f"      ⏭️ Gemini補完結果が逆の動物種のため除外: {found.get('product_name')}")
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
    print(f"\n📊 Gemini API 呼び出し回数: {get_gemini_call_count()}/{get_gemini_max_calls_per_run()}回")
    print(f"出力: {JAN_LIST} ({len(found_jans)}件)")


if __name__ == "__main__":
    main()
