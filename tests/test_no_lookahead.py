"""Teste obrigatório de invariante: ZERO LOOK-AHEAD BIAS em todas as features e regimes.

Executa o pipeline completo em série truncada até T e novamente na série estendida até T + K
(incluindo um choque extremo artificial em T+1) e exige igualdade numérica exata para todo t <= T.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from market_regime.config import Settings
from market_regime.models.asymmetry import compute_causal_fx_corr
from market_regime.models.regime import compute_asset_features

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _make_adversarial_series(
    n_total: int = 700,
    shock_at: int = 550,
    seed: int = 2026,
) -> pd.DataFrame:
    """Série OHLCV sintética com choque extremo (-45% + vol 5x) após `shock_at`."""
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2022-01-03", periods=n_total)
    rets = rng.normal(0.0003, 0.012, size=n_total)
    # Injeta choque dramático imediatamente após a data de corte
    rets[shock_at] = -0.45
    rets[shock_at + 1 : min(n_total, shock_at + 40)] = rng.normal(
        0.0, 0.06, size=min(n_total, shock_at + 40) - (shock_at + 1)
    )

    close = 100.0 * np.exp(np.cumsum(rets))
    open_ = close * np.exp(rng.normal(0.0, 0.003, size=n_total))
    spread = np.abs(rng.normal(0.004, 0.003, size=n_total))
    high = np.maximum(open_, close) * (1.0 + spread)
    low = np.minimum(open_, close) * (1.0 - spread)
    vol = rng.integers(100_000, 3_000_000, size=n_total).astype(float)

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


@pytest.mark.parametrize("cutoff", [320, 410, 550, 610])
def test_zero_lookahead_under_future_crash(cutoff: int) -> None:
    """Qualquer dado em t > cutoff (mesmo um crash extremo) não pode alterar nada em t <= cutoff."""
    settings = Settings()
    full_df = _make_adversarial_series(n_total=cutoff + 45, shock_at=cutoff, seed=100 + cutoff)
    trunc_df = full_df.iloc[:cutoff].copy()

    feats_trunc = compute_asset_features(trunc_df, settings=settings)
    feats_full = compute_asset_features(full_df, settings=settings)

    pd.testing.assert_frame_equal(
        feats_full.iloc[:cutoff],
        feats_trunc,
        check_exact=False,
        rtol=1e-12,
        atol=1e-12,
    )


def test_zero_lookahead_with_missing_ohl_fallback() -> None:
    """Garante invariância causal mesmo no caminho de fallback Close-to-Close (sem OHL)."""
    settings = Settings()
    full_df = _make_adversarial_series(n_total=600, shock_at=550, seed=77)
    full_df[["open", "high", "low"]] = np.nan
    trunc_df = full_df.iloc[:550].copy()

    feats_trunc = compute_asset_features(trunc_df, settings=settings)
    feats_full = compute_asset_features(full_df, settings=settings)

    pd.testing.assert_frame_equal(
        feats_full.iloc[:550],
        feats_trunc,
        check_exact=False,
        rtol=1e-12,
        atol=1e-12,
    )


def test_zero_lookahead_on_cached_real_asset_if_available() -> None:
    """Se existir cache real local (PETR4.parquet), valida invariância causal nos dados reais."""
    sample_path = PROJECT_ROOT / "data" / "raw" / "PETR4.parquet"
    if not sample_path.exists():
        pytest.skip("Cache local PETR4.parquet ausente (ambiente CI offline).")

    settings = Settings()
    full_df = pd.read_parquet(sample_path).tail(700)
    cutoff = len(full_df) - 30
    trunc_df = full_df.iloc[:cutoff].copy()

    feats_trunc = compute_asset_features(trunc_df, settings=settings)
    feats_full = compute_asset_features(full_df, settings=settings)

    pd.testing.assert_frame_equal(
        feats_full.iloc[:cutoff],
        feats_trunc,
        check_exact=False,
        rtol=1e-12,
        atol=1e-12,
    )


def test_fx_corr_60d_zero_lookahead() -> None:
    """Choque extremo em t > T no ativo ou no câmbio não altera fx_corr_60d calculado em T."""
    rng = np.random.default_rng(314)
    idx = pd.bdate_range("2025-01-02", periods=150)
    fx_full = pd.Series(rng.normal(0.0, 0.008, size=150), index=idx)
    asset_full = pd.Series(0.6 * fx_full.to_numpy() + rng.normal(0.0, 0.01, size=150), index=idx)

    cutoff = 110
    corr_trunc = compute_causal_fx_corr(
        asset_full.iloc[:cutoff], fx_full.iloc[:cutoff], window=60
    )

    # Injeta choque gigantesco e anticorrelação perfeita após cutoff na série completa do FX
    fx_shocked = fx_full.copy()
    fx_shocked.iloc[cutoff:] = -5.0 * asset_full.iloc[cutoff:]

    corr_with_future_fx = compute_causal_fx_corr(
        asset_full.iloc[:cutoff], fx_shocked, window=60
    )

    assert corr_trunc is not None
    assert corr_trunc > 0.2
    assert corr_with_future_fx == pytest.approx(corr_trunc, rel=1e-12, abs=1e-12)
