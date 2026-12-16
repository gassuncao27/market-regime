"""Normalização e validação de qualidade de séries OHLCV."""

from __future__ import annotations

from datetime import date
from typing import Literal

import numpy as np
import pandas as pd
from pydantic import BaseModel, Field

from market_regime.config import AssetConfig, Settings

OHLCV_COLUMNS: list[str] = ["open", "high", "low", "close", "adj_close", "volume"]


class ValidationReport(BaseModel):
    asset_id: str
    ticker_profit: str
    source: str
    status: Literal["OK", "WARN", "ERROR"]
    n_rows: int = 0
    has_min_history: bool = False
    start_date: str | None = None
    end_date: str | None = None
    nan_ratio: float = 0.0
    max_calendar_gap_days: int = 0
    max_stale_streak: int = 0
    invalid_hl_count: int = 0
    non_positive_close_count: int = 0
    outlier_days: int = 0
    age_days: int | None = None
    issues: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


def normalize_ohlcv(df: pd.DataFrame) -> pd.DataFrame:
    """Padroniza qualquer DataFrame OHLCV para o schema canônico do Radar.

    Garante:
    - DatetimeIndex ordenado, tz-naive (normalizado para meia-noite), sem duplicatas.
    - Colunas exatas: open, high, low, close, adj_close, volume (float64).
    - Remoção de linhas sem preço de fechamento.
    """
    if df is None or df.empty:
        empty = pd.DataFrame(columns=OHLCV_COLUMNS, dtype="float64")
        empty.index = pd.DatetimeIndex([], name="date")
        return empty

    out = df.copy()

    # Achata MultiIndex de colunas (comum no yfinance >= 0.2.50)
    if isinstance(out.columns, pd.MultiIndex):
        out.columns = [str(col[0]) for col in out.columns]

    # Normaliza nomes de colunas
    rename_map: dict[str, str] = {}
    for col in out.columns:
        key = str(col).strip().lower().replace(" ", "_")
        if key in ("adjclose", "adj_close", "adjusted_close"):
            rename_map[col] = "adj_close"
        elif key in ("open", "high", "low", "close", "volume"):
            rename_map[col] = key
    out = out.rename(columns=rename_map)

    # Normaliza índice temporal
    if not isinstance(out.index, pd.DatetimeIndex):
        out.index = pd.to_datetime(out.index, errors="coerce")
    if out.index.tz is not None:
        out.index = out.index.tz_convert(None)
    out.index = out.index.normalize()
    out.index.name = "date"
    out = out[out.index.notna()]

    # Garante todas as colunas canônicas como float64
    for col in OHLCV_COLUMNS:
        if col not in out.columns:
            out[col] = np.nan
        out[col] = pd.to_numeric(out[col], errors="coerce").astype("float64")

    out = out[OHLCV_COLUMNS]

    # Preenche close/adj_close mutuamente se um deles estiver ausente
    out["close"] = out["close"].fillna(out["adj_close"])
    out["adj_close"] = out["adj_close"].fillna(out["close"])
    out["volume"] = out["volume"].fillna(0.0)

    # Remove linhas sem preço de fechamento válido
    out = out.dropna(subset=["close", "adj_close"], how="all")

    # Ordena cronologicamente e remove duplicatas mantendo o último registro
    out = out.sort_index()
    out = out[~out.index.duplicated(keep="last")]

    # Trata OHLC zerado como NaN (comum em índices/FX sem abertura registrada)
    for col in ("open", "high", "low"):
        out.loc[out[col] <= 0, col] = np.nan

    return out


def _max_stale_streak(series: pd.Series) -> int:
    """Maior sequência consecutiva de pregões com fechamento idêntico (retorno 0)."""
    if len(series) < 2:
        return 0
    is_same = series.diff().eq(0)
    # Agrupa blocos contínuos de True
    groups = (~is_same).cumsum()
    streaks = is_same.groupby(groups).sum()
    return int(streaks.max()) if not streaks.empty else 0


def validate_ohlcv(
    df: pd.DataFrame,
    asset: AssetConfig,
    settings: Settings,
    source: str = "yfinance",
    reference_date: date | None = None,
) -> ValidationReport:
    """Executa checagens de qualidade sobre uma série OHLCV normalizada."""
    norm = normalize_ohlcv(df)
    issues: list[str] = []
    warnings: list[str] = []

    if norm.empty:
        return ValidationReport(
            asset_id=asset.id,
            ticker_profit=asset.ticker_profit,
            source=source,
            status="ERROR",
            n_rows=0,
            issues=["Série vazia após normalização."],
        )

    n_rows = int(len(norm))
    start_dt = norm.index[0].date()
    end_dt = norm.index[-1].date()
    ref_dt = reference_date if reference_date is not None else date.today()
    age_days = max(0, (ref_dt - end_dt).days)

    cfg = settings.data
    has_min_history = n_rows >= cfg.min_history_days

    if n_rows < 60:
        issues.append(f"Histórico insuficiente para janelas básicas ({n_rows} < 60 pregões).")
    elif not has_min_history:
        warnings.append(
            f"Histórico abaixo do mínimo recomendado ({n_rows} < {cfg.min_history_days} pregões)."
        )

    # Preços não positivos em close/adj_close
    non_pos = int(((norm["close"] <= 0) | (norm["adj_close"] <= 0)).sum())
    if non_pos > 0:
        issues.append(f"{non_pos} registro(s) com fechamento <= 0.")

    # Violação High < Low
    valid_hl = norm["high"].notna() & norm["low"].notna()
    invalid_hl = int((norm.loc[valid_hl, "high"] < norm.loc[valid_hl, "low"]).sum())
    if invalid_hl > 0:
        issues.append(f"{invalid_hl} registro(s) com High < Low.")

    # Fração de NaNs em close/adj_close
    nan_ratio = float(norm[["close", "adj_close"]].isna().any(axis=1).mean())
    if nan_ratio > cfg.max_missing_ratio:
        issues.append(
            f"Taxa de valores ausentes ({nan_ratio:.1%}) excede limite ({cfg.max_missing_ratio:.1%})."
        )

    # Maior gap de calendário entre pregões
    if n_rows > 1:
        date_diffs = norm.index.to_series().diff().dt.days.dropna()
        max_gap = int(date_diffs.max()) if not date_diffs.empty else 0
    else:
        max_gap = 0
    if max_gap > 14:
        warnings.append(f"Gap temporal elevado detectado ({max_gap} dias corridos entre pregões).")

    # Preço estagnado (stale)
    stale_streak = _max_stale_streak(norm["adj_close"])
    if stale_streak > cfg.max_stale_days:
        warnings.append(
            f"Preço estagnado por {stale_streak} pregões seguidos (limite: {cfg.max_stale_days})."
        )

    # Outliers de retorno diário (possível erro de split não ajustado)
    returns = norm["adj_close"].pct_change().dropna()
    outlier_days = int((returns.abs() > cfg.max_abs_daily_return).sum())
    if outlier_days > 0:
        warnings.append(
            f"{outlier_days} dia(s) com |retorno| > {cfg.max_abs_daily_return:.0%} "
            "(verificar splits/eventos extremos)."
        )

    # Atraso do último dado disponível
    if age_days > cfg.max_data_age_days:
        warnings.append(
            f"Último pregão defasado em {age_days} dias corridos (última data: {end_dt})."
        )

    status: Literal["OK", "WARN", "ERROR"]
    if issues:
        status = "ERROR"
    elif warnings:
        status = "WARN"
    else:
        status = "OK"

    return ValidationReport(
        asset_id=asset.id,
        ticker_profit=asset.ticker_profit,
        source=source,
        status=status,
        n_rows=n_rows,
        has_min_history=has_min_history,
        start_date=start_dt.isoformat(),
        end_date=end_dt.isoformat(),
        nan_ratio=nan_ratio,
        max_calendar_gap_days=max_gap,
        max_stale_streak=stale_streak,
        invalid_hl_count=invalid_hl,
        non_positive_close_count=non_pos,
        outlier_days=outlier_days,
        age_days=age_days,
        issues=issues,
        warnings=warnings,
    )
