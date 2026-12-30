import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from unittest.mock import MagicMock, patch

import requests

from smtm import (
    AssetFeedDataProvider,
    DataProviderFactory,
    SessionManager,
    UpbitAssetFeedDataProvider,
)

# Seven days that end the day before yesterday.
DATES = [(date.today() - timedelta(days=n)).isoformat() for n in range(8, 1, -1)]
MENTIONS = [120, 135, 150, 90, 80, 140, 160]
INDEX = [40, 42, 0, 47, 51, 55, 58]


def make_response(kind, values, dates=DATES):
    response = MagicMock()
    response.status_code = 200
    response.json.return_value = {
        "success": True,
        "data": {
            "asset": {"class": "crypto", "identifier": "bitcoin", "name": "Bitcoin"},
            "kind": kind,
            "days": 7,
            "series": [{"date": d, "value": v} for d, v in zip(dates, values)],
        },
        "meta": None,
    }
    return response


def fake_get(mentions=MENTIONS, index=INDEX):
    def get(url, params=None, headers=None, timeout=None):
        values = mentions if params["kind"] == "mentions" else index
        return make_response(params["kind"], values)

    return get


@patch.dict("os.environ", {"ASSETFEED_API_KEY": "test-key"})
class AssetFeedDataProviderTests(unittest.TestCase):
    @patch("requests.get", side_effect=fake_get())
    def test_get_info_returns_one_item_with_seven_days(self, mock_get):
        info = AssetFeedDataProvider("BTC").get_info()

        self.assertEqual(len(info), 1)
        item = info[0]
        self.assertEqual(item["type"], "crowd_mentions")
        self.assertEqual(item["source"], "assetfeed.com")
        self.assertEqual(item["market"], "BTC")
        self.assertEqual(item["date_time"], DATES[-1])
        self.assertEqual(item["mentions"], 160)
        self.assertEqual(item["sentiment_index"], 58)
        self.assertEqual(len(item["daily"]), 7)
        self.assertEqual(
            item["daily"][2],
            {"date": DATES[2], "mentions": 150, "sentiment_index": 0},
        )

    @patch.dict("os.environ", {"ASSETFEED_DAYS": "7"})
    @patch("requests.get", side_effect=fake_get())
    def test_get_info_asks_for_seven_days_with_bearer_key(self, mock_get):
        AssetFeedDataProvider("ETH").get_info()

        self.assertEqual(
            [c.kwargs["params"] for c in mock_get.call_args_list],
            [
                {"class": "crypto", "identifier": "ethereum", "kind": kind, "days": 7}
                for kind in ("mentions", "index")
            ],
        )
        for call in mock_get.call_args_list:
            self.assertEqual(
                call.args[0], "https://api.assetfeed.com/api/v2/get_chart_data"
            )
            self.assertEqual(
                call.kwargs["headers"], {"Authorization": "Bearer test-key"}
            )

    @patch("requests.get", side_effect=fake_get(index=[40, 42, 45, None, 51, 55, None]))
    def test_get_info_keeps_null_sentiment_as_none(self, mock_get):
        item = AssetFeedDataProvider("BTC").get_info()[0]

        self.assertIsNone(item["sentiment_index"])
        self.assertIsNone(item["daily"][3]["sentiment_index"])
        self.assertEqual(item["date_time"], DATES[-1])

    @patch("smtm.data.assetfeed_data_provider.time.monotonic")
    @patch("requests.get", side_effect=fake_get())
    def test_get_info_reuses_the_answer_for_a_day(self, mock_get, clock):
        dp = AssetFeedDataProvider("BTC")
        clock.return_value = 1000.0
        first = dp.get_info()
        clock.return_value = 1000.0 + 86399
        self.assertEqual(dp.get_info(), first)
        self.assertEqual(mock_get.call_count, 2)

        clock.return_value = 1000.0 + 86400
        dp.get_info()
        self.assertEqual(mock_get.call_count, 4)

    @patch("requests.get")
    def test_concurrent_calls_refresh_the_cache_once(self, mock_get):
        answer = fake_get()

        def slow_get(*args, **kwargs):
            time.sleep(0.05)
            return answer(*args, **kwargs)

        mock_get.side_effect = slow_get
        dp = AssetFeedDataProvider("BTC")

        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda _: dp.get_info(), range(4)))

        self.assertEqual(mock_get.call_count, 2)
        self.assertTrue(all(r == results[0] for r in results))

    @patch("smtm.data.assetfeed_data_provider.time.monotonic")
    @patch("requests.get")
    def test_get_info_waits_an_hour_after_a_failure(self, mock_get, clock):
        mock_get.side_effect = requests.exceptions.Timeout()
        dp = AssetFeedDataProvider("BTC")
        clock.return_value = 1000.0
        self.assertEqual(dp.get_info(), [])
        clock.return_value = 1000.0 + 3599
        self.assertEqual(dp.get_info(), [])
        self.assertEqual(mock_get.call_count, 1)

        mock_get.side_effect = fake_get()
        clock.return_value = 1000.0 + 3600
        self.assertEqual(len(dp.get_info()), 1)

    @patch("requests.get")
    def test_get_info_returns_empty_list_on_bad_answers(self, mock_get):
        for payload in (None, [], {"success": False}, {"success": True, "data": {}}):
            response = MagicMock(status_code=200)
            response.json.return_value = payload
            mock_get.return_value = response
            self.assertEqual(AssetFeedDataProvider("BTC").get_info(), [])

    @patch("requests.get")
    def test_get_info_skips_unsupported_currency(self, mock_get):
        self.assertEqual(AssetFeedDataProvider("ABC").get_info(), [])
        mock_get.assert_not_called()

    @patch.dict("os.environ", {"ASSETFEED_API_KEY": ""})
    @patch("requests.get")
    def test_get_info_without_key_makes_no_request(self, mock_get):
        self.assertEqual(AssetFeedDataProvider("BTC").get_info(), [])
        mock_get.assert_not_called()


@patch.dict("os.environ", {"ASSETFEED_API_KEY": "test-key"})
class UpbitAssetFeedDataProviderTests(unittest.TestCase):
    def test_factory_creates_provider_by_code(self):
        dp = DataProviderFactory.create("UAF", currency="BTC", interval=60)

        self.assertIsInstance(dp, UpbitAssetFeedDataProvider)

    @patch("requests.get", side_effect=fake_get())
    def test_get_info_puts_candle_before_crowd_data(self, mock_get):
        dp = UpbitAssetFeedDataProvider("BTC")
        dp.upbit_dp = MagicMock()
        dp.upbit_dp.get_info.return_value = [{"market": "BTC", "closing_price": 1.0}]

        info = dp.get_info()

        self.assertEqual(
            [item["type"] for item in info], ["primary_candle", "crowd_mentions"]
        )

    def test_virtual_session_can_be_created_with_code(self):
        result = SessionManager().create_session(
            {
                "name": "crowd",
                "exchange": "UAF",
                "currency": "BTC",
                "budget": 500000,
                "virtual": True,
                "strategy": "BNH",
            }
        )

        self.assertTrue(result["success"], result)


@patch.dict("os.environ", {"ASSETFEED_API_KEY": "test-key"})
class AssetFeedRefusalTests(unittest.TestCase):
    def test_refusals_are_explained(self):
        for status, words in (
            (401, "refused the API key"),
            (403, "ASSETFEED_DAYS"),
            (429, "request limit reached"),
        ):
            response = MagicMock()
            response.status_code = status
            provider = AssetFeedDataProvider("BTC")
            provider.logger = MagicMock()
            with patch("requests.get", return_value=response) as mock_get:
                self.assertEqual(provider.get_info(), [])
                self.assertEqual(provider.get_info(), [])
            mock_get.assert_called_once()
            self.assertIn(words, provider.logger.warning.call_args.args[0])

    @patch("requests.get", side_effect=fake_get())
    def test_days_can_be_raised_with_a_setting(self, mock_get):
        with patch.dict("os.environ", {"ASSETFEED_DAYS": "30"}):
            AssetFeedDataProvider("BTC").get_info()

        self.assertEqual(mock_get.call_args.kwargs["params"]["days"], 30)
