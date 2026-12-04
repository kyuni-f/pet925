#!/usr/bin/env python3
"""
Gemini API 安全ガード・404スキップ・429高速切替・説明文文字数リトライ・犬猫誤マッチ除外のユニットテスト。
外部APIには一切アクセスせず、すべてモックで検証する。
"""

import os
import sys
import types
import unittest
from unittest.mock import patch

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

try:
    import requests as _requests  # noqa: F401
except ModuleNotFoundError:
    stub = types.ModuleType("requests")

    def _unmocked(*_args, **_kwargs):
        raise RuntimeError("requests is stubbed in unit tests; mock requests.get/post")

    stub.get = _unmocked
    stub.post = _unmocked
    sys.modules["requests"] = stub

import auto_collect_all
import auto_discover
import collect_from_names


class FakeResponse:
    def __init__(self, status_code, payload=None, headers=None):
        self.status_code = status_code
        self._payload = payload if payload is not None else {}
        self.headers = headers or {}

    def json(self):
        return self._payload


def _gemini_ok_response(obj):
    import json

    return FakeResponse(
        200,
        {
            "candidates": [
                {
                    "content": {
                        "parts": [{"text": json.dumps(obj, ensure_ascii=False)}]
                    }
                }
            ]
        },
    )


class TestGeminiGuardsAndFallback(unittest.TestCase):
    def setUp(self):
        auto_collect_all.reset_gemini_runtime_state()
        self._orig_key = auto_collect_all.GEMINI_API_KEY
        self._orig_max_calls = auto_collect_all.GEMINI_MAX_CALLS_PER_RUN
        self._orig_min_interval = auto_collect_all.GEMINI_MIN_INTERVAL_SECONDS
        self._orig_max_fallback = auto_collect_all.GEMINI_MAX_FALLBACK_MODELS
        auto_collect_all.GEMINI_API_KEY = "test-api-key"
        auto_collect_all.GEMINI_MAX_CALLS_PER_RUN = 10
        auto_collect_all.GEMINI_MIN_INTERVAL_SECONDS = 0.0
        auto_collect_all.GEMINI_MAX_FALLBACK_MODELS = 3

    def tearDown(self):
        auto_collect_all.GEMINI_API_KEY = self._orig_key
        auto_collect_all.GEMINI_MAX_CALLS_PER_RUN = self._orig_max_calls
        auto_collect_all.GEMINI_MIN_INTERVAL_SECONDS = self._orig_min_interval
        auto_collect_all.GEMINI_MAX_FALLBACK_MODELS = self._orig_max_fallback
        auto_collect_all.reset_gemini_runtime_state()

    def test_parse_int_env_reads_override_and_defaults_safely(self):
        """GEMINI_MAX_CALLS_PER_RUN の環境変数パースがデフォルト・正常値・不正値を正しく扱う。"""
        with patch("auto_collect_all.get_env_value", return_value=None):
            self.assertEqual(auto_collect_all._parse_int_env("GEMINI_MAX_CALLS_PER_RUN", 10), 10)
        with patch("auto_collect_all.get_env_value", return_value="15"):
            self.assertEqual(auto_collect_all._parse_int_env("GEMINI_MAX_CALLS_PER_RUN", 10), 15)
        with patch("auto_collect_all.get_env_value", return_value="invalid"):
            self.assertEqual(auto_collect_all._parse_int_env("GEMINI_MAX_CALLS_PER_RUN", 10), 10)
        with patch("auto_collect_all.get_env_value", return_value="-5"):
            self.assertEqual(auto_collect_all._parse_int_env("GEMINI_MAX_CALLS_PER_RUN", 10, min_value=0), 0)

    def test_max_calls_per_run_stops_cleanly(self):
        """1プロセスあたりの総呼び出し回数上限到達後はAPIを呼ばず安全に打ち切る。"""
        auto_collect_all.GEMINI_MAX_CALLS_PER_RUN = 2
        posted_urls = []

        def fake_post(url, json=None, timeout=45):
            posted_urls.append(url)
            return _gemini_ok_response({"ok": len(posted_urls)})

        with patch("auto_collect_all.requests.post", side_effect=fake_post), \
             patch("auto_collect_all.time.sleep") as mock_sleep:
            r1, err1 = auto_collect_all._gemini_json("prompt-1", use_grounding=False)
            r2, err2 = auto_collect_all._gemini_json("prompt-2", use_grounding=False)
            r3, err3 = auto_collect_all._gemini_json("prompt-3", use_grounding=False)

        self.assertEqual(r1, {"ok": 1})
        self.assertEqual(err1, "")
        self.assertEqual(r2, {"ok": 2})
        self.assertEqual(err2, "")
        self.assertIsNone(r3)
        self.assertIn("呼び出し上限", err3)
        self.assertEqual(len(posted_urls), 2)
        self.assertEqual(auto_collect_all.get_gemini_call_count(), 2)
        self.assertTrue(auto_collect_all.is_gemini_call_limit_reached())
        mock_sleep.assert_not_called()

    def test_404_model_does_not_consume_fallback_limit_and_is_skipped_later(self):
        """/v1beta/models由来の404モデルはフォールバック上限を消費せず、2回目以降はスキップされる。"""
        auto_collect_all.GEMINI_MAX_FALLBACK_MODELS = 3
        auto_collect_all.GEMINI_MAX_CALLS_PER_RUN = 10
        called_models = []

        discovered_models_resp = FakeResponse(
            200,
            {
                "models": [
                    {"name": "models/gemini-2.5-flash", "supportedGenerationMethods": ["generateContent"]},
                    {"name": "models/gemini-2.5-flash-lite", "supportedGenerationMethods": ["generateContent"]},
                    {"name": "models/gemini-3.1-flash-lite", "supportedGenerationMethods": ["generateContent"]},
                    {"name": "models/gemini-3.5-flash-lite", "supportedGenerationMethods": ["generateContent"]},
                ]
            },
        )

        def fake_post(url, json=None, timeout=45):
            model = url.split("/models/")[1].split(":generateContent")[0]
            called_models.append(model)
            if model == "gemini-2.5-flash":
                return FakeResponse(
                    429,
                    {"error": {"message": "You exceeded your current quota, please check your plan and billing details."}},
                )
            if model == "gemini-2.5-flash-lite":
                return FakeResponse(404, {"error": {"message": "models/gemini-2.5-flash-lite is not found"}})
            if model == "gemini-3.1-flash-lite":
                return FakeResponse(
                    429,
                    {"error": {"message": "You exceeded your current quota, please check your plan and billing details."}},
                )
            if model == "gemini-3.5-flash-lite":
                return _gemini_ok_response({"products": [{"brand": "ヒルズ", "name": "毛玉軽減"}]})
            return FakeResponse(500, {})

        with patch("auto_collect_all.requests.get", return_value=discovered_models_resp), \
             patch("auto_collect_all.requests.post", side_effect=fake_post), \
             patch("auto_collect_all.time.sleep") as mock_sleep:
            parsed, err = auto_collect_all._gemini_json("discover-prompt-1", use_grounding=True)

            # 1) 404の gemini-2.5-flash-lite は上限3枠を消費しないため、4番目の gemini-3.5-flash-lite まで到達して成功する
            self.assertEqual(err, "")
            self.assertIsNotNone(parsed)
            self.assertEqual(
                called_models,
                [
                    "gemini-2.5-flash",
                    "gemini-2.5-flash-lite",
                    "gemini-3.1-flash-lite",
                    "gemini-3.5-flash-lite",
                ],
            )
            # 2) クォータ超過429なので無駄な15秒スリープリトライは一切発生しない
            mock_sleep.assert_not_called()

            # 3) 2回目の通常モード呼び出しでも、404だった gemini-2.5-flash-lite は二度と呼ばれない
            called_models.clear()
            auto_collect_all._EXHAUSTED_GEMINI_MODELS.add(("gemini-2.5-flash", False))
            parsed2, err2 = auto_collect_all._gemini_json("discover-prompt-2", use_grounding=False)
            self.assertEqual(err2, "")
            self.assertIsNotNone(parsed2)
            self.assertNotIn("gemini-2.5-flash-lite", called_models)

    def test_quota_exceeded_429_switches_immediately_without_15s_sleep(self):
        """exceeded your current quota の429は待機せず即座に次モデル・通常モードへ切り替わる。"""
        called = []

        def fake_post(url, json=None, timeout=45):
            model = url.split("/models/")[1].split(":generateContent")[0]
            grounding = bool((json or {}).get("tools"))
            called.append((model, grounding))
            if grounding:
                return FakeResponse(
                    429,
                    {
                        "error": {
                            "message": "You exceeded your current quota, please check your plan and billing details."
                        }
                    },
                )
            return _gemini_ok_response({"products": [{"brand": "ロイヤルカナン", "name": "ヘアボール ケア"}]})

        with patch("auto_collect_all.requests.get", return_value=FakeResponse(200, {"models": []})), \
             patch("auto_collect_all.requests.post", side_effect=fake_post), \
             patch("auto_collect_all.time.sleep") as mock_sleep:
            parsed, err = auto_collect_all._gemini_json(
                "quota-test-prompt",
                use_grounding=True,
                retries=1,
                fallback_without_grounding=True,
            )

        self.assertEqual(err, "")
        self.assertIsNotNone(parsed)
        # 15秒リトライが発生していないこと
        mock_sleep.assert_not_called()
        # 各モデルがグラウンディングで1回ずつしか試行されず、通常モードへ切り替わったこと
        grounded_models = [m for m, g in called if g]
        self.assertEqual(len(grounded_models), len(set(grounded_models)))
        self.assertTrue(any(not g for _, g in called))

    def test_rpm_429_still_retries_once(self):
        """明確な分次レート制限(PerMinute)は従来通りリトライ対象として扱う。"""
        resp = FakeResponse(
            429,
            {
                "error": {
                    "message": "Rate limit exceeded",
                    "details": [
                        {"violations": [{"quotaId": "GenerateRequestsPerMinutePerProjectPerModel"}]}
                    ],
                }
            },
        )
        is_quota, _summary = auto_collect_all._inspect_gemini_429(resp)
        self.assertFalse(is_quota)

    def test_collect_from_names_skips_gemini_fallback_at_call_limit(self):
        """collect_from_names.collect_one も呼び出し上限時は Gemini Grounding 検索をスキップする。"""
        auto_collect_all.GEMINI_MAX_CALLS_PER_RUN = 0
        with patch("collect_from_names.GEMINI_API_KEY", "test-api-key"), \
             patch("collect_from_names.search_by_keyword", return_value=([], "")), \
             patch("collect_from_names.find_smallest_jan_with_gemini_grounding") as mock_gemini_jan:
            result, failure = collect_from_names.collect_one(
                "ヒルズ",
                "サイエンスダイエット 猫用 毛玉軽減",
                {"cat", "adult"},
                [],
                {},
                list(auto_collect_all.FIELD_NAMES),
            )
        self.assertIsNone(result)
        self.assertIsNotNone(failure)
        self.assertTrue(any("呼び出し上限" in n for n in failure["notes"]))
        mock_gemini_jan.assert_not_called()


class TestDescriptionLengthRetry(unittest.TestCase):
    def setUp(self):
        auto_collect_all.reset_gemini_runtime_state()
        self._orig_key = auto_collect_all.GEMINI_API_KEY
        self._orig_max_calls = auto_collect_all.GEMINI_MAX_CALLS_PER_RUN
        self._orig_min_interval = auto_collect_all.GEMINI_MIN_INTERVAL_SECONDS
        auto_collect_all.GEMINI_API_KEY = "test-api-key"
        auto_collect_all.GEMINI_MAX_CALLS_PER_RUN = 10
        auto_collect_all.GEMINI_MIN_INTERVAL_SECONDS = 0.0

    def tearDown(self):
        auto_collect_all.GEMINI_API_KEY = self._orig_key
        auto_collect_all.GEMINI_MAX_CALLS_PER_RUN = self._orig_max_calls
        auto_collect_all.GEMINI_MIN_INTERVAL_SECONDS = self._orig_min_interval
        auto_collect_all.reset_gemini_runtime_state()

    def test_batch_retries_only_length_rejected_items_once(self):
        """48字未満・72字超で弾かれた商品だけを対象に1回だけまとめて文字数調整リトライを行う。"""
        valid_desc = "1歳以上の成猫向けに設計されたドライフードです。食物繊維のバランスに配慮し、日々の毛玉ケアをサポートします。"
        short_desc = "1歳以上の室内猫用ドライフード。毎日の毛玉ケアに配慮した栄養設計です。"
        long_desc = (
            "7歳以上の高齢猫向けに特別に開発された総合栄養食のドライフードで、厳選したチキンを主原料に使用しながら、"
            "日々の健康維持と栄養バランスに配慮して作られています"
        )

        retried_short = "1歳以上の室内飼い成猫向け総合栄養食です。食物繊維をバランスよく配合し、日々の毛玉ケアと健やかな毎日に配慮しています。"
        retried_long = "7歳以上の高齢猫向けドライフードです。チキンを主原料に使用し、シニア期の健康維持に配慮した栄養バランスが特徴です。"

        self.assertTrue(48 <= len(valid_desc) <= 72)
        self.assertTrue(len(short_desc) < 48)
        self.assertTrue(len(long_desc) > 72)
        self.assertTrue(48 <= len(retried_short) <= 72)
        self.assertTrue(48 <= len(retried_long) <= 72)

        calls = []

        def fake_post(url, json=None, timeout=45):
            prompt = json["contents"][0]["parts"][0]["text"]
            grounding = bool((json or {}).get("tools"))
            calls.append((prompt, grounding))
            if len(calls) == 1:
                return _gemini_ok_response(
                    {
                        "items": [
                            {
                                "jan": "4900000000001",
                                "official_name": "キャットフードA",
                                "official_url": "https://example-maker.jp/a",
                                "safe_desc_ja": valid_desc,
                                "tags": ["cat", "adult"],
                                "source_urls": [],
                                "needs_review": False,
                                "review_reason": "",
                            },
                            {
                                "jan": "4900000000002",
                                "official_name": "キャットフードB",
                                "official_url": "https://example-maker.jp/b",
                                "safe_desc_ja": short_desc,
                                "tags": ["cat", "adult"],
                                "source_urls": [],
                                "needs_review": False,
                                "review_reason": "",
                            },
                            {
                                "jan": "4900000000003",
                                "official_name": "キャットフードC",
                                "official_url": "https://example-maker.jp/c",
                                "safe_desc_ja": long_desc,
                                "tags": ["cat", "senior"],
                                "source_urls": [],
                                "needs_review": False,
                                "review_reason": "",
                            },
                        ]
                    }
                )
            return _gemini_ok_response(
                {
                    "items": [
                        {"jan": "4900000000002", "safe_desc_ja": retried_short},
                        {"jan": "4900000000003", "safe_desc_ja": retried_long},
                    ]
                }
            )

        fetched_items = [
            {"jan": "4900000000001", "shop_name": "キャットフードA 500g", "maker_name": "テスト社", "raw_desc": "成猫用", "existing": None},
            {"jan": "4900000000002", "shop_name": "キャットフードB 500g", "maker_name": "テスト社", "raw_desc": "室内猫用", "existing": None},
            {"jan": "4900000000003", "shop_name": "キャットフードC 500g", "maker_name": "テスト社", "raw_desc": "高齢猫用", "existing": None},
        ]
        allowed_tags = {"cat", "dog", "adult", "senior", "puppy", "all_ages"}

        with patch("auto_collect_all.requests.post", side_effect=fake_post):
            copies = auto_collect_all.resolve_product_copies_batch(fetched_items, allowed_tags)

        # 初回1回 + 文字数調整リトライ1回 = 計2回
        self.assertEqual(len(calls), 2)
        self.assertTrue(calls[0][1])   # 初回はグラウンディングあり
        self.assertFalse(calls[1][1])  # 文字数調整は通常モード（検索なし）
        # リトライプロンプトには範囲外の2商品のみ含まれ、正常な商品1は含まれない
        retry_prompt = calls[1][0]
        self.assertNotIn("4900000000001", retry_prompt)
        self.assertIn("4900000000002", retry_prompt)
        self.assertIn("4900000000003", retry_prompt)

        self.assertTrue(copies["4900000000001"]["write_desc"])
        self.assertEqual(copies["4900000000001"]["desc"], valid_desc)
        self.assertTrue(copies["4900000000002"]["write_desc"])
        self.assertEqual(copies["4900000000002"]["desc"], retried_short)
        self.assertTrue(copies["4900000000003"]["write_desc"])
        self.assertEqual(copies["4900000000003"]["desc"], retried_long)

    def test_single_item_resolve_product_copy_retries_short_desc_once(self):
        """単体生成 resolve_product_copy でも文字数不足時に1回だけリトライされる。"""
        short_desc = "1歳以上の成猫用ドライフード。毛玉に配慮した設計です。"
        retried_desc = "1歳以上の成猫向けに開発されたドライフードです。食物繊維をバランスよく配合し、日々の毛玉ケアに配慮しています。"
        calls = []

        def fake_post(url, json=None, timeout=45):
            calls.append(bool((json or {}).get("tools")))
            if len(calls) == 1:
                return _gemini_ok_response(
                    {
                        "official_name": "キャットフードS",
                        "official_url": "https://example-maker.jp/s",
                        "safe_desc_ja": short_desc,
                        "tags": ["cat", "adult"],
                        "source_urls": [],
                        "needs_review": False,
                        "review_reason": "",
                    }
                )
            return _gemini_ok_response(
                {"items": [{"jan": "4900000000099", "safe_desc_ja": retried_desc}]}
            )

        with patch("auto_collect_all.requests.post", side_effect=fake_post):
            copy = auto_collect_all.resolve_product_copy(
                "キャットフードS 500g",
                "テスト社",
                "成猫向け毛玉ケア",
                "4900000000099",
                {"cat", "adult"},
                None,
            )

        self.assertEqual(calls, [True, False])
        self.assertTrue(copy["write_desc"])
        self.assertEqual(copy["desc"], retried_desc)

    def test_retry_still_enforces_banned_terms_and_length_guard_and_call_limit(self):
        """リトライ後でも48〜72字・禁止語ガードが維持され、呼び出し上限時はリトライをスキップする。"""
        short_desc = "成猫用の毛玉ケア向けフード。毎日食べやすい設計です。"
        banned_retried = "腎臓病の治療に役立つ成猫向けのドライフードです。毎日の食事管理をサポートする栄養設計となっています。"

        calls = []

        def fake_post(url, json=None, timeout=45):
            calls.append(url)
            if len(calls) == 1:
                return _gemini_ok_response(
                    {
                        "items": [
                            {
                                "jan": "4900000000010",
                                "official_name": "キャットフードX",
                                "official_url": "",
                                "safe_desc_ja": short_desc,
                                "tags": ["cat", "adult"],
                                "source_urls": [],
                                "needs_review": False,
                                "review_reason": "",
                            },
                            {
                                "jan": "4900000000011",
                                "official_name": "キャットフードY",
                                "official_url": "",
                                "safe_desc_ja": short_desc,
                                "tags": ["cat", "adult"],
                                "source_urls": [],
                                "needs_review": False,
                                "review_reason": "",
                            },
                        ]
                    }
                )
            return _gemini_ok_response(
                {
                    "items": [
                        {"jan": "4900000000010", "safe_desc_ja": banned_retried},
                        {"jan": "4900000000011", "safe_desc_ja": "まだ短すぎる説明文です。"},
                    ]
                }
            )

        fetched_items = [
            {"jan": "4900000000010", "shop_name": "キャットフードX 500g", "maker_name": "テスト社", "raw_desc": "", "existing": None},
            {"jan": "4900000000011", "shop_name": "キャットフードY 500g", "maker_name": "テスト社", "raw_desc": "", "existing": None},
        ]
        allowed_tags = {"cat", "adult"}

        with patch("auto_collect_all.requests.post", side_effect=fake_post):
            copies = auto_collect_all.resolve_product_copies_batch(fetched_items, allowed_tags)

        # リトライは1回だけで打ち切り、禁止語・文字数不足の両方とも最終ガードで不採用
        self.assertEqual(len(calls), 2)
        self.assertFalse(copies["4900000000010"]["write_desc"])
        self.assertTrue(any("禁止語" in note for note in copies["4900000000010"]["notes"]))
        self.assertFalse(copies["4900000000011"]["write_desc"])
        self.assertTrue(any("許容範囲は48〜72字" in note for note in copies["4900000000011"]["notes"]))

        # 呼び出し上限が1回のときはリトライ自体をスキップする
        auto_collect_all.reset_gemini_runtime_state()
        auto_collect_all.GEMINI_MAX_CALLS_PER_RUN = 1
        calls.clear()
        with patch("auto_collect_all.requests.post", side_effect=fake_post):
            copies_limited = auto_collect_all.resolve_product_copies_batch(fetched_items, allowed_tags)

        self.assertEqual(len(calls), 1)
        self.assertFalse(copies_limited["4900000000010"]["write_desc"])


class TestRakutenSpeciesAndFallbackMatching(unittest.TestCase):
    def test_species_detection_and_inulin_false_positive_protection(self):
        """犬・猫の動物種判定とイヌリン等の誤判定回避を確認する。"""
        self.assertEqual(auto_discover.detect_species("猫 毛玉ケア フード 2件"), "cat")
        self.assertEqual(auto_discover.detect_species("サイエンス・ダイエット シニアプラス 7歳以上 小粒 高齢犬用"), "dog")
        self.assertEqual(auto_discover.detect_species("ワンちゃん用おやつ"), "dog")
        self.assertEqual(auto_discover.detect_species("ドッグフード チキン"), "dog")
        self.assertEqual(auto_discover.detect_species("キャットフード イヌリン配合"), "cat")
        self.assertTrue(
            auto_discover.has_opposite_species(
                "Hill's Pet Nutrition サイエンスダイエット シニアプラス 7歳以上 小粒 高齢犬用",
                "cat",
            )
        )
        self.assertTrue(
            auto_discover.has_opposite_species("ピュリナワン キャット 毛玉ケア", "dog")
        )
        self.assertFalse(
            auto_discover.has_opposite_species("犬猫兼用 サプリメント", "cat")
        )

    def test_excludes_dog_food_for_cat_hairball_theme(self):
        """猫毛玉ケアテーマに対して高齢犬用サイエンスダイエットを確実に除外する。"""
        dog_product = {
            "productCode": "0052742015248",
            "productName": "Hill's Pet Nutrition サイエンスダイエット シニアプラス 7歳以上 小粒 高齢犬用 1.4kg",
            "makerName": "ヒルズ",
            "brandName": "サイエンス・ダイエット",
            "mediumImageUrl": "https://r.r10s.jp/example.jpg",
        }
        with patch("auto_discover.search_by_keyword", return_value=([dog_product], "")), \
             patch("auto_discover.time.sleep"):
            jan, err = auto_discover.find_smallest_jan_via_rakuten(
                "ヒルズ",
                "サイエンスダイエット 猫用 毛玉軽減 アダルト 1歳以上",
                theme="猫 毛玉ケア フード 2件",
            )
        self.assertEqual(jan, "")
        self.assertIn("対象動物種", err)

    def test_rejects_single_series_token_mismatch_even_for_same_species(self):
        """同じ猫用でもシリーズ名1語一致だけの別目的商品には誤マッチしない。"""
        wrong_cat_product = {
            "productCode": "0052742000001",
            "productName": "ヒルズ サイエンスダイエット シニアプラス 11歳以上 高齢猫用 チキン 1.8kg",
            "makerName": "ヒルズ",
            "brandName": "サイエンス・ダイエット",
            "mediumImageUrl": "https://r.r10s.jp/example.jpg",
        }
        with patch("auto_discover.search_by_keyword", return_value=([wrong_cat_product], "")), \
             patch("auto_discover.time.sleep"):
            jan, err = auto_discover.find_smallest_jan_via_rakuten(
                "ヒルズ",
                "サイエンスダイエット 猫用 毛玉軽減 アダルト 1歳以上",
                theme="猫 毛玉ケア フード 2件",
            )
        self.assertEqual(jan, "")
        self.assertNotEqual(err, "")

    def test_rejects_missing_care_purpose_mismatch(self):
        """腎臓ケア候補が年齢＋チキン一致だけの室内猫用フードへ誤マッチしない。"""
        wrong_purpose_product = {
            "productCode": "4902201216012",
            "productName": "ピュリナワン キャット パウチ 室内飼い猫用 1歳以上 チキングレービー仕立て 70g",
            "makerName": "ネスレ日本",
            "brandName": "ピュリナワン",
            "mediumImageUrl": "https://r.r10s.jp/example.jpg",
        }
        with patch("auto_discover.search_by_keyword", return_value=([wrong_purpose_product], "")), \
             patch("auto_discover.time.sleep"):
            jan, err = auto_discover.find_smallest_jan_via_rakuten(
                "ピュリナ ワン",
                "優しく腎臓の健康維持 1歳以上 チキン",
                theme="猫 腎臓ケア フード 2件",
            )
        self.assertEqual(jan, "")
        self.assertNotEqual(err, "")

    def test_matches_correct_cat_hairball_smallest_size(self):
        """正しい猫用毛玉軽減フードがあれば犬用や別目的商品を除外して最小容量JANを選ぶ。"""
        candidates = [
            {
                "productCode": "0052742015248",
                "productName": "Hill's Pet Nutrition サイエンスダイエット シニアプラス 7歳以上 小粒 高齢犬用 1.4kg",
                "makerName": "ヒルズ",
                "brandName": "サイエンス・ダイエット",
                "mediumImageUrl": "https://r.r10s.jp/dog.jpg",
            },
            {
                "productCode": "0052742352916",
                "productName": "ヒルズ サイエンス・ダイエット キャットフード 毛玉軽減 アダルト 1〜6歳 成猫用 チキン 2.8kg",
                "makerName": "ヒルズ",
                "brandName": "サイエンス・ダイエット",
                "mediumImageUrl": "https://r.r10s.jp/cat28.jpg",
            },
            {
                "productCode": "0052742352909",
                "productName": "ヒルズ サイエンス・ダイエット キャットフード 毛玉軽減 アダルト 1〜6歳 成猫用 チキン 1.8kg",
                "makerName": "ヒルズ",
                "brandName": "サイエンス・ダイエット",
                "mediumImageUrl": "https://r.r10s.jp/cat18.jpg",
            },
        ]
        with patch("auto_discover.search_by_keyword", return_value=(candidates, "")), \
             patch("auto_discover.time.sleep"):
            jan, err = auto_discover.find_smallest_jan_via_rakuten(
                "ヒルズ",
                "サイエンスダイエット 猫用 毛玉軽減 アダルト 1歳以上",
                theme="猫 毛玉ケア フード 2件",
            )
        self.assertEqual(err, "")
        self.assertEqual(jan, "0052742352909")

    def test_search_queries_keep_species_on_broad_fallback(self):
        """広めのフォールバック検索クエリに動物種語が添えられ、1文字語は含まれない。"""
        queries = auto_discover._build_rakuten_search_queries(
            "ヒルズ",
            "サイエンスダイエット 猫用 毛玉軽減 アダルト 1歳以上",
            target_species="cat",
        )
        self.assertTrue(len(queries) >= 2)
        self.assertNotIn("ヒルズ サイエンスダイエット", queries)
        self.assertIn("ヒルズ サイエンスダイエット 猫用", queries)
        for q in queries:
            self.assertTrue(all(len(tok) >= 2 for tok in q.split()))

    def test_auto_discover_main_respects_call_limit_and_species_guard(self):
        """auto_discover.main() が逆動物種候補を除外し、呼び出し上限時も安全にJANリストを書き出す。"""
        auto_collect_all.reset_gemini_runtime_state()
        orig_max = auto_collect_all.GEMINI_MAX_CALLS_PER_RUN
        orig_key = auto_collect_all.GEMINI_API_KEY
        written = []
        try:
            auto_collect_all.GEMINI_API_KEY = "test-api-key"
            auto_collect_all.GEMINI_MAX_CALLS_PER_RUN = 1
            auto_collect_all._GEMINI_CALL_COUNT = 0

            def fake_discover(_theme, _exclude, target_count=10):
                # 初回リサーチで1回分消費した想定
                auto_collect_all._GEMINI_CALL_COUNT = 1
                return [
                    {"brand": "ヒルズ", "name": "サイエンスダイエット 高齢犬用", "jan": ""},
                    {"brand": "ヒルズ", "name": "サイエンスダイエット 猫用 毛玉軽減 アダルト", "jan": ""},
                    {"brand": "ロイヤルカナン", "name": "ヘアボール ケア 猫用", "jan": ""},
                ], ""

            def fake_rakuten(brand, name, theme=""):
                if "サイエンスダイエット" in name:
                    return "0052742352909", ""
                return "", "楽天で見つかりませんでした"

            with patch("auto_discover.load_themes", return_value=["猫 毛玉ケア フード 2件"]), \
                 patch("auto_discover.load_existing_products", return_value=(set(), set())), \
                 patch("auto_discover.discover_products_by_theme", side_effect=fake_discover), \
                 patch("auto_discover.find_smallest_jan_via_rakuten", side_effect=fake_rakuten), \
                 patch("auto_discover.find_smallest_jan_with_gemini_grounding") as mock_gemini_jan, \
                 patch("auto_discover.write_jan_list", side_effect=lambda _p, jans: written.extend(jans)), \
                 patch("auto_discover.time.sleep"):
                auto_discover.main()

            self.assertEqual(written, ["0052742352909"])
            # 上限到達済みのため Gemini Grounding 補完は呼ばれない
            mock_gemini_jan.assert_not_called()
        finally:
            auto_collect_all.GEMINI_MAX_CALLS_PER_RUN = orig_max
            auto_collect_all.GEMINI_API_KEY = orig_key
            auto_collect_all.reset_gemini_runtime_state()


class TestRakutenJanValidation(unittest.TestCase):
    def setUp(self):
        self._orig_app_id = auto_collect_all.RAKUTEN_APP_ID
        self._orig_access_key = auto_collect_all.RAKUTEN_ACCESS_KEY
        auto_collect_all.RAKUTEN_APP_ID = "test-app-id"
        auto_collect_all.RAKUTEN_ACCESS_KEY = "test-access-key"

    def tearDown(self):
        auto_collect_all.RAKUTEN_APP_ID = self._orig_app_id
        auto_collect_all.RAKUTEN_ACCESS_KEY = self._orig_access_key

    def test_exact_jan_accepts_long_rakuten_name_with_low_string_similarity(self):
        """JAN完全一致・動物種一致・ブランド一致・ケア目的一致なら、楽天の長文商品名でも採用する。"""
        cases = [
            (
                "ヒルズ",
                "サイエンスダイエット 毛玉ケア",
                "0052742352909",
                {
                    "productCode": "52742352909",
                    "productName": "ヒルズ サイエンス・ダイエット キャットフード 毛玉軽減 アダルト 1〜6歳 成猫用 チキン 1.8kg",
                    "makerName": "日本ヒルズ・コルゲート",
                    "brandName": "サイエンス・ダイエット",
                    "productDescription": "食物繊維配合で毛玉の排出を軽減",
                    "mediumImageUrl": "https://r.r10s.jp/hills.jpg",
                },
            ),
            (
                "ピュリナ ワン",
                "室内飼い猫用 インドアキャット 毛玉ケア",
                "4902201210942",
                {
                    "productCode": "4902201210942",
                    "productName": "ピュリナワン キャット 室内飼い猫用 インドアキャット 1歳以上 チキン 800g",
                    "makerName": "ネスレ日本",
                    "brandName": "ピュリナワン",
                    "productDescription": "天然の食物繊維を配合し毛玉ケアに配慮した総合栄養食",
                    "mediumImageUrl": "https://r.r10s.jp/purina.jpg",
                },
            ),
        ]
        for brand, query_name, jan, product_entry in cases:
            with self.subTest(brand=brand, jan=jan):
                resp = FakeResponse(200, {"Products": [{"Product": product_entry}]})
                with patch("auto_collect_all._product_search_request", return_value=resp):
                    prod, err = auto_collect_all.validate_jan_with_rakuten(
                        brand,
                        query_name,
                        jan,
                        target_species="cat",
                        theme="猫 毛玉ケア フード 2件",
                    )
                self.assertEqual(err, "")
                self.assertIsNotNone(prod)
                self.assertEqual(prod["productCode"], jan)

    def test_exact_jan_rejects_non_exact_rakuten_keyword_fallback(self):
        """楽天が別JANの先頭候補しか返さない場合は、JAN完全一致しないため不採用にする。"""
        wrong_jan_product = {
            "productCode": "4902201999999",
            "productName": "ピュリナワン キャット 毛玉ケア チキン 800g",
            "makerName": "ネスレ日本",
            "brandName": "ピュリナワン",
            "mediumImageUrl": "https://r.r10s.jp/wrong.jpg",
        }
        empty_resp = FakeResponse(200, {"Products": []})
        keyword_resp = FakeResponse(200, {"Products": [{"Product": wrong_jan_product}]})

        with patch(
            "auto_collect_all._product_search_request",
            side_effect=[empty_resp, keyword_resp],
        ):
            prod, err = auto_collect_all.validate_jan_with_rakuten(
                "ピュリナワン",
                "インドアキャット 毛玉ケア",
                "4902201210942",
                target_species="cat",
                theme="猫 毛玉ケア フード 2件",
            )
        self.assertIsNone(prod)
        self.assertIn("JAN完全一致", err)

        # デフォルトの fetch_product_search_v2(exact_jan_only=False) は従来通り先頭候補フォールバックを維持
        with patch(
            "auto_collect_all._product_search_request",
            side_effect=[empty_resp, keyword_resp],
        ):
            fallback_prod = auto_collect_all.fetch_product_search_v2("4902201210942")
        self.assertIsNotNone(fallback_prod)
        self.assertEqual(fallback_prod["productCode"], "4902201999999")

    def test_validate_jan_rejects_opposite_species_brand_and_care_mismatches(self):
        """JAN完全一致でも、逆動物種・別ブランド・ケア目的不一致は確実に除外する。"""
        # 1) 逆動物種（猫テーマに犬用）
        dog_prod = {
            "productCode": "0052742015248",
            "name": "ヒルズ サイエンス・ダイエット シニアプラス 7歳以上 高齢犬用 毛玉ケア 1.4kg",
            "makerName": "日本ヒルズ・コルゲート",
            "brandName": "サイエンス・ダイエット",
            "description": "",
        }
        with patch("auto_collect_all.fetch_product_search_v2", return_value=dog_prod):
            prod, err = auto_collect_all.validate_jan_with_rakuten(
                "ヒルズ",
                "サイエンスダイエット 毛玉ケア",
                "0052742015248",
                target_species="cat",
                theme="猫 毛玉ケア フード 2件",
            )
        self.assertIsNone(prod)
        self.assertIn("動物種", err)

        # 2) 別ブランド
        other_brand_prod = {
            "productCode": "3182550721394",
            "name": "ロイヤルカナン ヘアボール ケア 猫用 400g",
            "makerName": "ロイヤルカナン",
            "brandName": "ロイヤルカナン",
            "description": "毛玉が気になる成猫用",
        }
        with patch("auto_collect_all.fetch_product_search_v2", return_value=other_brand_prod):
            prod, err = auto_collect_all.validate_jan_with_rakuten(
                "ヒルズ",
                "サイエンスダイエット 毛玉ケア",
                "3182550721394",
                target_species="cat",
                theme="猫 毛玉ケア フード 2件",
            )
        self.assertIsNone(prod)
        self.assertIn("ブランド", err)

        # 3) ケア目的不一致（毛玉ケアに対して腎臓ケアのみの商品）
        wrong_care_prod = {
            "productCode": "0052742000123",
            "name": "ヒルズ サイエンス・ダイエット シニア 11歳以上 高齢猫用 チキン 1.8kg",
            "makerName": "日本ヒルズ・コルゲート",
            "brandName": "サイエンス・ダイエット",
            "description": "高齢猫の腎臓と下部尿路の健康維持に配慮",
        }
        with patch("auto_collect_all.fetch_product_search_v2", return_value=wrong_care_prod):
            prod, err = auto_collect_all.validate_jan_with_rakuten(
                "ヒルズ",
                "サイエンスダイエット 毛玉ケア",
                "0052742000123",
                target_species="cat",
                theme="猫 毛玉ケア フード 2件",
            )
        self.assertIsNone(prod)
        self.assertIn("ケア目的", err)

    def test_auto_discover_main_accepts_hinted_jan_via_exact_validation(self):
        """初回リサーチのhinted_janが3点検証を通過すれば、追加の楽天検索・Gemini補完なしで採用される。"""
        auto_collect_all.reset_gemini_runtime_state()
        orig_max = auto_collect_all.GEMINI_MAX_CALLS_PER_RUN
        orig_key = auto_collect_all.GEMINI_API_KEY
        written = []
        try:
            auto_collect_all.GEMINI_API_KEY = "test-api-key"
            auto_collect_all.GEMINI_MAX_CALLS_PER_RUN = 10
            exact_prod = {
                "productCode": "0052742352909",
                "name": "ヒルズ サイエンス・ダイエット キャットフード 毛玉軽減 アダルト 1〜6歳 成猫用 チキン 1.8kg",
                "makerName": "日本ヒルズ・コルゲート",
                "brandName": "サイエンス・ダイエット",
                "description": "食物繊維で毛玉の排出をサポート",
                "image": "https://r.r10s.jp/hills.jpg",
            }
            with patch("auto_discover.load_themes", return_value=["猫 毛玉ケア フード 1件"]), \
                 patch("auto_discover.load_existing_products", return_value=(set(), set())), \
                 patch(
                     "auto_discover.discover_products_by_theme",
                     return_value=(
                         [{"brand": "ヒルズ", "name": "サイエンスダイエット 毛玉ケア", "jan": "0052742352909"}],
                         "",
                     ),
                 ), \
                 patch("auto_collect_all.fetch_product_search_v2", return_value=exact_prod), \
                 patch("auto_discover.find_smallest_jan_via_rakuten") as mock_rakuten_kw, \
                 patch("auto_discover.find_smallest_jan_with_gemini_grounding") as mock_gemini_jan, \
                 patch("auto_discover.write_jan_list", side_effect=lambda _p, jans: written.extend(jans)), \
                 patch("auto_discover.time.sleep"):
                auto_discover.main()

            self.assertEqual(written, ["0052742352909"])
            mock_rakuten_kw.assert_not_called()
            mock_gemini_jan.assert_not_called()
        finally:
            auto_collect_all.GEMINI_MAX_CALLS_PER_RUN = orig_max
            auto_collect_all.GEMINI_API_KEY = orig_key
            auto_collect_all.reset_gemini_runtime_state()


if __name__ == "__main__":
    unittest.main()
