"""Camada 2 — Estrutura de Range vs. Tendência (Kaufman ER, Variance Ratio, Donchian, Z-Score)."""

from __future__ import annotations

import numpy as np
import pandas as pd
from numpy.lib.stride_tricks import sliding_window_view

from market_regime.config import StructureConfig


def kaufman_efficiency_ratio(prices: pd.Series, window: int) -> pd.Series:
    """Kaufman Efficiency Ratio (ER) em [0, 1]: deslocamento líquido / caminho total."""
    net_move = (prices - prices.shift(window)).abs()
    path_len = prices.diff().abs().rolling(window=window, min_periods=window).sum()

    er = pd.Series(np.nan, index=prices.index, dtype="float64")
    valid = net_move.notna() & path_len.notna()
    positive_path = valid & (path_len > 1e-12)
    zero_path = valid & (path_len <= 1e-12)

    er.loc[positive_path] = (net_move.loc[positive_path] / path_len.loc[positive_path]).clip(
        0.0, 1.0
    )
    er.loc[zero_path] = 0.0
    return er


def rolling_variance_ratio(
    log_returns: pd.Series,
    window: int = 60,
    horizon: int = 5,
) -> tuple[pd.Series, pd.Series]:
    """Teste Lo-MacKinlay Variance Ratio rolling (estritamente causal).

    Retorna (vr, vr_z):
      - vr > 1 indica persistência/tendência
      - vr < 1 indica reversão à média/range
    """
    if horizon < 2 or window <= horizon + 2:
        raise ValueError("Parâmetros inválidos para Variance Ratio (window > horizon + 2).")

    r = log_returns.to_numpy(dtype="float64")
    n = len(r)
    vr_out = np.full(n, np.nan, dtype="float64")
    z_out = np.full(n, np.nan, dtype="float64")

    if n < window:
        return (
            pd.Series(vr_out, index=log_returns.index, dtype="float64"),
            pd.Series(z_out, index=log_returns.index, dtype="float64"),
        )

    # Janelas deslizantes de retornos simples de tamanho `window`
    win = sliding_window_view(r, window_shape=window)  # shape (n - window + 1, window)
    valid_rows = ~np.isnan(win).any(axis=1)

    q = horizon
    m = q * (window - q + 1) * (1.0 - q / window)
    asymp_var = 2.0 * (2.0 * q - 1.0) * (q - 1.0) / (3.0 * q * window)
    asymp_std = np.sqrt(asymp_var)

    # Somas móveis de tamanho q dentro de cada janela usando soma cumulativa
    cs = np.concatenate(
        [np.zeros((win.shape[0], 1), dtype="float64"), np.cumsum(win, axis=1)],
        axis=1,
    )
    q_returns = cs[:, q:] - cs[:, :-q]  # shape (rows, window - q + 1)

    mu = win.mean(axis=1, keepdims=True)
    var_1 = np.sum((win - mu) ** 2, axis=1) / (window - 1.0)
    var_q = np.sum((q_returns - q * mu) ** 2, axis=1) / m

    good = valid_rows & (var_1 > 1e-14)
    vr_vals = np.full(win.shape[0], np.nan, dtype="float64")
    z_vals = np.full(win.shape[0], np.nan, dtype="float64")
    vr_vals[good] = var_q[good] / var_1[good]
    z_vals[good] = (vr_vals[good] - 1.0) / asymp_std

    vr_out[window - 1 :] = vr_vals
    z_out[window - 1 :] = z_vals

    return (
        pd.Series(vr_out, index=log_returns.index, dtype="float64"),
        pd.Series(z_out, index=log_returns.index, dtype="float64"),
    )


def donchian_range_position(df: pd.DataFrame, window: int = 60) -> pd.Series:
    """Posição normalizada do fechamento no canal Donchian de `window` pregões ([0, 1])."""
    close = df["adj_close"].astype("float64")
    high_src = df["high"].combine_first(close)
    low_src = df["low"].combine_first(close)

    roll_high = high_src.rolling(window=window, min_periods=window).max()
    roll_low = low_src.rolling(window=window, min_periods=window).min()
    span = roll_high - roll_low

    pos = pd.Series(np.nan, index=df.index, dtype="float64")
    valid = roll_high.notna() & roll_low.notna() & close.notna()
    has_span = valid & (span > 1e-12)
    flat_span = valid & (span <= 1e-12)

    pos.loc[has_span] = ((close.loc[has_span] - roll_low.loc[has_span]) / span.loc[has_span]).clip(
        0.0, 1.0
    )
    pos.loc[flat_span] = 0.5
    return pos


def robust_zscore(prices: pd.Series, window: int = 60) -> tuple[pd.Series, pd.Series]:
    """Z-score robusto rolling: (P - mediana_rolling) / (1.4826 * MAD), 100% causal."""
    arr = prices.to_numpy(dtype="float64")
    n = len(arr)
    med_out = np.full(n, np.nan, dtype="float64")
    z_out = np.full(n, np.nan, dtype="float64")

    if n < window:
        return (
            pd.Series(med_out, index=prices.index, dtype="float64"),
            pd.Series(z_out, index=prices.index, dtype="float64"),
        )

    win = sliding_window_view(arr, window_shape=window)
    valid = ~np.isnan(win).any(axis=1)
    med = np.full(win.shape[0], np.nan, dtype="float64")
    z = np.full(win.shape[0], np.nan, dtype="float64")

    if np.any(valid):
        w_valid = win[valid]
        m = np.median(w_valid, axis=1)
        mad = np.median(np.abs(w_valid - m[:, None]), axis=1)
        scale = 1.4826 * mad
        # Fallback para desvio padrão da janela se MAD == 0 mas série não é constante
        std_fallback = np.std(w_valid, axis=1, ddof=1)
        scale = np.where(scale > 1e-12, scale, std_fallback)

        current = w_valid[:, -1]
        safe_scale = np.where(scale > 1e-12, scale, 1.0)
        z_valid = np.where(scale > 1e-12, (current - m) / safe_scale, 0.0)
        med[valid] = m
        z[valid] = z_valid

    med_out[window - 1 :] = med
    z_out[window - 1 :] = z
    return (
        pd.Series(med_out, index=prices.index, dtype="float64"),
        pd.Series(z_out, index=prices.index, dtype="float64"),
    )


def compute_structure_features(
    df: pd.DataFrame,
    cfg: StructureConfig | None = None,
) -> pd.DataFrame:
    """Calcula todas as features causais da Camada 2 (Estrutura de Range vs. Tendência)."""
    scfg = cfg if cfg is not None else StructureConfig()
    adj = df["adj_close"].astype("float64")
    log_ret = np.log(adj / adj.shift(1))

    er_20 = kaufman_efficiency_ratio(adj, window=scfg.er_short_window)
    er_60 = kaufman_efficiency_ratio(adj, window=scfg.er_long_window)
    vr_60, vr_z_60 = rolling_variance_ratio(
        log_ret,
        window=scfg.vr_window,
        horizon=scfg.vr_horizon,
    )
    range_pos_60d = donchian_range_position(df, window=scfg.donchian_window)
    rolling_median_60d, z_robust = robust_zscore(adj, window=scfg.zscore_window)

    # Classificação estrutural determinística e transparente
    structure_state = pd.Series(pd.NA, index=df.index, dtype="object")
    valid = er_60.notna() & rolling_median_60d.notna()
    trending = valid & (er_60 >= scfg.trend_er_threshold)
    structure_state.loc[valid] = "RANGE"
    structure_state.loc[trending & (adj >= rolling_median_60d)] = "TREND_UP"
    structure_state.loc[trending & (adj < rolling_median_60d)] = "TREND_DOWN"

    return pd.DataFrame(
        {
            "er_20": er_20,
            "er_60": er_60,
            "vr_60": vr_60,
            "vr_z_60": vr_z_60,
            "range_pos_60d": range_pos_60d,
            "rolling_median_60d": rolling_median_60d,
            "z_robust": z_robust,
            "structure_state": structure_state,
        },
        index=df.index,
    )
