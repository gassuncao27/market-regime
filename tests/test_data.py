"""Testes offline da camada de configuração, ingestão, CSV ProfitChart e validação."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from typer.testing import CliRunner

from market_regime.cli import app
from market_regime.config import (
    AssetConfig,
    Settings,
    UniverseConfig,
    config_hash,
    load_config,
)
from market_regime.data.dadosdemercado import (
    load_dadosdemercado_credentials,
    quotes_payload_to_ohlcv,
)
from market_regime.data.fetcher import (
    _has_unadjusted_split_artifact,
    fetch_asset,
    fetch_universe,
    parse_profitchart_csv,
)
from market_regime.data.validator import OHLCV_COLUMNS, normalize_ohlcv, validate_ohlcv

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _make_synthetic_ohlcv(
    n_days: int = 800,
    end: str = "2026-12-11",
    base_price: float = 100.0,
    seed: int = 42,
) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range(end=end, periods=n_days)
    returns = rng.normal(0.0003, 0.012, size=n_days)
    close = base_price * np.exp(np.cumsum(returns))
    open_ = close * (1 + rng.normal(0.0, 0.003, size=n_days))
    high = np.maximum(open_, close) * (1 + np.abs(rng.normal(0.004, 0.003, size=n_days)))
    low = np.minimum(open_, close) * (1 - np.abs(rng.normal(0.004, 0.003, size=n_days)))
    volume = rng.integers(100_000, 5_000_000, size=n_days).astype(float)
    return pd.DataFrame(
        {
            "open": open_,
            "high": high,
            "low": low,
            "close": close,
            "adj_close": close,
            "volume": volume,
        },
        index=idx,
    )


def _sample_asset(
    asset_id: str = "PETR4",
    ticker_profit: str = "PETR4",
    ticker_data: str = "PETR4.SA",
    is_proxy: bool = False,
) -> AssetConfig:
    return AssetConfig(
        id=asset_id,
        ticker_profit=ticker_profit,
        ticker_data=ticker_data,
        name="Ativo Teste",
        asset_class="br_equity",
        role="tradable",
        currency="BRL",
        is_proxy=is_proxy,
    )


def test_load_real_config_and_hash() -> None:
    settings, universe = load_config(PROJECT_ROOT / "config")
    assert len(universe.tradable_assets()) > 0
    assert len(universe.macro_assets()) > 0
    bdrs = [a for a in universe.assets if a.asset_class == "br_bdr"]
    assert len(bdrs) == 20
    assert all(a.role == "tradable" and not a.is_proxy for a in bdrs)
    assert settings.costs_bps.for_class("br_bdr") == 20.0
    assert settings.costs_bps.for_class("br_future") == 6.0
    assert settings.costs_bps.for_class("unknown") == settings.costs_bps.default
    assert settings.risk.max_class_exposure == pytest.approx(0.50)

    h1 = config_hash(settings, universe)
    h2 = config_hash(settings, universe)
    assert len(h1) == 12
    assert h1 == h2


def test_universe_rejects_duplicate_ids() -> None:
    a1 = _sample_asset("PETR4")
    a2 = _sample_asset("petr4")
    with pytest.raises(ValueError, match="duplicado"):
        UniverseConfig(assets=[a1, a2])


def test_normalize_ohlcv_handles_multiindex_tz_and_duplicates() -> None:
    idx = pd.date_range("2026-01-02", periods=3, freq="B", tz="UTC")
    cols = pd.MultiIndex.from_tuples(
        [
            ("Open", "PETR4.SA"),
            ("High", "PETR4.SA"),
            ("Low", "PETR4.SA"),
            ("Close", "PETR4.SA"),
            ("Volume", "PETR4.SA"),
        ]
    )
    raw = pd.DataFrame(
        [
            [10.0, 11.0, 9.5, 10.5, 1000],
            [10.5, 11.5, 10.0, 11.0, 2000],
            [11.0, 12.0, 10.5, 11.5, 3000],
        ],
        index=idx,
        columns=cols,
    )
    # Adiciona duplicata desordenada
    dup = pd.concat([raw.iloc[[2]], raw])
    norm = normalize_ohlcv(dup)

    assert list(norm.columns) == OHLCV_COLUMNS
    assert len(norm) == 3
    assert norm.index.tz is None
    assert norm.index.is_monotonic_increasing
    assert (norm["adj_close"] == norm["close"]).all()
    assert all(dtype == np.float64 for dtype in norm.dtypes)


def test_validator_ok_and_detects_quality_issues() -> None:
    settings = Settings()
    asset = _sample_asset()
    ref = date(2026, 12, 12)

    clean = _make_synthetic_ohlcv(n_days=800, end="2026-12-11")
    rep_ok = validate_ohlcv(clean, asset, settings, reference_date=ref)
    assert rep_ok.status == "OK"
    assert rep_ok.has_min_history is True
    assert rep_ok.invalid_hl_count == 0

    # Testa detecção de High < Low (ERROR)
    bad_hl = clean.copy()
    bad_hl.iloc[10, bad_hl.columns.get_loc("high")] = bad_hl.iloc[10]["low"] - 1.0
    rep_err = validate_ohlcv(bad_hl, asset, settings, reference_date=ref)
    assert rep_err.status == "ERROR"
    assert rep_err.invalid_hl_count == 1

    # Testa preço estagnado e outlier (WARN)
    warn_df = clean.copy()
    warn_df.iloc[-8:, warn_df.columns.get_loc("adj_close")] = 100.0
    warn_df.iloc[-8:, warn_df.columns.get_loc("close")] = 100.0
    warn_df.iloc[50, warn_df.columns.get_loc("adj_close")] *= 2.0
    rep_warn = validate_ohlcv(warn_df, asset, settings, reference_date=ref)
    assert rep_warn.status == "WARN"
    assert rep_warn.max_stale_streak >= 7
    assert rep_warn.outlier_days >= 1


def test_parse_profitchart_csv_brazilian_format(tmp_path: Path) -> None:
    csv_path = tmp_path / "WINFUT.csv"
    csv_content = (
        "Data;Abertura;Máxima;Mínima;Fechamento;Volume\n"
        "09/12/2026;128.100,00;129.500,50;127.800,00;129.200,25;1,5M\n"
        "10/12/2026;129.200,25;130.000,00;128.900,00;129.850,75;2,3M\n"
        "11/12/2026;129.850,75;131.200,00;129.500,00;131.000,00;1.850,0K\n"
    )
    csv_path.write_bytes(csv_content.encode("cp1252"))

    df = parse_profitchart_csv(csv_path)
    assert list(df.columns) == OHLCV_COLUMNS
    assert len(df) == 3
    assert df.index[0] == pd.Timestamp("2026-12-09")
    assert df.loc[pd.Timestamp("2026-12-09"), "close"] == pytest.approx(129200.25)
    assert df.loc[pd.Timestamp("2026-12-10"), "volume"] == pytest.approx(2_300_000.0)
    assert df.loc[pd.Timestamp("2026-12-11"), "volume"] == pytest.approx(1_850_000.0)


def test_fetch_incremental_cache_and_corporate_action_refetch(tmp_path: Path) -> None:
    settings = Settings()
    asset = _sample_asset()
    full_df = _make_synthetic_ohlcv(n_days=800, end="2026-12-11")
    initial_df = full_df.iloc[:-5]
    calls: list[str] = []

    def fake_dl_initial(ticker: str, start: str, end: str | None, retries: int, backoff: float):
        calls.append(start)
        return initial_df

    # 1. Primeiro fetch -> full_fetch
    r1 = fetch_asset(
        asset,
        settings,
        base_dir=tmp_path,
        downloader=fake_dl_initial,
        reference_date=date(2026, 12, 11),
    )
    assert r1.ok is True
    assert r1.cache_action == "full_fetch"
    assert Path(r1.parquet_path).exists()

    # 2. Fetch incremental com overlap consistente -> incremental
    def fake_dl_inc(ticker: str, start: str, end: str | None, retries: int, backoff: float):
        calls.append(start)
        return full_df.loc[pd.Timestamp(start) :]

    r2 = fetch_asset(
        asset,
        settings,
        base_dir=tmp_path,
        downloader=fake_dl_inc,
        reference_date=date(2026, 12, 11),
    )
    assert r2.ok is True
    assert r2.cache_action == "incremental"
    assert r2.validation is not None
    assert r2.validation.n_rows == len(full_df)

    # 3. Fetch quando já atualizado -> up_to_date (sem chamar downloader)
    prev_calls = len(calls)
    r3 = fetch_asset(
        asset,
        settings,
        base_dir=tmp_path,
        downloader=fake_dl_inc,
        reference_date=date(2026, 12, 11),
    )
    assert r3.cache_action == "up_to_date"
    assert len(calls) == prev_calls

    # 4. Provento retroativo (overlap diverge em 10%) -> força full_fetch automático
    adjusted_full = full_df.copy()
    for col in ("open", "high", "low", "close", "adj_close"):
        adjusted_full[col] = adjusted_full[col] * 0.90

    def fake_dl_dividend(ticker: str, start: str, end: str | None, retries: int, backoff: float):
        calls.append(start)
        return adjusted_full.loc[pd.Timestamp(start) :]

    r4 = fetch_asset(
        asset,
        settings,
        base_dir=tmp_path,
        downloader=fake_dl_dividend,
        reference_date=date(2026, 12, 15),
    )
    assert r4.ok is True
    assert r4.cache_action == "full_fetch"
    stored = pd.read_parquet(r4.parquet_path)
    assert stored["adj_close"].iloc[0] == pytest.approx(adjusted_full["adj_close"].iloc[0])


def test_fetch_prioritizes_manual_profitchart_csv_and_degrades_gracefully(tmp_path: Path) -> None:
    settings = Settings()
    a_csv = _sample_asset(
        asset_id="WINFUT", ticker_profit="WINFUT", ticker_data="^BVSP", is_proxy=True
    )
    a_fail = _sample_asset(asset_id="FAIL1", ticker_profit="FAIL1", ticker_data="FAIL1.SA")
    universe = UniverseConfig(assets=[a_csv, a_fail])

    # Cria CSV manual para WINFUT
    manual_dir = tmp_path / "data" / "manual"
    manual_dir.mkdir(parents=True)
    synth = _make_synthetic_ohlcv(n_days=100, end="2026-12-11")
    lines = ["Data;Abertura;Maxima;Minima;Fechamento;Volume"]
    for dt, row in synth.iterrows():
        lines.append(
            f"{dt.strftime('%d/%m/%Y')};{row['open']:.2f};{row['high']:.2f};"
            f"{row['low']:.2f};{row['close']:.2f};{row['volume']:.0f}".replace(".", ",")
        )
    (manual_dir / "WINFUT.csv").write_text("\n".join(lines), encoding="utf-8")

    def failing_dl(*args, **kwargs):
        raise RuntimeError("Erro simulado de rede")

    results = fetch_universe(
        settings,
        universe,
        base_dir=tmp_path,
        downloader=failing_dl,
        reference_date=date(2026, 12, 12),
    )
    by_id = {r.asset_id: r for r in results}

    assert by_id["WINFUT"].ok is True
    assert by_id["WINFUT"].source == "profitchart_csv"
    assert by_id["WINFUT"].cache_action == "manual_csv"

    # Falha graciosa sem abortar lote
    assert by_id["FAIL1"].ok is False
    assert by_id["FAIL1"].cache_action == "failed"
    assert "Erro simulado" in (by_id["FAIL1"].error or "")


def test_cli_fetch_help() -> None:
    runner = CliRunner()
    root_help = runner.invoke(app, ["--help"])
    assert root_help.exit_code == 0
    assert "fetch" in root_help.output

    res = runner.invoke(app, ["fetch", "--help"])
    assert res.exit_code == 0
    assert "--force" in res.output
    assert "--ticker" in res.output


def test_dadosdemercado_credentials_and_ohlc_adjustment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("ENDPOINT", raising=False)
    monkeypatch.delenv("TOKEN", raising=False)
    assert load_dadosdemercado_credentials(tmp_path) is None

    (tmp_path / ".env").write_text(
        'ENDPOINT="https://api.dadosdemercado.com.br/v1/"\nTOKEN=fake_test_token_123\n',
        encoding="utf-8",
    )
    creds = load_dadosdemercado_credentials(tmp_path)
    assert creds == ("https://api.dadosdemercado.com.br/v1", "fake_test_token_123")

    # Valida conversão max/min -> high/low e ajuste contínuo de OHLC por adj_close / close
    rows = [
        {
            "date": "2020-01-02",
            "open": 30.0,
            "max": 32.0,
            "min": 28.0,
            "close": 30.0,
            "adj_close": 15.0,  # fator 0.5
            "volume": 10_000_000,
        },
        {
            "date": "2020-01-03",
            "open": 31.0,
            "max": 33.0,
            "min": 29.0,
            "close": 32.0,
            "adj_close": 16.0,  # fator 0.5
            "volume": 12_000_000,
        },
    ]
    df = quotes_payload_to_ohlcv(rows)
    assert list(df.columns) == OHLCV_COLUMNS
    assert len(df) == 2
    assert df.iloc[0]["open"] == pytest.approx(15.0)
    assert df.iloc[0]["high"] == pytest.approx(16.0)
    assert df.iloc[0]["low"] == pytest.approx(14.0)
    assert df.iloc[0]["close"] == pytest.approx(15.0)
    assert df.iloc[0]["adj_close"] == pytest.approx(15.0)

    # Valida detector de split não ajustado (>75% em 1 dia)
    clean_df = _make_synthetic_ohlcv(n_days=80, end="2026-12-15")
    assert _has_unadjusted_split_artifact(clean_df) is False
    corrupt_df = clean_df.copy()
    corrupt_df.iloc[40:, corrupt_df.columns.get_loc("adj_close")] *= 0.10
    assert _has_unadjusted_split_artifact(corrupt_df) is True
