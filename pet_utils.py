"""
pet925プロジェクトの複数のPythonスクリプト（csv_to_json.py / auto_collect_all.py / check_links.py）から
共通で利用するユーティリティ集。

「いつ実行するか」に依存しない純粋な処理（文字列正規化、.env読み込み、CSV読み込み、
楽天/Yahoo APIリクエストの共通定数）をここに集約し、スクリプト間のコピペ重複を防ぐ。
"""
import csv
import os
import re
import unicodedata

# ─────────────────────────────────────────────
# 文字列・JANコードの正規化
# ─────────────────────────────────────────────

def normalize_text(s):
    """JS版のnormalizeと動作を合わせる（NFKC正規化 + ひらがなをカタカナへ変換）"""
    if not s:
        return ""
    s = unicodedata.normalize('NFKC', str(s))
    # ひらがな (U+3041-3096) を カタカナ (U+30A1-30F6) に変換 (+0x60)
    chars = []
    for char in s:
        cp = ord(char)
        if 0x3041 <= cp <= 0x3096:
            chars.append(chr(cp + 0x60))
        else:
            chars.append(char)
    s = "".join(chars).lower()
    return re.sub(r'\s+', ' ', s).strip()  # 連続する空白を1つに統合


def normalize_jan(jan_str):
    """
    JANコードを半角数字のみに正規化する。
    13桁未満は先頭ゼロ埋めで13桁にする。
    """
    jan = unicodedata.normalize('NFKC', str(jan_str)).strip().replace(" ", "").replace("-", "")
    if jan.isdigit() and 1 <= len(jan) < 13:
        return jan.zfill(13)
    return jan


def compact_norm(text):
    norm = normalize_text(text)
    return re.sub(r"[\s・/／\-‐―()（）【】\[\],、&＆]+", "", norm)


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
CARE_FEATURE_GROUPS = (
    ("毛玉", "ヘアボール", "ヘアーボール"),
    ("腎臓", "リナール", "キドニー"),
    ("尿路", "尿石", "ユリナリー", "ストルバイト"),
    ("皮膚", "スキン", "ダーマ", "被毛"),
    ("避妊", "去勢", "ステアライズド"),
    ("グレインフリー", "穀物不使用", "穀類不使用"),
    (
        "デンタル",
        "デンタルケア",
        "歯石",
        "歯垢",
        "オーラル",
        "歯の健康",
        "歯みがき",
        "歯磨き",
        "歯と歯ぐき",
        "oral",
        "t/d",
    ),
    ("関節", "モビリティ"),
    ("消化", "胃腸", "お腹", "センシティブ"),
)

# 商品区分（将来 CSV 列名は「商品区分」を想定。「種類」=犬猫区分と衝突させない）
PRODUCT_SEGMENT_FOOD = "food"
PRODUCT_SEGMENT_SNACK = "snack"
PRODUCT_SEGMENT_THERAPEUTIC = "therapeutic"
PRODUCT_SEGMENTS = (
    PRODUCT_SEGMENT_FOOD,
    PRODUCT_SEGMENT_SNACK,
    PRODUCT_SEGMENT_THERAPEUTIC,
)

# 拡張しやすい語彙リスト（順序: おやつ → 療法食 → それ以外は主食フード扱い）
PRODUCT_SEGMENT_SNACK_TERMS = (
    "おやつ",
    "スナック",
    "ジャーキー",
    "ちゅ〜る",
    "ちゅーる",
    "チュール",
    "かま",
    "トリーツ",
    "treat",
    "treats",
    "snack",
    "snacks",
    "ビスケット",
    "クッキー",
)
PRODUCT_SEGMENT_THERAPEUTIC_TERMS = (
    "療法食",
    "食事療法食",
    "プリスクリプション",
    "prescription",
    "ベテリナリー",
    "veterinary diet",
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


def care_features_match(query_text, candidate_text):
    """クエリに明確なケア目的語がある場合、候補にも同グループの語が含まれることを要求する。"""
    q_norm = normalize_text(query_text)
    c_norm = normalize_text(candidate_text)
    for group in CARE_FEATURE_GROUPS:
        norm_group = tuple(normalize_text(term) for term in group)
        if any(term in q_norm for term in norm_group):
            if not any(term in c_norm for term in norm_group):
                return False
    return True


def detect_product_segment(text):
    """
    商品名などから商品区分を判定する。
    戻り値: 'food' / 'snack' / 'therapeutic'
    （用品はブログ化のため対象外。未判定は主食フード扱い）
    """
    norm = normalize_text(text)
    if not norm:
        return PRODUCT_SEGMENT_FOOD
    for term in PRODUCT_SEGMENT_SNACK_TERMS:
        term_norm = normalize_text(term)
        if term_norm and term_norm in norm:
            return PRODUCT_SEGMENT_SNACK
    for term in PRODUCT_SEGMENT_THERAPEUTIC_TERMS:
        term_norm = normalize_text(term)
        if term_norm and term_norm in norm:
            return PRODUCT_SEGMENT_THERAPEUTIC
    return PRODUCT_SEGMENT_FOOD


def theme_allowed_product_segments(theme):
    """
    テーマ文から許可する商品区分の集合を返す。
    フード／おやつ／療法食のいずれも無いテーマは制限なし（None）。
    """
    norm = normalize_text(theme)
    if not norm:
        return None
    wants_food = ("フード" in norm) or ("総合栄養" in norm)
    wants_snack = any(
        normalize_text(term) in norm
        for term in ("おやつ", "スナック", "トリーツ", "treat", "snack")
    )
    wants_therapeutic = any(
        normalize_text(term) in norm
        for term in ("療法食", "食事療法", "プリスクリプション", "prescription")
    )
    if not (wants_food or wants_snack or wants_therapeutic):
        return None
    allowed = set()
    if wants_food:
        allowed.add(PRODUCT_SEGMENT_FOOD)
    if wants_snack:
        allowed.add(PRODUCT_SEGMENT_SNACK)
    if wants_therapeutic:
        allowed.add(PRODUCT_SEGMENT_THERAPEUTIC)
    return allowed


def product_segment_allowed_for_theme(theme, *texts):
    """テーマの商品区分制限に、候補テキスト群のいずれかが合うか。制限なしなら常に True。"""
    allowed = theme_allowed_product_segments(theme)
    if allowed is None:
        return True
    blob = " ".join(str(t or "") for t in texts)
    return detect_product_segment(blob) in allowed


# ─────────────────────────────────────────────
# .envファイル読み込み（環境変数を優先しつつ、.envファイルの値で補完・上書き）
# ─────────────────────────────────────────────

_ENV_FILE_CACHE = None


def _read_env_file():
    """.envファイルを1度だけ読み込み、key→valueの辞書にキャッシュして返す"""
    global _ENV_FILE_CACHE
    if _ENV_FILE_CACHE is not None:
        return _ENV_FILE_CACHE
    values = {}
    base_dir = os.path.dirname(os.path.abspath(__file__))
    env_path = os.path.join(base_dir, ".env")
    if os.path.exists(env_path):
        with open(env_path, "r", encoding="utf-8-sig") as f:
            for line in f:
                line = line.split('#')[0].strip()
                if not line or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                values[key.strip()] = value.strip().strip("'").strip('"')
    _ENV_FILE_CACHE = values
    return values


def get_env_value(primary_key, *alias_keys):
    """
    設定値を取得する共通ヘルパー。
    ターミナル環境変数(os.getenv)をベースにしつつ、.envファイルに同名キー（別名含む）が
    あればそちらを優先して返す。
    """
    value = os.getenv(primary_key)
    env_file = _read_env_file()
    for key in (primary_key,) + alias_keys:
        if key in env_file:
            value = env_file[key]
    return value


# ─────────────────────────────────────────────
# CSV読み込み（ヘッダー名ベースで読み込み、列の並び順変更に強くする）
# ─────────────────────────────────────────────

def load_dict_rows(path):
    """
    ヘッダー行付きCSVを csv.DictReader で読み込み、辞書のリストとして返す。
    列の「並び順」ではなく「列名」でアクセスするため、CSVの列順を入れ替えても壊れない。
    ファイルが存在しない場合は空リストを返す。
    """
    if not os.path.exists(path):
        return []
    with open(path, 'r', encoding='utf-8-sig', errors='replace', newline='') as f:
        reader = csv.DictReader(f)
        return [row for row in reader if row]


# ─────────────────────────────────────────────
# 楽天/Yahoo APIリクエストの共通定数
# ─────────────────────────────────────────────

RAKUTEN_REGISTERED_DOMAIN = "https://kyuni-f.github.io/pet925/"
RAKUTEN_REQUEST_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Origin": RAKUTEN_REGISTERED_DOMAIN,
    "Referer": RAKUTEN_REGISTERED_DOMAIN,  # 末尾が "//" にならないよう、二重スラッシュを修正
}

# 楽天商品検索API（マイクロサービス版 Product Search）: 白バックのきれいな公式カタログ画像を取得できる
RAKUTEN_PRODUCT_SEARCH_V2_URL = "https://openapi.rakuten.co.jp/ichibaproduct/api/Product/Search/20250801"
# 楽天商品検索API（マイクロサービス版 IchibaItem Search）: 店舗の出品情報を検索する
RAKUTEN_ITEM_SEARCH_URL = "https://openapi.rakuten.co.jp/ichibams/api/IchibaItem/Search/20260401"
# Yahoo!ショッピング商品検索API
YAHOO_SHOPPING_SEARCH_URL = "https://shopping.yahooapis.jp/ShoppingWebService/V3/itemSearch"
