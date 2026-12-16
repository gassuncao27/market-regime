"""Camada de ingestão, normalização e validação de séries OHLCV."""

from market_regime.data.dadosdemercado import (
    download_dadosdemercado_cdi,
    download_dadosdemercado_quotes,
    load_dadosdemercado_credentials,
    quotes_payload_to_ohlcv,
)
from market_regime.data.fetcher import (
    FetchResult,
    download_yfinance,
    fetch_asset,
    fetch_universe,
    parse_profitchart_csv,
)
from market_regime.data.validator import (
    OHLCV_COLUMNS,
    ValidationReport,
    normalize_ohlcv,
    validate_ohlcv,
)

__all__ = [
    "FetchResult",
    "OHLCV_COLUMNS",
    "ValidationReport",
    "download_dadosdemercado_cdi",
    "download_dadosdemercado_quotes",
    "download_yfinance",
    "fetch_asset",
    "fetch_universe",
    "load_dadosdemercado_credentials",
    "normalize_ohlcv",
    "parse_profitchart_csv",
    "quotes_payload_to_ohlcv",
    "validate_ohlcv",
]
