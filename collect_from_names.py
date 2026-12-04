#!/usr/bin/env python3
"""
商品名リストから products.csv 行を作る専用スクリプト。
JAN リストからの収集（auto_collect_all.py）はそのまま残す。

使い方:
  python3 collect_from_names.py name_list.csv

name_list.csv は見出し付き:
  brand,name
  アカナ,パピー スモールブリード

1商品につき楽天 Product Search は1回。
JAN（productCode）と画像 URL はその応答から取る。
画像が空のときだけ、既存の画像補完（Item Search など）を使う。
公式ページ、説明文、タグは auto_collect_all と同じ処理に渡す。
近い商品が無い、容量が読めない行は CSV に足さない。
終わるとブラウザが開く。同じ JAN・同じ商品名を見比べて直し、
「CSVに反映」で商品名・ブランド・タグ・説明文・容量だけを書き戻す。
見送り（JANが無い行）はボタンでは書けない。
"""

import csv
import json
import os
import random
import re
import socket
import sys
import time
import webbrowser
from difflib import SequenceMatcher
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from pet_utils import (
    normalize_jan,
    normalize_text,
    RAKUTEN_PRODUCT_SEARCH_V2_URL,
    RAKUTEN_REQUEST_HEADERS,
)
from auto_collect_all import (
    FIELD_NAMES,
    PRODUCT_CSV,
    RAKUTEN_ACCESS_KEY,
    RAKUTEN_APP_ID,
    GEMINI_API_KEY,
    WEIGHT_RE,
    _get_with_retry,
    apply_product_copy,
    apply_sibling_images,
    fetch_product_search_v2,
    find_smallest_jan_with_gemini_grounding,
    get_gemini_call_count,
    get_gemini_max_calls_per_run,
    is_gemini_call_limit_reached,
    load_allowed_tags,
    merge_into_existing,
    product_image_url,
    product_to_result,
    resolve_better_image,
    resolve_product_copy,
    sibling_family_key,
    unwrap_product_entry,
    pick_better_image,
)

REVIEW_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "name_collect_review.txt")
NAME_RATIO = 0.9
EDIT_FIELDS = ("name", "brand", "tags", "desc", "size")
REVIEW_HOST = "127.0.0.1"
REVIEW_PORT_START = 8766
# 楽天の商品名に付く動物ラベル。容量違いを同じ商品として比べるときだけ外す。
SPECIES_LABEL_RE = re.compile(r"犬・ドッグ|猫・キャット")


def weight_grams(name):
    """商品名の最初の容量をグラムにする。読めなければ None。"""
    match = WEIGHT_RE.search(name or "")
    if not match:
        return None
    text = re.sub(r"\s+", "", match.group(0)).lower()
    number = re.match(r"[\d.]+", text)
    if not number:
        return None
    try:
        amount = float(number.group(0))
    except ValueError:
        return None
    if amount <= 0:
        return None
    if text.endswith("kg"):
        return amount * 1000
    return amount


def _strip_brand(key, brand):
    brand_key = sibling_family_key(brand)
    if brand_key and brand_key in key:
        return key.replace(brand_key, "", 1)
    return key


def names_close(query_name, product_name, brand):
    """容量とブランドを外した名前が、同じ商品と言えるときだけ True。"""
    left = _strip_brand(sibling_family_key(SPECIES_LABEL_RE.sub(" ", query_name)), brand)
    right = _strip_brand(sibling_family_key(SPECIES_LABEL_RE.sub(" ", product_name)), brand)
    if len(left) < 2 or len(right) < 2:
        return False
    if left == right:
        return True
    if len(left) < 4 or len(right) < 4:
        return False
    return SequenceMatcher(None, left, right).ratio() >= NAME_RATIO


def maker_matches(product, brand, product_name):
    want = normalize_text(brand)
    if not want:
        return False
    blob = normalize_text(" ".join([
        str(product.get("makerName") or ""),
        str(product.get("brandName") or ""),
        product_name or "",
    ]))
    return want in blob


def product_jan(product):
    jan = normalize_jan(product.get("productCode") or "")
    if jan.isdigit() and len(jan) == 13:
        return jan
    return ""


def catalog_name(product):
    return product.get("productName") or product.get("productTitle") or product.get("title") or ""


def choose_smallest(products, brand, name):
    """
    メーカーが一致し、名前が近く、容量が読めるヒットから、一番小さい容量を返す。
    戻り値は (product or None, 理由, 候補名のリスト)。
    """
    close = []
    brand_names = []
    for product in products:
        pname = catalog_name(product)
        if not maker_matches(product, brand, pname):
            continue
        if len(brand_names) < 5 and pname:
            brand_names.append(pname)
        if not names_close(name, pname, brand):
            continue
        grams = weight_grams(pname)
        jan = product_jan(product)
        close.append((grams, jan, product, pname))

    usable = [item for item in close if item[0] is not None and item[1]]
    if usable:
        usable.sort(key=lambda item: (item[0], 0 if product_image_url(item[2]) else 1, item[1]))
        return usable[0][2], "", [item[3] for item in usable[:5]]
    if close and any(item[0] is None for item in close):
        return None, "容量が読めないため、JANを確定できませんでした", [item[3] for item in close[:5]]
    if close:
        return None, "JANを確定できませんでした", [item[3] for item in close[:5]]
    if brand_names:
        return None, "名前が近い商品がありませんでした", brand_names
    return None, "メーカーが一致する商品がありませんでした", []


def search_by_keyword(keyword):
    """商品名で Product Search を1回叩く。製品辞書のリストを返す。"""
    if not RAKUTEN_APP_ID or not RAKUTEN_ACCESS_KEY:
        return None, "楽天APIが未設定です"
    params = {
        "applicationId": RAKUTEN_APP_ID.strip(),
        "accessKey": RAKUTEN_ACCESS_KEY.strip(),
        "format": "json",
        "keyword": keyword,
        "hits": 30,
    }
    try:
        resp = _get_with_retry(
            RAKUTEN_PRODUCT_SEARCH_V2_URL,
            params,
            RAKUTEN_REQUEST_HEADERS,
            10,
            "商品名検索",
            keyword,
        )
    except Exception as e:
        return None, f"商品名検索の通信に失敗しました: {e}"
    if resp.status_code == 429:
        return None, "楽天APIのレート制限です"
    if resp.status_code != 200:
        return None, f"商品名検索エラー {resp.status_code}"
    try:
        data = resp.json()
    except ValueError:
        return None, "商品名検索の応答がJSONではありません"
    raw = data.get("Products") or data.get("products") or []
    if not isinstance(raw, list):
        return [], ""
    products = [p for p in (unwrap_product_entry(entry) for entry in raw) if p]
    return products, ""


def load_name_list(path):
    rows = []
    seen = set()
    with open(path, "r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        fields = set(reader.fieldnames or [])
        if "brand" not in fields or "name" not in fields:
            print("エラー: 見出し行に brand と name が必要です。")
            print("例: brand,name")
            sys.exit(1)
        for i, row in enumerate(reader, start=2):
            brand = (row.get("brand") or "").strip()
            name = (row.get("name") or "").strip()
            if not brand and not name:
                continue
            if not brand or not name:
                print(f"⚠️ {i}行目は brand と name の両方が必要です")
                continue
            key = normalize_text(f"{brand} {name}")
            if key in seen:
                print(f"⏭️ 入力内の重複をスキップ: {brand} {name}")
                continue
            seen.add(key)
            rows.append((brand, name))
    return rows


def price_text(value):
    try:
        num = int(float(value))
    except (TypeError, ValueError):
        return "0"
    return str(num) if num > 0 else "0"


def load_products():
    rows = []
    fieldnames = list(FIELD_NAMES)
    if os.path.exists(PRODUCT_CSV) and os.path.getsize(PRODUCT_CSV) > 0:
        with open(PRODUCT_CSV, "r", encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            fieldnames = list(reader.fieldnames or fieldnames)
            rows = list(reader)
    index = {}
    for row in rows:
        jan = normalize_jan(row.get("jan", ""))
        if jan and jan != "#":
            index[jan] = row
    return rows, fieldnames, index


def name_key(brand, name):
    """ビルドと同じく、ブランドと空白を除いた商品名で同一視する。"""
    brand_key = normalize_text(brand)
    name_key_text = "".join(normalize_text(name).split())
    if not brand_key or not name_key_text:
        return ""
    return f"{brand_key}|{name_key_text}"


def blank_to_empty(value):
    text = (value or "").strip()
    return "" if text == "#" else text


def field_snapshot(row):
    return {field: blank_to_empty(row.get(field)) for field in EDIT_FIELDS}


def find_same_names(rows, brand, name, jan):
    """別 JAN で、ブランドと商品名が同じ既存行を返す。"""
    key = name_key(brand, name)
    if not key:
        return []
    found = []
    for row in rows:
        other = normalize_jan(row.get("jan", ""))
        if not other or other == jan or other == "#":
            continue
        if name_key(row.get("brand"), row.get("name")) != key:
            continue
        found.append({
            "jan": other,
            "name": blank_to_empty(row.get("name")),
            "size": blank_to_empty(row.get("size")),
        })
    return found


def save_products(rows, fieldnames):
    def sort_key(row):
        jan = normalize_jan(row.get("jan", "#"))
        if jan and jan != "#" and jan.isdigit():
            return (0, jan)
        return (1, row.get("name", ""))

    rows.sort(key=sort_key)
    with open(PRODUCT_CSV, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def write_products(rows, fieldnames, collected_count, updated_count):
    save_products(rows, fieldnames)
    print(f"\n✅ products.csv を更新しました（全{len(rows)}行、新規{collected_count}件・更新{updated_count}件）")
    print("💡 サイトに出すには: python3 csv_to_json.py")


def apply_to_rows(rows, items):
    """JANが一致する行の5列だけを、画面の入力で上書きする。"""
    index = {}
    for row in rows:
        jan = normalize_jan(row.get("jan", ""))
        if jan and jan != "#":
            index[jan] = row
    updated = []
    errors = []
    for item in items:
        if not isinstance(item, dict):
            continue
        jan = normalize_jan(item.get("jan") or "")
        if not (jan.isdigit() and len(jan) == 13) or jan not in index:
            errors.append({"jan": jan, "error": "products.csv にこの JAN がありません"})
            continue
        name = str(item.get("name") or "").strip()
        if not name or name == "#":
            errors.append({"jan": jan, "error": "商品名が空です"})
            continue
        row = index[jan]
        for field in EDIT_FIELDS:
            value = str(item.get(field) or "").strip()
            row[field] = "#" if not value or value == "#" else value
        row["name"] = name
        updated.append(jan)
    return updated, errors


def write_review(entries):
    lines = []
    if entries:
        lines.append(f"要確認 {len(entries)}件")
        lines.append("")
        for entry in entries:
            lines.append(entry["title"])
            for note in entry["notes"]:
                lines.append(f"- {note}")
            candidates = entry.get("candidates") or []
            if candidates:
                lines.append("- 候補: " + " / ".join(candidates))
            lines.append("")
    else:
        lines.append("要確認はありません。")
    text = "\n".join(lines).rstrip() + "\n"
    with open(REVIEW_PATH, "w", encoding="utf-8") as f:
        f.write(text)
    print(f"\n{'=' * 60}")
    print(text.rstrip())
    print(f"確認リスト: {REVIEW_PATH}")


def page_flags(is_update, same_names):
    flags = []
    if is_update:
        flags.append("same_jan")
    if same_names:
        flags.append("same_name")
    if not flags:
        flags.append("new")
    return flags


REVIEW_PAGE = """<!DOCTYPE html>
<html lang="ja">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>商品名収集の確認</title>
<style>
  body { margin: 0; font-family: sans-serif; background: #f6f3ee; color: #241c16; }
  header, main { max-width: 880px; margin: 0 auto; padding: 20px 16px; }
  header p { line-height: 1.6; }
  article { background: #fff; border: 1px solid #e4d9cc; border-radius: 12px; padding: 16px; margin: 0 0 16px; }
  article.same_jan { border-color: #e0b15a; }
  article.same_name { border-color: #d07a45; }
  article.skip { background: #f3f0ec; }
  .flags { display: flex; gap: 8px; flex-wrap: wrap; margin-bottom: 8px; }
  .flag { font-size: 12px; padding: 2px 8px; border-radius: 999px; background: #efe7dc; }
  .same_jan > .flags .flag.same_jan { background: #f6e3b8; }
  .same_name > .flags .flag.same_name { background: #f6d2c0; }
  h2 { font-size: 16px; margin: 0 0 8px; }
  .meta, .note, .old { font-size: 14px; line-height: 1.5; color: #5c5148; }
  img { width: 96px; height: 96px; object-fit: contain; background: #fafafa; border-radius: 8px; }
  label { display: block; font-size: 13px; margin: 10px 0 4px; }
  input, textarea { width: 100%; box-sizing: border-box; font: inherit; padding: 8px; border: 1px solid #d9cfc3; border-radius: 8px; }
  textarea { min-height: 72px; }
  button.restore { margin-top: 8px; }
  .bar { position: sticky; bottom: 0; background: #fff; border-top: 1px solid #e4d9cc; padding: 12px 16px; }
  .bar-inner { max-width: 880px; margin: 0 auto; display: flex; gap: 12px; align-items: center; }
  button { font: inherit; background: #241c16; color: #fff; border: 0; border-radius: 8px; padding: 10px 16px; cursor: pointer; }
  button:disabled { opacity: 0.5; cursor: default; }
  #status { font-size: 14px; }
</style>
</head>
<body>
<header>
  <h1>商品名収集の確認</h1>
  <p>商品名・ブランド・タグ・説明文・容量を直して「CSVに反映」を押すと、その JAN の5列だけが products.csv に書き戻ります。画像と公式URLは変わりません。見送りの行は JAN が無いので反映できません。このページを開いているあいだは、ターミナルを閉じないでください。</p>
</header>
<main id="list"></main>
<div class="bar"><div class="bar-inner">
  <button id="apply" type="button">CSVに反映</button>
  <span id="status"></span>
</div></div>
<script>
const ROWS = __ROWS__;
const FIELDS = [
  ["name", "商品名"],
  ["brand", "ブランド"],
  ["tags", "タグ"],
  ["desc", "説明文"],
  ["size", "容量"]
];
const FLAG_LABEL = { new: "新規", same_jan: "同じJAN", same_name: "同じ商品名", skip: "見送り" };
const list = document.getElementById("list");

function addText(parent, tag, text) {
  const el = document.createElement(tag);
  el.textContent = text;
  parent.appendChild(el);
  return el;
}

ROWS.forEach((row) => {
  const card = document.createElement("article");
  card.className = (row.flags || []).join(" ");
  if (row.jan) card.dataset.jan = row.jan;
  const flags = document.createElement("div");
  flags.className = "flags";
  (row.flags || []).forEach((flag) => {
    const chip = addText(flags, "span", FLAG_LABEL[flag] || flag);
    chip.className = "flag " + flag;
  });
  card.appendChild(flags);
  addText(card, "h2", row.query || row.jan || "確認");
  if (row.jan) addText(card, "p", "JAN " + row.jan).className = "meta";
  (row.notes || []).forEach((note) => addText(card, "p", note).className = "note");
  if (row.candidates && row.candidates.length) {
    addText(card, "p", "候補: " + row.candidates.join(" / ")).className = "note";
  }
  (row.same_names || []).forEach((other) => {
    addText(card, "p", "既存の同じ商品名: JAN " + other.jan + " / " + (other.name || "") + (other.size ? " / " + other.size : "")).className = "note";
  });
  if (row.img) {
    const img = document.createElement("img");
    img.src = row.img;
    img.alt = "";
    card.appendChild(img);
  }
  if (row.old) {
    const old = addText(card, "p", "既存: " + [row.old.name, row.old.brand, row.old.tags, row.old.desc, row.old.size].filter(Boolean).join(" / "));
    old.className = "old";
  }
  if (row.fields) {
    FIELDS.forEach(([key, label]) => {
      const id = row.jan + "-" + key;
      const lab = addText(card, "label", label);
      lab.htmlFor = id;
      const input = key === "desc" ? document.createElement("textarea") : document.createElement("input");
      input.id = id;
      input.dataset.field = key;
      input.value = row.fields[key] || "";
      card.appendChild(input);
    });
    if (row.old) {
      const restore = addText(card, "button", "既存の値を入れる");
      restore.type = "button";
      restore.className = "restore";
      restore.addEventListener("click", () => {
        FIELDS.forEach(([key]) => {
          card.querySelector("[data-field='" + key + "']").value = row.old[key] || "";
        });
      });
    }
  }
  list.appendChild(card);
});

const applyButton = document.getElementById("apply");
if (!ROWS.some((row) => row.jan && row.fields)) applyButton.disabled = true;
applyButton.addEventListener("click", async () => {
  const items = [...document.querySelectorAll("article[data-jan]")].map((card) => {
    const item = { jan: card.dataset.jan };
    FIELDS.forEach(([key]) => {
      item[key] = card.querySelector("[data-field='" + key + "']").value;
    });
    return item;
  });
  applyButton.disabled = true;
  const status = document.getElementById("status");
  status.textContent = "反映しています…";
  try {
    const res = await fetch("/api/apply", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ items })
    });
    const data = await res.json();
    if (!res.ok) {
      status.textContent = data.error || "反映できませんでした";
    } else {
      const errs = (data.errors || []).map((err) => err.jan + ": " + err.error).join(" ");
      status.textContent = data.updated + "件を反映しました。" + (errs ? " " + errs : "");
    }
  } catch (err) {
    status.textContent = "反映できませんでした。ターミナルが動いているか確認してください。";
  }
  applyButton.disabled = false;
});
</script>
</body>
</html>
"""


def review_html(rows):
    payload = json.dumps(rows, ensure_ascii=False).replace("<", "\\u003c")
    return REVIEW_PAGE.replace("__ROWS__", payload)


def send_json(handler, status, payload):
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", "no-store")
    handler.end_headers()
    handler.wfile.write(body)


class ReviewHandler(BaseHTTPRequestHandler):
    rows = []

    def log_message(self, fmt, *args):
        return

    def do_GET(self):
        if self.path.split("?", 1)[0] != "/":
            self.send_error(404, "Not Found")
            return
        body = review_html(self.rows).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if self.path.split("?", 1)[0] != "/api/apply":
            self.send_error(404, "Not Found")
            return
        length = int(self.headers.get("Content-Length") or 0)
        if length > 1_000_000:
            send_json(self, 400, {"error": "リクエストが大きすぎます。"})
            return
        raw = self.rfile.read(length) if length else b"{}"
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            send_json(self, 400, {"error": "JSON を解析できません。"})
            return
        items = payload.get("items")
        if not isinstance(items, list):
            send_json(self, 400, {"error": "反映する行がありません。"})
            return
        try:
            rows, fieldnames, _index = load_products()
            updated, errors = apply_to_rows(rows, items)
            if updated:
                save_products(rows, fieldnames)
        except OSError as e:
            send_json(self, 500, {"error": f"CSVを上書きできません。LibreOfficeで開いている場合は閉じてください。 ({e})"})
            return
        print(f"📝 確認ページから反映: {len(updated)}件")
        send_json(self, 200, {"updated": len(updated), "errors": errors})


def find_free_port(start=REVIEW_PORT_START):
    for port in range(start, start + 10):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.bind((REVIEW_HOST, port))
                return port
            except OSError:
                continue
    raise RuntimeError("空きポートが見つかりませんでした。")


def serve_review(rows):
    ReviewHandler.rows = rows
    port = find_free_port()
    server = ThreadingHTTPServer((REVIEW_HOST, port), ReviewHandler)
    origin = f"http://{REVIEW_HOST}:{port}/"
    print(f"\n📝 確認ページ: {origin}")
    print("直して「CSVに反映」を押してください。終了するには Ctrl+C")
    try:
        webbrowser.open(origin)
    except Exception:
        pass
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n確認ページを停止しました。")
        server.server_close()


def collect_one(brand, name, allowed_tags, existing_rows, existing_index, fieldnames):
    """1商品を検索して行を作る。失敗時は (None, review_entry)。"""
    keyword = f"{brand} {name}".strip()
    print(f"  検索: {keyword}")
    products, error = search_by_keyword(keyword)
    if error:
        print(f"  ❌ {error}")
        return None, {"title": f"{brand} / {name}", "notes": [error], "candidates": []}
    chosen, reason, candidates = choose_smallest(products, brand, name)
    if not chosen:
        if GEMINI_API_KEY:
            if is_gemini_call_limit_reached():
                reason = (
                    f"Gemini API 呼び出し上限に達しているためJAN補完をスキップしました "
                    f"({get_gemini_call_count()}/{get_gemini_max_calls_per_run()}回)"
                )
                print(f"  🛑 {reason}")
            else:
                print(f"  ℹ️ 楽天検索だけでは確定できないため、Gemini GroundingでJANを探索します")
                fallback = find_smallest_jan_with_gemini_grounding(
                    brand,
                    name,
                    exclude_jans=set(existing_index.keys()),
                    exclude_names={normalize_text(row.get("name", "")) for row in existing_rows},
                )
                jan = fallback.get("jan") or ""
                if jan:
                    gemini_data = fetch_product_search_v2(jan, exact_jan_only=True) or {}
                    if gemini_data.get("name"):
                        chosen = {
                            "productCode": jan,
                            "productName": gemini_data.get("name"),
                            "makerName": gemini_data.get("makerName"),
                            "brandName": gemini_data.get("brandName"),
                            "productDescription": gemini_data.get("description"),
                            "catalogPrice": gemini_data.get("catalogPrice"),
                            "mediumImageUrl": gemini_data.get("image"),
                        }
                        print(f"  ✅ Gemini候補JANを採用: {jan}")
                    else:
                        reason = "GeminiでJANは特定できましたが、楽天で商品情報を取得できませんでした"
                else:
                    reason = fallback.get("reason") or reason
        if not chosen:
            print(f"  ⚠️ {reason}")
            return None, {"title": f"{brand} / {name}", "notes": [reason], "candidates": candidates}

    facts = product_to_result(chosen) or {}
    catalog = facts.get("name") or catalog_name(chosen)
    jan = product_jan(chosen)
    maker = facts.get("makerName") or facts.get("brandName") or brand
    image = facts.get("image")
    grams = weight_grams(catalog)
    print(f"  ✅ 最小容量: {catalog[:60]} ({grams:g}g)")
    print(f"    JAN: {jan}")
    if image:
        print(f"    画像: {image[:50]}...")
    else:
        print("    画像なし → 画像だけ補完")
        image = resolve_better_image(jan, catalog, image, existing_rows)

    is_update = jan in existing_index
    existing = existing_index.get(jan)
    if existing:
        image = pick_better_image(existing.get("img"), image)

    copy = resolve_product_copy(catalog, maker, facts.get("description") or "", jan, allowed_tags, existing)
    notes = list(copy["notes"])
    for note in notes:
        print(f"    ⚠️ 要確認: {note}")

    new_row = {field: "#" for field in fieldnames}
    new_row["jan"] = jan
    new_row["name"] = catalog
    new_row["brand"] = brand
    new_row["img"] = image or "#"
    new_row["rak"] = "#"
    new_row["rak_p"] = price_text(facts.get("catalogPrice"))
    apply_product_copy(new_row, existing, copy)

    review = None
    if notes:
        review = {"title": f"{jan} {copy['name'] or catalog}", "notes": notes, "candidates": []}
    return (new_row, is_update, review), None


def main(name_list_path):
    if not os.path.exists(name_list_path):
        print(f"エラー: 商品名リスト '{name_list_path}' が見つかりません。")
        sys.exit(1)
    if not RAKUTEN_APP_ID or not RAKUTEN_ACCESS_KEY:
        print("❌ エラー: 楽天APIの設定が不足しています（RAKUTEN_APP_ID, RAKUTEN_ACCESS_KEY）")
        sys.exit(1)

    print(f"{'=' * 60}")
    print("pet925 商品名からの収集")
    print(f"{'=' * 60}")
    print("🔑 楽天API: 設定済み（1商品につき Product Search 1回）")
    if GEMINI_API_KEY:
        print("🔑 Gemini API: 設定済み（説明文だけ自動生成。タグはプログラムが判定）")
        print(f"🛡️ Gemini API 呼び出し上限: 最大 {get_gemini_max_calls_per_run()}回/実行")
    else:
        print("⚠️ Gemini API: 未設定（説明文は自動生成されません）")
    print("🔎 公式情報探索: Gemini Google検索連携を使用")

    allowed_tags = load_allowed_tags()
    names = load_name_list(name_list_path)
    if not names:
        print("\n✅ 処理対象の商品名はありません。")
        write_review([])
        return

    existing_rows, fieldnames, existing_index = load_products()
    print(f"\n📂 既存 products.csv: {len(existing_rows)}行")
    print(f"🆕 商品名: {len(names)}件")

    collected = 0
    updated = 0
    skipped = 0
    reviews = []
    events = []
    changed = False

    for idx, (brand, name) in enumerate(names):
        if idx > 0:
            wait = 3.0 + random.uniform(0.5, 2.0)
            print(f"\n⏳ {wait:.0f}秒待機（レート制限回避）...")
            time.sleep(wait)
        print(f"\n{'─' * 50}")
        print(f"[{idx + 1}/{len(names)}] {brand} / {name}")
        query = f"{brand} / {name}"
        result, failure = collect_one(
            brand, name, allowed_tags, existing_rows, existing_index, fieldnames,
        )
        if failure:
            reviews.append(failure)
            events.append({
                "jan": "",
                "query": query,
                "flags": ["skip"],
                "notes": failure["notes"],
                "candidates": failure.get("candidates") or [],
                "same_names": [],
                "old": None,
                "fields": None,
                "img": "",
            })
            skipped += 1
            continue
        new_row, is_update, review = result
        jan = new_row["jan"]
        same_names = find_same_names(existing_rows, new_row.get("brand"), new_row.get("name"), jan)
        notes = list(review["notes"]) if review else []
        if is_update:
            notes.append("同じJANの既存行を上書きしました")
        if same_names:
            listed = ", ".join(item["jan"] for item in same_names)
            notes.append(f"同じ商品名の既存行があります: {listed}")
        if notes:
            reviews.append({"title": f"{jan} {new_row.get('name')}", "notes": notes, "candidates": []})
        old = None
        if is_update:
            old = field_snapshot(existing_index[jan])
            merge_into_existing(existing_index[jan], new_row, fieldnames)
            updated += 1
            print(f"  🔄 既存JANを更新: {jan}")
        else:
            existing_rows.append(new_row)
            existing_index[jan] = new_row
            collected += 1
            print(f"  🆕 追加: {jan}")
        if same_names:
            print(f"    ⚠️ 同じ商品名の既存行: {', '.join(item['jan'] for item in same_names)}")
        events.append({
            "jan": jan,
            "query": query,
            "flags": page_flags(is_update, same_names),
            "notes": notes,
            "candidates": [],
            "same_names": same_names,
            "old": old,
        })
        changed = True

    if changed:
        filled = apply_sibling_images(existing_rows)
        if filled:
            print(f"🧩 書き出し前の兄弟SKU補完: {filled}件")
        write_products(existing_rows, fieldnames, collected, updated)
    else:
        print("\nproducts.csv は変更していません。")

    page_rows = []
    for event in events:
        jan = event.get("jan") or ""
        row = existing_index.get(jan) if jan else None
        img = ""
        fields = None
        if row:
            fields = field_snapshot(row)
            image = (row.get("img") or "").strip()
            if image.startswith("http://") or image.startswith("https://"):
                img = image
        page_rows.append({
            "jan": jan,
            "query": event["query"],
            "flags": event["flags"],
            "notes": event["notes"],
            "candidates": event["candidates"],
            "same_names": event["same_names"],
            "old": event["old"],
            "fields": fields,
            "img": img,
        })

    print(f"\n{'=' * 60}")
    print(f"完了: 新規 {collected}件 / 更新 {updated}件 / 見送り {skipped}件")
    if GEMINI_API_KEY:
        print(f"📊 Gemini API 呼び出し回数: {get_gemini_call_count()}/{get_gemini_max_calls_per_run()}回")
    write_review(reviews)
    if page_rows:
        serve_review(page_rows)


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args:
        print("使用法: python3 collect_from_names.py name_list.csv")
        print("")
        print("name_list.csv の形式: 見出し brand,name")
        print("例: python3 collect_from_names.py name_list.csv")
        sys.exit(1)
    main(args[0])
