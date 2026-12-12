"""Camada 1 — Estimadores parcimoniosos de volatilidade e regime de risco (100% causais)."""

from __future__ import annotations

import numpy as np
import pandas as pd
from numpy.lib.stride_tricks import sliding_window_view

from market_regime.config import VolatilityConfig


def close_to_close_vol(
    adj_close: pd.Series,
    window: int,
    annualization_factor: int = 252,
) -> pd.Series:
    """Volatilidade anualizada Close-to-Close sobre retornos logarítmicos."""
    log_ret = np.log(adj_close / adj_close.shift(1))
    vol = log_ret.rolling(window=window, min_periods=window).std(ddof=1)
    return vol * np.sqrt(annualization_factor)


def garman_klass_vol(
    df: pd.DataFrame,
    window: int,
    annualization_factor: int = 252,
) -> pd.Series:
    """Estimador OHLC Garman-Klass anualizado (mais eficiente que Close-to-Close)."""
    o = df["open"].where(df["open"] > 0)
    h = df["high"].where(df["high"] > 0)
    low = df["low"].where(df["low"] > 0)
    c = df["close"].where(df["close"] > 0)

    log_hl = np.log(h / low)
    log_co = np.log(c / o)
    daily_var = 0.5 * (log_hl**2) - (2.0 * np.log(2.0) - 1.0) * (log_co**2)
    mean_var = daily_var.rolling(window=window, min_periods=window).mean()
    return np.sqrt(mean_var.clip(lower=0.0) * annualization_factor)


def yang_zhang_vol(
    df: pd.DataFrame,
    window: int,
    annualization_factor: int = 252,
) -> pd.Series:
    """Estimador OHLC Yang-Zhang anualizado (robusto a gaps overnight e drift)."""
    if window < 2:
        raise ValueError("Janela do estimador Yang-Zhang deve ser >= 2.")

    o = df["open"].where(df["open"] > 0)
    h = df["high"].where(df["high"] > 0)
    low = df["low"].where(df["low"] > 0)
    c = df["close"].where(df["close"] > 0)
    prev_c = c.shift(1)

    log_oc = np.log(o / prev_c)  # retorno overnight
    log_co = np.log(c / o)  # retorno intradiário open->close
    log_ho = np.log(h / o)
    log_lo = np.log(low / o)

    rs_daily = log_ho * (log_ho - log_co) + log_lo * (log_lo - log_co)

    var_o = log_oc.rolling(window=window, min_periods=window).var(ddof=1)
    var_c = log_co.rolling(window=window, min_periods=window).var(ddof=1)
    var_rs = rs_daily.rolling(window=window, min_periods=window).mean()

    k = 0.34 / (1.34 + (window + 1.0) / (window - 1.0))
    yz_var = var_o + k * var_c + (1.0 - k) * var_rs
    return np.sqrt(yz_var.clip(lower=0.0) * annualization_factor)


def _causal_vol(
    df: pd.DataFrame,
    window: int,
    annualization_factor: int,
) -> pd.Series:
    """Yang-Zhang com fallback causal linha a linha para Garman-Klass e Close-to-Close."""
    yz = yang_zhang_vol(df, window=window, annualization_factor=annualization_factor)
    gk = garman_klass_vol(df, window=window, annualization_factor=annualization_factor)
    cc = close_to_close_vol(
        df["adj_close"], window=window, annualization_factor=annualization_factor
    )
    return yz.combine_first(gk).combine_first(cc)


def rolling_percentile_rank(series: pd.Series, window: int) -> pd.Series:
    """Percentil rolling estritamente causal: fração da janela [t-W+1..t] <= valor[t]."""
    arr = series.to_numpy(dtype="float64")
    n = len(arr)
    out = np.full(n, np.nan, dtype="float64")
    if n < window:
        return pd.Series(out, index=series.index, dtype="float64")

    windows = sliding_window_view(arr, window_shape=window)
    current = windows[:, -1:]
    valid_mask = ~np.isnan(windows)
    valid_counts = valid_mask.sum(axis=1)
    has_current = ~np.isnan(current[:, 0])
    enough_obs = (valid_counts >= max(20, window // 2)) & has_current

    le_counts = np.sum((windows <= current) & valid_mask, axis=1)
    pct = np.full(len(windows), np.nan, dtype="float64")
    pct[enough_obs] = le_counts[enough_obs] / valid_counts[enough_obs]
    out[window - 1 :] = pct
    return pd.Series(out, index=series.index, dtype="float64")


def compute_volatility_features(
    df: pd.DataFrame,
    cfg: VolatilityConfig | None = None,
) -> pd.DataFrame:
    """Calcula todas as features causais da Camada 1 (Volatilidade)."""
    vcfg = cfg if cfg is not None else VolatilityConfig()
    ann = vcfg.annualization_factor

    adj = df["adj_close"].astype("float64")
    log_return = np.log(adj / adj.shift(1))

    vol_cc_20d = close_to_close_vol(adj, window=vcfg.medium_window, annualization_factor=ann)
    vol_10d = _causal_vol(df, window=vcfg.short_window, annualization_factor=ann)
    vol_20d = _causal_vol(df, window=vcfg.medium_window, annualization_factor=ann)
    vol_60d = _causal_vol(df, window=vcfg.long_window, annualization_factor=ann)

    safe_vol_60d = vol_60d.where(vol_60d > 1e-12)
    vol_ratio = vol_10d / safe_vol_60d
    vol_pct = rolling_percentile_rank(vol_20d, window=vcfg.percentile_window)

    vol_state = pd.Series(pd.NA, index=df.index, dtype="object")
    valid_pct = vol_pct.notna()
    vol_state.loc[valid_pct] = "NORMAL"
    vol_state.loc[valid_pct & (vol_pct <= vcfg.compressed_pct_threshold)] = "COMPRESSED"
    vol_state.loc[valid_pct & (vol_pct >= vcfg.stressed_pct_threshold)] = "STRESSED"

    return pd.DataFrame(
        {
            "log_return": log_return,
            "vol_cc_20d": vol_cc_20d,
            "vol_10d": vol_10d,
            "vol_20d": vol_20d,
            "vol_60d": vol_60d,
            "vol_ratio": vol_ratio,
            "vol_pct": vol_pct,
            "vol_state": vol_state,
        },
        index=df.index,
    )
