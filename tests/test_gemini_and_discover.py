#!/usr/bin/env python3
"""
Gemini API 安全ガード・404スキップ・429高速切替・説明文文字数リトライ・犬猫誤マッチ除外のユニットテスト。
外部APIには一切アクセスせず、すべてモックで検証する。
"""

import csv
import json
import os
import sys
import tempfile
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
import csv_to_json
import generate_collect_summary
import promote_approved_products
import sync_google_sheet
import collect_from_names
import desc_helper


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
        self._orig_model = auto_collect_all.GEMINI_MODEL
        self._orig_max_calls = auto_collect_all.GEMINI_MAX_CALLS_PER_RUN
        self._orig_min_interval = auto_collect_all.GEMINI_MIN_INTERVAL_SECONDS
        self._orig_max_fallback = auto_collect_all.GEMINI_MAX_FALLBACK_MODELS
        auto_collect_all.GEMINI_API_KEY = "test-api-key"
        auto_collect_all.GEMINI_MODEL = auto_collect_all.DEFAULT_GEMINI_MODEL
        auto_collect_all.GEMINI_MAX_CALLS_PER_RUN = 10
        auto_collect_all.GEMINI_MIN_INTERVAL_SECONDS = 0.0
        auto_collect_all.GEMINI_MAX_FALLBACK_MODELS = 3

    def tearDown(self):
        auto_collect_all.GEMINI_API_KEY = self._orig_key
        auto_collect_all.GEMINI_MODEL = self._orig_model
        auto_collect_all.GEMINI_MAX_CALLS_PER_RUN = self._orig_max_calls
        auto_collect_all.GEMINI_MIN_INTERVAL_SECONDS = self._orig_min_interval
        auto_collect_all.GEMINI_MAX_FALLBACK_MODELS = self._orig_max_fallback
        auto_collect_all.reset_gemini_runtime_state()

    def test_default_gemini_model_prioritizes_3_1_flash_lite_first(self):
        """デフォルトモデルが gemini-3.1-flash-lite 最優先で、初回1回で成功する。"""
        self.assertEqual(auto_collect_all.DEFAULT_GEMINI_MODEL, "gemini-3.1-flash-lite")
        self.assertEqual(desc_helper.DEFAULT_GEMINI_MODEL, "gemini-3.1-flash-lite")
        self.assertEqual(auto_collect_all._candidate_gemini_models()[0], "gemini-3.1-flash-lite")

        called_models = []

        def fake_post(url, json=None, timeout=45):
            model = url.split("/models/")[1].split(":generateContent")[0]
            called_models.append(model)
            return _gemini_ok_response({"ok": True})

        with patch("auto_collect_all.requests.get") as mock_get, \
             patch("auto_collect_all.requests.post", side_effect=fake_post):
            parsed, err = auto_collect_all._gemini_json("default-model-prompt", use_grounding=True)

        self.assertEqual(err, "")
        self.assertEqual(parsed, {"ok": True})
        self.assertEqual(called_models, ["gemini-3.1-flash-lite"])
        mock_get.assert_not_called()

    def test_gemini_model_sort_key_prioritizes_3_1_flash_lite(self):
        """/v1beta/models のソート順で gemini-3.1-flash-lite が最優先になる。"""
        models = [
            "gemini-2.0-flash",
            "gemini-2.5-flash",
            "gemini-2.5-flash-lite",
            "gemini-3.5-flash-lite",
            "gemini-3.1-flash",
            "gemini-3.1-flash-lite-preview",
            "gemini-3.1-flash-lite",
        ]
        sorted_models = sorted(models, key=auto_collect_all._gemini_model_sort_key)
        self.assertEqual(
            sorted_models,
            [
                "gemini-3.1-flash-lite",
                "gemini-3.1-flash-lite-preview",
                "gemini-3.5-flash-lite",
                "gemini-3.1-flash",
                "gemini-2.5-flash-lite",
                "gemini-2.5-flash",
                "gemini-2.0-flash",
            ],
        )

    def test_gemini_model_env_override_puts_override_first(self):
        """GEMINI_MODEL の環境変数オーバーライドが最優先され、フォールバック候補も維持される。"""
        with patch("auto_collect_all.get_env_value", return_value=None):
            self.assertEqual(
                auto_collect_all._parse_str_env("GEMINI_MODEL", auto_collect_all.DEFAULT_GEMINI_MODEL),
                "gemini-3.1-flash-lite",
            )
        with patch("auto_collect_all.get_env_value", return_value="  "):
            self.assertEqual(
                auto_collect_all._parse_str_env("GEMINI_MODEL", auto_collect_all.DEFAULT_GEMINI_MODEL),
                "gemini-3.1-flash-lite",
            )
        with patch("auto_collect_all.get_env_value", return_value="gemini-3.5-flash"):
            self.assertEqual(
                auto_collect_all._parse_str_env("GEMINI_MODEL", auto_collect_all.DEFAULT_GEMINI_MODEL),
                "gemini-3.5-flash",
            )

        auto_collect_all.GEMINI_MODEL = "gemini-3.5-flash"
        candidates = auto_collect_all._candidate_gemini_models()
        self.assertEqual(candidates[0], "gemini-3.5-flash")
        self.assertIn("gemini-3.1-flash-lite", candidates)
        self.assertEqual(len(candidates), len(set(candidates)))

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
            if model == "gemini-3.1-flash-lite":
                return FakeResponse(
                    429,
                    {"error": {"message": "You exceeded your current quota, please check your plan and billing details."}},
                )
            if model == "gemini-3.5-flash-lite":
                return FakeResponse(404, {"error": {"message": "models/gemini-3.5-flash-lite is not found"}})
            if model == "gemini-2.5-flash-lite":
                return FakeResponse(
                    429,
                    {"error": {"message": "You exceeded your current quota, please check your plan and billing details."}},
                )
            if model == "gemini-2.5-flash":
                return _gemini_ok_response({"products": [{"brand": "ヒルズ", "name": "毛玉軽減"}]})
            return FakeResponse(500, {})

        with patch("auto_collect_all.requests.get", return_value=discovered_models_resp), \
             patch("auto_collect_all.requests.post", side_effect=fake_post), \
             patch("auto_collect_all.time.sleep") as mock_sleep:
            parsed, err = auto_collect_all._gemini_json("discover-prompt-1", use_grounding=True)

            # 1) 404の gemini-3.5-flash-lite は上限3枠を消費しないため、4番目の gemini-2.5-flash まで到達して成功する
            self.assertEqual(err, "")
            self.assertIsNotNone(parsed)
            self.assertEqual(
                called_models,
                [
                    "gemini-3.1-flash-lite",
                    "gemini-3.5-flash-lite",
                    "gemini-2.5-flash-lite",
                    "gemini-2.5-flash",
                ],
            )
            # 2) クォータ超過429なので無駄な15秒スリープリトライは一切発生しない
            mock_sleep.assert_not_called()

            # 3) 2回目の通常モード呼び出しでも、404だった gemini-3.5-flash-lite は二度と呼ばれない
            called_models.clear()
            auto_collect_all._EXHAUSTED_GEMINI_MODELS.add(("gemini-3.1-flash-lite", False))
            parsed2, err2 = auto_collect_all._gemini_json("discover-prompt-2", use_grounding=False)
            self.assertEqual(err2, "")
            self.assertIsNotNone(parsed2)
            self.assertNotIn("gemini-3.5-flash-lite", called_models)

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
    def test_parse_theme_limit_defaults_to_5_and_parses_explicit_count(self):
        """件数省略時のデフォルトは5件、明示指定・全角数字・上下限クランプも正しく動く。"""
        self.assertEqual(auto_discover.DEFAULT_THEME_LIMIT, 5)
        self.assertEqual(auto_discover.parse_theme_limit("セレクトバランス 犬 心臓 フード"), 5)
        self.assertEqual(auto_discover.parse_theme_limit("猫 毛玉ケア フード 2件"), 2)
        self.assertEqual(auto_discover.parse_theme_limit("猫 腎臓ケア フード ３件"), 3)
        self.assertEqual(auto_discover.parse_theme_limit("犬 フード 50件"), auto_discover.MAX_THEME_LIMIT)
        self.assertEqual(auto_discover.parse_theme_limit("犬 フード 0件"), 1)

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


class TestWeightExtraction(unittest.TestCase):
    def test_extract_weight_handles_fullwidth_decimal_symbols_and_spaces(self):
        """全角数字・全角ピリオド・半角句点・スペース・記号直後でも正確に 1.8kg 等を抽出する。"""
        cases = [
            ("ヒルズ サイエンス・ダイエット 猫用 毛玉軽減 1.8kg", "1.8kg"),
            ("ヒルズ サイエンス・ダイエット 猫用 毛玉軽減 1．8kg", "1.8kg"),
            ("ヒルズ サイエンス・ダイエット 猫用 毛玉軽減 １．８ｋｇ", "1.8kg"),
            ("ヒルズ サイエンス・ダイエット 猫用 毛玉軽減 １．８kg", "1.8kg"),
            ("ヒルズ サイエンス・ダイエット 猫用 毛玉軽減 1｡8kg", "1.8kg"),
            ("ヒルズ サイエンス・ダイエット 猫用 毛玉軽減 1。8kg", "1.8kg"),
            ("ヒルズ サイエンス・ダイエット 猫用 毛玉軽減 1.8 kg", "1.8kg"),
            ("ヒルズ サイエンス・ダイエット 猫用 毛玉軽減 １．８　ＫＧ", "1.8kg"),
            ("ヒルズ サイエンス・ダイエット 猫用 毛玉軽減 1.8㎏", "1.8kg"),
            ("ヒルズ サイエンス・ダイエット(1.8kg)", "1.8kg"),
            ("ヒルズ サイエンス・ダイエット【1.8kg】", "1.8kg"),
            ("ヒルズ サイエンス・ダイエット[1．8kg]", "1.8kg"),
            ("ヒルズ サイエンス・ダイエット/1.8kg", "1.8kg"),
            ("ヒルズ サイエンス・ダイエット・1.8kg", "1.8kg"),
            ("ヒルズ サイエンス・ダイエット-1.8kg", "1.8kg"),
            ("ヒルズ サイエンス・ダイエット★1.8kg", "1.8kg"),
            ("毛玉を軽減。1.8kg", "1.8kg"),
            ("毛玉を軽減.1.8kg", "1.8kg"),
            ("ヒルズ c/d1.8kg", "1.8kg"),
            ("ヒルズ 1.8kgx2", "1.8kg"),
            ("ヒルズ 1.8kg×2袋", "1.8kg"),
            ("ロイヤルカナン 400gx3", "400g"),
            ("ロイヤルカナン 800Ｇ", "800g"),
            ("ヒルズ 1,800g", "1800g"),
            ("ヒルズ １，８００ｇ", "1800g"),
            ("ビタミンE 100mg 配合 1.8kg", "1.8kg"),
            ("タウリン200ｍｇ 800g", "800g"),
            ("1gold キャットフード 1.8kg", "1.8kg"),
            ("ビタミン100mgのみ配合", ""),
        ]
        for title, expected in cases:
            with self.subTest(title=title):
                self.assertEqual(auto_collect_all.extract_weight(title), expected)

    def test_weight_grams_and_weight_stripping_handle_fullwidth_variants(self):
        """weight_grams・WEIGHT_RE除去・_finalize_copy_result のすべてで全角小数が正しく扱われる。"""
        self.assertEqual(collect_from_names.weight_grams("ヒルズ １．８ｋｇ"), 1800.0)
        self.assertEqual(collect_from_names.weight_grams("ヒルズ 1．8kg"), 1800.0)
        self.assertEqual(collect_from_names.weight_grams("ヒルズ 1｡8kg"), 1800.0)
        self.assertEqual(collect_from_names.weight_grams("ヒルズ 1,800g"), 1800.0)
        self.assertEqual(collect_from_names.weight_grams("ヒルズ 400ｇ"), 400.0)
        self.assertIsNone(collect_from_names.weight_grams("ビタミン100mg"))

        self.assertEqual(
            auto_collect_all.official_search_query("ヒルズ サイエンスダイエット １．８ｋｇ"),
            "ヒルズ サイエンスダイエット 公式",
        )
        self.assertEqual(
            auto_collect_all.official_search_query("ヒルズ サイエンスダイエット 1．8kg"),
            "ヒルズ サイエンスダイエット 公式",
        )

        orig_key = auto_collect_all.GEMINI_API_KEY
        try:
            auto_collect_all.GEMINI_API_KEY = ""
            res = auto_collect_all._finalize_copy_result(
                None,
                "",
                "ヒルズ サイエンス・ダイエット 猫用 毛玉軽減 1．8kg",
                None,
                {"cat", "adult"},
            )
            self.assertEqual(res["size"], "1.8kg")
        finally:
            auto_collect_all.GEMINI_API_KEY = orig_key


class TestDietBrandAndAgeTagGuards(unittest.TestCase):
    """ブランド名の『〜ダイエット』誤タグと、年齢タグの二重付けを防ぐ。"""

    ALLOWED = {
        "dog", "cat", "all_ages", "puppy", "adult", "senior",
        "tear", "diet", "kidney", "urinary", "skin", "joint",
        "tooth", "appetite", "gf", "digestive", "lamb",
    }

    def test_mask_brand_diet_phrases(self):
        masked = auto_collect_all._mask_brand_diet_phrases(
            "ヒルズ プリスクリプション・ダイエット 猫用 t/d 成猫"
        )
        self.assertNotIn("ダイエット", masked)
        self.assertIn("ヒルズ", masked)
        # 本物の体重管理表現は残る
        kept = auto_collect_all._mask_brand_diet_phrases("満腹感ダイエット 減量サポート")
        self.assertIn("ダイエット", kept)

    def test_assign_tags_ignores_prescription_diet_brand(self):
        tags, notes = auto_collect_all.assign_tags_from_facts(
            "キャットフード 成猫 プリスクリプション・ダイエット",
            "歯と歯ぐきの健康を維持する特別療法食です。",
            "愛猫の歯と歯ぐきの健康を維持する特別療法食です。",
            self.ALLOWED,
        )
        self.assertIn("cat", tags)
        self.assertIn("adult", tags)
        self.assertNotIn("diet", tags)
        self.assertEqual(notes, [])

    def test_assign_tags_keeps_real_weight_diet(self):
        tags, _notes = auto_collect_all.assign_tags_from_facts(
            "ドッグフード 成犬 ダイエット 体重管理",
            "肥満気味の犬の体重管理をサポートします。",
            "肥満気味の愛犬の体重管理をサポートするフードです。",
            self.ALLOWED,
        )
        self.assertIn("diet", tags)

    def test_ordered_allowed_tags_drops_conflicting_ages(self):
        ordered = auto_collect_all._ordered_allowed_tags(
            ["cat", "adult", "senior", "kidney", "appetite"],
            self.ALLOWED,
        )
        self.assertIn("cat", ordered)
        self.assertIn("kidney", ordered)
        self.assertNotIn("adult", ordered)
        self.assertNotIn("senior", ordered)

    def test_auto_assign_tags_skips_science_diet_brand(self):
        rules = {"diet": ["ダイエット", "減量", "肥満", "体重"]}
        tags = auto_collect_all.auto_assign_tags(
            "ヒルズ サイエンス・ダイエット 猫用 毛玉軽減 成猫用",
            "ヒルズ",
            rules,
            self.ALLOWED,
        )
        self.assertIn("cat", tags)
        self.assertIn("adult", tags)
        self.assertNotIn("diet", tags)

    def test_finalize_size_falls_back_to_official_name(self):
        """楽天商品名に容量が無くても、公式名からサイズを拾う。"""
        orig_key = auto_collect_all.GEMINI_API_KEY
        try:
            auto_collect_all.GEMINI_API_KEY = "dummy"
            with patch("auto_collect_all.probe_official_page_url", side_effect=lambda u, **_k: u), \
                 patch("auto_collect_all.is_valid_official_url", return_value=True):
                res = auto_collect_all._finalize_copy_result(
                    {
                        "official_name": "腎臓サポート スペシャル 500g",
                        "official_url": "https://www.royalcanin.com/jp/cats/products/vet-products/renal-special-3949",
                        "safe_desc_ja": "慢性腎臓病の猫のためにリンを制限し、食欲に配慮した香りで食事をサポートする食事療法食です。",
                        "tags": ["cat", "adult", "senior", "kidney"],
                        "source_urls": [],
                        "needs_review": False,
                        "review_reason": "",
                    },
                    "",
                    "ロイヤルカナン 猫用 腎臓サポート スペシャル",
                    None,
                    self.ALLOWED,
                )
            self.assertEqual(res["size"], "500g")
            # 年齢二重は落とす
            self.assertNotIn("adult", res["tags"].split())
            self.assertNotIn("senior", res["tags"].split())
            self.assertIn("kidney", res["tags"].split())
        finally:
            auto_collect_all.GEMINI_API_KEY = orig_key


class TestOfficialUrlAssetGuard(unittest.TestCase):
    def test_is_static_asset_url_and_is_valid_official_url(self):
        """画像や静的アセット（大文字小文字・クエリ・フラグメント含む）およびモールURLを除外する。"""
        rejected = [
            "https://www.npf.co.jp/assets/img/kv_obi_sp.png",
            "https://www.npf.co.jp/assets/img/KV_OBI_SP.PNG?v=20260401#top",
            "https://www.npf.co.jp/img/product.jpg",
            "https://www.npf.co.jp/img/product.JPEG?w=800",
            "https://www.npf.co.jp/img/anim.gif?t=1",
            "https://www.npf.co.jp/img/photo.webp?fmt=auto",
            "https://www.npf.co.jp/img/logo.svg#icon",
            "https://www.npf.co.jp/favicon.ico",
            "https://www.npf.co.jp/img/old.bmp",
            "https://www.npf.co.jp/img/new.avif?quality=80",
            "https://www.npf.co.jp/assets/style.css?v=3",
            "https://www.npf.co.jp/assets/app.JS?v=3",
            "https://www.npf.co.jp/assets/img/kv_obi_sp%2Epng",
            "https://www.npf.co.jp/assets/img/kv_obi_sp.png/",
            "https://item.rakuten.co.jp/shop/123/",
            "https://www.amazon.co.jp/dp/B000000000",
            "",
            "#",
        ]
        for url in rejected:
            with self.subTest(rejected_url=url):
                self.assertFalse(auto_collect_all.is_valid_official_url(url))

        accepted = [
            "https://www.npf.co.jp/products/cat/food-123.html",
            "https://www.royalcanin.com/jp-shop/dogs/products/retail-products/mini-adult-3001?ean=3182550793124",
            "https://acana.net/products/orijen-puppy",
            "https://www.petline.co.jp/cat/MFA/U5235/",
            "https://www.npf.co.jp/products/detail.php?id=99",
            "https://www.npf.co.jp/products/jsp-cat-food",
        ]
        for url in accepted:
            with self.subTest(accepted_url=url):
                self.assertTrue(auto_collect_all.is_valid_official_url(url))

    def test_pick_official_url_skips_images_and_selects_product_page(self):
        """候補に画像URLが先頭にあっても除外し、商品ページURLを採用する。"""
        with patch(
            "auto_collect_all.probe_official_page_url",
            side_effect=lambda u, **_k: u if auto_collect_all.is_valid_official_url(u) else "",
        ):
            picked = auto_collect_all._pick_official_url(
                [
                    "https://www.npf.co.jp/assets/img/kv_obi_sp.png",
                    "https://www.npf.co.jp/assets/img/banner.JPG?v=2",
                    "https://www.npf.co.jp/products/cat-food.html",
                ]
            )
            self.assertEqual(picked, "https://www.npf.co.jp/products/cat-food.html")

            # 画像URLのみの場合は空文字を返す
            self.assertEqual(
                auto_collect_all._pick_official_url(
                    [
                        "https://www.npf.co.jp/assets/img/kv_obi_sp.png",
                        "https://www.npf.co.jp/assets/app.js?v=1",
                    ]
                ),
                "",
            )

        # Grounding のリダイレクト先が画像URLならスキップし、次の商品ページURLを採用する
        class FakeRedirectResp:
            def __init__(self, url, content_type="text/html; charset=utf-8", status_code=200):
                self.url = url
                self.status_code = status_code
                self.headers = {"Content-Type": content_type}

            def close(self):
                pass

        redirect_map = {
            "https://vertexaisearch.cloud.google.com/grounding-api-redirect/1": FakeRedirectResp(
                "https://www.npf.co.jp/assets/img/kv_obi_sp.png",
                "image/png",
            ),
            "https://vertexaisearch.cloud.google.com/grounding-api-redirect/2": FakeRedirectResp(
                "https://www.npf.co.jp/media/serve?id=55",
                "image/webp",
            ),
            "https://vertexaisearch.cloud.google.com/grounding-api-redirect/3": FakeRedirectResp(
                "https://www.npf.co.jp/products/cat-food.html",
                "text/html; charset=utf-8",
            ),
            "https://www.npf.co.jp/products/cat-food.html": FakeRedirectResp(
                "https://www.npf.co.jp/products/cat-food.html",
                "text/html; charset=utf-8",
                200,
            ),
        }

        with patch(
            "auto_collect_all.requests.get",
            side_effect=lambda url, **_kwargs: redirect_map[url],
        ), patch(
            "auto_collect_all._fetch_official_with_urllib",
            side_effect=lambda url, timeout, user_agent: (
                200,
                url,
                "text/html",
                "<html>product</html>",
            ),
        ):
            picked_from_chunks = auto_collect_all._pick_official_url(
                ["https://www.npf.co.jp/assets/img/kv_obi_sp.png?v=1"],
                grounding_chunks=[
                    ("https://vertexaisearch.cloud.google.com/grounding-api-redirect/1", "NPF"),
                    ("https://vertexaisearch.cloud.google.com/grounding-api-redirect/2", "NPF"),
                    ("https://vertexaisearch.cloud.google.com/grounding-api-redirect/3", "NPF 公式商品ページ"),
                ],
            )
        self.assertEqual(picked_from_chunks, "https://www.npf.co.jp/products/cat-food.html")

    def test_probe_official_page_url_rejects_404_and_keeps_200(self):
        """公式URLの到達確認で404は除外し、200は採用する。"""
        with patch(
            "auto_collect_all._fetch_official_with_urllib",
            return_value=(
                404,
                "https://www.royalcanin.com/jp/dogs/products/vet-products/cardiac-wet-canine",
                "text/html",
                "404",
            ),
        ):
            self.assertEqual(
                auto_collect_all.probe_official_page_url(
                    "https://www.royalcanin.com/jp/dogs/products/vet-products/cardiac-wet-canine"
                ),
                "",
            )

        with patch(
            "auto_collect_all._fetch_official_with_urllib",
            return_value=(
                200,
                "https://www.petline.co.jp/drs/care/e4200/",
                "text/html",
                "<html><title>キドニーケア</title></html>",
            ),
        ):
            self.assertEqual(
                auto_collect_all.probe_official_page_url("https://www.petline.co.jp/drs/care/e4200/"),
                "https://www.petline.co.jp/drs/care/e4200/",
            )

        with patch(
            "auto_collect_all._fetch_official_with_urllib",
            return_value=(403, "https://www.petline.co.jp/drs/care/e4200/", "text/html", ""),
        ):
            self.assertEqual(
                auto_collect_all.probe_official_page_url("https://www.petline.co.jp/drs/care/e4200/"),
                "",
            )

        with patch(
            "auto_collect_all._fetch_official_with_urllib",
            return_value=(
                200,
                "https://www.royalcanin.com/jp/cats/products/vet-products/renal-fish-wet-pouch",
                "text/html",
                "<html><title>404</title><p>ページが見つかりません</p></html>",
            ),
        ):
            self.assertEqual(
                auto_collect_all.probe_official_page_url(
                    "https://www.royalcanin.com/jp/cats/products/vet-products/renal-fish-wet-pouch"
                ),
                "",
            )

    def test_trim_description_hard_fit_and_finalize_rejects_404_official_url(self):
        """長すぎる説明文は切り詰めて採用し、404の公式URLは空にする。"""
        long_desc = (
            "心臓の健康維持に配慮しナトリウム量を調整した犬用食事療法食のウェットタイプで"
            "毎日の食事管理を無理なくサポートするための選択肢としておすすめですよね"
        )
        self.assertGreater(len(long_desc), auto_collect_all.DESC_MAX_LEN)
        soft = auto_collect_all._trim_description(long_desc)
        self.assertGreater(len(soft), auto_collect_all.DESC_MAX_LEN)
        hard = auto_collect_all._trim_description(long_desc, hard_fit=True)
        self.assertTrue(auto_collect_all.DESC_MIN_LEN <= len(hard) <= auto_collect_all.DESC_MAX_LEN)

        orig_key = auto_collect_all.GEMINI_API_KEY
        try:
            auto_collect_all.GEMINI_API_KEY = "test-api-key"
            with patch(
                "auto_collect_all.probe_official_page_url",
                side_effect=lambda u, **_k: "" if "cardiac-wet-canine" in u else u,
            ):
                res = auto_collect_all._finalize_copy_result(
                    {
                        "official_name": "犬用 心臓サポート ウェット 缶",
                        "official_url": "https://www.royalcanin.com/jp/dogs/products/vet-products/cardiac-wet-canine",
                        "source_urls": [
                            "https://www.royalcanin.com/jp/dogs/products/vet-products/cardiac-wet-canine",
                            "https://www.royalcanin.com/jp/dogs/products/vet-products/cardiac",
                        ],
                        "safe_desc_ja": long_desc,
                        "tags": ["dog", "adult"],
                    },
                    "",
                    "ロイヤルカナン 犬用 心臓サポート ウェット 缶 200g",
                    None,
                    {"dog", "adult"},
                )
            self.assertEqual(res["official_url"], "https://www.royalcanin.com/jp/dogs/products/vet-products/cardiac")
            self.assertTrue(res["write_desc"])
            self.assertTrue(auto_collect_all.DESC_MIN_LEN <= len(res["desc"]) <= auto_collect_all.DESC_MAX_LEN)
            self.assertTrue(any("切り詰めて採用" in note for note in res["notes"]))
        finally:
            auto_collect_all.GEMINI_API_KEY = orig_key

    def test_finalize_copy_result_merge_and_choose_page_reject_image_urls(self):
        """_finalize_copy_result / merge_into_existing / choose_official_page でも画像URLをa8へ採用しない。"""
        orig_key = auto_collect_all.GEMINI_API_KEY
        valid_desc = "1歳以上の成猫向けに設計されたドライフードです。食物繊維のバランスに配慮し、日々の毛玉ケアをサポートします。"
        try:
            auto_collect_all.GEMINI_API_KEY = "test-api-key"
            with patch(
                "auto_collect_all.probe_official_page_url",
                side_effect=lambda u, **_k: u if auto_collect_all.is_valid_official_url(u) else "",
            ):
                res_with_fallback = auto_collect_all._finalize_copy_result(
                    {
                        "official_name": "テスト猫フード",
                        "official_url": "https://www.npf.co.jp/assets/img/kv_obi_sp.png",
                        "source_urls": [
                            "https://www.npf.co.jp/assets/img/sub.webp?v=2",
                            "https://www.npf.co.jp/products/cat-food.html",
                        ],
                        "safe_desc_ja": valid_desc,
                        "tags": ["cat", "adult"],
                    },
                    "",
                    "テスト猫フード 500g",
                    None,
                    {"cat", "adult"},
                )
                self.assertEqual(res_with_fallback["official_url"], "https://www.npf.co.jp/products/cat-food.html")

                res_images_only = auto_collect_all._finalize_copy_result(
                    {
                        "official_name": "テスト猫フード",
                        "official_url": "https://www.npf.co.jp/assets/img/kv_obi_sp.png",
                        "source_urls": ["https://www.npf.co.jp/assets/img/sub.jpg?v=1"],
                        "safe_desc_ja": valid_desc,
                        "tags": ["cat", "adult"],
                    },
                    "",
                    "テスト猫フード 500g",
                    None,
                    {"cat", "adult"},
                )
                self.assertEqual(res_images_only["official_url"], "")
        finally:
            auto_collect_all.GEMINI_API_KEY = orig_key

        existing = {"jan": "4900000000001", "name": "旧", "a8": "#"}
        merged = auto_collect_all.merge_into_existing(
            existing,
            {"jan": "4900000000001", "a8": "https://www.npf.co.jp/assets/img/kv_obi_sp.png"},
            list(auto_collect_all.FIELD_NAMES),
        )
        self.assertEqual(merged["a8"], "#")

        page = auto_collect_all.choose_official_page(
            [
                {
                    "title": "【公式】ナチュラルペットフーズ",
                    "url": "https://www.npf.co.jp/products/kv_obi_sp.png",
                    "text": "ナチュラルペットフーズ 猫フード",
                },
                {
                    "title": "【公式】ナチュラルペットフーズ 猫フード",
                    "url": "https://www.npf.co.jp/products/cat-food.html",
                    "text": "ナチュラルペットフーズ 猫フード",
                },
            ],
            "ナチュラルペットフーズ 猫フード",
        )
        self.assertIsNotNone(page)
        self.assertEqual(page["url"], "https://www.npf.co.jp/products/cat-food.html")


class TestProductsAutoSplitAndSummary(unittest.TestCase):
    def test_is_approved_auto_status(self):
        for val in ("ok", "OK", " ＯＫ ", "publish", "published", "approved", "公開", "承認", "○", "〇"):
            with self.subTest(approved=val):
                self.assertTrue(csv_to_json.is_approved_auto_status(val))
        for val in ("", "draft", "DRAFT", "hold", "skip", "下書き", "保留", "#"):
            with self.subTest(rejected=val):
                self.assertFalse(csv_to_json.is_approved_auto_status(val))

    def test_load_approved_auto_rows_filters_draft_and_migrated_jans(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            auto_csv = os.path.join(tmpdir, "products_auto.csv")
            header = auto_collect_all.AUTO_FIELD_NAMES
            rows = [
                {f: "#" for f in header} | {"status": "draft", "name": "下書き商品", "jan": "4900000000101"},
                {f: "#" for f in header} | {"status": "ok", "name": "公開承認商品", "jan": "4900000000102"},
                {f: "#" for f in header} | {"status": "ok", "name": "既存へ移行済み商品", "jan": "4900000000103"},
                {f: "#" for f in header} | {"status": "hold", "name": "保留商品", "jan": "4900000000104"},
            ]
            with open(auto_csv, "w", encoding="utf-8-sig", newline="") as f:
                w = csv.DictWriter(f, fieldnames=header)
                w.writeheader()
                w.writerows(rows)

            approved, pending, migrated = csv_to_json.load_approved_auto_rows(
                main_jans={"4900000000103"},
                auto_csv_path=auto_csv,
            )
            self.assertEqual(len(approved), 1)
            self.assertEqual(approved[0][0], "auto:3")
            self.assertEqual(approved[0][1]["name"], "公開承認商品")
            self.assertNotIn("status", approved[0][1])
            self.assertEqual(pending, 2)
            self.assertEqual(migrated, 1)

    def test_auto_discover_loads_existing_from_both_main_and_auto_csv(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            main_csv = os.path.join(tmpdir, "products.csv")
            auto_csv = os.path.join(tmpdir, "products_auto.csv")
            with open(main_csv, "w", encoding="utf-8-sig", newline="") as f:
                w = csv.DictWriter(f, fieldnames=["name", "jan"])
                w.writeheader()
                w.writerow({"name": "既存フードA", "jan": "4900000000201"})
            with open(auto_csv, "w", encoding="utf-8-sig", newline="") as f:
                w = csv.DictWriter(f, fieldnames=["status", "name", "jan"])
                w.writeheader()
                w.writerow({"status": "draft", "name": "自動収集下書きB", "jan": "4900000000202"})

            with patch.object(auto_discover, "PRODUCT_CSV", main_csv), \
                 patch.object(auto_discover, "PRODUCTS_AUTO_CSV", auto_csv):
                jans, names = auto_discover.load_existing_products()

            self.assertEqual(jans, {"4900000000201", "4900000000202"})
            self.assertIn(auto_discover.normalize_text("既存フードA"), names)
            self.assertIn(auto_discover.normalize_text("自動収集下書きB"), names)

    def test_auto_collect_all_writes_draft_rows_to_top_of_auto_csv_and_summary_json(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            main_csv = os.path.join(tmpdir, "products.csv")
            auto_csv = os.path.join(tmpdir, "products_auto.csv")
            jan_csv = os.path.join(tmpdir, "jan_list.csv")
            summary_json = os.path.join(tmpdir, "summary.json")
            review_txt = os.path.join(tmpdir, "review.txt")

            main_header = auto_collect_all.FIELD_NAMES + ["exclude_tags"]
            auto_header = auto_collect_all.AUTO_FIELD_NAMES

            with open(main_csv, "w", encoding="utf-8-sig", newline="") as f:
                w = csv.DictWriter(f, fieldnames=main_header)
                w.writeheader()
                w.writerow({k: "#" for k in main_header} | {"name": "既存商品", "jan": "4900000000301"})

            with open(auto_csv, "w", encoding="utf-8-sig", newline="") as f:
                w = csv.DictWriter(f, fieldnames=auto_header)
                w.writeheader()
                w.writerow({k: "#" for k in auto_header} | {"status": "ok", "name": "過去承認済み", "jan": "4900000000302"})

            with open(jan_csv, "w", encoding="utf-8", newline="") as f:
                f.write("4900000000301\n4900000000303\n")

            fake_prod = {
                "name": "ドクターズケア 犬用 ハートケア 3kg",
                "makerName": "ペットライン",
                "description": "心臓の健康維持に配慮した療法食",
                "catalogPrice": 6200,
                "image": "https://r.r10s.jp/example/heart.jpg",
            }
            fake_copy = {
                "4900000000303": {
                    "name": "ドクターズケア 犬用 ハートケア",
                    "size": "3kg",
                    "desc": "心臓の健康維持に配慮し、ナトリウム量を調整した犬用食事療法食です。毎日の食事管理をサポートします。",
                    "tags": "dog adult diet",
                    "official_url": "https://www.petline.co.jp/drs/care/e4200/",
                    "write_desc": True,
                    "write_tags": True,
                    "notes": ["サンプル要確認メモ"],
                }
            }

            with patch.object(auto_collect_all, "PRODUCT_CSV", main_csv), \
                 patch.object(auto_collect_all, "REVIEW_PATH", review_txt), \
                 patch.object(auto_collect_all, "RAKUTEN_APP_ID", "dummy-id"), \
                 patch.object(auto_collect_all, "RAKUTEN_ACCESS_KEY", "dummy-key"), \
                 patch.object(auto_collect_all, "GEMINI_API_KEY", "dummy-gemini"), \
                 patch("auto_collect_all.fetch_product_search_v2", return_value=fake_prod), \
                 patch("auto_collect_all.resolve_better_image", side_effect=lambda _j, _n, img, *_a, **_kw: img), \
                 patch("auto_collect_all.resolve_product_copies_batch", return_value=fake_copy), \
                 patch("auto_collect_all.time.sleep"):
                auto_collect_all.main(
                    jan_csv,
                    output_csv=auto_csv,
                    default_status="draft",
                    summary_json_path=summary_json,
                )

            with open(auto_csv, "r", encoding="utf-8-sig", newline="") as f:
                rows = list(csv.DictReader(f))
            # 新着の draft 行が先頭（2行目）、既存の ok 行がその下、既存 products.csv の JAN はスキップ
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0]["status"], "draft")
            self.assertEqual(rows[0]["jan"], "4900000000303")
            self.assertEqual(rows[0]["size"], "3kg")
            self.assertEqual(rows[0]["a8"], "https://www.petline.co.jp/drs/care/e4200/")
            self.assertEqual(rows[1]["status"], "ok")
            self.assertEqual(rows[1]["jan"], "4900000000302")

            with open(summary_json, "r", encoding="utf-8") as f:
                summary = json.load(f)
            self.assertEqual(len(summary["collected"]), 1)
            self.assertEqual(summary["collected"][0]["jan"], "4900000000303")

            # サマリーMarkdown生成も合わせて検証
            md = generate_collect_summary.build_summary_markdown(
                mode="theme",
                themes=["犬 心臓 フード 2件"],
                collect_summary=summary,
                products_csv=main_csv,
                products_auto_csv=auto_csv,
                repo="kyuni-f/pet925",
                branch="main",
                site_url="https://kyuni-f.github.io/pet925/",
                sheet_url="https://docs.google.com/spreadsheets/d/example",
            )
            self.assertIn("テーマ自動収集レポート（下書き保存）", md)
            self.assertIn("ドクターズケア 犬用 ハートケア", md)
            self.assertIn("https://github.com/kyuni-f/pet925/blob/main/data/products_auto.csv#L2", md)
            self.assertIn("https://github.com/kyuni-f/pet925/edit/main/data/products_auto.csv", md)
            self.assertIn("https://docs.google.com/spreadsheets/d/example", md)
            self.assertIn("公開中の商品総数（`data/products.csv`） | **1件**", md)

            promo = promote_approved_products.promote_approved_products(
                products_csv=main_csv,
                products_auto_csv=auto_csv,
            )
            self.assertEqual(len(promo["promoted"]), 1)
            self.assertEqual(promo["promoted"][0]["jan"], "4900000000302")
            self.assertEqual(promo["remaining_pending"], 1)
            self.assertEqual(promo["total_main_products"], 2)

            with open(main_csv, "r", encoding="utf-8-sig", newline="") as f:
                main_after = list(csv.DictReader(f))
            with open(auto_csv, "r", encoding="utf-8-sig", newline="") as f:
                auto_after = list(csv.DictReader(f))
            self.assertEqual([r["jan"] for r in main_after], ["4900000000301", "4900000000302"])
            self.assertEqual([r["jan"] for r in auto_after], ["4900000000303"])
            self.assertEqual(auto_after[0]["status"], "draft")

            pub_md = generate_collect_summary.build_summary_markdown(
                mode="publish",
                promote_summary=promo,
                products_csv=main_csv,
                products_auto_csv=auto_csv,
            )
            self.assertIn("商品データ統合・公開レポート", pub_md)
            self.assertIn("今回 `data/products.csv` へ統合・公開した商品（1件）", pub_md)
            self.assertIn("過去承認済み", pub_md)
            self.assertIn("公開中の商品総数（`data/products.csv`） | **2件**", pub_md)
            self.assertIn("確認待ち（未公開）の商品一覧（全1件）", pub_md)
            self.assertIn("問題なければこのレポート分だけ公開", md)
            self.assertIn("approve_report_batch.yml", md)
            self.assertIn("`4900000000303`", md)

    def test_approve_collect_batch_publishes_only_report_jans(self):
        import approve_collect_batch

        with tempfile.TemporaryDirectory() as tmpdir:
            main_csv = os.path.join(tmpdir, "products.csv")
            auto_csv = os.path.join(tmpdir, "products_auto.csv")
            batch_json = os.path.join(tmpdir, "last_collect_batch.json")
            main_header = auto_collect_all.FIELD_NAMES + ["exclude_tags"]
            auto_header = auto_collect_all.AUTO_FIELD_NAMES

            with open(main_csv, "w", encoding="utf-8-sig", newline="") as f:
                w = csv.DictWriter(f, fieldnames=main_header)
                w.writeheader()
                w.writerow({k: "#" for k in main_header} | {"name": "既存商品", "jan": "4900000000401"})

            with open(auto_csv, "w", encoding="utf-8-sig", newline="") as f:
                w = csv.DictWriter(f, fieldnames=auto_header)
                w.writeheader()
                w.writerow({k: "#" for k in auto_header} | {
                    "status": "draft", "name": "今回レポート商品", "jan": "4900000000402",
                    "brand": "A", "tags": "dog", "desc": "説明",
                })
                w.writerow({k: "#" for k in auto_header} | {
                    "status": "draft", "name": "あとで編集予定", "jan": "4900000000403",
                    "brand": "B", "tags": "cat", "desc": "保留説明",
                })
                w.writerow({k: "#" for k in auto_header} | {
                    "status": "ok", "name": "別件で既にok", "jan": "4900000000404",
                    "brand": "C", "tags": "dog", "desc": "別件",
                })
                w.writerow({k: "#" for k in auto_header} | {
                    "status": "hold", "name": "保留指定", "jan": "4900000000405",
                    "brand": "D", "tags": "dog", "desc": "保留",
                })

            payload = approve_collect_batch.build_collect_batch_payload(
                collect_summary={
                    "collected": [
                        {"jan": "4900000000402", "name": "今回レポート商品", "status": "draft"},
                        {"jan": "4900000000405", "name": "保留指定", "status": "hold"},
                    ],
                    "updated": [],
                },
                themes=["犬 テスト 1件"],
                run_id="123",
            )
            approve_collect_batch.write_collect_batch_json(batch_json, payload)
            self.assertEqual(payload["jans"], ["4900000000402", "4900000000405"])

            result = approve_collect_batch.approve_collect_batch(
                batch_json_path=batch_json,
                products_csv=main_csv,
                products_auto_csv=auto_csv,
            )
            self.assertEqual(result["error"], "")
            self.assertEqual([x["jan"] for x in result["approved"]], ["4900000000402"])
            self.assertEqual([x["jan"] for x in result["skipped_held"]], ["4900000000405"])
            self.assertEqual([x["jan"] for x in result["promoted"]], ["4900000000402"])

            with open(main_csv, "r", encoding="utf-8-sig", newline="") as f:
                main_rows = list(csv.DictReader(f))
            with open(auto_csv, "r", encoding="utf-8-sig", newline="") as f:
                auto_rows = list(csv.DictReader(f))

            self.assertEqual([r["jan"] for r in main_rows], ["4900000000401", "4900000000402"])
            # 他の draft / 対象外 ok / hold は残る
            self.assertEqual(
                {(r["jan"], r["status"]) for r in auto_rows},
                {
                    ("4900000000403", "draft"),
                    ("4900000000404", "ok"),
                    ("4900000000405", "hold"),
                },
            )

            with open(batch_json, "r", encoding="utf-8") as f:
                left = json.load(f)
            self.assertEqual(left["jans"], ["4900000000405"])

    def test_promote_only_jans_leaves_other_ok_rows(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            main_csv = os.path.join(tmpdir, "products.csv")
            auto_csv = os.path.join(tmpdir, "products_auto.csv")
            main_header = auto_collect_all.FIELD_NAMES + ["exclude_tags"]
            auto_header = auto_collect_all.AUTO_FIELD_NAMES

            with open(main_csv, "w", encoding="utf-8-sig", newline="") as f:
                w = csv.DictWriter(f, fieldnames=main_header)
                w.writeheader()

            with open(auto_csv, "w", encoding="utf-8-sig", newline="") as f:
                w = csv.DictWriter(f, fieldnames=auto_header)
                w.writeheader()
                w.writerow({k: "#" for k in auto_header} | {"status": "ok", "name": "対象", "jan": "4900000000501"})
                w.writerow({k: "#" for k in auto_header} | {"status": "ok", "name": "対象外", "jan": "4900000000502"})

            res = promote_approved_products.promote_approved_products(
                products_csv=main_csv,
                products_auto_csv=auto_csv,
                only_jans=["4900000000501"],
            )
            self.assertEqual([r["jan"] for r in res["promoted"]], ["4900000000501"])
            with open(auto_csv, "r", encoding="utf-8-sig", newline="") as f:
                auto_rows = list(csv.DictReader(f))
            self.assertEqual(len(auto_rows), 1)
            self.assertEqual(auto_rows[0]["jan"], "4900000000502")
            self.assertEqual(auto_rows[0]["status"], "ok")

    def test_promote_approved_skips_duplicate_jan_and_preserves_main_row(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            main_csv = os.path.join(tmpdir, "products.csv")
            auto_csv = os.path.join(tmpdir, "products_auto.csv")
            main_header = auto_collect_all.FIELD_NAMES + ["exclude_tags"]
            auto_header = auto_collect_all.AUTO_FIELD_NAMES

            with open(main_csv, "w", encoding="utf-8-sig", newline="") as f:
                w = csv.DictWriter(f, fieldnames=main_header)
                w.writeheader()
                w.writerow({k: "#" for k in main_header} | {"name": "既存オリジナル", "jan": "0052742352909"})

            with open(auto_csv, "w", encoding="utf-8-sig", newline="") as f:
                w = csv.DictWriter(f, fieldnames=auto_header)
                w.writeheader()
                w.writerow({k: "#" for k in auto_header} | {"status": "ok", "name": "重複テスト", "jan": "0052742352909"})
                w.writerow({k: "#" for k in auto_header} | {"status": "hold", "name": "保留テスト", "jan": "4900000000999"})

            res = promote_approved_products.promote_approved_products(
                products_csv=main_csv,
                products_auto_csv=auto_csv,
            )
            self.assertEqual(len(res["promoted"]), 0)
            self.assertEqual(len(res["skipped_duplicates"]), 1)
            self.assertEqual(res["remaining_pending"], 1)

            with open(main_csv, "r", encoding="utf-8-sig", newline="") as f:
                main_rows = list(csv.DictReader(f))
            with open(auto_csv, "r", encoding="utf-8-sig", newline="") as f:
                auto_rows = list(csv.DictReader(f))
            self.assertEqual(len(main_rows), 1)
            self.assertEqual(main_rows[0]["name"], "既存オリジナル")
            self.assertEqual(len(auto_rows), 1)
            self.assertEqual(auto_rows[0]["status"], "hold")


class TestGoogleSheetSync(unittest.TestCase):
    def test_sync_skips_when_unconfigured_unless_required(self):
        with patch("sync_google_sheet.get_env_value", return_value=""):
            self.assertEqual(sync_google_sheet.main(["--mode", "push"]), 0)
            with self.assertRaises(SystemExit) as ctx:
                sync_google_sheet.main(["--mode", "pull", "--require-config"])
            self.assertEqual(ctx.exception.code, 1)

    def test_push_to_sheet_preserves_leading_zero_jan_and_strategy(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            auto_csv = os.path.join(tmpdir, "products_auto.csv")
            main_csv = os.path.join(tmpdir, "products.csv")
            auto_header = auto_collect_all.AUTO_FIELD_NAMES
            main_header = auto_collect_all.FIELD_NAMES + ["exclude_tags"]

            with open(auto_csv, "w", encoding="utf-8-sig", newline="") as f:
                w = csv.DictWriter(f, fieldnames=auto_header)
                w.writeheader()
                w.writerow({k: "#" for k in auto_header} | {
                    "status": "draft",
                    "name": "ヒルズ テスト",
                    "jan": "0052742352909",
                })
            with open(main_csv, "w", encoding="utf-8-sig", newline="") as f:
                w = csv.DictWriter(f, fieldnames=main_header)
                w.writeheader()
                w.writerow({k: "#" for k in main_header} | {
                    "name": "既存商品",
                    "jan": "0064992180348",
                })

            captured = {}

            class _Resp:
                status_code = 200
                text = '{"ok": true}'

                def json(self):
                    return {"ok": True, "auto_rows": 1, "existing_rows": 1}

            def _fake_post(url, json=None, timeout=None, allow_redirects=None):
                captured["url"] = url
                captured["json"] = json
                return _Resp()

            with patch("sync_google_sheet.requests.post", side_effect=_fake_post):
                res = sync_google_sheet.push_to_sheet(
                    webhook_url="https://script.google.com/macros/s/dummy/exec",
                    sync_token="secret-token",
                    products_auto_csv=auto_csv,
                    products_csv=main_csv,
                    strategy="merge_auto",
                )

            self.assertTrue(res["ok"])
            self.assertEqual(captured["json"]["action"], "sync_from_github")
            self.assertEqual(captured["json"]["token"], "secret-token")
            self.assertEqual(captured["json"]["strategy"], "merge_auto")
            jan_idx = captured["json"]["products_auto_header"].index("jan")
            self.assertEqual(captured["json"]["products_auto_rows"][0][jan_idx], "0052742352909")

    def test_pull_from_sheet_normalizes_and_writes_utf8_bom_csv(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            auto_csv = os.path.join(tmpdir, "products_auto.csv")
            header = list(auto_collect_all.AUTO_FIELD_NAMES)
            row_ok = ["ok", "承認済みテスト", "ヒルズ", "cat adult", "説明文テスト", "1.8kg", "0052742352909"] + [""] * (len(header) - 7)
            row_empty_status = ["", "下書き扱いテスト", "ペットライン", "dog adult", "説明文2", "3kg", "4902162012345"] + [""] * (len(header) - 7)

            class _Resp:
                status_code = 200
                text = '{"ok": true}'

                def json(self):
                    return {"ok": True, "header": header, "rows": [row_ok, row_empty_status, [""] * len(header)]}

            with patch("sync_google_sheet.requests.post", return_value=_Resp()):
                res = sync_google_sheet.pull_from_sheet(
                    webhook_url="https://script.google.com/macros/s/dummy/exec",
                    sync_token="secret-token",
                    products_auto_csv=auto_csv,
                )

            self.assertEqual(res["row_count"], 2)
            with open(auto_csv, "rb") as fb:
                raw_bytes = fb.read(4)
            self.assertTrue(raw_bytes.startswith(b"\xef\xbb\xbf"))

            with open(auto_csv, "r", encoding="utf-8-sig", newline="") as f:
                rows = list(csv.DictReader(f))
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0]["status"], "ok")
            self.assertEqual(rows[0]["jan"], "0052742352909")
            self.assertEqual(rows[0]["a8"], "#")
            self.assertEqual(rows[0]["rak_p"], "0")
            self.assertEqual(rows[1]["status"], "draft")

    def test_pull_from_sheet_rejects_missing_required_columns(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            auto_csv = os.path.join(tmpdir, "products_auto.csv")

            class _BadResp:
                status_code = 200
                text = '{"ok": true}'

                def json(self):
                    return {"ok": True, "header": ["name", "brand"], "rows": [["テスト", "ブランド"]]}

            with patch("sync_google_sheet.requests.post", return_value=_BadResp()):
                with self.assertRaises(ValueError):
                    sync_google_sheet.pull_from_sheet(
                        webhook_url="https://script.google.com/macros/s/dummy/exec",
                        sync_token="secret-token",
                        products_auto_csv=auto_csv,
                    )
            self.assertFalse(os.path.exists(auto_csv))


class TestDentalFoodThemeGuards(unittest.TestCase):
    """テーマ「猫　デンタル　フード」でおやつ・テーマ外商品を除外し、主食デンタルは残す。"""

    THEME = "猫　デンタル　フード"

    def test_care_dictionary_covers_tooth_health_and_brushing_synonyms(self):
        """ケア語辞書が『歯の健康』『歯みがき』等を検知し、非デンタル姉妹品を弾く。"""
        import pet_utils

        dental_group = next(g for g in pet_utils.CARE_FEATURE_GROUPS if "デンタル" in g)
        for term in ("歯の健康", "歯みがき", "歯磨き", "歯と歯ぐき", "デンタルケア", "oral", "t/d"):
            self.assertIn(term, dental_group)

        # 候補名に『歯の健康ケア』があっても、楽天側が普通のおやつなら不一致
        self.assertFalse(
            pet_utils.care_features_match(
                f"{self.THEME} 銀のスプーン 三ツ星グルメ おやつ にゃんSpoon 歯の健康ケア",
                "銀のスプーン 三ツ星グルメ にゃんSpoon まぐろ味 ペースト",
            )
        )
        self.assertTrue(
            pet_utils.care_features_match(
                f"{self.THEME} ロイヤルカナン デンタルケア",
                "ロイヤルカナン デンタルケア 歯垢・歯石が気になる成猫用 ドライ",
            )
        )

    def test_product_segment_detects_food_snack_therapeutic(self):
        """商品区分はフード／おやつ／療法食の3区分で拡張できる形。"""
        import pet_utils

        self.assertEqual(
            pet_utils.detect_product_segment(
                "ロイヤルカナン デンタルケア 歯垢・歯石が気になる成猫用"
            ),
            pet_utils.PRODUCT_SEGMENT_FOOD,
        )
        self.assertEqual(
            pet_utils.detect_product_segment("ピュリナ デンタライフ キャット デンタルケア スナック"),
            pet_utils.PRODUCT_SEGMENT_SNACK,
        )
        self.assertEqual(
            pet_utils.detect_product_segment("PETKISS ネコちゃんの歯みがきおやつ カニ風味かま"),
            pet_utils.PRODUCT_SEGMENT_SNACK,
        )
        self.assertEqual(
            pet_utils.detect_product_segment("ヒルズ プリスクリプション・ダイエット 猫用 t/d ドライ"),
            pet_utils.PRODUCT_SEGMENT_THERAPEUTIC,
        )
        self.assertEqual(
            pet_utils.theme_allowed_product_segments(self.THEME),
            {pet_utils.PRODUCT_SEGMENT_FOOD},
        )
        self.assertFalse(
            pet_utils.product_segment_allowed_for_theme(
                self.THEME, "デンタライフ デンタルケア スナック"
            )
        )
        self.assertTrue(
            pet_utils.product_segment_allowed_for_theme(
                self.THEME, "ロイヤルカナン デンタルケア 成猫用"
            )
        )
        # テーマにおやつが含まれるときはおやつを許可
        self.assertTrue(
            pet_utils.product_segment_allowed_for_theme(
                "猫 デンタル おやつ", "歯みがきおやつ かま"
            )
        )

    def test_gemini_prompt_requires_main_meal_food_only_for_food_theme(self):
        """フードテーマの Gemini 候補プロンプトに主食のみ制約が入る。"""
        captured = {}

        def fake_gemini(prompt, use_grounding=True, fallback_without_grounding=True):
            captured["prompt"] = prompt
            return {"products": []}, ""

        with patch("auto_discover._gemini_json", side_effect=fake_gemini):
            auto_discover.discover_products_by_theme(self.THEME, set(), target_count=5)

        prompt = captured["prompt"]
        self.assertIn("主食", prompt)
        self.assertIn("おやつ", prompt)
        self.assertIn("禁止", prompt)

    def test_dental_food_theme_excludes_three_mismatched_jans_keeps_royal_canin(self):
        """
        不一致3件（にゃんSpoon / デンタライフ / PETKISS）を除外し、
        ロイヤルカナン デンタルケア（3182550717182）だけ残す。
        """
        theme = self.THEME
        # 楽天検索で返りうる商品（実運用で混ざったケースを模す）
        rakuten_catalog = {
            "銀のスプーン": [
                {
                    "productCode": "4520699694718",
                    "productName": "銀のスプーン 三ツ星グルメ にゃんSpoon まぐろ味 10g×20本",
                    "makerName": "ユニ・チャーム",
                    "brandName": "銀のスプーン",
                    "mediumImageUrl": "https://r.r10s.jp/nyanspoon.jpg",
                }
            ],
            "デンタライフ": [
                {
                    "productCode": "0017800174558",
                    "productName": "ピュリナ デンタライフ キャット デンタルケア スナック 51g",
                    "makerName": "ネスレ日本",
                    "brandName": "ピュリナ",
                    "mediumImageUrl": "https://r.r10s.jp/dentalife.jpg",
                }
            ],
            "ペットキッス": [
                {
                    "productCode": "4903351003033",
                    "productName": "PETKISS ネコちゃんの歯みがきおやつ カニ風味かま 3本",
                    "makerName": "ライオン",
                    "brandName": "ペットキッス",
                    "mediumImageUrl": "https://r.r10s.jp/petkiss.jpg",
                }
            ],
            "ロイヤルカナン": [
                {
                    "productCode": "3182550717182",
                    "productName": "ロイヤルカナン デンタルケア 歯垢・歯石が気になる成猫用 400g",
                    "makerName": "ロイヤルカナン",
                    "brandName": "ロイヤルカナン",
                    "mediumImageUrl": "https://r.r10s.jp/rc-dental.jpg",
                }
            ],
        }

        # 候補名にスナック語が無くても楽天側がおやつのケース、およびケア語だけの姉妹品
        cases = [
            (
                "銀のスプーン",
                "三ツ星グルメ おやつ にゃんSpoon 歯の健康ケア",
                "",
                "4520699694718",
            ),
            (
                "ピュリナ",
                "デンタライフ キャット デンタルケア",
                "",
                "0017800174558",
            ),
            (
                "ペットキッス",
                "オーラルケア 歯みがき",
                "",
                "4903351003033",
            ),
            (
                "ロイヤルカナン",
                "デンタルケア",
                "3182550717182",
                "3182550717182",
            ),
        ]

        def fake_search(keyword):
            for key, products in rakuten_catalog.items():
                if key in keyword or any(key in (p["productName"]) for p in products if key in keyword):
                    return products, ""
            for key, products in rakuten_catalog.items():
                brand = products[0].get("brandName") or ""
                maker = products[0].get("makerName") or ""
                if key in keyword or brand in keyword or maker in keyword:
                    return products, ""
            # ブランド名でのヒット
            for products in rakuten_catalog.values():
                pname = products[0]["productName"]
                if any(tok and tok in pname for tok in keyword.split()):
                    # 緩い一致は避け、明示マップへ
                    pass
            if "銀のスプーン" in keyword or "にゃんSpoon" in keyword or "三ツ星" in keyword:
                return rakuten_catalog["銀のスプーン"], ""
            if "デンタライフ" in keyword or "ピュリナ" in keyword:
                return rakuten_catalog["デンタライフ"], ""
            if "ペットキッス" in keyword or "PETKISS" in keyword or "歯みがき" in keyword:
                return rakuten_catalog["ペットキッス"], ""
            if "ロイヤルカナン" in keyword or "デンタルケア" in keyword:
                return rakuten_catalog["ロイヤルカナン"], ""
            return [], ""

        kept = []
        rejected = []
        with patch("auto_discover.search_by_keyword", side_effect=fake_search), \
             patch("auto_discover.time.sleep"):
            for brand, name, hinted, expected_reject_or_keep_jan in cases:
                # 候補名段階でのおやつ除外
                if not auto_discover.product_segment_allowed_for_theme(theme, name):
                    rejected.append(expected_reject_or_keep_jan)
                    continue
                jan = ""
                if hinted:
                    # 初回JAN+検証相当: 楽天商品名で区分・ケアを見る
                    prod = rakuten_catalog["ロイヤルカナン"][0]
                    if auto_discover._rakuten_candidate_passes_theme_guards(
                        theme, name, prod["productName"], prod
                    ):
                        jan = hinted
                if not jan:
                    jan, err = auto_discover.find_smallest_jan_via_rakuten(
                        brand, name, theme=theme
                    )
                    if not jan:
                        rejected.append(expected_reject_or_keep_jan)
                        self.assertNotEqual(err, "")
                        continue
                kept.append(jan)

        self.assertNotIn("4520699694718", kept)
        self.assertNotIn("0017800174558", kept)
        self.assertNotIn("4903351003033", kept)
        self.assertEqual(kept, ["3182550717182"])
        self.assertEqual(
            set(rejected),
            {"4520699694718", "0017800174558", "4903351003033"},
        )

    def test_find_smallest_jan_rejects_sister_product_without_care_terms(self):
        """楽天検索成功後もテーマのケア目的一致が必須（歯ケア無しの姉妹品は落とす）。"""
        sister = {
            "productCode": "4520699694718",
            "productName": "銀のスプーン 三ツ星グルメ にゃんSpoon まぐろ味 10g×20本",
            "makerName": "ユニ・チャーム",
            "brandName": "銀のスプーン",
            "mediumImageUrl": "https://r.r10s.jp/nyanspoon.jpg",
        }
        # 候補名におやつ語を入れず、ケア語辞書ヒットだけでも楽天側にケア語が無ければ除外
        with patch("auto_discover.search_by_keyword", return_value=([sister], "")), \
             patch("auto_discover.time.sleep"), \
             patch("auto_discover.choose_smallest", return_value=(sister, "", [sister["productName"]])):
            jan, err = auto_discover.find_smallest_jan_via_rakuten(
                "銀のスプーン",
                "三ツ星グルメ にゃんSpoon",
                theme=self.THEME,
            )
        self.assertEqual(jan, "")
        self.assertNotEqual(err, "")


if __name__ == "__main__":
    unittest.main()
