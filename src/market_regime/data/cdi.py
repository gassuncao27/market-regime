"""Coleta e série de referência da taxa CDI diária (BCB SGS Série 12 + fallback histórico BR)."""

from __future__ import annotations

import json
import urllib.request
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

_BCB_SGS_CDI_URL = (
    "https://api.bcb.gov.br/dados/serie/bcdata.sgs.12/dados"
    "?formato=json&dataInicial={start}&dataFinal={end}"
)

# Taxas anuais efetivas aproximadas do CDI Brasil por ano calendário (fallback quando BCB 503/offline)
_BR_CDI_ANNUAL_REFERENCE: dict[int, float] = {
    2015: 0.1323,
    2016: 0.1400,
    2017: 0.0993,
    2018: 0.0642,
    2019: 0.0596,
    2020: 0.0276,
    2021: 0.0442,
    2022: 0.1239,
    2023: 0.1304,
    2024: 0.1088,
    2025: 0.1415,
    2026: 0.1425,
}


def _fetch_bcb_chunk(start_dt: date, end_dt: date, timeout: float = 12.0) -> list[dict]:
    url = _BCB_SGS_CDI_URL.format(
        start=start_dt.strftime("%d/%m/%Y"),
        end=end_dt.strftime("%d/%m/%Y"),
    )
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/json",
            "User-Agent": "market-regime-radar/0.1",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
        return json.loads(resp.read().decode("utf-8"))


def download_bcb_cdi(
    start_date: str = "2015-01-01",
    end_date: str | None = None,
    timeout: float = 12.0,
) -> pd.Series:
    """Baixa série diária do CDI (% ao dia em decimal) do BCB em janelas de até 9 anos."""
    start_dt = date.fromisoformat(start_date)
    end_dt = date.fromisoformat(end_date) if end_date else date.today()

    rows: list[dict] = []
    cursor = start_dt
    while cursor <= end_dt:
        chunk_end = min(end_dt, cursor + timedelta(days=365 * 9))
        rows.extend(_fetch_bcb_chunk(cursor, chunk_end, timeout=timeout))
        cursor = chunk_end + timedelta(days=1)

    if not rows:
        raise RuntimeError("API do BCB (SGS 12) retornou lista vazia para CDI.")

    df = pd.DataFrame(rows)
    dates = pd.to_datetime(df["data"], format="%d/%m/%Y", errors="coerce")
    rates = pd.to_numeric(df["valor"], errors="coerce") / 100.0
    series = pd.Series(rates.to_numpy(dtype="float64"), index=dates, name="cdi_daily")
    series = series[series.index.notna() & series.notna()].sort_index()
    series = series[~series.index.duplicated(keep="last")]
    series.index.name = "date"
    return series


def fetch_and_cache_cdi(
    raw_dir: Path,
    start_date: str = "2015-01-01",
    force: bool = False,
    base_dir: Path | None = None,
) -> tuple[pd.Series | None, str]:
    """Atualiza `data/raw/CDI_BCB.parquet` via Dados de Mercado (primário) ou BCB SGS."""
    from market_regime.data.dadosdemercado import (
        download_dadosdemercado_cdi,
        load_dadosdemercado_credentials,
    )

    cache_path = raw_dir / "CDI_BCB.parquet"
    if cache_path.exists() and not force:
        try:
            cached = pd.read_parquet(cache_path)["cdi_daily"]
            if not cached.empty and (date.today() - cached.index[-1].date()).days <= 3:
                return cached, "bcb_cache"
        except Exception:  # noqa: BLE001
            pass

    # 1. Primário: Dados de Mercado (/macro/cdi-daily -> espelho oficial BCB SGS 12)
    root = base_dir if base_dir is not None else raw_dir.parent.parent
    if load_dadosdemercado_credentials(root) is not None:
        try:
            series = download_dadosdemercado_cdi(start_date=start_date, base_dir=root)
            if not series.empty:
                raw_dir.mkdir(parents=True, exist_ok=True)
                tmp = cache_path.with_suffix(".parquet.tmp")
                series.to_frame("cdi_daily").to_parquet(tmp, engine="pyarrow")
                tmp.replace(cache_path)
                return series, "dadosdemercado_cdi"
        except Exception:  # noqa: BLE001
            pass

    # 2. Secundário: API direta do BCB SGS 12
    try:
        series = download_bcb_cdi(start_date=start_date)
        raw_dir.mkdir(parents=True, exist_ok=True)
        tmp = cache_path.with_suffix(".parquet.tmp")
        series.to_frame("cdi_daily").to_parquet(tmp, engine="pyarrow")
        tmp.replace(cache_path)
        return series, "bcb_live"
    except Exception:  # noqa: BLE001
        if cache_path.exists():
            try:
                return pd.read_parquet(cache_path)["cdi_daily"], "bcb_cache"
            except Exception:  # noqa: BLE001
                return None, "fallback"
        return None, "fallback"


def load_cached_cdi(raw_dir: Path) -> pd.Series | None:
    """Lê CDI diário oficial já salvo em cache local (sem chamadas de rede)."""
    cache_path = raw_dir / "CDI_BCB.parquet"
    if not cache_path.exists():
        return None
    try:
        s = pd.read_parquet(cache_path)["cdi_daily"].astype("float64")
        return s if not s.empty else None
    except Exception:  # noqa: BLE001
        return None


def build_cdi_daily_series(
    calendar: pd.DatetimeIndex,
    raw_dir: Path | None = None,
    fallback_annual_rate: float = 0.11,
    annualization: int = 252,
) -> tuple[pd.Series, str]:
    """Alinha taxa CDI diária ao calendário de pregões (BCB oficial se cached, senão curva BR)."""
    if len(calendar) == 0:
        return pd.Series(dtype="float64"), "CDI (vazio)"

    cached = load_cached_cdi(raw_dir) if raw_dir is not None else None
    if cached is not None:
        aligned = cached.reindex(calendar)
        coverage = float(aligned.notna().mean())
        if coverage >= 0.80:
            # Preenche feriados pontuais com taxa anterior (ou 0 no início)
            filled = aligned.ffill().fillna(0.0)
            return filled.astype("float64"), "Caixa remunerado a 100% CDI oficial (BCB SGS 12)"

    # Fallback determinístico usando curva anual histórica do CDI Brasil por ano calendário
    annual_rates = np.array(
        [_BR_CDI_ANNUAL_REFERENCE.get(int(dt.year), fallback_annual_rate) for dt in calendar],
        dtype="float64",
    )
    daily_rates = np.power(1.0 + annual_rates, 1.0 / float(annualization)) - 1.0
    series = pd.Series(daily_rates, index=calendar, name="cdi_daily", dtype="float64")
    return series, "Caixa remunerado a 100% CDI (curva histórica anual BR)"
