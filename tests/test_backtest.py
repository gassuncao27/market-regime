"""Testes unitários do backtest walk-forward (lag D+1, custos, cap de exposição e métricas)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import yaml
from typer.testing import CliRunner

from market_regime.backtest.walkforward import (
    _compute_return_metrics,
    format_backtest_markdown,
    run_sensitivity_analysis,
    simulate_walkforward,
)
from market_regime.cli import app
from market_regime.config import AssetConfig, Settings, UniverseConfig


def _make_asset(
    asset_id: str,
    role: str = "tradable",
    asset_class: str = "br_equity",
) -> AssetConfig:
    return AssetConfig(
        id=asset_id,
        ticker_profit=asset_id,
        ticker_data=f"{asset_id}.SA",
        name=f"Ativo {asset_id}",
        asset_class=asset_class,
        role=role,
        currency="BRL",
        is_proxy=False,
    )


def _make_positive_edge_features(
    n_days: int = 800,
    drift: float = 0.0025,
    vol_20d: float = 0.18,
    seed: int = 42,
) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2022-01-03", periods=n_days)
    rets = rng.normal(drift, 0.004, size=n_days)
    prices = 100.0 * np.exp(np.cumsum(rets))

    return pd.DataFrame(
        {
            "adj_close": prices,
            "log_return": rets,
            "vol_10d": np.full(n_days, vol_20d),
            "vol_20d": np.full(n_days, vol_20d),
            "vol_60d": np.full(n_days, vol_20d),
            "vol_ratio": np.ones(n_days),
            "vol_pct": np.full(n_days, 0.50),
            "vol_state": ["NORMAL"] * n_days,
            "er_20": np.full(n_days, 0.45),
            "er_60": np.full(n_days, 0.45),
            "vr_60": np.full(n_days, 1.20),
            "range_pos_60d": np.full(n_days, 0.70),
            "z_robust": np.full(n_days, 1.0),
            "structure_state": ["TREND_UP"] * n_days,
            "regime_label": ["TREND_UP__NORMAL"] * n_days,
            "stress_prob": np.full(n_days, 0.10),
            "stress_state": ["CALM"] * n_days,
            "regime_changed_10d": [False] * n_days,
        },
        index=idx,
    )


def test_return_metrics_math_coherence() -> None:
    # 252 dias com +0.1% ao dia -> retorno anual exato = 1.001^252 - 1, max_dd = 0
    idx = pd.bdate_range("2025-01-02", periods=252)
    rets = pd.Series(0.001, index=idx)
    tot, cagr, vol, sharpe, sortino, mdd, calmar = _compute_return_metrics(rets, annualization=252)
    expected = (1.001**252) - 1.0
    assert tot == pytest.approx(expected, rel=1e-6)
    assert cagr == pytest.approx(expected, rel=1e-6)
    assert mdd == pytest.approx(0.0, abs=1e-12)
    assert vol == pytest.approx(0.0, abs=1e-12)

    # Série com queda conhecida de -20% seguida de estabilidade
    r2 = pd.Series([0.10, -0.20, 0.0, 0.05], index=pd.bdate_range("2025-01-02", periods=4))
    _, _, _, _, _, mdd2, _ = _compute_return_metrics(r2)
    assert mdd2 == pytest.approx(-0.20, abs=1e-9)


def test_walkforward_cost_drag_and_exposure_cap() -> None:
    """Custos maiores reduzem retorno líquido e exposição nunca excede o limite do portfólio."""
    settings = Settings()
    assets = [_make_asset(f"E{i}") for i in range(6)]
    feats = {
        a.id: _make_positive_edge_features(n_days=720, seed=10 + i)
        for i, a in enumerate(assets)
    }

    rep_low = simulate_walkforward(
        assets=assets,
        features_by_id=feats,
        settings=settings,
        burn_in_days=504,
        cost_override_bps=5.0,
    )
    rep_high = simulate_walkforward(
        assets=assets,
        features_by_id=feats,
        settings=settings,
        burn_in_days=504,
        cost_override_bps=80.0,
    )

    assert rep_low.strategy.n_trades > 0
    assert rep_low.strategy.total_return > rep_high.strategy.total_return
    assert rep_high.strategy.total_cost_drag > rep_low.strategy.total_cost_drag

    # Invariante de exposição máxima (<= 1.00 em todos os pregões)
    max_exp = max(pt["exposure"] for pt in rep_low.equity_curve)
    assert float(max_exp) <= settings.risk.max_portfolio_exposure + 1e-9


def test_walkforward_respects_execution_lag_d_plus_1() -> None:
    """Sinal gerado em D entra apenas no fechamento de D+1 (não captura o salto de D -> D+1)."""
    settings = Settings()
    asset = _make_asset("LAG1")
    feats = _make_positive_edge_features(n_days=620, drift=0.003, seed=99)

    # Injeta um salto gigante exatamente no dia burn_in + 1 (D+1), onde o sinal de D executa
    burn_in = 504
    jump_idx = burn_in + 1
    feats_jump = feats.copy()
    feats_jump.iloc[jump_idx:, feats_jump.columns.get_loc("adj_close")] *= 1.50

    rep_base = simulate_walkforward(
        assets=[asset],
        features_by_id={asset.id: feats},
        settings=settings,
        burn_in_days=burn_in,
        execution_lag_days=1,
        cost_override_bps=0.0,
    )
    rep_jump = simulate_walkforward(
        assets=[asset],
        features_by_id={asset.id: feats_jump},
        settings=settings,
        burn_in_days=burn_in,
        execution_lag_days=1,
        cost_override_bps=0.0,
    )

    # No primeiro dia fora da amostra (D+1), equity deve ser exatamente 1.0 (0% de ganho do salto)
    assert rep_jump.equity_curve[0]["equity"] == pytest.approx(1.0, abs=1e-9)
    # A trajetória relativa depois do salto (multiplicação constante de preços) deve ser idêntica
    assert rep_jump.strategy.total_return == pytest.approx(rep_base.strategy.total_return, rel=1e-4)


def test_sensitivity_and_markdown_and_cli(tmp_path: Path) -> None:
    cfg_dir = tmp_path / "config"
    raw_dir = tmp_path / "data" / "raw"
    proc_dir = tmp_path / "data" / "processed"
    cfg_dir.mkdir(parents=True)
    raw_dir.mkdir(parents=True)
    proc_dir.mkdir(parents=True)

    settings = Settings()
    settings.backtest.burn_in_days = 450
    a1 = _make_asset("BOVA11", asset_class="br_etf")
    a_macro = _make_asset("VIX", role="macro_context", asset_class="macro_context")
    universe = UniverseConfig(assets=[a1, a_macro])

    (cfg_dir / "settings.yaml").write_text(
        yaml.safe_dump(settings.model_dump(mode="json")), encoding="utf-8"
    )
    (cfg_dir / "universe.yaml").write_text(
        yaml.safe_dump(universe.model_dump(mode="json")), encoding="utf-8"
    )

    feats = _make_positive_edge_features(n_days=600, drift=0.0025, seed=7)
    # Grava raw e features pré-processadas (mais recente -> usada pelo backtest)
    raw_ohlcv = pd.DataFrame(
        {
            "open": feats["adj_close"],
            "high": feats["adj_close"] * 1.005,
            "low": feats["adj_close"] * 0.995,
            "close": feats["adj_close"],
            "adj_close": feats["adj_close"],
            "volume": 1_000_000.0,
        },
        index=feats.index,
    )
    raw_ohlcv.to_parquet(raw_dir / "BOVA11.parquet")
    feats.to_parquet(proc_dir / "BOVA11_features.parquet")

    sens = run_sensitivity_analysis([a1], {"BOVA11": feats}, settings)
    assert len(sens) == 6

    runner = CliRunner()
    res = runner.invoke(app, ["backtest", "--config-dir", str(cfg_dir), "--sensitivity"])
    assert res.exit_code == 0
    assert "DESEMPENHO DA ESTRATÉGIA" in res.output
    assert "ANÁLISE DE SENSIBILIDADE" in res.output

    end_dt = feats.index[-1].date().isoformat()
    md_file = tmp_path / "data" / "outputs" / f"backtest_{end_dt}.md"
    json_file = tmp_path / "data" / "outputs" / f"backtest_{end_dt}.json"
    assert md_file.exists()
    assert json_file.exists()
    assert "Diagnóstico Walk-Forward" in format_backtest_markdown(
        simulate_walkforward([a1], {"BOVA11": feats}, settings)
    )


def test_cdi_cash_remuneration_and_aligned_benchmark_curves() -> None:
    """Remuneração em CDI eleva retorno do caixa ocioso e inclui curvas BOVA11, IVVB11 e CDI."""
    a_bova = _make_asset("BOVA11", asset_class="br_etf")
    a_ivvb = _make_asset("IVVB11", asset_class="br_etf")
    f_bova = _make_positive_edge_features(n_days=620, drift=0.002, vol_20d=0.22, seed=31)
    f_ivvb = _make_positive_edge_features(n_days=620, drift=0.0025, vol_20d=0.20, seed=32)

    s_zero = Settings()
    s_zero.backtest.remunerate_cash_cdi = False
    rep_zero = simulate_walkforward(
        [a_bova, a_ivvb], {"BOVA11": f_bova, "IVVB11": f_ivvb}, s_zero, burn_in_days=480
    )

    s_cdi = Settings()
    s_cdi.backtest.remunerate_cash_cdi = True
    rep_cdi = simulate_walkforward(
        [a_bova, a_ivvb], {"BOVA11": f_bova, "IVVB11": f_ivvb}, s_cdi, burn_in_days=480
    )

    assert rep_cdi.strategy.cash_yield_return > 0.0
    assert rep_cdi.strategy.total_return > rep_zero.strategy.total_return
    assert any("CDI" in b.name for b in rep_cdi.benchmarks)

    first_pt = rep_cdi.equity_curve[0]
    last_pt = rep_cdi.equity_curve[-1]
    assert 0.999 <= float(first_pt["equity"]) <= 1.0
    assert first_pt["bova11"] == pytest.approx(1.0)
    assert first_pt["ivvb11"] == pytest.approx(1.0)
    assert first_pt["cdi"] == pytest.approx(1.0)
    assert float(last_pt["cdi"]) > 1.0
    assert last_pt["bova11"] is not None and last_pt["ivvb11"] is not None


def test_long_short_walkforward_enforces_no_leverage_and_equity_short_cap() -> None:
    """Garante execução L+S com W_short <= W_long_equity e exposição bruta <= 1.00."""
    settings = Settings()
    a_long = _make_asset("LONG_EQ", asset_class="br_equity")
    a_short1 = _make_asset("SHORT_1", asset_class="br_equity")
    a_short2 = _make_asset("SHORT_2", asset_class="br_future")

    f_long = _make_positive_edge_features(n_days=620, drift=0.003, vol_20d=0.20, seed=41)
    f_short1 = _make_positive_edge_features(n_days=620, drift=-0.003, vol_20d=0.20, seed=42)
    f_short2 = _make_positive_edge_features(n_days=620, drift=-0.003, vol_20d=0.20, seed=43)

    rep = simulate_walkforward(
        assets=[a_long, a_short1, a_short2],
        features_by_id={"LONG_EQ": f_long, "SHORT_1": f_short1, "SHORT_2": f_short2},
        settings=settings,
        burn_in_days=480,
        mode="long_short",
    )

    assert rep.mode == "long_short"
    assert rep.strategy.n_long_trades > 0
    assert rep.strategy.n_short_trades > 0
    assert rep.strategy.avg_short_exposure <= rep.strategy.avg_long_exposure + 1e-9
    assert max(float(pt["exposure"]) for pt in rep.equity_curve) <= 1.0 + 1e-9


def test_hedge_bova11_portable_alpha_and_long_only_modes() -> None:
    """Valida modo `long_only` (zero shorts) e `hedge_bova11` (Portable Alpha 100% hedgeado)."""
    settings = Settings()
    a_eq = _make_asset("EQTL3", asset_class="br_equity")
    a_bova = _make_asset("BOVA11", asset_class="br_etf")
    f_eq = _make_positive_edge_features(n_days=620, drift=0.003, vol_20d=0.20, seed=61)
    f_bova = _make_positive_edge_features(n_days=620, drift=0.001, vol_20d=0.20, seed=62)

    rep_lo = simulate_walkforward(
        assets=[a_eq, a_bova],
        features_by_id={"EQTL3": f_eq, "BOVA11": f_bova},
        settings=settings,
        burn_in_days=480,
        mode="long_only",
    )
    assert rep_lo.mode == "long_only"
    assert rep_lo.strategy.n_short_trades == 0
    assert rep_lo.strategy.avg_short_exposure == pytest.approx(0.0)

    rep_hedge = simulate_walkforward(
        assets=[a_eq, a_bova],
        features_by_id={"EQTL3": f_eq, "BOVA11": f_bova},
        settings=settings,
        burn_in_days=480,
        mode="hedge_bova11",
    )
    assert rep_hedge.mode == "hedge_bova11"
    assert rep_hedge.strategy.n_long_trades > 0
    assert rep_hedge.strategy.n_short_trades > 0
    # Hedge de 100%: exposição média vendida (BOVA11) iguala exposição média comprada
    assert rep_hedge.strategy.avg_short_exposure == pytest.approx(
        rep_hedge.strategy.avg_long_exposure, rel=1e-4
    )
    assert rep_hedge.strategy.cash_yield_return > rep_lo.strategy.cash_yield_return


def test_hedge_mode_hedges_bdrs_with_ivvb11_and_br_with_bova11() -> None:
    """No modo hedge 100%, BDRs (`br_bdr`) são hedgeados em IVVB11 e ativos BR em BOVA11."""
    settings = Settings()
    a_eq = _make_asset("EQTL3", asset_class="br_equity")
    a_bdr = _make_asset("NVDC34", asset_class="br_bdr")
    a_bova = _make_asset("BOVA11", asset_class="br_etf")
    a_ivvb = _make_asset("IVVB11", asset_class="br_etf")

    f_eq = _make_positive_edge_features(n_days=620, drift=0.003, vol_20d=0.20, seed=71)
    f_bdr = _make_positive_edge_features(n_days=620, drift=0.0035, vol_20d=0.22, seed=72)
    f_bova = _make_positive_edge_features(n_days=620, drift=0.001, vol_20d=0.20, seed=73)
    f_ivvb = _make_positive_edge_features(n_days=620, drift=0.001, vol_20d=0.20, seed=74)

    # 1. Carteira combinada (BR + BDR): deve abrir short tanto em BOVA11 quanto em IVVB11
    rep_mix = simulate_walkforward(
        assets=[a_eq, a_bdr, a_bova, a_ivvb],
        features_by_id={"EQTL3": f_eq, "NVDC34": f_bdr, "BOVA11": f_bova, "IVVB11": f_ivvb},
        settings=settings,
        burn_in_days=480,
        mode="hedge_bova11",
    )
    short_ids_mix = {t.asset_id for t in rep_mix.recent_trades if t.direction == "SHORT"}
    assert "IVVB11" in short_ids_mix
    assert "BOVA11" in short_ids_mix
    assert rep_mix.strategy.avg_short_exposure == pytest.approx(
        rep_mix.strategy.avg_long_exposure, rel=1e-4
    )

    # 2. Carteira somente BDR: hedge 100% exclusivo em IVVB11 (zero short em BOVA11)
    rep_bdr_only = simulate_walkforward(
        assets=[a_bdr, a_bova, a_ivvb],
        features_by_id={"NVDC34": f_bdr, "BOVA11": f_bova, "IVVB11": f_ivvb},
        settings=settings,
        burn_in_days=480,
        mode="hedge_bova11",
    )
    short_ids_bdr = {t.asset_id for t in rep_bdr_only.recent_trades if t.direction == "SHORT"}
    assert short_ids_bdr == {"IVVB11"}
    assert rep_bdr_only.strategy.avg_short_exposure == pytest.approx(
        rep_bdr_only.strategy.avg_long_exposure, rel=1e-4
    )


def test_walkforward_enforces_max_class_exposure_with_bdrs() -> None:
    """4 BDRs com sinal forte não podem ultrapassar max_class_exposure (50%) no walk-forward."""
    settings = Settings()
    bdrs = [_make_asset(f"BDR{i}", asset_class="br_bdr") for i in range(4)]
    feats = {
        a.id: _make_positive_edge_features(n_days=620, drift=0.0035, vol_20d=0.12, seed=80 + i)
        for i, a in enumerate(bdrs)
    }

    rep = simulate_walkforward(
        assets=bdrs,
        features_by_id=feats,
        settings=settings,
        burn_in_days=480,
        mode="long_only",
    )
    max_exp = max(float(pt["exposure"]) for pt in rep.equity_curve)
    assert rep.strategy.n_long_trades > 0
    assert max_exp <= settings.risk.max_class_exposure + 1e-6
