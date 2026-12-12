"""Testes unitários dos modelos parcimoniosos de volatilidade, estrutura e regime."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from market_regime.config import Settings
from market_regime.models.regime import (
    compute_asset_features,
    fit_predict_stress_regime,
    format_regime_pt,
)
from market_regime.models.structure import (
    compute_structure_features,
    donchian_range_position,
    kaufman_efficiency_ratio,
    robust_zscore,
    rolling_variance_ratio,
)
from market_regime.models.volatility import (
    close_to_close_vol,
    compute_volatility_features,
    garman_klass_vol,
    yang_zhang_vol,
)


def _make_regime_ohlcv(
    segments: list[tuple[int, float, float]],
    base_price: float = 100.0,
    seed: int = 123,
) -> pd.DataFrame:
    """Gera série OHLCV sintética por segmentos (n_days, drift_diario, vol_anual)."""
    rng = np.random.default_rng(seed)
    rets_list = []
    for n_days, drift, ann_vol in segments:
        daily_vol = ann_vol / np.sqrt(252.0)
        rets_list.append(rng.normal(drift, daily_vol, size=n_days))
    rets = np.concatenate(rets_list)
    total = len(rets)
    idx = pd.bdate_range("2022-01-03", periods=total)

    close = base_price * np.exp(np.cumsum(rets))
    open_ = close * np.exp(rng.normal(0.0, 0.002, size=total))
    spread = np.abs(rng.normal(0.0, 0.004, size=total)) + 0.001
    high = np.maximum(open_, close) * (1.0 + spread)
    low = np.minimum(open_, close) * (1.0 - spread)
    vol = rng.integers(500_000, 2_000_000, size=total).astype(float)

    return pd.DataFrame(
        {
            "open": open_,
            "high": high,
            "low": low,
            "close": close,
            "adj_close": close,
            "volume": vol,
        },
        index=idx,
    )


def test_volatility_estimators_accuracy_and_fallback() -> None:
    df = _make_regime_ohlcv([(600, 0.0002, 0.22)], seed=7)
    cc = close_to_close_vol(df["adj_close"], window=20)
    gk = garman_klass_vol(df, window=20)
    yz = yang_zhang_vol(df, window=20)

    # Estimadores devem convergir em torno da volatilidade verdadeira (~22% a.a.)
    assert 0.14 < cc.dropna().median() < 0.30
    assert 0.14 < yz.dropna().median() < 0.30
    assert gk.dropna().min() >= 0.0

    # Fallback causal quando open/high/low estão ausentes (caso típico de FX/índices)
    no_ohl = df.copy()
    no_ohl[["open", "high", "low"]] = np.nan
    vdf = compute_volatility_features(no_ohl)
    assert vdf["vol_20d"].dropna().equals(vdf["vol_cc_20d"].dropna())


def test_volatility_detects_compression_and_stress() -> None:
    # 300 dias normais (20%), 40 dias estresse (65%), 60 dias compressão (5%)
    df = _make_regime_ohlcv(
        [(300, 0.0, 0.20), (40, -0.002, 0.65), (60, 0.0005, 0.05)],
        seed=99,
    )
    vdf = compute_volatility_features(df)

    # Durante o choque de volatilidade -> STRESSED e vol_ratio > 1
    stress_slice = vdf.iloc[315:339]
    assert (stress_slice["vol_state"] == "STRESSED").mean() > 0.70
    assert stress_slice["vol_pct"].median() >= 0.85

    # Ao final da fase de baixa volatilidade -> COMPRESSED
    calm_slice = vdf.iloc[375:399]
    assert (calm_slice["vol_state"] == "COMPRESSED").mean() > 0.70
    assert calm_slice["vol_pct"].median() <= 0.15


def test_kaufman_er_and_variance_ratio() -> None:
    idx = pd.bdate_range("2024-01-02", periods=150)

    # Tendência puramente monotônica -> ER == 1.0 e VR > 1
    trend_prices = pd.Series(100.0 * np.exp(np.linspace(0, 0.8, 150)), index=idx)
    er_trend = kaufman_efficiency_ratio(trend_prices, window=20)
    assert er_trend.dropna().iloc[-1] == pytest.approx(1.0, abs=1e-9)

    # Série oscilando fortemente (reversão à média) -> ER próximo de 0 e VR < 1
    osc = np.array([100.0 * (1.03 if i % 2 == 0 else 0.97) for i in range(150)])
    osc_prices = pd.Series(osc, index=idx)
    er_osc = kaufman_efficiency_ratio(osc_prices, window=20)
    assert er_osc.dropna().median() < 0.10

    log_ret_osc = np.log(osc_prices / osc_prices.shift(1))
    vr_osc, _ = rolling_variance_ratio(log_ret_osc, window=60, horizon=5)
    assert vr_osc.dropna().median() < 0.50

    # Processo persistente AR(1) positivo -> VR > 1
    rng = np.random.default_rng(11)
    r = np.zeros(200)
    for t in range(1, 200):
        r[t] = 0.55 * r[t - 1] + rng.normal(0.0, 0.01)
    vr_pers, _ = rolling_variance_ratio(
        pd.Series(r, index=pd.bdate_range("2024-01-02", periods=200)),
        window=60,
        horizon=5,
    )
    assert vr_pers.dropna().median() > 1.30


def test_donchian_and_robust_zscore_and_flat_series() -> None:
    idx = pd.bdate_range("2024-01-02", periods=100)
    flat_df = pd.DataFrame(
        {
            "open": 50.0,
            "high": 50.0,
            "low": 50.0,
            "close": 50.0,
            "adj_close": 50.0,
            "volume": 0.0,
        },
        index=idx,
    )
    pos = donchian_range_position(flat_df, window=60)
    med, z = robust_zscore(flat_df["adj_close"], window=60)
    assert (pos.dropna() == 0.5).all()
    assert (med.dropna() == 50.0).all()
    assert (z.dropna() == 0.0).all()

    # Não deve gerar inf nem exceção no pipeline completo em série plana
    feats = compute_asset_features(flat_df)
    numeric = feats.select_dtypes(include=[np.number])
    assert not np.isinf(numeric.to_numpy()).any()


def test_structure_classifies_trend_up_and_range() -> None:
    # Tendência de alta forte seguida de lateralidade
    df_up = _make_regime_ohlcv([(150, 0.008, 0.10)], seed=21)
    s_up = compute_structure_features(df_up)
    assert (s_up["structure_state"].dropna().tail(30) == "TREND_UP").mean() > 0.80

    df_range = _make_regime_ohlcv([(150, 0.0, 0.18)], seed=22)
    s_range = compute_structure_features(df_range)
    assert (s_range["structure_state"].dropna() == "RANGE").mean() > 0.50


def test_two_state_stress_model_separates_calm_and_crisis() -> None:
    # 450 dias calmos (11% vol), 80 dias crise (55% vol), 120 dias retorno à calma (11% vol)
    df = _make_regime_ohlcv(
        [(450, 0.0004, 0.11), (80, -0.004, 0.55), (120, 0.0003, 0.11)],
        seed=55,
    )
    settings = Settings()
    feats = compute_asset_features(df, settings=settings)

    prob = feats["stress_prob"].dropna()
    assert prob.min() >= 0.0
    assert prob.max() <= 1.0

    calm_pre = feats["stress_prob"].iloc[300:445].mean()
    crisis = feats["stress_prob"].iloc[465:525].mean()
    calm_post = feats["stress_prob"].iloc[560:645].mean()

    assert crisis > 0.70
    assert calm_pre < 0.35
    assert calm_post < 0.35

    # Transição de regime deve acionar logo após a virada para crise
    assert bool(feats["regime_changed_10d"].iloc[455:470].any())


def test_fit_predict_stress_short_series_returns_all_nan() -> None:
    idx = pd.bdate_range("2025-01-02", periods=80)
    s_ret = pd.Series(0.001, index=idx)
    s_vol = pd.Series(0.15, index=idx)
    probs = fit_predict_stress_regime(s_ret, s_vol, min_expanding_obs=252)
    assert probs.isna().all()


def test_format_regime_pt() -> None:
    assert format_regime_pt("TREND_UP__COMPRESSED") == "Tendência Alta + Vol Comprimida"
    assert format_regime_pt("RANGE__STRESSED") == "Lateral/Range + Vol Estressada"
    assert format_regime_pt(None) == "Indefinido"
