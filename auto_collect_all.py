#!/usr/bin/env python3
"""
JANコードリストから全自動で products.csv 行を生成する統合スクリプト。

使い方:
  python3 auto_collect_all.py jan_list.csv
  python3 auto_collect_all.py jan_list.csv --img-only

ワークフロー:
  1. Product Search API v2 → 商品名・画像・メーカー名・説明文・価格を一発取得
  2. 名前は取れたが画像が無い場合、画像だけ Item Search → 兄弟SKU → Yahoo の順で補完
  3. 取得できなければ Item Search API にフォールバック（商品名ごと）
  4. 楽天の商品説明が無い、または薄いときは Gemini + Google検索連携で公式情報を探す
  5. 公式情報を根拠に、50〜70字の説明文と tags.csv 由来タグを生成する
  6. 食い違い・失敗は collect_review.txt に出す
  7. products.csv に追記

  --img-only: 既存行の img 列だけ更新する。名前・説明・タグは触らない。

注意:
  GEMINI_API_KEY が .env に設定されている場合、説明文とタグの自動生成が有効になります。
  設定がない場合でも、楽天APIから取得できる情報だけで products.csv は完成します（タグはrules.csvベース）。
"""

import argparse
import csv
import os
import sys
import time
import re
import json
import unicodedata
import random
import urllib.error
import urllib.request
import requests
from difflib import SequenceMatcher
from urllib.parse import unquote, urlparse

from desc_helper import fetch_url_facts
from pet_utils import (
    normalize_text,
    normalize_jan,
    compact_norm,
    detect_species,
    resolve_target_species,
    has_opposite_species,
    care_features_match,
    get_env_value,
    load_dict_rows,
    RAKUTEN_REQUEST_HEADERS,
    RAKUTEN_PRODUCT_SEARCH_V2_URL,
    RAKUTEN_ITEM_SEARCH_URL,
    YAHOO_SHOPPING_SEARCH_URL,
)

# ─────────────────────────────────────────────
# 設定
# ─────────────────────────────────────────────
DATA_DIR = 'data'
PRODUCT_CSV = os.path.join(DATA_DIR, 'products.csv')
PRODUCTS_AUTO_CSV = os.path.join(DATA_DIR, 'products_auto.csv')
TAG_CSV = os.path.join(DATA_DIR, 'tags.csv')
RULE_CSV = os.path.join(DATA_DIR, 'rules.csv')
IMAGE_SHOP_CSV = os.path.join(DATA_DIR, 'image_shops.csv')

FIELD_NAMES = ['name', 'brand', 'tags', 'desc', 'size', 'jan', 'img', 'amz', 'rak', 'yah', 'a8', 'label', 'promo', 'amz_p', 'rak_p', 'yah_p']
AUTO_FIELD_NAMES = ['status'] + FIELD_NAMES + ['exclude_tags']

# 既存JANが見つかった場合でも、この項目だけは自動取得結果で上書き更新する
# （amz/yah/label/promo/size/amz_p/yah_p などの手動編集項目は既存値を保持する）
# a8 は merge_into_existing で、未設定のときだけ公式URLを入れる
AUTO_UPDATE_FIELDS = ['name', 'brand', 'tags', 'desc', 'img', 'rak', 'rak_p']

_WEIGHT_DECIMAL_TRANS = str.maketrans("．｡。․﹒", ".....")
WEIGHT_RE = re.compile(
    r'[0-9０-９]+(?:(?:[,，][0-9０-９]{3})*(?:[.．｡。․﹒][0-9０-９]+)?)'
    r'\s*(?:[kｋ][gｇ]|㎏|[gｇ])'
    r'(?!(?![xXｘＸ]\s*[0-9０-９])[a-zA-Zａ-ｚＡ-Ｚ])',
    re.I,
)
SHOP_JUNK_RE = re.compile(r'【[^】]*】|\[[^\]]*\]')
SIBLING_GENERIC_TOKENS = {
    normalize_text(t) for t in (
        'ロイヤルカナン', 'royalcanin', 'royal', 'canin',
        'ドッグフード', 'キャットフード', 'ドライフード', 'ドライ',
        '正規品', 'フード', '犬用', '猫用', '成犬用', '成猫用',
        '子犬用', '子猫用', '中高齢犬用', '中・高齢犬用', '中高齢猫用',
        'ジッパー付き', 'プレミアムフード', 'shn', 'lhn', 'ccn',
        '小型犬用', '超小型犬', '超小型犬~小型犬用', '超小型犬〜小型犬用',
        '生後10ヵ月齢以上', '生後10ヵ月以上', '減量したい犬用',
        '健康な尿を維持したい犬用',
    )
}

# ─────────────────────────────────────────────
# 設定読み込み（.env読み込みの実処理は pet_utils.get_env_value に共通化）
# ─────────────────────────────────────────────
RAKUTEN_APP_ID = get_env_value("RAKUTEN_APP_ID")
RAKUTEN_ACCESS_KEY = get_env_value("RAKUTEN_ACCESS_KEY")
GEMINI_API_KEY = get_env_value("GEMINI_API_KEY")
YAHOO_CLIENT_ID = get_env_value("YAHOO_CLIENT_ID")
DEFAULT_GEMINI_MODEL = "gemini-3.1-flash-lite"
GEMINI_FALLBACK_MODELS = (
    "gemini-3.1-flash-lite",
    "gemini-3.5-flash-lite",
    "gemini-3.5-flash",
    "gemini-2.5-flash-lite",
    "gemini-2.5-flash",
)
GEMINI_MAX_FALLBACK_MODELS = 3
DEFAULT_GEMINI_MAX_CALLS_PER_RUN = 10


def _parse_str_env(name, default):
    raw = get_env_value(name)
    if raw is None or str(raw).strip() == "":
        return default
    return str(raw).strip()


def _parse_int_env(name, default, min_value=0):
    raw = get_env_value(name)
    if raw is None or str(raw).strip() == "":
        return default
    try:
        value = int(str(raw).strip())
    except ValueError:
        return default
    return max(min_value, value)


GEMINI_MODEL = _parse_str_env("GEMINI_MODEL", DEFAULT_GEMINI_MODEL)
GEMINI_MAX_CALLS_PER_RUN = _parse_int_env(
    "GEMINI_MAX_CALLS_PER_RUN",
    DEFAULT_GEMINI_MAX_CALLS_PER_RUN,
    min_value=0,
)
GEMINI_COPY_BATCH_SIZE = 5
OFFICIAL_PAGE_LIMIT = 2
OFFICIAL_TEXT_LIMIT = 2400
PAGE_TEXT_LIMIT = 12000
GEMINI_RETRY_WAIT_SECONDS = 4
GEMINI_429_WAIT_SECONDS = 15
GEMINI_MIN_INTERVAL_SECONDS = 6.5
_LAST_GEMINI_CALL_AT = 0.0
_GEMINI_CALL_COUNT = 0
_GEMINI_LIMIT_LOGGED = False
_EXHAUSTED_GEMINI_MODELS = set()
_GROUNDING_QUOTA_EXHAUSTED = False
_DISCOVERED_GEMINI_MODELS = None
GEMINI_JSON_CACHE = {}


def get_gemini_call_count():
    return _GEMINI_CALL_COUNT


def get_gemini_max_calls_per_run():
    return GEMINI_MAX_CALLS_PER_RUN


def remaining_gemini_calls():
    return max(0, GEMINI_MAX_CALLS_PER_RUN - _GEMINI_CALL_COUNT)


def is_gemini_call_limit_reached():
    return _GEMINI_CALL_COUNT >= GEMINI_MAX_CALLS_PER_RUN


def reset_gemini_runtime_state():
    """Gemini の実行時状態（呼び出し回数・キャッシュ・モデル除外状態）を初期化する。"""
    global _LAST_GEMINI_CALL_AT, _GEMINI_CALL_COUNT, _GEMINI_LIMIT_LOGGED
    global _GROUNDING_QUOTA_EXHAUSTED, _DISCOVERED_GEMINI_MODELS
    _LAST_GEMINI_CALL_AT = 0.0
    _GEMINI_CALL_COUNT = 0
    _GEMINI_LIMIT_LOGGED = False
    _EXHAUSTED_GEMINI_MODELS.clear()
    _GROUNDING_QUOTA_EXHAUSTED = False
    _DISCOVERED_GEMINI_MODELS = None
    GEMINI_JSON_CACHE.clear()


def _log_gemini_call_limit_once():
    global _GEMINI_LIMIT_LOGGED
    msg = (
        f"Gemini API 呼び出し上限に達しました "
        f"({_GEMINI_CALL_COUNT}/{GEMINI_MAX_CALLS_PER_RUN}回)"
    )
    if not _GEMINI_LIMIT_LOGGED:
        _GEMINI_LIMIT_LOGGED = True
        print(f"    🛑 {msg} → これ以上のGemini呼び出しを安全に停止します")
    return msg
DESC_MIN_LEN = 48
DESC_MAX_LEN = 72
DESC_BANNED_TERMS = (
    "膀胱炎",
    "腎臓病",
    "健康寿命",
    "治療",
    "完治",
    "必ず",
    "絶対",
    "圧倒的",
    "高品質",
    "first class",
)
# モール・SNS・百科・検索リダイレクト。公式判定から外すだけで、メーカーのドメインは先に登録しない。
MALL_HOST_SUFFIXES = (
    "rakuten.co.jp",
    "amazon.co.jp",
    "amazon.com",
    "amazon.jp",
    "yahoo.co.jp",
    "mercari.com",
    "kakaku.com",
    "wowma.jp",
    "qoo10.jp",
    "instagram.com",
    "facebook.com",
    "x.com",
    "twitter.com",
    "youtube.com",
    "google.com",
    "googleapis.com",
    "vertexaisearch.cloud.google.com",
    "wikipedia.org",
)
# 公式商品ページ（a8）として採用しない画像・静的アセットの拡張子
STATIC_ASSET_EXTENSIONS = (
    ".png",
    ".jpg",
    ".jpeg",
    ".jpe",
    ".jfif",
    ".gif",
    ".webp",
    ".svg",
    ".svgz",
    ".ico",
    ".bmp",
    ".avif",
    ".apng",
    ".tif",
    ".tiff",
    ".heic",
    ".heif",
    ".css",
    ".js",
    ".mjs",
    ".cjs",
    ".map",
    ".woff",
    ".woff2",
    ".ttf",
    ".otf",
    ".eot",
    ".mp4",
    ".webm",
    ".mov",
    ".avi",
    ".mp3",
    ".wav",
    ".ogg",
    ".json",
    ".xml",
    ".zip",
)
_NON_PAGE_CONTENT_TYPE_PREFIXES = (
    "image/",
    "audio/",
    "video/",
    "font/",
    "text/css",
    "text/javascript",
    "application/javascript",
    "application/x-javascript",
    "application/octet-stream",
)

# ─────────────────────────────────────────────
# マスターCSV読み込み（normalize_text / normalize_jan は pet_utils.py で共有）
# ─────────────────────────────────────────────
def load_rules_map():
    """rules.csv から {タグID: [キーワードリスト]} を読み込む"""
    rules = {}
    for row in load_dict_rows(RULE_CSV):
        tag = (row.get('tag') or '').strip()
        kw_str = (row.get('keywords') or '').strip()
        if tag and kw_str:
            kws = [normalize_text(k) for k in kw_str.replace(',', ' ').split() if k]
            rules[tag] = kws
    return rules

def load_allowed_tags():
    """tags.csv から許可タグセットを読み込む"""
    allowed = set()
    # rules.csv のタグも許可
    rules = load_rules_map()
    allowed.update(normalize_text(t) for t in rules.keys())
    # tags.csv の key
    for row in load_dict_rows(TAG_CSV):
        key = (row.get('key') or '').strip()
        if key:
            allowed.add(normalize_text(key))
    return allowed


def load_tag_catalog_text():
    """
    tags.csv から「key:日本語名」の一覧テキストを作る（Geminiへのタグ選択プロンプト用）。
    ここに載っているキーだけをAIに選ばせることで、tags.csvに無い野良タグが生まれるのを防ぐ。
    """
    lines = []
    for row in load_dict_rows(TAG_CSV):
        key = (row.get('key') or '').strip()
        name = (row.get('name') or '').strip()
        if key:
            key_norm = normalize_text(key)
            # 表示名の「子犬・子猫」「成犬・成猫」は、犬と猫の両方という意味ではない。
            if key_norm == "puppy":
                name = "子犬または子猫。本文が犬なら子犬、猫なら子猫。両方には付けない"
            elif key_norm == "adult":
                name = "成犬または成猫。本文が犬なら成犬、猫なら成猫。両方には付けない"
            lines.append(f"{key_norm}:{name}")
    return "\n".join(lines)

def clean_image_url(url):
    if not url or not isinstance(url, str):
        return None
    url = url.strip()
    if not url.startswith('http'):
        return None
    return re.sub(r"\?_ex=.*$", "", url)


def is_catalog_image(url):
    return bool(url) and 'r.r10s.jp' in url


def load_preferred_image_shop_scores():
    """
    image_shops.csv の行順を、Item Search で r.r10s.jp の次に選ぶ優先にする。
    1行目が90点、次が89点。ファイルが無い・空なら加点しない。
    """
    scores = {}
    index = 0
    for row in load_dict_rows(IMAGE_SHOP_CSV):
        shop = (row.get('shop') or '').strip().lower()
        if not shop or shop in scores:
            continue
        # サムネイル(40)より上。50件を超える分は41点で同点。
        scores[shop] = max(41, 90 - index)
        index += 1
    return scores


PREFERRED_IMAGE_SHOP_SCORE = load_preferred_image_shop_scores()


def score_image_url(url):
    if not url or not str(url).startswith('http'):
        return -1
    lower = url.lower()
    if 'r.r10s.jp' in lower:
        return 100
    if 'thumbnail.image.rakuten.co.jp' in lower:
        return 40
    if 'yimg.jp' in lower:
        return 20
    return 10


def item_shop_code(item):
    """出品のショップID。Item Search の shopCode を優先する。"""
    if not isinstance(item, dict):
        return ""
    code = item.get("shopCode") or item.get("shopcode") or ""
    if isinstance(code, str) and code.strip():
        return code.strip().lower()
    item_code = item.get("itemCode") or item.get("itemcode") or ""
    if isinstance(item_code, str) and ":" in item_code:
        return item_code.split(":", 1)[0].strip().lower()
    return ""


def score_item_image(item, url):
    """r.r10s.jp が最優先。無ければ指定ショップ、それ以外は URL の点数。"""
    score = score_image_url(url)
    if score >= 100:
        return score
    shop_score = PREFERRED_IMAGE_SHOP_SCORE.get(item_shop_code(item))
    if shop_score is None:
        return score
    return shop_score


def pick_better_image(old, new):
    """既存のカタログ画像を、店画像や空値で潰さない。"""
    old = old if old and old != '#' else None
    new = new if new and new != '#' else None
    if is_catalog_image(new):
        return new
    if is_catalog_image(old):
        return old
    return new or old


def product_image_url(product):
    return clean_image_url(
        product.get("mediumImageUrl") or product.get("smallImageUrl") or product.get("imageUrl")
    )


def unwrap_product_entry(entry):
    if not isinstance(entry, dict):
        return None
    product = entry.get("Product", entry)
    return product if isinstance(product, dict) else None


def pick_product(products, jan, exact_only=False):
    """JAN一致の製品を優先し、その中で画像があるものを選ぶ。exact_only=False のときのみ先頭へフォールバック。"""
    parsed = [p for p in (unwrap_product_entry(e) for e in products) if p]
    if not parsed:
        return None
    norm_jan = normalize_jan(jan)
    exact = [p for p in parsed if normalize_jan(p.get("productCode") or "") == norm_jan]
    pool = exact if exact_only else (exact or parsed[:1])
    if not pool:
        return None
    pool.sort(key=lambda p: 1 if product_image_url(p) else 0, reverse=True)
    return pool[0]


def product_to_result(product):
    if not product:
        return None
    return {
        "productCode": normalize_jan(product.get("productCode") or ""),
        "name": product.get("productName") or product.get("productTitle") or product.get("title"),
        "makerName": product.get("makerName"),
        "brandName": product.get("brandName"),
        "description": product.get("productDescription") or product.get("explanation") or product.get("productCaption"),
        "catalogPrice": product.get("catalogPrice") or product.get("price"),
        "image": product_image_url(product),
    }


def extract_item_images(item):
    urls = []
    direct = clean_image_url(item.get("image_url") or item.get("imageUrl"))
    if direct:
        urls.append(direct)
    for key in ("medium_image_urls", "mediumImageUrls"):
        urls_list = item.get(key)
        if not isinstance(urls_list, list):
            continue
        for entry in urls_list:
            if isinstance(entry, dict):
                cleaned = clean_image_url(entry.get("imageUrl") or entry.get("image_url"))
            else:
                cleaned = clean_image_url(entry)
            if cleaned:
                urls.append(cleaned)
    return urls


def sibling_family_key(name):
    text = SHOP_JUNK_RE.sub(' ', name or '')
    text = WEIGHT_RE.sub(' ', text)
    text = normalize_text(text)
    tokens = [
        t for t in text.split()
        if t not in SIBLING_GENERIC_TOKENS and not t.startswith('rcdb')
    ]
    # スペース有無のゆれ（ライト ウェイト ケア vs ライトウェイトケア）を吸収
    return ''.join(tokens)


def sibling_life_stage(name):
    text = normalize_text(name or '')
    if re.search(r'パピー|子犬|幼犬|puppy', text):
        return 'puppy'
    if re.search(r'シニア|高齢|8\+|8＋|senior', text):
        return 'senior'
    if re.search(r'アダルト|成犬|成猫|adult', text):
        return 'adult'
    return ''


def find_sibling_image(jan, name, rows, min_ratio=0.82):
    """容量違いなど、同じラインのカタログ画像を借りる。"""
    key = sibling_family_key(name)
    if len(key) < 8:
        return None
    stage = sibling_life_stage(name)
    best_img = None
    best_ratio = 0
    for row in rows:
        other_jan = normalize_jan(row.get('jan', ''))
        if not other_jan or other_jan == jan:
            continue
        img = (row.get('img') or '').strip()
        if not is_catalog_image(img):
            continue
        other_key = sibling_family_key(row.get('name') or '')
        if len(other_key) < 8:
            continue
        other_stage = sibling_life_stage(row.get('name') or '')
        if stage and other_stage and stage != other_stage:
            continue
        ratio = SequenceMatcher(None, key, other_key).ratio()
        if ratio > best_ratio:
            best_ratio = ratio
            best_img = img
    if best_ratio >= min_ratio:
        return best_img
    return None


# ─────────────────────────────────────────────
# 楽天 Product Search API v2（全情報取得）
# ─────────────────────────────────────────────
def _get_with_retry(url, params, headers, timeout, label, jan, retries=1):
    """429 のときだけ待って1回やり直す。"""
    resp = requests.get(url, params=params, headers=headers, timeout=timeout)
    if resp.status_code == 429 and retries > 0:
        print(f"  ⚠️ {label} レート制限: JAN {jan} → 8秒待って再試行")
        time.sleep(8)
        return _get_with_retry(url, params, headers, timeout, label, jan, retries - 1)
    return resp


def _product_search_request(jan, use_product_code):
    params = {
        "applicationId": RAKUTEN_APP_ID.strip(),
        "accessKey": RAKUTEN_ACCESS_KEY.strip(),
        "format": "json",
    }
    if use_product_code:
        params["productCode"] = jan
    else:
        params["keyword"] = jan
        params["hits"] = 30
    return _get_with_retry(
        RAKUTEN_PRODUCT_SEARCH_V2_URL,
        params,
        RAKUTEN_REQUEST_HEADERS,
        10,
        "Product Search API",
        jan,
    )


def fetch_product_search_v2(jan, exact_jan_only=False):
    """
    楽天Product Search API (v2) から全情報を一度に取得する。
    戻り値: {
      "productCode": "13桁JAN",
      "name": "商品名",
      "makerName": "メーカー名",
      "brandName": "ブランド名",
      "description": "商品説明文",
      "catalogPrice": 価格(数値),
      "image": "画像URL"
    } または None
    """
    if not RAKUTEN_APP_ID or not RAKUTEN_ACCESS_KEY or not jan or jan == '#':
        return None
    try:
        resp = _product_search_request(jan, use_product_code=True)
        product = None
        if resp.status_code == 200:
            data = resp.json()
            products = data.get("Products") or []
            if isinstance(products, list) and products:
                product = pick_product(products, jan, exact_only=exact_jan_only)
        elif resp.status_code == 429:
            print(f"  ⚠️ Product Search API レート制限: JAN {jan}")
            return None
        elif resp.status_code not in (400, 404):
            print(f"  ⚠️ Product Search API エラー {resp.status_code}: JAN {jan}")

        if not product:
            resp = _product_search_request(jan, use_product_code=False)
            if resp.status_code == 200:
                data = resp.json()
                products = data.get("Products") or []
                if isinstance(products, list) and products:
                    product = pick_product(products, jan, exact_only=exact_jan_only)
            elif resp.status_code == 429:
                print(f"  ⚠️ Product Search API レート制限: JAN {jan}")
                return None
            elif resp.status_code != 200:
                print(f"  ⚠️ Product Search API エラー {resp.status_code}: JAN {jan}")
                return None

        result = product_to_result(product)
        if result and result.get("name"):
            return result
    except Exception as e:
        print(f"  ❌ Product Search API 通信エラー: {e} (JAN: {jan})")
    return None

# ─────────────────────────────────────────────
# 楽天 Item Search API（フォールバック用）
# ─────────────────────────────────────────────
def fetch_item_search(jan):
    """
    楽天Item Search API。Product Search API で取得できなかった場合のフォールバック。
    画像ありの出品を最大10件見て、r.r10s.jp、指定ショップ、その他の順に選ぶ。
    戻り値: {"name": ..., "image": ..., "url": ...} または None
    """
    if not RAKUTEN_APP_ID or not RAKUTEN_ACCESS_KEY or not jan or jan == '#':
        return None
    url = RAKUTEN_ITEM_SEARCH_URL
    params = {
        "applicationId": RAKUTEN_APP_ID.strip(),
        "accessKey": RAKUTEN_ACCESS_KEY.strip(),
        "keyword": jan,
        "hits": 10,
        "imageFlag": 1,
        "format": "json",
        "formatVersion": 2
    }
    try:
        resp = _get_with_retry(
            url, params, RAKUTEN_REQUEST_HEADERS, 10, "Item Search API", jan
        )
        if resp.status_code == 200:
            data = resp.json()
            items = data.get("items") or data.get("Items", [])
            best = None
            best_score = -1
            for entry in items:
                item = entry.get("Item") if isinstance(entry, dict) and "Item" in entry else entry
                if not isinstance(item, dict):
                    continue
                images = extract_item_images(item)
                if not images:
                    continue
                img_url = max(images, key=lambda image: score_item_image(item, image))
                score = score_item_image(item, img_url)
                if score > best_score:
                    best_score = score
                    best = {
                        "name": item.get("itemName") or item.get("name"),
                        "image": img_url,
                        "url": item.get("itemUrl")
                    }
                    if score >= 100:
                        break
            return best
        elif resp.status_code == 429:
            print(f"  ⚠️ Item Search API レート制限: JAN {jan}")
        else:
            print(f"  ⚠️ Item Search API エラー {resp.status_code}: JAN {jan}")
    except Exception as e:
        print(f"  ❌ Item Search API 通信エラー: {e} (JAN: {jan})")
    return None


def resolve_better_image(jan, name, current_image, rows, try_item=True, try_yahoo=True):
    """
    カタログ画像が無いときだけ、Item Search → 兄弟SKU → Yahoo の順で補完する。
    商品名は変えない。
    """
    image = current_image if current_image and current_image != '#' else None
    if is_catalog_image(image):
        return image

    if try_item:
        time.sleep(1.5)
        item_data = fetch_item_search(jan)
        if item_data and item_data.get("image"):
            candidate = item_data["image"]
            if not image or score_image_url(candidate) > score_image_url(image):
                image = candidate
                print(f"    画像補完 (Item Search): {image[:50]}...")
        if is_catalog_image(image):
            return image

    sibling = find_sibling_image(jan, name, rows)
    if sibling:
        print(f"    画像補完 (兄弟SKU): {sibling[:50]}...")
        return sibling

    if try_yahoo and not image:
        yahoo_data = fetch_yahoo_shopping(jan)
        if yahoo_data and yahoo_data.get("image"):
            image = yahoo_data["image"]
            print(f"    画像補完 (Yahoo): {image[:50]}...")
    return image


def apply_sibling_images(rows):
    """書き出し前に、まだ欠けている img を兄弟SKUのカタログ画像で埋める。"""
    filled = 0
    for row in rows:
        img = (row.get('img') or '').strip()
        if img and img != '#':
            continue
        jan = normalize_jan(row.get('jan', ''))
        name = row.get('name') or ''
        sibling = find_sibling_image(jan, name, rows)
        if sibling:
            row['img'] = sibling
            filled += 1
            print(f"  🧩 兄弟SKU画像: JAN {jan} ← {sibling[:50]}...")
    return filled

# ─────────────────────────────────────────────
# Yahoo!ショッピング API（フォールバック用）
# ─────────────────────────────────────────────
def fetch_yahoo_shopping(jan):
    """Yahoo!ショッピングAPIから商品名と画像を取得"""
    if not YAHOO_CLIENT_ID or not jan or jan == '#':
        return None
    url = YAHOO_SHOPPING_SEARCH_URL
    params = {"appid": YAHOO_CLIENT_ID.strip(), "jan_code": jan, "results": 1}
    try:
        resp = requests.get(url, params=params, timeout=10)
        if resp.status_code == 200:
            data = resp.json()
            hits = data.get("hits", [])
            if hits and isinstance(hits, list):
                first = hits[0]
                if isinstance(first, dict):
                    img_obj = first.get("image", {})
                    img_url = img_obj.get("medium") or img_obj.get("small")
                    if img_url:
                        img_url = img_url.replace("/i/c/", "/i/g/").replace("/i/d/", "/i/g/")
                    return {
                        "name": first.get("name"),
                        "image": clean_image_url(img_url),
                        "url": first.get("url")
                    }
    except Exception as e:
        pass  # フォールバックなのでエラーは表示しない
    return None

# ─────────────────────────────────────────────
# 公式情報探索で使う共通関数
# ─────────────────────────────────────────────
def _host_of(url):
    host = (urlparse(url).hostname or "").lower().rstrip(".")
    if host.startswith("www."):
        host = host[4:]
    return host


def is_mall_url(url):
    """モール・SNS・百科は公式候補にしない。"""
    host = _host_of(url)
    if not host:
        return True
    return any(host == suffix or host.endswith("." + suffix) for suffix in MALL_HOST_SUFFIXES)


def is_static_asset_url(url):
    """画像やCSS/JS/フォント等の静的アセットURLなら True（大文字小文字・クエリ・フラグメント含む）。"""
    clean = _http_url(url)
    if not clean:
        return False
    parsed = urlparse(clean)
    path = unquote(parsed.path or "").strip().lower().rstrip("/")
    if not path:
        return False
    return path.endswith(STATIC_ASSET_EXTENSIONS)


def _is_non_page_content_type(content_type):
    ctype = str(content_type or "").split(";", 1)[0].strip().lower()
    if not ctype:
        return False
    return ctype.startswith(_NON_PAGE_CONTENT_TYPE_PREFIXES)


def is_valid_official_url(url):
    """公式商品ページ（a8）として採用可能なURLなら True。モールURLおよび画像・静的アセットURLは除外。"""
    clean = _http_url(url)
    if not clean:
        return False
    if is_mall_url(clean):
        return False
    if is_static_asset_url(clean):
        return False
    return True


_OFFICIAL_URL_DEAD_STATUSES = {400, 404, 410, 451}
_OFFICIAL_URL_SOFT_BLOCK_STATUSES = {401, 403, 429}


_OFFICIAL_URL_BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
)
_OFFICIAL_URL_NOT_FOUND_MARKERS = (
    "ページが見つかりません",
    "お探しのページ",
    "ご指定のページ",
    "page not found",
    "404 not found",
    "this page does not exist",
)


def _body_looks_like_not_found(text):
    sample = (text or "").lower()
    if not sample:
        return False
    if any(marker.lower() in sample for marker in _OFFICIAL_URL_NOT_FOUND_MARKERS):
        return True
    # Next.js 等のソフト404は本文に "404" と「見つかり」が同時に出ることがある
    return "404" in sample and "見つかり" in sample


def _classify_official_fetch(status, final_url, content_type, body):
    """採用する最終URL、不採用なら空文字、遮断で別経路を試すなら None。"""
    status = int(status or 0)
    if status in _OFFICIAL_URL_DEAD_STATUSES or status >= 500:
        return ""
    if _is_non_page_content_type(content_type):
        return ""
    if not is_valid_official_url(final_url):
        return ""
    if _body_looks_like_not_found(body):
        return ""
    if 200 <= status < 300:
        return final_url
    if status in _OFFICIAL_URL_SOFT_BLOCK_STATUSES:
        return None
    return ""


def _fetch_official_with_urllib(url, timeout, user_agent):
    """公式ページの生死確認は、標準ライブラリで開く。"""
    req = urllib.request.Request(
        url,
        headers={"User-Agent": user_agent, "Accept": "text/html"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read(12000)
            final_url = _http_url(resp.geturl()) or url
            content_type = resp.headers.get("Content-Type") or ""
            status = int(getattr(resp, "status", 200) or 200)
    except urllib.error.HTTPError as exc:
        raw = exc.read(12000) if getattr(exc, "fp", None) else b""
        final_url = _http_url(getattr(exc, "url", "") or url) or url
        content_type = (exc.headers.get("Content-Type") if exc.headers else "") or ""
        status = int(exc.code or 0)
    except Exception:
        return None
    if isinstance(raw, bytes):
        body = raw.decode("utf-8", "replace")
    else:
        body = str(raw or "")
    return status, final_url, content_type, body


def probe_official_page_url(url, timeout=8):
    """
    公式ページとして到達可能なURLなら最終URLを返す。
    ページの生死は Python 標準ライブラリで確認する。404/410 と不存在ページは不採用。
    403 だけの応答はページがある証拠にしない。
    """
    clean = _http_url(url)
    if not clean or not is_valid_official_url(clean):
        return ""

    user_agents = (
        "Mozilla/5.0 (compatible; pet925-link-check/1.0)",
        _OFFICIAL_URL_BROWSER_UA,
    )
    saw_block = False
    for user_agent in user_agents:
        fetched = _fetch_official_with_urllib(clean, timeout, user_agent)
        if not fetched:
            continue
        verdict = _classify_official_fetch(*fetched)
        if verdict:
            return verdict
        if verdict == "":
            return ""
        saw_block = True
    if saw_block:
        return ""
    return ""


def official_search_query(product_name):
    """容量と宣伝括弧を外した商品名に「公式」を足す。JANは検索に使わない。"""
    name = SHOP_JUNK_RE.sub(" ", product_name or "")
    name = WEIGHT_RE.sub(" ", name)
    name = re.sub(r"\s+", " ", name).strip()
    if not name:
        return ""
    return f"{name} 公式"


def _http_url(value):
    url = (value or "").strip()
    if url.startswith("http://") or url.startswith("https://"):
        return url
    return ""


def fetch_page_excerpt(url, product_name=""):
    """商品名のあとの説明段落を返す。画面先頭のメニューは渡さない。"""
    try:
        text = fetch_url_facts(url, limit=PAGE_TEXT_LIMIT)
    except Exception as e:
        print(f"  ⚠️ ページを開けませんでした: {e}")
        return ""
    return focus_product_excerpt(text, product_name)


def focus_product_excerpt(text, product_name=""):
    """商品説明の段落から、関連商品が始まる手前までを抜き出す。"""
    body = (text or "").strip()
    if not body:
        return ""
    name = re.sub(r"\s+", " ", official_search_query(product_name).replace("公式", "")).strip()
    start = _excerpt_start(body, name)
    end = len(body)
    for marker in ("関連商品", "この商品を見た人", "最近チェックした商品", "販売元", "現在の体重"):
        idx = body.find(marker, start + 1)
        if idx != -1:
            end = min(end, idx)
    # スラッシュの直前にある「オリジン」「アカナ」も残す。
    return body[max(0, start - 8):min(end, start + OFFICIAL_TEXT_LIMIT)].strip()


def _product_tokens(name):
    """商品名から、ページ上の商品見出しを探す語を取り出す。"""
    stop = {"アカナ", "オリジン", "acana", "orijen", "pet", "フード", "レシピ"}
    folded = (name or "").replace("＆", "&")
    tokens = []
    for part in re.split(r"[\s・/&]+", folded):
        part = part.strip()
        if len(part) < 2 or part.casefold() in stop:
            continue
        tokens.append(part)
    return tokens


def _excerpt_start(body, name):
    folded = body.replace("＆", "&")
    tokens = _product_tokens(name)
    for marker in (" / ドッグフード", " / キャットフード"):
        pos = 0
        while True:
            idx = folded.find(marker, pos)
            if idx == -1:
                break
            window = folded[idx:idx + 90]
            if any(token in window for token in tokens):
                return idx
            pos = idx + len(marker)
    folded_name = (name or "").replace("＆", "&")
    hits = []
    if len(folded_name) >= 2:
        pos = 0
        while True:
            idx = folded.find(folded_name, pos)
            if idx == -1:
                break
            hits.append(idx)
            pos = idx + max(len(folded_name), 1)
    anchor = None
    for idx in hits:
        window = folded[idx:idx + 900]
        if any(hint in window for hint in ("原材料", "穀類", "穀物", "主原料", "新鮮")):
            anchor = idx
            break
    if anchor is None and hits:
        anchor = hits[0]
    if anchor is None:
        for needle in ("穀類不使用", "穀物不使用", "原材料"):
            idx = body.find(needle)
            if idx != -1:
                return max(0, idx - 80)
        return 0
    for marker in (" / ドッグフード", " / キャットフード"):
        pos = body.rfind(marker, 0, anchor)
        if pos != -1 and anchor - pos < 500:
            return pos
    return max(0, anchor - 280)


def align_species_tags(tags, source_text):
    """
    本文に猫と無いのに cat は残さない。犬も同じ。
    片方だけ書いてあるときは、その動物タグが落ちていれば足す。
    """
    text = source_text or ""
    has_dog = any(word in text for word in ("犬", "ドッグ", "わんこ", "子犬"))
    has_cat = any(word in text for word in ("猫", "キャット", "ねこ", "子猫"))
    kept = list(tags)
    if has_dog and not has_cat:
        kept = [tag for tag in kept if tag != "cat"]
        if "dog" not in kept:
            kept.append("dog")
    elif has_cat and not has_dog:
        kept = [tag for tag in kept if tag != "dog"]
        if "cat" not in kept:
            kept.append("cat")
    elif not has_dog and not has_cat:
        kept = [tag for tag in kept if tag not in ("dog", "cat")]
    return kept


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


def _parse_retry_after_seconds(resp, default_wait):
    wait = float(default_wait)
    try:
        header = (resp.headers or {}).get("Retry-After")
        if header is not None:
            wait = max(wait, float(str(header).strip()))
    except (TypeError, ValueError):
        pass
    try:
        details = (resp.json().get("error") or {}).get("details") or []
        for item in details:
            if not isinstance(item, dict):
                continue
            delay = str(item.get("retryDelay") or "").strip()
            match = re.match(r"^(\d+(?:\.\d+)?)s$", delay)
            if match:
                wait = max(wait, float(match.group(1)) + 1.0)
    except Exception:
        pass
    return min(wait, 65.0)


def _extract_grounding_chunks(data):
    chunks = []
    try:
        candidates = data.get("candidates") or []
        metadata = (candidates[0] if candidates else {}).get("groundingMetadata") or {}
        for chunk in metadata.get("groundingChunks") or []:
            if not isinstance(chunk, dict):
                continue
            web = chunk.get("web") or {}
            uri = _http_url(str(web.get("uri") or ""))
            title = str(web.get("title") or "").strip()
            if uri:
                chunks.append((uri, title))
    except Exception:
        return []
    return chunks


def _looks_like_mall_title(title):
    text = (title or "").strip().lower()
    if not text:
        return False
    return any(suffix in text for suffix in MALL_HOST_SUFFIXES)


def _resolve_grounding_url(url):
    clean = _http_url(url)
    if not clean:
        return ""
    host = _host_of(clean)
    if host == "vertexaisearch.cloud.google.com" or host.endswith(".vertexaisearch.cloud.google.com"):
        try:
            resp = requests.get(
                clean,
                allow_redirects=True,
                timeout=8,
                stream=True,
                headers={"User-Agent": "Mozilla/5.0"},
            )
            final_url = _http_url(resp.url)
            status = int(getattr(resp, "status_code", 0) or 0)
            content_type = (resp.headers or {}).get("Content-Type") or ""
            resp.close()
            if status in _OFFICIAL_URL_DEAD_STATUSES or status >= 500:
                return ""
            if _is_non_page_content_type(content_type):
                return ""
            return final_url
        except Exception:
            return ""
    return clean


def _pick_official_url(direct_urls, grounding_chunks=None, max_resolve=4):
    seen = set()
    for raw in direct_urls or []:
        url = _http_url(str(raw or ""))
        if not url or url in seen:
            continue
        seen.add(url)
        if not is_valid_official_url(url):
            continue
        probed = probe_official_page_url(url)
        if probed:
            return probed

    resolved_attempts = 0
    for uri, title in grounding_chunks or []:
        if not uri or uri in seen:
            continue
        seen.add(uri)
        if _looks_like_mall_title(title):
            continue
        candidate = ""
        if is_valid_official_url(uri):
            candidate = uri
        else:
            host = _host_of(uri)
            if host == "vertexaisearch.cloud.google.com" or host.endswith(".vertexaisearch.cloud.google.com"):
                if resolved_attempts >= max_resolve:
                    continue
                resolved_attempts += 1
                candidate = _resolve_grounding_url(uri)
        if candidate and is_valid_official_url(candidate):
            probed = probe_official_page_url(candidate)
            if probed:
                return probed
    return ""


def _trim_description(text, max_len=DESC_MAX_LEN, hard_fit=False):
    cleaned = re.sub(r"\s+", " ", (text or "").strip())
    if len(cleaned) <= max_len:
        return cleaned
    clipped = cleaned[:max_len]
    for sep in ("。", "！", "？", "!", "?"):
        cut = clipped.rfind(sep)
        if cut >= DESC_MIN_LEN - 1:
            return clipped[:cut + 1].strip()
    if hard_fit:
        for sep in ("、", " ", "　", "・", "／", "/"):
            cut = clipped.rfind(sep)
            if cut >= DESC_MIN_LEN:
                return clipped[:cut].strip()
        return clipped.strip()
    # 句点で切れない長文はリトライ判定のために元の長さを残す
    return cleaned


_GEMINI_MODEL_EXCLUDE_TOKENS = (
    "image",
    "audio",
    "tts",
    "live",
    "native",
    "robotics",
    "computer",
    "embedding",
    "customtools",
    "thinking",
    "vision",
)


def _gemini_model_sort_key(name):
    low = (name or "").lower()
    if low == "gemini-3.1-flash-lite":
        tier = 0
    elif low.startswith("gemini-3.1-flash-lite"):
        tier = 1
    elif "flash-lite" in low and ("3." in low or "3-" in low):
        tier = 2
    elif "flash" in low and ("3." in low or "3-" in low):
        tier = 3
    elif low.startswith("gemini-2.5-flash-lite"):
        tier = 4
    elif low == "gemini-2.5-flash":
        tier = 5
    elif low.startswith("gemini-2.5-flash"):
        tier = 6
    elif low.startswith("gemini-2.0-flash-lite"):
        tier = 7
    elif low.startswith("gemini-2.0-flash"):
        tier = 8
    elif "flash-lite" in low:
        tier = 9
    else:
        tier = 10
    is_exp = 1 if ("exp" in low or "preview" in low) else 0
    return (tier, is_exp, low)


def _discover_available_gemini_models():
    """Gemini /v1beta/models を1回だけ照会し、利用可能な flash / lite モデル一覧を返す。"""
    global _DISCOVERED_GEMINI_MODELS
    if _DISCOVERED_GEMINI_MODELS is not None:
        return list(_DISCOVERED_GEMINI_MODELS)
    if not GEMINI_API_KEY:
        _DISCOVERED_GEMINI_MODELS = []
        return []
    url = f"https://generativelanguage.googleapis.com/v1beta/models?key={GEMINI_API_KEY}&pageSize=100"
    found = []
    try:
        resp = requests.get(url, timeout=15)
        if resp.status_code == 200:
            data = resp.json() or {}
            for entry in data.get("models") or []:
                if not isinstance(entry, dict):
                    continue
                methods = entry.get("supportedGenerationMethods") or []
                if "generateContent" not in methods:
                    continue
                raw_name = str(entry.get("name") or "")
                short = raw_name.split("/")[-1].strip()
                low = short.lower()
                if not low.startswith("gemini-"):
                    continue
                if "flash" not in low and "lite" not in low:
                    continue
                if any(tok in low for tok in _GEMINI_MODEL_EXCLUDE_TOKENS):
                    continue
                if short not in found:
                    found.append(short)
    except Exception:
        found = []
    found.sort(key=_gemini_model_sort_key)
    _DISCOVERED_GEMINI_MODELS = found
    if found:
        print(f"    🔎 利用可能なGemini代替モデル候補: {', '.join(found[:6])}")
    return list(found)


_QUOTA_HARD_MARKERS = (
    "perday",
    "per_day",
    "daily",
    "rpd",
    "limit: 0",
    "limit:0",
)
_QUOTA_PLAN_MARKERS = (
    "exceeded your current quota",
    "check your plan and billing",
    "quota exceeded",
    "billing",
)
_QUOTA_PER_MINUTE_MARKERS = (
    "perminute",
    "per_minute",
    "rpm",
    "tpm",
)


def _inspect_gemini_429(resp):
    """429応答から待機リトライ不要のクォータ超過（日次・プラン上限）かどうかと、ログ用の短い理由を返す。"""
    quota_ids = []
    message = ""
    try:
        err = (resp.json() or {}).get("error") or {}
        message = str(err.get("message") or "").strip()
        for detail in err.get("details") or []:
            if not isinstance(detail, dict):
                continue
            for v in detail.get("violations") or []:
                if not isinstance(v, dict):
                    continue
                qid = str(v.get("quotaId") or v.get("quotaMetric") or "").strip()
                if qid:
                    quota_ids.append(qid)
    except Exception:
        pass
    joined = " ".join(quota_ids + [message]).lower()
    joined_ids = " ".join(quota_ids).lower()
    has_hard_quota = any(marker in joined for marker in _QUOTA_HARD_MARKERS)
    has_per_minute = any(marker in joined_ids for marker in _QUOTA_PER_MINUTE_MARKERS)
    has_plan_quota = any(marker in joined for marker in _QUOTA_PLAN_MARKERS)
    is_quota_exhausted = has_hard_quota or (has_plan_quota and not has_per_minute)
    summary = ", ".join(quota_ids[:2]) if quota_ids else (message[:160] or "rate limit")
    return is_quota_exhausted, summary


def _candidate_gemini_models(include_discovered=False):
    models = []
    if GEMINI_MODEL:
        models.append(GEMINI_MODEL)
    if include_discovered:
        for name in _discover_available_gemini_models():
            if name and name not in models:
                models.append(name)
    for name in GEMINI_FALLBACK_MODELS:
        if name and name not in models:
            models.append(name)
    return models


def _gemini_json(
    prompt,
    use_grounding=False,
    retries=1,
    with_grounding_chunks=False,
    fallback_without_grounding=False,
):
    global _LAST_GEMINI_CALL_AT, _GEMINI_CALL_COUNT, _GROUNDING_QUOTA_EXHAUSTED
    if not GEMINI_API_KEY:
        err = "GEMINI_API_KEY が未設定です"
        return (None, err, []) if with_grounding_chunks else (None, err)
    grounding_flag = bool(use_grounding)
    cache_key = f"{'g' if grounding_flag else 'n'}:{hash(prompt)}"
    if cache_key in GEMINI_JSON_CACHE:
        cached = GEMINI_JSON_CACHE[cache_key]
        return cached if with_grounding_chunks else (cached[0], cached[1])
    if is_gemini_call_limit_reached():
        err = _log_gemini_call_limit_once()
        return (None, err, []) if with_grounding_chunks else (None, err)
    if grounding_flag and _GROUNDING_QUOTA_EXHAUSTED:
        if fallback_without_grounding:
            return _gemini_json(
                prompt,
                use_grounding=False,
                retries=retries,
                with_grounding_chunks=with_grounding_chunks,
                fallback_without_grounding=False,
            )
        err = "Google検索連携が日次上限に達しています"
        return (None, err, []) if with_grounding_chunks else (None, err)

    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.1},
    }
    if grounding_flag:
        payload["tools"] = [{"google_search": {}}]

    def _is_exhausted(m):
        return (m, grounding_flag) in _EXHAUSTED_GEMINI_MODELS or m in _EXHAUSTED_GEMINI_MODELS

    last_err = "Geminiが応答しませんでした"
    attempted_models = set()
    counted_models = set()
    rate_limited_models = 0
    discovered_loaded = _DISCOVERED_GEMINI_MODELS is not None
    queue = [
        m for m in _candidate_gemini_models(include_discovered=discovered_loaded)
        if not _is_exhausted(m)
    ]
    if not queue and not discovered_loaded:
        queue = [m for m in _candidate_gemini_models(include_discovered=True) if not _is_exhausted(m)]
        discovered_loaded = True

    while queue and len(counted_models) < GEMINI_MAX_FALLBACK_MODELS:
        if is_gemini_call_limit_reached():
            last_err = _log_gemini_call_limit_once()
            break
        model_name = queue.pop(0)
        if model_name in attempted_models or _is_exhausted(model_name):
            continue
        is_first_model = len(counted_models) == 0
        attempted_models.add(model_name)
        api_url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{model_name}:generateContent?key={GEMINI_API_KEY}"
        )
        need_fallback = False
        skipped_not_found = False
        model_retries = retries if is_first_model else 0
        for attempt in range(model_retries + 1):
            if is_gemini_call_limit_reached():
                last_err = _log_gemini_call_limit_once()
                break
            elapsed = time.monotonic() - _LAST_GEMINI_CALL_AT
            if _LAST_GEMINI_CALL_AT > 0 and elapsed < GEMINI_MIN_INTERVAL_SECONDS:
                time.sleep(GEMINI_MIN_INTERVAL_SECONDS - elapsed)
            _LAST_GEMINI_CALL_AT = time.monotonic()
            _GEMINI_CALL_COUNT += 1
            try:
                resp = requests.post(api_url, json=payload, timeout=45)
            except Exception as e:
                last_err = f"Gemini通信エラー: {e}"
                if attempt < model_retries and not is_gemini_call_limit_reached():
                    time.sleep(GEMINI_RETRY_WAIT_SECONDS * (attempt + 1))
                    continue
                break
            if resp.status_code == 429:
                is_quota_exhausted, summary = _inspect_gemini_429(resp)
                last_err = f"Gemini API エラー 429 ({model_name}: {summary})"
                if is_quota_exhausted:
                    _EXHAUSTED_GEMINI_MODELS.add((model_name, grounding_flag))
                    rate_limited_models += 1
                    print(f"    ⚠️ Gemini 429 クォータ上限 ({model_name}: {summary}) → 待機せず別モデルへ切替")
                    need_fallback = True
                    break
                if attempt < model_retries and not is_gemini_call_limit_reached():
                    wait_sec = _parse_retry_after_seconds(resp, GEMINI_429_WAIT_SECONDS * (attempt + 1))
                    print(f"    ⏳ Gemini 429 レート制限 ({model_name}: {summary}): {wait_sec:.0f}秒待機して再試行 ({attempt + 1}/{model_retries})")
                    time.sleep(wait_sec)
                    continue
                _EXHAUSTED_GEMINI_MODELS.add((model_name, grounding_flag))
                rate_limited_models += 1
                print(f"    ⚠️ Gemini 429 解消せず ({model_name}) → 別モデルを確認")
                need_fallback = True
                break
            if resp.status_code == 404:
                _EXHAUSTED_GEMINI_MODELS.add(model_name)
                skipped_not_found = True
                err_msg = ""
                try:
                    err_msg = str(((resp.json() or {}).get("error") or {}).get("message") or "")[:120]
                except Exception:
                    err_msg = ""
                last_err = f"Gemini API エラー 404 ({model_name}{': ' + err_msg if err_msg else ''})"
                print(f"    ⚠️ Geminiモデル未存在 ({model_name}: 404・フォールバック上限消費なし) → 以降スキップして別モデルへ切替")
                need_fallback = True
                break
            if resp.status_code == 400:
                _EXHAUSTED_GEMINI_MODELS.add((model_name, grounding_flag))
                err_msg = ""
                try:
                    err_msg = str(((resp.json() or {}).get("error") or {}).get("message") or "")[:120]
                except Exception:
                    err_msg = ""
                last_err = f"Gemini API エラー 400 ({model_name}{': ' + err_msg if err_msg else ''})"
                print(f"    ⚠️ Geminiモデル非対応 ({model_name}: 400) → 別モデルへ切替")
                need_fallback = True
                break
            if resp.status_code in (500, 503) and attempt < model_retries and not is_gemini_call_limit_reached():
                last_err = f"Gemini API エラー {resp.status_code} ({model_name})"
                time.sleep(GEMINI_RETRY_WAIT_SECONDS * (attempt + 1))
                continue
            if resp.status_code != 200:
                last_err = f"Gemini API エラー {resp.status_code} ({model_name})"
                break
            try:
                data = resp.json()
                parts = data["candidates"][0]["content"]["parts"]
                text = "".join(str(p.get("text") or "") for p in parts if isinstance(p, dict))
            except (KeyError, IndexError, TypeError, ValueError):
                last_err = "Gemini応答を読めませんでした"
                break
            parsed = _extract_first_json(text)
            if not parsed:
                last_err = "Gemini応答がJSON形式ではありません"
                break
            chunks = _extract_grounding_chunks(data) if grounding_flag else []
            result = (parsed, "", chunks)
            GEMINI_JSON_CACHE[cache_key] = result
            return result if with_grounding_chunks else (parsed, "")

        if not skipped_not_found:
            counted_models.add(model_name)

        if is_gemini_call_limit_reached():
            last_err = _log_gemini_call_limit_once()
            break

        if need_fallback and not discovered_loaded:
            discovered_loaded = True
            discovered = _discover_available_gemini_models()
            if discovered:
                prioritized = [
                    m for m in discovered
                    if m not in attempted_models and not _is_exhausted(m)
                ]
                for m in queue:
                    if m not in prioritized and m not in attempted_models and not _is_exhausted(m):
                        prioritized.append(m)
                queue = prioritized

    if grounding_flag and rate_limited_models >= 2:
        _GROUNDING_QUOTA_EXHAUSTED = True

    if grounding_flag and fallback_without_grounding and not is_gemini_call_limit_reached():
        print("    ↪️ Google検索連携が上限のため、通常モード（検索なし）で再試行します")
        return _gemini_json(
            prompt,
            use_grounding=False,
            retries=retries,
            with_grounding_chunks=with_grounding_chunks,
            fallback_without_grounding=False,
        )
    return (None, last_err, []) if with_grounding_chunks else (None, last_err)


AGE_TAG_KEYS = ("all_ages", "puppy", "adult", "senior")

# ブランド名に含まれる「ダイエット」は体重管理タグではない
_BRAND_DIET_PHRASE_RE = re.compile(
    r"プリスクリプション[・･\s]*ダイエット|"
    r"サイエンス[・･\s]*ダイエット|"
    r"ドクターズ[・･\s]*ダイエット|"
    r"prescription\s*diet|"
    r"science\s*diet|"
    r"dr\.?\s*'?s\s*diet",
    re.I,
)


def _mask_brand_diet_phrases(text):
    """『プリスクリプション・ダイエット』等を伏せ、体重管理の『ダイエット』だけ残す。"""
    return _BRAND_DIET_PHRASE_RE.sub(" ", text or "")


def _ordered_allowed_tags(raw_tags, allowed_tags, source_text=None):
    """
    許可タグだけを TAG_ORDER 順に並べる。
    年齢タグが2つ以上あるときは矛盾として落とす。
    source_text があるときだけ動物種タグを本文に合わせて補正する
    （タグキーだけを渡すと dog/cat が消えるため、本文無しでは補正しない）。
    """
    found = []
    for value in raw_tags or []:
        key = normalize_text(value)
        if key and key in allowed_tags and key not in found:
            found.append(key)
    if source_text:
        found = align_species_tags(found, source_text)
    # 年齢タグは1つだけ。adult+senior など矛盾は付けない（assign_tags_from_facts と同じ方針）
    age_hits = [key for key in found if key in AGE_TAG_KEYS]
    if len(age_hits) > 1:
        found = [key for key in found if key not in AGE_TAG_KEYS]
    ordered = []
    for key in TAG_ORDER:
        if key in found and key not in ordered:
            ordered.append(key)
    return ordered


def validate_jan_with_rakuten(brand, query_name, jan, target_species="", theme=""):
    """Geminiが特定したJANを楽天再照会し、JAN完全一致・動物種・ブランド・ケア目的を検証する。"""
    norm_jan = normalize_jan(jan or "")
    if not (norm_jan.isdigit() and len(norm_jan) == 13):
        return None, "有効な13桁JANではありません"
    prod = fetch_product_search_v2(norm_jan, exact_jan_only=True)
    if not prod or not prod.get("name"):
        return None, "楽天でJAN完全一致の商品が見つかりませんでした"
    returned_jan = normalize_jan(prod.get("productCode") or "")
    if returned_jan != norm_jan:
        return None, "楽天のJANコードが一致しませんでした"

    candidate_name = prod.get("name") or ""
    resolved_species = target_species or resolve_target_species(theme=theme, name=query_name)
    if resolved_species:
        species_blob = (
            candidate_name
            if detect_species(candidate_name)
            else f"{candidate_name} {prod.get('brandName') or ''}"
        )
        if has_opposite_species(species_blob, resolved_species):
            return None, "対象動物種と逆の動物種の商品です"

    brand_blob = compact_norm(
        " ".join(
            [
                str(prod.get("makerName") or ""),
                str(prod.get("brandName") or ""),
                candidate_name,
            ]
        )
    )
    want_brand = compact_norm(brand or "")
    if want_brand and want_brand not in brand_blob:
        return None, "ブランド一致が確認できませんでした"

    care_query = f"{theme or ''} {query_name or ''}".strip()
    care_candidate = f"{candidate_name} {prod.get('brandName') or ''} {prod.get('description') or ''}"
    if care_query and not care_features_match(care_query, care_candidate):
        return None, "ケア目的が一致しませんでした"
    return prod, ""


def find_smallest_jan_with_gemini_grounding(
    brand,
    name,
    exclude_jans=None,
    exclude_names=None,
    theme="",
    target_species="",
):
    exclude_jans = sorted({j for j in (exclude_jans or set()) if j})
    exclude_names = sorted({n for n in (exclude_names or set()) if n})
    prompt = f"""あなたは日本国内の商品リサーチ担当です。
Google検索連携を使い、次の商品条件に一致する単品商品のうち、最も容量が小さい（お試しサイズ）商品の13桁JANを1件だけ特定してください。

【ブランド】{brand}
【シリーズ・商品名】{name}
【除外JAN】{", ".join(exclude_jans[:40]) or "なし"}
【除外商品名】{", ".join(exclude_names[:20]) or "なし"}

必ず日本国内流通の商品を優先し、13桁JAN以外は返さないでください。
説明文は不要。JSONのみ:
{{"jan":"", "product_name":"", "size_hint":"", "source_urls":[""], "reason":""}}"""
    parsed, error = _gemini_json(prompt, use_grounding=True)
    if not parsed:
        return {"jan": "", "reason": error or "GeminiがJANを返せませんでした"}
    jan = normalize_jan(parsed.get("jan") or "")
    if not (jan.isdigit() and len(jan) == 13):
        return {"jan": "", "reason": "13桁JANを特定できませんでした"}
    if jan in exclude_jans:
        return {"jan": "", "reason": "既存JANと重複しました"}
    verified, verify_reason = validate_jan_with_rakuten(
        brand,
        name,
        jan,
        target_species=target_species,
        theme=theme,
    )
    if not verified:
        return {"jan": "", "reason": f"JAN検証に失敗: {verify_reason}"}
    return {
        "jan": jan,
        "product_name": str(verified.get("name") or parsed.get("product_name") or "").strip(),
        "size_hint": str(parsed.get("size_hint") or "").strip(),
        "source_urls": [u for u in (parsed.get("source_urls") or []) if _http_url(str(u))][:3],
        "reason": str(parsed.get("reason") or "").strip(),
    }


def _generate_copy_with_grounding(shop_name, maker_name, jan, raw_description, allowed_tags, existing_a8=""):
    banned_list = "、".join(DESC_BANNED_TERMS)
    prompt = f"""あなたはペットフード比較サイトの編集担当です。
Google検索連携を使ってメーカー公式情報を確認し、薬機法・景表法に配慮した説明文・タグ・公式URLを返してください。

【商品名】{shop_name}
【メーカー】{maker_name or "不明"}
【JAN】{jan}
【楽天説明文】{(raw_description or "")[:500] or "なし"}
【既存公式URL】{existing_a8 or "なし"}
【許可タグ】{" ".join(sorted(allowed_tags))}

ルール:
- safe_desc_ja は必ず55〜65文字（最低48文字以上・最大72文字以内）の日本語1〜2文にする
- 48文字未満の短い文はシステムで自動却下されるため、対象動物・年齢区分・主原料や栄養設計の特徴を具体的に盛り込み、60文字前後になるように書くこと（例: 「7歳以上の高齢犬向けに設計された小粒ドライフード。関節や消化の健康維持に配慮した栄養バランスが特徴です。」＝53文字）
- 効果効能の断定・誇張・比較優良・治療表現を書かない
- 禁止語（絶対に使わない）: {banned_list}
- 言い換え例: 「腎臓病」→「腎臓の健康維持」、「膀胱炎」→「下部尿路の健康維持」、「治療」→「食事管理のサポート」
- 公式情報にない内容を追加しない
- tags は許可タグからのみ選ぶ。対象動物（dog または cat）と、年齢区分（puppy/adult/senior/all_ages のうちちょうど1つ）を分かる範囲で含める（複数の年齢タグは禁止）
- diet は体重管理・減量・肥満向けのときだけ付ける。「プリスクリプション・ダイエット」「サイエンス・ダイエット」などブランド名の一部では付けない
- official_url はメーカー公式の商品ページURL（楽天・Amazon・Yahoo等のモールURLや画像・静的ファイルURLは除外。見つからなければ空文字）

JSONのみ:
{{
  "official_name":"",
  "official_url":"",
  "safe_desc_ja":"",
  "tags":[],
  "source_urls":[],
  "needs_review":false,
  "review_reason":""
}}"""
    used_ungrounded_fallback = False
    parsed, error, grounding_chunks = _gemini_json(
        prompt,
        use_grounding=True,
        with_grounding_chunks=True,
    )
    if not parsed and not is_gemini_call_limit_reached():
        print("    ↪️ Google検索連携が上限のため、楽天情報ベース（検索なし）で説明文・タグを生成します")
        parsed, error, grounding_chunks = _gemini_json(
            prompt,
            use_grounding=False,
            with_grounding_chunks=True,
        )
        used_ungrounded_fallback = bool(parsed)
    if not parsed:
        return None, error
    safe_desc = _trim_description(str(parsed.get("safe_desc_ja") or ""))
    direct_urls = []
    if not used_ungrounded_fallback:
        if parsed.get("official_url"):
            direct_urls.append(str(parsed.get("official_url")))
        for u in parsed.get("source_urls") or []:
            direct_urls.append(str(u))
    official_url = "" if used_ungrounded_fallback else _pick_official_url(direct_urls, grounding_chunks)
    review_reason = str(parsed.get("review_reason") or "").strip()
    needs_review = bool(parsed.get("needs_review", False))
    if used_ungrounded_fallback:
        needs_review = True
        if not review_reason:
            review_reason = "Google検索連携の上限到達のため楽天情報ベースで生成（公式URL未取得）"
    return {
        "official_name": str(parsed.get("official_name") or "").strip(),
        "official_url": official_url,
        "safe_desc_ja": safe_desc,
        "tags": _ordered_allowed_tags(parsed.get("tags"), allowed_tags),
        "source_urls": [u for u in direct_urls if _http_url(u)][:3],
        "needs_review": needs_review,
        "review_reason": review_reason,
    }, ""


def _product_match_tokens(shop_name, maker_name):
    tokens = set()
    for text in (maker_name or "", shop_name or ""):
        for tok in re.findall(r"[A-Za-z0-9]{3,}|[ァ-ヶー]{3,}|[一-龥]{2,}", text):
            low = tok.lower()
            if low not in ("dog", "cat", "food", "pet", "フード", "キャット", "ドッグ", "ペット"):
                tokens.add(low)
    return tokens


def _filter_chunks_for_product(grounding_chunks, shop_name, maker_name):
    tokens = _product_match_tokens(shop_name, maker_name)
    if not tokens:
        return []
    matched = []
    for uri, title in grounding_chunks or []:
        blob = f"{title} {uri}".lower()
        if any(tok in blob for tok in tokens):
            matched.append((uri, title))
    return matched


def _generate_copy_batch_with_grounding(items, allowed_tags):
    """最大5商品を1回のGemini呼び出しでまとめて生成し、JANごとの辞書を返す。"""
    if not items:
        return {}, ""
    banned_list = "、".join(DESC_BANNED_TERMS)
    lines = []
    for idx, item in enumerate(items, start=1):
        lines.append(
            f"{idx}. JAN={item['jan']} / 商品名={item['shop_name']} / "
            f"メーカー={item.get('maker_name') or '不明'} / "
            f"楽天説明文={(item.get('raw_description') or '')[:200] or 'なし'} / "
            f"既存公式URL={item.get('existing_a8') or 'なし'}"
        )
    prompt = f"""あなたはペットフード比較サイトの編集担当です。
Google検索連携を使って以下の{len(items)}商品のメーカー公式情報を確認し、各商品の説明文・タグ・公式URLをまとめてJSONで返してください。

【対象商品】
{chr(10).join(lines)}

【許可タグ】{" ".join(sorted(allowed_tags))}

ルール:
- 対象商品すべてを漏れなく items 配列に含め、各要素に必ず元の jan をそのまま入れる
- safe_desc_ja は必ず55〜65文字（最低48文字以上・最大72文字以内）の日本語1〜2文にする
- 48文字未満の短い文はシステムで自動却下されるため、対象動物・年齢区分・主原料や栄養設計の特徴を具体的に盛り込み、60文字前後になるように書くこと（例: 「7歳以上の高齢犬向けに設計された小粒ドライフード。関節や消化の健康維持に配慮した栄養バランスが特徴です。」＝53文字）
- 効果効能の断定・誇張・比較優良・治療表現を書かない
- 禁止語（絶対に使わない）: {banned_list}
- 言い換え例: 「腎臓病」→「腎臓の健康維持」、「膀胱炎」→「下部尿路の健康維持」、「治療」→「食事管理のサポート」
- 公式情報にない内容を追加しない
- tags は許可タグからのみ選ぶ。対象動物（dog または cat）と、年齢区分（puppy/adult/senior/all_ages のうちちょうど1つ）を分かる範囲で含める（複数の年齢タグは禁止）
- diet は体重管理・減量・肥満向けのときだけ付ける。「プリスクリプション・ダイエット」「サイエンス・ダイエット」などブランド名の一部では付けない
- official_url はメーカー公式の商品ページURL（楽天・Amazon・Yahoo等のモールURLや画像・静的ファイルURLは除外。見つからなければ空文字）

JSONのみ:
{{
  "items":[
    {{
      "jan":"",
      "official_name":"",
      "official_url":"",
      "safe_desc_ja":"",
      "tags":[],
      "source_urls":[],
      "needs_review":false,
      "review_reason":""
    }}
  ]
}}"""
    used_ungrounded_fallback = False
    parsed, error, grounding_chunks = _gemini_json(
        prompt,
        use_grounding=True,
        with_grounding_chunks=True,
    )
    if not parsed and not is_gemini_call_limit_reached():
        # Google検索連携が上限の場合は、楽天の商品名・メーカー・説明文ベースで通常生成へフォールバック
        print("    ↪️ Google検索連携が上限のため、楽天情報ベース（検索なし）で説明文・タグを生成します")
        parsed, error, grounding_chunks = _gemini_json(
            prompt,
            use_grounding=False,
            with_grounding_chunks=True,
        )
        used_ungrounded_fallback = bool(parsed)
    if not parsed:
        return {}, error

    raw_items = parsed.get("items") or []
    by_jan = {}
    for row in raw_items:
        if not isinstance(row, dict):
            continue
        jan = normalize_jan(str(row.get("jan") or ""))
        if not jan:
            continue
        by_jan[jan] = row

    results = {}
    for item in items:
        jan = normalize_jan(item["jan"])
        row = by_jan.get(jan)
        if not row:
            continue
        safe_desc = _trim_description(str(row.get("safe_desc_ja") or ""))
        direct_urls = []
        if not used_ungrounded_fallback:
            if row.get("official_url"):
                direct_urls.append(str(row.get("official_url")))
            for u in row.get("source_urls") or []:
                direct_urls.append(str(u))
        scoped_chunks = (
            []
            if used_ungrounded_fallback
            else (
                grounding_chunks
                if len(items) == 1
                else _filter_chunks_for_product(
                    grounding_chunks,
                    item.get("shop_name") or "",
                    item.get("maker_name") or "",
                )
            )
        )
        official_url = "" if used_ungrounded_fallback else _pick_official_url(direct_urls, scoped_chunks)
        review_reason = str(row.get("review_reason") or "").strip()
        needs_review = bool(row.get("needs_review", False))
        if used_ungrounded_fallback:
            needs_review = True
            if not review_reason:
                review_reason = "Google検索連携の上限到達のため楽天情報ベースで生成（公式URL未取得）"
        results[jan] = {
            "official_name": str(row.get("official_name") or "").strip(),
            "official_url": official_url,
            "safe_desc_ja": safe_desc,
            "tags": _ordered_allowed_tags(row.get("tags"), allowed_tags),
            "source_urls": [u for u in direct_urls if _http_url(u)][:3],
            "needs_review": needs_review,
            "review_reason": review_reason,
        }
    return results, ""


# ─────────────────────────────────────────────
# 公式ページの事実から、商品名・説明文・タグを決める
# ─────────────────────────────────────────────
TAG_ORDER = [
    "dog", "cat", "puppy", "adult", "senior", "all_ages",
    "tear", "diet", "kidney", "urinary", "skin", "joint", "tooth",
    "appetite", "gf", "digestive", "lamb",
]
REVIEW_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "collect_review.txt")


def split_page_facts(excerpt):
    """表示行（対象・年齢・穀類）と、商品説明の最初の段落を分ける。"""
    text = excerpt or ""
    cut = text.find("通常価格")
    badges = text[:cut].strip() if cut > 10 else text[:220].strip()
    brand_at = re.search(r"(オリジン|アカナ)\s*/", badges)
    if brand_at:
        badges = badges[brand_at.start():].strip()
    paragraph = ""
    start = text.find("「")
    if start == -1:
        mark = text.find("更新 ")
        start = mark + 3 if mark != -1 else -1
    if start != -1:
        paragraph = text[start:]
        for end in ("詳細を表示する", "特長", "LINEで送る"):
            end_at = paragraph.find(end)
            if end_at > 40:
                paragraph = paragraph[:end_at]
                break
        paragraph = paragraph.strip()
    return badges, paragraph


def official_display_name(excerpt, shop_name):
    """公式ページの見出しを商品名にする。容量は付けない。"""
    match = re.search(
        r"(オリジン|アカナ)\s*/\s*(?:ドッグフード|キャットフード)\s+(\S+)",
        excerpt or "",
    )
    if match:
        name = f"{match.group(1)} {match.group(2)}"
    else:
        name = SHOP_JUNK_RE.sub(" ", shop_name or "")
        name = re.sub(r"犬・ドッグ|猫・キャット", " ", name)
    name = WEIGHT_RE.sub(" ", name)
    return re.sub(r"\s+", " ", name).strip()


def _normalize_weight_token(raw):
    text = unicodedata.normalize("NFKC", str(raw or ""))
    text = text.translate(_WEIGHT_DECIMAL_TRANS)
    return re.sub(r"\s+", "", text).replace(",", "").lower()


def extract_weight(name):
    match = WEIGHT_RE.search(name or "")
    if not match:
        return ""
    return _normalize_weight_token(match.group(0))


def choose_official_page(pages, product_name):
    """候補のうち、メーカーの商品ページらしいものを1つ選ぶ。通販店や静的アセットは外す。"""
    tokens = _product_tokens(product_name)
    best = None
    best_score = 0
    for page in pages:
        title = page.get("title") or ""
        url = page.get("url") or ""
        if url and not is_valid_official_url(url):
            continue
        excerpt = page.get("text") or ""
        blob = (title + " " + excerpt[:500]).replace("＆", "&")
        if tokens and not any(token in blob for token in tokens):
            continue
        score = 0
        if "【公式】" in title or "【公式】" in excerpt[:160]:
            score += 2
        if "/products/" in url:
            score += 2
        if "公式通販" in title:
            score -= 3
        if score > best_score:
            best_score = score
            best = page
    if best_score >= 2:
        return best
    return None


def _has_any(text, words):
    return any(word in (text or "") for word in words)


def _paragraph_ages(paragraph):
    text = (paragraph or "").replace("成犬時", "").replace("成猫時", "")
    ages = []
    if _has_any(text, ("全年齢", "全齢")):
        ages.append("all_ages")
    if _has_any(text, ("子犬", "子猫")):
        ages.append("puppy")
    if _has_any(text, ("成犬", "成猫")):
        ages.append("adult")
    if "シニア" in text:
        ages.append("senior")
    return ages


def assign_tags_from_facts(badges, paragraph, description, allowed_tags):
    """
    動物と年齢は公式ページの表示行から決める。
    お悩みタグは、説明文とページの両方にある語だけ付ける。
    食い違う年齢・動物は付けず、確認事項として返す。
    """
    notes = []
    badges = badges or ""
    paragraph = paragraph or ""
    description = description or ""
    page = f"{badges} {paragraph}"
    has_dog = "ドッグフード" in badges or _has_any(badges, ("子犬", "成犬", "シニア犬", "全犬種"))
    has_cat = "キャットフード" in badges or _has_any(badges, ("子猫", "成猫", "シニア猫", "全猫種"))
    ages = []
    if _has_any(badges, ("全年齢", "全齢")):
        ages.append("all_ages")
    if _has_any(badges, ("子犬", "子猫", "パピー")):
        ages.append("puppy")
    if _has_any(badges, ("成犬", "成猫")):
        ages.append("adult")
    if "シニア" in badges:
        ages.append("senior")
    para_ages = _paragraph_ages(paragraph)
    if len(set(ages)) > 1 or (ages and para_ages and set(ages) != set(para_ages)):
        notes.append("年齢の表示が食い違うため、年齢タグは付けていません")
        ages = []
    elif not ages and len(set(para_ages)) == 1:
        ages = para_ages
    elif not ages and len(set(para_ages)) > 1:
        notes.append("年齢の表示が食い違うため、年齢タグは付けていません")
    if has_dog and has_cat:
        notes.append("犬と猫の両方の表示があるため、動物タグは付けていません")
        has_dog = False
        has_cat = False
    found = []
    if has_dog:
        found.append("dog")
    if has_cat:
        found.append("cat")
    found.extend(ages)

    # ブランド名の「〜ダイエット」は体重管理タグの根拠にしない
    diet_badges = _mask_brand_diet_phrases(badges)
    diet_page = _mask_brand_diet_phrases(page)
    diet_description = _mask_brand_diet_phrases(description)

    def add_cond(tag, badge_words, shared_words, badge_text=None, page_text=None, desc_text=None):
        badge_src = badges if badge_text is None else badge_text
        page_src = page if page_text is None else page_text
        desc_src = description if desc_text is None else desc_text
        if _has_any(badge_src, badge_words):
            found.append(tag)
        elif desc_src and _has_any(desc_src, shared_words) and _has_any(page_src, shared_words):
            found.append(tag)

    add_cond("gf", ("穀類不使用", "穀物不使用", "グレインフリー"), ("穀類不使用", "穀物不使用", "グレインフリー"))
    add_cond(
        "diet",
        ("ダイエット", "肥満", "減量", "体重管理"),
        ("肥満", "減量", "ダイエット", "体重管理"),
        badge_text=diet_badges,
        page_text=diet_page,
        desc_text=diet_description,
    )
    add_cond("lamb", ("ラム", "子羊"), ("ラム", "子羊"))
    add_cond("skin", ("皮膚", "被毛"), ("皮膚", "被毛"))
    add_cond("digestive", ("消化", "お腹", "胃腸"), ("消化", "お腹", "胃腸", "食物アレルギー"))
    add_cond("appetite", ("食いつき", "偏食"), ("食いつき", "偏食"))
    add_cond("tear", ("涙やけ",), ("涙やけ",))
    add_cond("kidney", ("腎臓",), ("腎臓",))
    add_cond("urinary", ("尿路", "尿石"), ("尿路", "尿石"))
    add_cond("joint", ("関節",), ("関節",))
    add_cond("tooth", ("歯垢", "歯石", "デンタル"), ("歯垢", "歯石", "デンタル"))
    ordered = []
    for key in TAG_ORDER:
        if key in found and key in allowed_tags and key not in ordered:
            ordered.append(key)
    return ordered, notes


def _finalize_copy_result(copy_data, reason, shop_name, existing_row, allowed_tags):
    existing_row = existing_row or {}
    notes = []
    existing_a8 = existing_row.get("a8") or ""
    existing_desc = (existing_row.get("desc") or "").strip()
    if existing_desc == "#":
        existing_desc = ""

    official_url = ""
    display_name = shop_name
    write_desc = False
    description = ""
    tags = ""
    write_tags = False

    if not GEMINI_API_KEY:
        notes.append("Geminiが未設定のため、説明文とタグは既存のままです")
    elif copy_data:
        if copy_data.get("official_name"):
            display_name = copy_data["official_name"]
        candidate_official = _http_url(copy_data.get("official_url") or "")
        rejected_officials = []
        if candidate_official and is_valid_official_url(candidate_official):
            probed = probe_official_page_url(candidate_official)
            if probed:
                official_url = probed
            else:
                rejected_officials.append(candidate_official)
        if not official_url:
            source_urls = copy_data.get("source_urls") or []
            for url in source_urls:
                if not is_valid_official_url(url):
                    continue
                probed = probe_official_page_url(url)
                if probed:
                    official_url = probed
                    break
                rejected_officials.append(url)
        if not official_url and _http_url(existing_a8) and is_valid_official_url(existing_a8):
            probed_existing = probe_official_page_url(existing_a8)
            if probed_existing:
                official_url = probed_existing
            else:
                rejected_officials.append(existing_a8)
        if official_url:
            print(f"    ✅ 公式URL: {official_url[:70]}")
        elif rejected_officials:
            notes.append(
                "公式URL候補が到達不能（404等）のため採用しません: "
                + rejected_officials[0][:80]
            )
            print(f"    ⚠️ 公式URLを除外（404等）: {rejected_officials[0][:70]}")

        description = _trim_description(copy_data.get("safe_desc_ja") or "")
        if description:
            lowered = description.lower()
            banned = [term for term in DESC_BANNED_TERMS if term in lowered]
            if banned:
                notes.append("禁止語が含まれるため説明文を採用しません: " + ", ".join(banned))
                description = ""
            elif not (DESC_MIN_LEN <= len(description) <= DESC_MAX_LEN):
                fitted = _trim_description(description, hard_fit=True)
                if DESC_MIN_LEN <= len(fitted) <= DESC_MAX_LEN:
                    notes.append(
                        f"説明文が{len(description)}字だったため"
                        f"{len(fitted)}字に切り詰めて採用しました"
                        f"（許容範囲は{DESC_MIN_LEN}〜{DESC_MAX_LEN}字）"
                    )
                    description = fitted
                else:
                    notes.append(
                        f"説明文が{len(description)}字のため採用しません"
                        f"（許容範囲は{DESC_MIN_LEN}〜{DESC_MAX_LEN}字）"
                    )
                    description = ""
            if description:
                print(f"    ✅ 説明文生成 ({len(description)}字): {description[:40]}...")
        if description:
            write_desc = True
        else:
            notes.append("説明文を確定できませんでした。既存の説明文を残します")

        tag_list = copy_data.get("tags") or []
        # 商品名・説明文で動物種を補正し、年齢矛盾があれば落とす
        tag_list = _ordered_allowed_tags(
            tag_list,
            allowed_tags,
            source_text=f"{display_name} {description}",
        )
        if tag_list:
            tags = " ".join(tag_list)
            write_tags = True
            print(f"    🏷️ タグ: {tags}")
        else:
            notes.append("タグを確定できませんでした。既存のタグを残します")

        if copy_data.get("needs_review"):
            notes.append(copy_data.get("review_reason") or "根拠が弱いため要確認です")
    else:
        notes.append((reason or "Geminiが公式情報を返せませんでした") + "。既存の説明文とタグを残します")

    if not write_desc and existing_desc:
        description = existing_desc
        write_desc = False
    size = extract_weight(shop_name)
    if not size and copy_data:
        size = extract_weight(copy_data.get("official_name") or "")
    return {
        "name": display_name,
        "desc": description,
        "write_desc": write_desc,
        "tags": tags,
        "write_tags": write_tags,
        "official_url": official_url,
        "size": size,
        "notes": notes,
    }


def _needs_desc_length_retry(copy_data):
    """説明文が禁止語を含まず、48〜72字の範囲外で弾かれる場合のみ True を返す。"""
    if not isinstance(copy_data, dict):
        return False
    desc = _trim_description(copy_data.get("safe_desc_ja") or "")
    if not desc:
        return False
    lowered = desc.lower()
    if any(term in lowered for term in DESC_BANNED_TERMS):
        return False
    return not (DESC_MIN_LEN <= len(desc) <= DESC_MAX_LEN)


def _retry_descriptions_length_batch(retry_targets):
    """初回生成で48字未満・72字超となった商品だけを対象に、1回だけまとめて文字数調整を行う。"""
    if not retry_targets or not GEMINI_API_KEY:
        return {}, ""
    if is_gemini_call_limit_reached():
        err = _log_gemini_call_limit_once()
        print("    🛑 Gemini API 呼び出し上限のため説明文の文字数調整リトライをスキップします")
        return {}, err

    banned_list = "、".join(DESC_BANNED_TERMS)
    lines = []
    for idx, target in enumerate(retry_targets, start=1):
        current_desc = _trim_description(target.get("current_desc") or "")
        issue = "短すぎる" if len(current_desc) < DESC_MIN_LEN else "長すぎる"
        lines.append(
            f"{idx}. JAN={target['jan']} / 商品名={target['shop_name']} / "
            f"メーカー={target.get('maker_name') or '不明'} / "
            f"現在の説明文({len(current_desc)}字・{issue})={current_desc} / "
            f"楽天説明文={(target.get('raw_description') or '')[:200] or 'なし'}"
        )

    prompt = f"""あなたはペットフード比較サイトの編集担当です。
以下の{len(retry_targets)}商品の説明文は文字数が許容範囲（{DESC_MIN_LEN}〜{DESC_MAX_LEN}文字）から外れました。
各商品の safe_desc_ja だけを、必ず55〜65文字（最低{DESC_MIN_LEN}文字以上・最大{DESC_MAX_LEN}文字以内）の日本語1〜2文に書き直してください。

【対象商品】
{chr(10).join(lines)}

ルール:
- 対象商品すべてを漏れなく items 配列に含め、各要素に必ず元の jan をそのまま入れる
- safe_desc_ja は必ず55〜65文字（最低{DESC_MIN_LEN}文字以上・最大{DESC_MAX_LEN}文字以内）にする。{DESC_MIN_LEN}文字未満や{DESC_MAX_LEN}文字超は不可
- 短すぎる場合は、商品名・現在の説明文・楽天説明文で確認できる範囲の対象動物・年齢区分・形状や主原料・栄養設計の特徴を自然に補って60文字前後にする
- 長すぎる場合は、要点を保ったまま自然な日本語で60文字前後に整える
- 確認できない情報を追加しない。効果効能の断定・誇張・比較優良・治療表現を書かない
- 禁止語（絶対に使わない）: {banned_list}
- 言い換え例: 「腎臓病」→「腎臓の健康維持」、「膀胱炎」→「下部尿路の健康維持」、「治療」→「食事管理のサポート」

JSONのみ:
{{
  "items":[
    {{
      "jan":"",
      "safe_desc_ja":""
    }}
  ]
}}"""
    print(f"\n🔁 説明文の文字数不足/超過 {len(retry_targets)}商品を1回だけまとめて調整中...")
    parsed, error = _gemini_json(
        prompt,
        use_grounding=False,
        retries=1,
    )
    if not parsed:
        print(f"    ⚠️ 文字数調整リトライ失敗: {error or '応答なし'}")
        return {}, error or "文字数調整リトライに失敗しました"
    adjusted = {}
    for row in parsed.get("items") or []:
        if not isinstance(row, dict):
            continue
        jan = normalize_jan(str(row.get("jan") or ""))
        desc = _trim_description(str(row.get("safe_desc_ja") or ""))
        if jan and desc:
            adjusted[jan] = desc
    return adjusted, ""


def resolve_product_copy(shop_name, maker_name, raw_description, jan, allowed_tags, existing_row, allow_length_retry=True):
    """
    楽天の商品名から公式情報を検索し、正式な商品名と説明文とタグを決める。
    Gemini が失敗したときは、既存の説明文を残す。
    """
    existing_row = existing_row or {}
    existing_a8 = existing_row.get("a8") or ""
    copy_data = None
    reason = ""
    if GEMINI_API_KEY:
        print("  🤖 Gemini+Google検索連携で公式情報を検索中...")
        copy_data, reason = _generate_copy_with_grounding(
            shop_name,
            maker_name,
            jan,
            raw_description,
            allowed_tags,
            existing_a8=existing_a8,
        )
        if allow_length_retry and _needs_desc_length_retry(copy_data):
            norm_jan = normalize_jan(jan)
            adjusted_map, _retry_err = _retry_descriptions_length_batch([
                {
                    "jan": norm_jan,
                    "shop_name": shop_name,
                    "maker_name": maker_name or "",
                    "raw_description": raw_description or "",
                    "current_desc": copy_data.get("safe_desc_ja") or "",
                }
            ])
            if adjusted_map.get(norm_jan):
                copy_data = dict(copy_data)
                copy_data["safe_desc_ja"] = adjusted_map[norm_jan]
    return _finalize_copy_result(copy_data, reason, shop_name, existing_row, allowed_tags)


def resolve_product_copies_batch(fetched_items, allowed_tags, batch_size=GEMINI_COPY_BATCH_SIZE):
    """複数商品の説明文・タグ・公式URLを最大5件ずつ1回のGemini呼び出しでまとめて生成する。"""
    copies = {}
    if not fetched_items:
        return copies
    if not GEMINI_API_KEY:
        for entry in fetched_items:
            copies[entry["jan"]] = resolve_product_copy(
                entry["shop_name"],
                entry.get("maker_name") or "",
                entry.get("raw_desc") or "",
                entry["jan"],
                allowed_tags,
                entry.get("existing"),
                allow_length_retry=False,
            )
        return copies

    step = max(1, int(batch_size or 1))
    pending = []
    for start in range(0, len(fetched_items), step):
        chunk = fetched_items[start:start + step]
        if len(chunk) == 1:
            entry = chunk[0]
            print("  🤖 Gemini+Google検索連携で公式情報を検索中...")
            copy_data, reason = _generate_copy_with_grounding(
                entry["shop_name"],
                entry.get("maker_name") or "",
                entry["jan"],
                entry.get("raw_desc") or "",
                allowed_tags,
                existing_a8=(entry.get("existing") or {}).get("a8") or "",
            )
            pending.append((entry, copy_data, reason))
            continue

        print(f"\n🤖 Gemini+Google検索連携で {len(chunk)}商品をまとめて生成中...")
        batch_payload = [
            {
                "jan": e["jan"],
                "shop_name": e["shop_name"],
                "maker_name": e.get("maker_name") or "",
                "raw_description": e.get("raw_desc") or "",
                "existing_a8": (e.get("existing") or {}).get("a8") or "",
            }
            for e in chunk
        ]
        batch_map, reason = _generate_copy_batch_with_grounding(batch_payload, allowed_tags)
        for entry in chunk:
            jan = normalize_jan(entry["jan"])
            copy_data = batch_map.get(jan)
            item_reason = reason or ("まとめ生成の応答に対象JANが含まれませんでした" if not copy_data else "")
            pending.append((entry, copy_data, item_reason))

    # 初回生成で48〜72字から外れた商品だけを対象に、1回だけまとめて文字数調整リトライを行う
    retry_targets = []
    for entry, copy_data, _item_reason in pending:
        if _needs_desc_length_retry(copy_data):
            retry_targets.append({
                "jan": normalize_jan(entry["jan"]),
                "shop_name": entry["shop_name"],
                "maker_name": entry.get("maker_name") or "",
                "raw_description": entry.get("raw_desc") or "",
                "current_desc": copy_data.get("safe_desc_ja") or "",
            })

    adjusted_map = {}
    if retry_targets:
        adjusted_map, _retry_err = _retry_descriptions_length_batch(retry_targets)

    for entry, copy_data, item_reason in pending:
        jan = normalize_jan(entry["jan"])
        print(f"  📦 {jan} / {entry['shop_name'][:35]}")
        if copy_data and adjusted_map.get(jan):
            copy_data = dict(copy_data)
            copy_data["safe_desc_ja"] = adjusted_map[jan]
        copies[entry["jan"]] = _finalize_copy_result(
            copy_data,
            item_reason,
            entry["shop_name"],
            entry.get("existing"),
            allowed_tags,
        )
    return copies


def apply_product_copy(new_row, existing_row, copy):
    """決めた商品名・説明文・タグを行へ入れる。失敗した説明文とタグは空のまま残し、マージで既存値を守る。"""
    if copy["name"]:
        new_row["name"] = copy["name"]
    new_row["desc"] = copy["desc"] if copy["write_desc"] else ""
    new_row["tags"] = copy["tags"] if copy["write_tags"] else ""
    if copy["official_url"]:
        new_row["a8"] = copy["official_url"]
    weight = copy["size"]
    target = existing_row if existing_row is not None else new_row
    current = (target.get("size") or "").strip()
    if weight and current in ("", "#"):
        target["size"] = weight


def record_review(reviews, jan, copy):
    for note in copy["notes"]:
        print(f"    ⚠️ 要確認: {note}")
    if copy["notes"]:
        reviews.append({"jan": jan, "name": copy["name"], "notes": list(copy["notes"])})

# ─────────────────────────────────────────────
# タグ自動判定
# ─────────────────────────────────────────────
def auto_assign_tags(product_name, maker_name, rules_map, allowed_tags):
    """
    rules.csv のルールと商品名から自動でタグを判定する。
    戻り値: ["dog", "adult", "gf", ...] のリスト
    """
    tags = set()
    raw_check = f"{maker_name or ''} {product_name or ''}"
    # diet 判定用はブランド名の「〜ダイエット」を伏せる
    diet_masked = normalize_text(_mask_brand_diet_phrases(raw_check))
    check_text = normalize_text(raw_check)

    # 1. rules.csv のキーワードマッチング
    for tag_id, keywords in rules_map.items():
        tag_key = normalize_text(tag_id)
        match_text = diet_masked if tag_key == "diet" else check_text
        for kw in keywords:
            if kw in match_text:
                tags.add(tag_key)
                break

    # 2. 年齢判定
    name_lower = (product_name or "").lower()
    if re.search(r'子[犬猫]|パピー|puppy|子いぬ|子ねこ|り乳|幼犬|幼猫', name_lower):
        tags.add('puppy')
    elif re.search(r'シニア|senior|老[犬猫]|高齢', name_lower):
        tags.add('senior')
    elif re.search(r'成[犬猫]|adult|1歳|2歳|3歳|4歳|5歳|6歳', name_lower):
        tags.add('adult')
    else:
        # 「全年齢」「全齢」がなければall_agesにしない（デフォルトはadultと判断）
        if re.search(r'全年齢|全齢|all.?ages|オールステージ', name_lower):
            tags.add('all_ages')
        else:
            tags.add('adult')

    # 3. 動物種判定
    if re.search(r'[犬]|dog', name_lower):
        tags.add('dog')
    if re.search(r'[猫]|cat', name_lower):
        tags.add('cat')
    # dog も cat もなければ両方つける（汎用フード）
    if 'dog' not in tags and 'cat' not in tags:
        tags.add('dog')
        tags.add('cat')

    # 許可タグのみフィルタし、年齢矛盾があれば落とす
    return _ordered_allowed_tags(sorted(tags), allowed_tags)

def merge_into_existing(existing_row, new_data, fieldnames):
    """
    既存行に対して、AUTO_UPDATE_FIELDS の項目だけ新データで上書きする。
    新データの値が '#' や空文字の場合は既存値を維持する。
    手動編集項目（amz/yah/label/promo/size/amz_p/yah_p など）は変更しない。
    a8 は空または # のときだけ、今回確定した公式URLで埋める。既にあるURLは残す。
    """
    for field in AUTO_UPDATE_FIELDS:
        new_val = new_data.get(field)
        if new_val is not None and new_val != '#' and str(new_val).strip() != '':
            existing_row[field] = new_val
    new_a8 = _http_url(new_data.get("a8"))
    old_a8 = (existing_row.get("a8") or "").strip()
    if new_a8 and is_valid_official_url(new_a8) and (not old_a8 or old_a8 == "#"):
        existing_row["a8"] = new_a8
    # jan は変わらないはずだが念のため保持
    existing_row['jan'] = new_data.get('jan', existing_row.get('jan'))
    # fieldnames に存在しないキーが無いことを保証
    for f in fieldnames:
        if f not in existing_row:
            existing_row[f] = '#'
    return existing_row

# ─────────────────────────────────────────────
# メイン処理
# ─────────────────────────────────────────────

def fill_images_only(jans, existing_row_index, existing_rows):
    """既存行の img だけ更新する。名前・説明・タグは触らない。"""
    updated_count = 0
    api_calls = 0
    for idx, jan in enumerate(jans):
        if jan not in existing_row_index:
            print(f"⏭️ --img-only は既存行のみ対象のためスキップ: JAN {jan}")
            continue

        row = existing_row_index[jan]
        old_img = (row.get('img') or '').strip()
        name = row.get('name') or ''
        if is_catalog_image(old_img):
            print(f"⏭️ カタログ画像済みのためスキップ: JAN {jan}")
            continue

        print(f"\n{'─'*50}")
        print(f"[{idx+1}/{len(jans)}] JAN: {jan} （画像のみ） {name[:40]}")

        if not old_img or old_img == '#':
            sibling = find_sibling_image(jan, name, existing_rows)
            if sibling:
                row['img'] = sibling
                updated_count += 1
                print(f"  🧩 兄弟SKU画像を採用（APIスキップ）")
                continue

        if api_calls > 0:
            wait = 3.0 + random.uniform(0.5, 2.0)
            print(f"\n⏳ {wait:.0f}秒待機（レート制限回避）...")
            time.sleep(wait)
        api_calls += 1

        resolved = None
        prod_data = fetch_product_search_v2(jan)
        if prod_data and prod_data.get("image"):
            resolved = prod_data["image"]
            print(f"  ✅ Product Search 画像: {resolved[:50]}...")
        elif prod_data and prod_data.get("name"):
            print(f"  ℹ️ Product Search: 名前あり・画像なし → 画像だけ補完")
            if not name:
                name = prod_data["name"]

        resolved = resolve_better_image(jan, name, resolved, existing_rows)
        final = pick_better_image(old_img, resolved)
        if final and final != '#' and final != old_img:
            row['img'] = final
            updated_count += 1
            print(f"  ✅ img 更新")
        else:
            print(f"  ⏭️ 画像は更新しませんでした")
    return updated_count


def _is_auto_csv_path(path):
    return os.path.basename(os.path.normpath(path or '')) == os.path.basename(PRODUCTS_AUTO_CSV)


def _write_summary_json(path, payload):
    if not path:
        return
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)


def main(jan_list_path, img_only=False, output_csv=None, default_status=None, summary_json_path=None):
    if not os.path.exists(jan_list_path):
        print(f"エラー: JANコードリスト '{jan_list_path}' が見つかりません。")
        sys.exit(1)

    target_csv = output_csv or PRODUCT_CSV
    is_auto_output = _is_auto_csv_path(target_csv) or bool(default_status)
    effective_default_status = (default_status or ('draft' if is_auto_output else '')).strip()

    print(f"{'='*60}")
    print("pet925 全自動データ収集スクリプト")
    print(f"{'='*60}")

    # 設定チェック
    if not RAKUTEN_APP_ID or not RAKUTEN_ACCESS_KEY:
        print("❌ エラー: 楽天APIの設定が不足しています（RAKUTEN_APP_ID, RAKUTEN_ACCESS_KEY）")
        print("   .env ファイルまたは環境変数を確認してください。")
        sys.exit(1)

    print(f"🔑 楽天API: 設定済み")
    if GEMINI_API_KEY:
        print(f"🔑 Gemini API: 設定済み（説明文だけ自動生成。タグはプログラムが判定）")
        print(f"🛡️ Gemini API 呼び出し上限: 最大 {GEMINI_MAX_CALLS_PER_RUN}回/実行")
    else:
        print(f"⚠️ Gemini API: 未設定（説明文は自動生成されません。商品名のみで行きます）")
    print("🔎 公式情報探索: Gemini Google検索連携を使用")
    print(f"📝 出力先CSV: {target_csv}" + (f"（新規status: {effective_default_status}）" if effective_default_status else ""))

    # 各種データ読み込み
    rules_map = load_rules_map()
    allowed_tags = load_allowed_tags()

    print(f"\n📋 タグルール: {len(rules_map)}件")
    print(f"📋 許可タグ: {len(allowed_tags)}件")

    # ── 出力先CSV読み込み ──
    existing_rows = []
    existing_jans = set()
    fieldnames = list(AUTO_FIELD_NAMES) if is_auto_output else list(FIELD_NAMES)
    if os.path.exists(target_csv) and os.path.getsize(target_csv) > 0:
        with open(target_csv, 'r', encoding='utf-8-sig', newline='') as f:
            reader = csv.DictReader(f)
            if reader.fieldnames:
                fieldnames = list(reader.fieldnames)
            for row in reader:
                jan = normalize_jan(row.get('jan', ''))
                if jan and jan != '#':
                    existing_jans.add(jan)
                existing_rows.append(row)
    if is_auto_output and 'status' not in fieldnames:
        fieldnames = ['status'] + fieldnames
    print(f"\n📂 既存 {target_csv}: {len(existing_rows)}行 ({len(existing_jans)}件のJAN)")

    # 別ファイル出力時（products_auto.csv 等）は既存 products.csv も参照し、重複収集防止・兄弟画像補完に使う
    main_product_rows = []
    main_product_jans = set()
    if os.path.abspath(target_csv) != os.path.abspath(PRODUCT_CSV) and os.path.exists(PRODUCT_CSV) and os.path.getsize(PRODUCT_CSV) > 0:
        with open(PRODUCT_CSV, 'r', encoding='utf-8-sig', newline='') as f:
            for row in csv.DictReader(f):
                jan = normalize_jan(row.get('jan', ''))
                if jan and jan != '#':
                    main_product_jans.add(jan)
                main_product_rows.append(row)
        print(f"📂 参照用 {PRODUCT_CSV}: {len(main_product_rows)}行 ({len(main_product_jans)}件のJAN)")

    reference_rows = existing_rows + main_product_rows

    # JAN → 既存行 のインデックス（更新用マージに使用）
    existing_row_index = {}
    for row in existing_rows:
        jan_key = normalize_jan(row.get('jan', ''))
        if jan_key and jan_key != '#':
            existing_row_index[jan_key] = row

    # ── JANリスト読み込み ──
    new_jans = []
    update_jans = []
    seen_in_list = set()
    with open(jan_list_path, 'r', encoding='utf-8-sig', newline='') as f:
        for i, row in enumerate(csv.reader(f)):
            if not row: continue
            jan = normalize_jan(row[0])
            if jan and jan != 'Undefined' and jan.isdigit() and len(jan) == 13:
                jan13 = jan
                if jan13 in seen_in_list:
                    print(f"⏭️ 入力ファイル内で重複のためスキップ: JAN {jan13}")
                    continue
                seen_in_list.add(jan13)
                if jan13 in existing_jans:
                    update_jans.append(jan13)
                    print(f"🔄 更新対象: JAN {jan13}")
                elif jan13 in main_product_jans:
                    print(f"⏭️ 既に {PRODUCT_CSV} に登録済みのためスキップ: JAN {jan13}")
                else:
                    new_jans.append(jan13)
            else:
                print(f"⚠️ 無効な行 {i+1}: '{row[0]}'")

    all_jans = new_jans + update_jans

    if not all_jans:
        print("\n✅ 処理対象のJANコードはありません。処理を終了します。")
        _write_summary_json(summary_json_path, {
            "output_csv": target_csv,
            "default_status": effective_default_status,
            "requested_jans": [],
            "collected": [],
            "updated": [],
            "reviews": [],
            "gemini_calls": get_gemini_call_count(),
            "gemini_max_calls": GEMINI_MAX_CALLS_PER_RUN,
            "total_rows_in_output": len(existing_rows),
        })
        return

    print(f"\n{'='*60}")
    print(f"🆕 新規JANコード: {len(new_jans)}件 / 🔄 更新JANコード: {len(update_jans)}件 を処理します")
    print(f"{'='*60}")

    def write_products_csv(collected_count=0, updated_count=0):
        if 'status' not in fieldnames:
            existing_rows.sort(key=lambda r: (0, normalize_jan(r.get('jan', '#'))) if r.get('jan', '#') != '#' and r['jan'].isdigit() else (1, r.get('name', '')))
        out_dir = os.path.dirname(os.path.abspath(target_csv))
        if out_dir:
            os.makedirs(out_dir, exist_ok=True)
        with open(target_csv, 'w', encoding='utf-8-sig', newline='') as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction='ignore')
            writer.writeheader()
            writer.writerows(existing_rows)
        print(f"\n✅ {target_csv} を更新しました（全{len(existing_rows)}行、新規{collected_count}件・更新{updated_count}件）")
        print(f"💡 内容を確認するには ODS で開くか、以下のコマンドを実行:")
        print(f"   python3 csv_to_json.py")
        if 'status' in fieldnames:
            print(f"💡 公開したい行は先頭の status を 'ok' に変更して保存してください")
        else:
            print(f"💡 手動で微調整したい場合は pet925_master.ods の products シートに貼り付けてください")

    if img_only:
        print("🖼 画像のみ更新モード（名前・説明・タグは変更しません）")
        updated_count = fill_images_only(all_jans, existing_row_index, existing_rows)
        sibling_filled = apply_sibling_images(existing_rows)
        print(f"\n{'='*60}")
        print(f"完了: img 更新 {updated_count}件 / 兄弟SKU補完 {sibling_filled}件")
        if updated_count or sibling_filled:
            write_products_csv(updated_count=updated_count + sibling_filled)
        else:
            print("画像の更新はありませんでした。")
        return

    # ── 各JANを処理（Step 1: 楽天/Yahooで画像・価格を取得） ──
    collected = []
    updated = []
    reviews = []
    fetched_items = []
    success_count = 0
    update_jans_set = set(update_jans)

    for idx, jan in enumerate(all_jans):
        if idx > 0:
            wait = 2.0 + random.uniform(0.5, 1.5)
            print(f"\n⏳ {wait:.0f}秒待機（レート制限回避）...")
            time.sleep(wait)

        is_update = jan in update_jans_set
        print(f"\n{'─'*50}")
        print(f"[{idx+1}/{len(all_jans)}] JAN: {jan} {'（更新）' if is_update else '（新規）'}")

        # Step 1: Product Search API v2（一発取得）
        prod_data = fetch_product_search_v2(jan)
        if prod_data and prod_data.get("name"):
            product_name = prod_data["name"]
            maker_name = prod_data.get("makerName") or prod_data.get("brandName") or ""
            raw_desc = prod_data.get("description") or ""
            catalog_price = prod_data.get("catalogPrice")
            image_url = prod_data.get("image")

            print(f"  ✅ Product Search API: {product_name[:40]}...")
            if maker_name:
                print(f"    メーカー: {maker_name}")
            if catalog_price:
                print(f"    価格: {catalog_price}円")
            if image_url:
                print(f"    画像: {image_url[:50]}...")
            else:
                print(f"    画像なし → 画像だけフォールバック")

            old_img = existing_row_index[jan].get('img') if is_update else None
            image_url = resolve_better_image(jan, product_name, image_url, reference_rows)
            image_url = pick_better_image(old_img, image_url)

            existing = existing_row_index.get(jan) if is_update else None
            brand_display = maker_name or ""
            price_str = str(catalog_price) if catalog_price and catalog_price > 0 else "0"

            new_row = {f: '#' for f in fieldnames}
            new_row['jan'] = jan
            new_row['name'] = product_name
            new_row['brand'] = brand_display
            new_row['img'] = image_url or '#'
            new_row['rak'] = '#'
            new_row['rak_p'] = price_str
            fetched_items.append({
                "jan": jan,
                "is_update": is_update,
                "shop_name": product_name,
                "maker_name": maker_name,
                "raw_desc": raw_desc,
                "new_row": new_row,
                "existing": existing,
            })
            continue

        # Step 1-b: Item Search API（フォールバック）
        print(f"  [フォールバック] Item Search API を試行...")
        item_data = fetch_item_search(jan)
        if item_data and item_data.get("name"):
            product_name = item_data["name"]
            image_url = item_data.get("image")
            item_url = item_data.get("url")

            print(f"  ✅ Item Search API: {product_name[:40]}...")

            old_img = existing_row_index[jan].get('img') if is_update else None
            image_url = resolve_better_image(jan, product_name, image_url, reference_rows, try_item=False, try_yahoo=True)
            image_url = pick_better_image(old_img, image_url)

            existing = existing_row_index.get(jan) if is_update else None
            new_row = {f: '#' for f in fieldnames}
            new_row['jan'] = jan
            new_row['name'] = product_name
            new_row['brand'] = ''
            new_row['img'] = image_url or '#'
            new_row['rak'] = item_url or '#'
            new_row['rak_p'] = '0'
            fetched_items.append({
                "jan": jan,
                "is_update": is_update,
                "shop_name": product_name,
                "maker_name": "",
                "raw_desc": "",
                "new_row": new_row,
                "existing": existing,
            })
            continue

        # Step 1-c: Yahoo! ショッピング（最終フォールバック）
        print(f"  [最終フォールバック] Yahoo!ショッピングAPI を試行...")
        yahoo_data = fetch_yahoo_shopping(jan)
        if yahoo_data and yahoo_data.get("name"):
            product_name = yahoo_data["name"]
            image_url = yahoo_data.get("image")

            print(f"  ✅ Yahoo! Shopping: {product_name[:40]}...")

            old_img = existing_row_index[jan].get('img') if is_update else None
            image_url = resolve_better_image(jan, product_name, image_url, reference_rows, try_item=False, try_yahoo=False)
            image_url = pick_better_image(old_img, image_url)

            existing = existing_row_index.get(jan) if is_update else None
            new_row = {f: '#' for f in fieldnames}
            new_row['jan'] = jan
            new_row['name'] = product_name
            new_row['brand'] = ''
            new_row['img'] = image_url or '#'
            new_row['yah'] = '#'
            new_row['rak_p'] = '0'
            fetched_items.append({
                "jan": jan,
                "is_update": is_update,
                "shop_name": product_name,
                "maker_name": "",
                "raw_desc": "",
                "new_row": new_row,
                "existing": existing,
            })
            continue

        print(f"  ❌ 全API失敗: JAN={jan}")

    # ── Step 2: 説明文・タグ・公式URLを最大5件まとめて生成 ──
    copies_by_jan = resolve_product_copies_batch(fetched_items, allowed_tags)
    for item in fetched_items:
        jan = item["jan"]
        existing = item["existing"]
        new_row = item["new_row"]
        copy = copies_by_jan[jan]
        record_review(reviews, jan, copy)
        apply_product_copy(new_row, existing, copy)

        if item["is_update"]:
            merged = merge_into_existing(existing_row_index[jan], new_row, fieldnames)
            updated.append(merged)
        else:
            if 'status' in fieldnames:
                new_row['status'] = effective_default_status or 'draft'
            collected.append(new_row)
        success_count += 1

    # ── 出力先CSV に追記・更新 ──
    print(f"\n{'='*60}")
    print(f"完了: {success_count}/{len(all_jans)}件取得成功（新規 {len(collected)}件 / 更新 {len(updated)}件）")
    if GEMINI_API_KEY:
        print(f"📊 Gemini API 呼び出し回数: {get_gemini_call_count()}/{GEMINI_MAX_CALLS_PER_RUN}回")

    if collected or updated:
        # 新規行を既存行リストに追加
        # （updated の内容は existing_row_index 経由で existing_rows 内のオブジェクトを
        #   直接書き換えているため、既に existing_rows に反映済み）
        new_valid_rows = [item for item in collected if item.get('jan', '')]
        if 'status' in fieldnames:
            # status 管理CSV（products_auto.csv等）は新着の確認待ち行を先頭に置く
            existing_rows[:0] = new_valid_rows
        else:
            existing_rows.extend(new_valid_rows)

        sibling_filled = apply_sibling_images(existing_rows)
        if sibling_filled:
            print(f"🧩 書き出し前の兄弟SKU補完: {sibling_filled}件")

        write_products_csv(collected_count=len(collected), updated_count=len(updated))
    else:
        print("どのAPIからもデータを取得できませんでした。")
        print("JANコードが正しいか確認してください。")

    _write_summary_json(summary_json_path, {
        "output_csv": target_csv,
        "default_status": effective_default_status,
        "requested_jans": all_jans,
        "collected": collected,
        "updated": updated,
        "reviews": reviews,
        "gemini_calls": get_gemini_call_count(),
        "gemini_max_calls": GEMINI_MAX_CALLS_PER_RUN,
        "total_rows_in_output": len(existing_rows),
    })

    review_lines = []
    if reviews:
        review_lines.append(f"要確認 {len(reviews)}件")
        review_lines.append("")
        for item in reviews:
            review_lines.append(f"{item['jan']} {item['name']}")
            for note in item["notes"]:
                review_lines.append(f"- {note}")
            review_lines.append("")
    else:
        review_lines.append("要確認はありません。")
    review_text = "\n".join(review_lines).rstrip() + "\n"
    with open(REVIEW_PATH, "w", encoding="utf-8") as review_file:
        review_file.write(review_text)
    print(f"\n{'='*60}")
    print(review_text.rstrip())
    print(f"確認リスト: {REVIEW_PATH}")


def _parse_cli_args(argv):
    parser = argparse.ArgumentParser(
        description="JANコードリストから商品情報を自動収集してCSVを更新します。"
    )
    parser.add_argument("jan_list", help="1列目に13桁JANコードを並べたCSVファイル")
    parser.add_argument("--img-only", action="store_true", help="画像URLのみ更新")
    parser.add_argument("--output", default=None, help="出力先CSVパス（既定: data/products.csv）")
    parser.add_argument("--default-status", default=None, help="新規行のstatus値（例: draft）")
    parser.add_argument("--summary-json", default=None, help="収集サマリーJSONの出力先パス")
    return parser.parse_args(argv)


if __name__ == '__main__':
    cli = _parse_cli_args(sys.argv[1:])
    main(
        cli.jan_list,
        img_only=cli.img_only,
        output_csv=cli.output,
        default_status=cli.default_status,
        summary_json_path=cli.summary_json,
    )