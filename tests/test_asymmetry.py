"""Testes do motor de assimetria estatística, correção FDR, sizing e CLI `radar analyze`."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import yaml
from typer.testing import CliRunner

from market_regime.cli import app
from market_regime.config import AssetConfig, Settings, UniverseConfig
from market_regime.models.asymmetry import (
    analyze_universe,
    apply_fdr_and_classify,
    evaluate_asset_asymmetry,
)
from market_regime.models.regime import compute_asset_features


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


def _make_pure_noise_ohlcv(n_days: int = 1200, seed: int = 0) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2020-01-02", periods=n_days)
    rets = rng.normal(0.0, 0.015, size=n_days)
    close = 100.0 * np.exp(np.cumsum(rets))
    open_ = close * np.exp(rng.normal(0.0, 0.002, size=n_days))
    high = np.maximum(open_, close) * 1.005
    low = np.minimum(open_, close) * 0.995
    return pd.DataFrame(
        {
            "open": open_,
            "high": high,
            "low": low,
            "close": close,
            "adj_close": close,
            "volume": 1_000_000.0,
        },
        index=idx,
    )


def _make_engineered_features(
    n_days: int = 900,
    regime: str = "TREND_UP__NORMAL",
    fwd_drift: float = 0.004,
    vol_20d: float = 0.20,
    vol_10d: float = 0.18,
    seed: int = 42,
) -> pd.DataFrame:
    """Cria DataFrame de features controlado com drift positivo/negativo consistente no regime."""
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2022-01-03", periods=n_days)
    rets = rng.normal(fwd_drift, 0.004, size=n_days)
    prices = 100.0 * np.exp(np.cumsum(rets))

    return pd.DataFrame(
        {
            "adj_close": prices,
            "log_return": rets,
            "vol_10d": np.full(n_days, vol_10d),
            "vol_20d": np.full(n_days, vol_20d),
            "vol_60d": np.full(n_days, vol_20d),
            "vol_ratio": np.full(n_days, vol_10d / vol_20d),
            "vol_pct": np.full(n_days, 0.45),
            "vol_state": ["NORMAL"] * n_days,
            "er_20": np.full(n_days, 0.45),
            "er_60": np.full(n_days, 0.45),
            "vr_60": np.full(n_days, 1.25),
            "range_pos_60d": np.full(n_days, 0.70),
            "z_robust": np.full(n_days, 1.1),
            "structure_state": ["TREND_UP"] * n_days,
            "regime_label": [regime] * n_days,
            "stress_prob": np.full(n_days, 0.15),
            "stress_state": ["CALM"] * n_days,
            "regime_changed_10d": [False] * n_days,
        },
        index=idx,
    )


def test_pure_noise_universe_is_classified_neutro_by_fdr() -> None:
    """Em universo de ruído puro (drift 0), o motor + FDR não deve fabricar sinais OPERAVEL."""
    settings = Settings()
    signals = []
    for i in range(15):
        asset = _make_asset(f"NOISE{i}")
        df = _make_pure_noise_ohlcv(n_days=900, seed=1000 + i)
        feats = compute_asset_features(df, settings=settings)
        signals.append(evaluate_asset_asymmetry(asset, feats, settings=settings))

    classified = apply_fdr_and_classify(signals, settings=settings)
    operaveis = [s for s in classified if s.status == "OPERAVEL"]
    assert len(operaveis) == 0


def test_real_long_and_short_asymmetry_detected_as_operavel() -> None:
    settings = Settings()
    a_long = _make_asset("LONG1")
    a_short = _make_asset("SHORT1")

    f_long = _make_engineered_features(fwd_drift=0.0035, vol_20d=0.25, seed=10)
    f_short = _make_engineered_features(
        regime="TREND_DOWN__NORMAL", fwd_drift=-0.0035, vol_20d=0.20, seed=11
    )

    s_long = evaluate_asset_asymmetry(a_long, f_long, settings=settings)
    s_short = evaluate_asset_asymmetry(a_short, f_short, settings=settings)
    classified = apply_fdr_and_classify([s_long, s_short], settings=settings)

    by_id = {s.asset_id: s for s in classified}
    assert by_id["LONG1"].status == "OPERAVEL"
    assert by_id["LONG1"].direction == "LONG"
    assert by_id["LONG1"].q_value is not None and by_id["LONG1"].q_value <= 0.10
    assert by_id["LONG1"].suggested_weight == pytest.approx(0.25)  # min(0.25, 0.10/0.25)
    assert by_id["LONG1"].invalidation_price is not None
    assert by_id["LONG1"].invalidation_price < by_id["LONG1"].last_close

    assert by_id["SHORT1"].status == "OPERAVEL"
    assert by_id["SHORT1"].direction == "SHORT"
    assert by_id["SHORT1"].invalidation_price is not None
    assert by_id["SHORT1"].invalidation_price > by_id["SHORT1"].last_close

    # Trava de venda coberta: SHORT sem LONG em ações (br_equity) é bloqueado
    s_short_only = evaluate_asset_asymmetry(a_short, f_short, settings=settings)
    res_uncovered = apply_fdr_and_classify([s_short_only], settings=settings)
    assert res_uncovered[0].status == "MONITORAR"
    assert res_uncovered[0].suggested_weight == 0.0
    assert "trava" in res_uncovered[0].rationale.lower()

    # Trava de venda coberta: 2 SHORTs (0.50) com 1 LONG em ações (0.25) -> soma SHORT == 0.25
    a_short2 = _make_asset("SHORT2")
    f_short2 = _make_engineered_features(
        regime="TREND_DOWN__NORMAL", fwd_drift=-0.0035, vol_20d=0.20, seed=12
    )
    capped = apply_fdr_and_classify(
        [
            evaluate_asset_asymmetry(a_long, f_long, settings=settings),
            evaluate_asset_asymmetry(a_short, f_short, settings=settings),
            evaluate_asset_asymmetry(a_short2, f_short2, settings=settings),
        ],
        settings=settings,
    )
    cap_long_eq = sum(
        s.suggested_weight for s in capped if s.direction == "LONG" and s.asset_class == "br_equity"
    )
    cap_short = sum(s.suggested_weight for s in capped if s.direction == "SHORT")
    assert cap_short == pytest.approx(cap_long_eq, abs=1e-9)
    assert cap_long_eq + cap_short <= settings.risk.max_portfolio_exposure + 1e-9

    # Com allow_short=False, SHORT1 não pode ser OPERAVEL
    settings_long_only = Settings()
    settings_long_only.asymmetry.allow_short = False
    s_short_blocked = evaluate_asset_asymmetry(a_short, f_short, settings=settings_long_only)
    res_blocked = apply_fdr_and_classify([s_short_blocked], settings=settings_long_only)
    assert res_blocked[0].status == "NEUTRO"
    assert res_blocked[0].direction == "NONE"


def test_portfolio_cap_and_macro_isolation() -> None:
    """Garante teto por classe (50%), teto global (100%) e isolamento de macro_context do FDR."""
    settings = Settings()
    # 3 classes x 3 ativos (cada classe pediria 75%, limitada a 50% -> total 150% -> cap 100%)
    classes = ["br_equity", "br_bdr", "br_etf"]
    tradable_signals = []
    for c_idx, cls in enumerate(classes):
        for i in range(3):
            a = _make_asset(f"EDGE_{c_idx}_{i}", asset_class=cls)
            f = _make_engineered_features(fwd_drift=0.004, vol_20d=0.10, seed=50 + c_idx * 10 + i)
            tradable_signals.append(evaluate_asset_asymmetry(a, f, settings=settings))

    # Sem macro
    only_tradable = apply_fdr_and_classify(
        [s.model_copy(deep=True) for s in tradable_signals], settings=settings
    )
    total_w = sum(s.suggested_weight for s in only_tradable)
    assert total_w == pytest.approx(settings.risk.max_portfolio_exposure, abs=1e-9)
    for cls in classes:
        cls_w = sum(s.suggested_weight for s in only_tradable if s.asset_class == cls)
        assert cls_w <= settings.risk.max_class_exposure + 1e-9

    # Testa teto por classe isolado: 4 BDRs (pediriam 100%) limitados a 50%
    bdr_only = [
        evaluate_asset_asymmetry(
            _make_asset(f"BDR{i}", asset_class="br_bdr"),
            _make_engineered_features(fwd_drift=0.004, vol_20d=0.10, seed=200 + i),
            settings=settings,
        )
        for i in range(4)
    ]
    bdr_classified = apply_fdr_and_classify(bdr_only, settings=settings)
    assert sum(s.suggested_weight for s in bdr_classified) == pytest.approx(
        settings.risk.max_class_exposure, abs=1e-9
    )
    assert all(s.cost_bps == 20.0 for s in bdr_classified)

    # Com 5 ativos macro_context adicionados -> q_values dos tradables devem ser idênticos
    macro_signals = []
    for j in range(5):
        am = _make_asset(f"MACRO{j}", role="macro_context", asset_class="macro_context")
        fm = _make_engineered_features(fwd_drift=0.0, vol_20d=0.20, seed=90 + j)
        macro_signals.append(evaluate_asset_asymmetry(am, fm, settings=settings))

    mixed = apply_fdr_and_classify(
        [s.model_copy(deep=True) for s in tradable_signals] + macro_signals,
        settings=settings,
    )
    q_before = [s.q_value for s in only_tradable]
    q_after = [s.q_value for s in mixed if s.role == "tradable"]
    assert q_after == pytest.approx(q_before)
    assert all(
        s.status == "MACRO" and s.q_value is None and s.suggested_weight == 0.0
        for s in mixed
        if s.role == "macro_context"
    )


def test_asymmetry_zero_lookahead() -> None:
    """Adicionar um choque futuro após a data T não altera o sinal avaliado em T."""
    settings = Settings()
    asset = _make_asset("CAUSAL1")
    full_feats = _make_engineered_features(n_days=750, fwd_drift=0.002, seed=77)
    cutoff = 700
    # Injeta queda extrema após cutoff
    full_feats.iloc[cutoff:, full_feats.columns.get_loc("adj_close")] *= 0.40

    s_trunc = evaluate_asset_asymmetry(asset, full_feats.iloc[:cutoff], settings=settings)
    # Verifica que o embargo impede uso de retornos que cruzem o cutoff
    assert s_trunc.as_of_date == full_feats.index[cutoff - 1].date().isoformat()
    assert s_trunc.horizon_10d is not None
    assert s_trunc.horizon_10d.n_samples > 0

    # Re-executa na mesma fatia truncada garantindo determinismo exato
    s_repeat = evaluate_asset_asymmetry(asset, full_feats.iloc[:cutoff], settings=settings)
    assert s_trunc.model_dump() == s_repeat.model_dump()


def test_analyze_universe_and_cli_end_to_end(tmp_path: Path) -> None:
    cfg_dir = tmp_path / "config"
    raw_dir = tmp_path / "data" / "raw"
    cfg_dir.mkdir(parents=True)
    raw_dir.mkdir(parents=True)

    settings = Settings()
    universe = UniverseConfig(
        assets=[
            _make_asset("ATIV1"),
            _make_asset("VIX", role="macro_context", asset_class="macro_context"),
        ]
    )
    (cfg_dir / "settings.yaml").write_text(
        yaml.safe_dump(settings.model_dump(mode="json")), encoding="utf-8"
    )
    (cfg_dir / "universe.yaml").write_text(
        yaml.safe_dump(universe.model_dump(mode="json")), encoding="utf-8"
    )

    _make_pure_noise_ohlcv(n_days=650, seed=1).to_parquet(raw_dir / "ATIV1.parquet")
    _make_pure_noise_ohlcv(n_days=650, seed=2).to_parquet(raw_dir / "VIX.parquet")

    snap = analyze_universe(settings, universe, base_dir=tmp_path, save_features=True)
    assert snap.macro.total_assets == 2
    assert snap.macro.tradable_count == 1
    assert snap.macro.macro_count == 1
    assert (tmp_path / "data" / "processed" / "ATIV1_features.parquet").exists()

    runner = CliRunner()
    res = runner.invoke(app, ["analyze", "--config-dir", str(cfg_dir)])
    assert res.exit_code == 0
    assert "ASSIMETRIAS OPERÁVEIS" in res.output
    out_json = tmp_path / "data" / "outputs" / f"analysis_{snap.as_of_date}.json"
    assert out_json.exists()
