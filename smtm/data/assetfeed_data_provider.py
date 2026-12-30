import os
import threading
import time

import requests

from ..http_session import request_with_retry
from ..log_manager import LogManager
from .data_provider import DataProvider


class AssetFeedDataProvider(DataProvider):
    """
    AssetFeed의 일별 언급 수와 감정 지수(0~100)를
    type='crowd_mentions' 딕셔너리 한 건으로 제공하는 DataProvider.

    Daily mention counts and the Sentiment Index (0 = very bearish,
    100 = very bullish) for the traded coin, from AssetFeed
    (https://assetfeed.com/market-data/api?utm_source=github&utm_medium=pr&utm_campaign=integrations&utm_content=smtm).

    - `ASSETFEED_API_KEY` 환경변수 또는 `api_key` 인자가 필요. 없으면 빈 리스트.
    - 기본은 최근 7일. `ASSETFEED_DAYS` 환경변수로 바꿀 수 있다.
    - 날짜는 UTC 기준이며 최신 날짜가 오늘보다 늦을 수 있다.
    - null 값은 게시물이 너무 적어 판단할 수 없다는 뜻이며 0이 아니므로 None 유지.
    - 일별 데이터이므로 응답을 하루 동안 재사용하고, 실패하면 한 시간 뒤 다시 시도한다.
    - primary_candle을 생성하지 않으며, 실패해도 매매 루프를 막지 않는다.
    """

    NAME = "ASSETFEED DP"
    CODE = "AFD"

    URL = "https://api.assetfeed.com/api/v2/get_chart_data"
    IDENTIFIERS = {
        "BTC": "bitcoin",
        "ETH": "ethereum",
        "DOGE": "dogecoin",
        "XRP": "xrp",
    }
    DAYS = 7
    TIMEOUT = 5
    CACHE_SECONDS = 24 * 60 * 60
    RETRY_SECONDS = 60 * 60
    PROBLEMS = {
        401: "AssetFeed refused the API key (HTTP 401), check ASSETFEED_API_KEY",
        403: "AssetFeed refused the request (HTTP 403), check ASSETFEED_API_KEY "
        "or remove ASSETFEED_DAYS",
        429: "AssetFeed request limit reached (HTTP 429), trying again in an hour",
    }

    def __init__(self, currency="BTC", interval=60, api_key=None):
        self.logger = LogManager.get_logger("AssetFeedDataProvider")
        self.market = currency
        self.interval = interval
        self._api_key = api_key or os.environ.get("ASSETFEED_API_KEY")
        self._items = []
        self._expires_at = None
        self._lock = threading.Lock()
        try:
            self.days = max(1, int(os.environ.get("ASSETFEED_DAYS") or self.DAYS))
        except ValueError:
            self.days = self.DAYS
        if not self._api_key:
            self.logger.warning("ASSETFEED_API_KEY is not set")

    def get_info(self):
        """최근 7일의 언급 수와 감정 지수를 반환.

        Returns 예시:
        [
            {
                "type": "crowd_mentions",
                "source": "assetfeed.com",
                "market": "BTC",
                "date_time": "2026-04-20",   # 도착한 최신 날짜 (UTC)
                "mentions": 1200,
                "sentiment_index": 57,       # 0~100 또는 None
                "daily": [{"date": ..., "mentions": ..., "sentiment_index": ...}]
            }
        ]
        """
        identifier = self.IDENTIFIERS.get(self.market)
        if identifier is None or not self._api_key:
            return []

        # 동시에 호출돼도 한 번만 갱신하도록 잠금 안에서 만료를 확인한다
        with self._lock:
            now = time.monotonic()
            if self._expires_at is None or now >= self._expires_at:
                self._items = self._load(identifier)
                lifetime = self.CACHE_SECONDS if self._items else self.RETRY_SECONDS
                self._expires_at = now + lifetime
            return [dict(item) for item in self._items]

    def _load(self, identifier):
        mentions = self._fetch_series(identifier, "mentions")
        if mentions is None:
            return []
        sentiment = self._fetch_series(identifier, "index")
        if sentiment is None:
            return []

        dates = sorted(set(mentions) | set(sentiment))
        if not dates:
            return []
        daily = [
            {
                "date": date,
                "mentions": mentions.get(date),
                "sentiment_index": sentiment.get(date),
            }
            for date in dates
        ]
        return [
            {
                "type": "crowd_mentions",
                "source": "assetfeed.com",
                "market": self.market,
                "date_time": daily[-1]["date"],
                "mentions": daily[-1]["mentions"],
                "sentiment_index": daily[-1]["sentiment_index"],
                "daily": daily,
            }
        ]

    def _fetch_series(self, identifier, kind):
        """{date: value} 딕셔너리를 반환. 실패 시 None"""
        try:
            response = request_with_retry(
                requests.get,
                self.URL,
                params={
                    "class": "crypto",
                    "identifier": identifier,
                    "kind": kind,
                    "days": self.days,
                },
                headers={"Authorization": f"Bearer {self._api_key}"},
                timeout=self.TIMEOUT,
            )
            if response.status_code in self.PROBLEMS:
                self.logger.warning(self.PROBLEMS[response.status_code])
                return None
            response.raise_for_status()
            series = response.json()["data"]["series"]
            return {point["date"]: point["value"] for point in series}
        except (
            requests.exceptions.RequestException,
            ValueError,
            KeyError,
            TypeError,
        ) as err:
            self.logger.warning(f"Failed to fetch AssetFeed {kind}: {err}")
            return None
