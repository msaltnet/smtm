from .assetfeed_data_provider import AssetFeedDataProvider
from .data_provider import DataProvider
from .upbit_data_provider import UpbitDataProvider


class UpbitAssetFeedDataProvider(DataProvider):
    """
    Upbit 캔들과 AssetFeed의 언급 수·감정 지수를 함께 제공하는 복합 DataProvider.

    Upbit primary_candle plus the AssetFeed crowd_mentions item.
    CODE="UAF"로 Factory에 등록되며, 대응하는 Trader가 없으므로
    `virtual: true` 프로파일에서 사용한다.
    """

    NAME = "UPBIT ASSETFEED DP"
    CODE = "UAF"

    def __init__(self, currency="BTC", interval=60, api_key=None):
        self.upbit_dp = UpbitDataProvider(currency, interval)
        self.assetfeed_dp = AssetFeedDataProvider(currency, interval, api_key=api_key)

    def get_info(self):
        """Returns: [primary_candle 한 건, crowd_mentions 0~1건]"""
        candle_info = self.upbit_dp.get_info() or []
        if candle_info:
            candle_info[0]["type"] = "primary_candle"
        return [*candle_info, *self.assetfeed_dp.get_info()]
