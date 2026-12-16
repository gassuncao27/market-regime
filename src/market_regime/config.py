"""Carregamento e validação tipada das configurações do Radar."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field, model_validator

AssetClass = Literal[
    "br_equity",
    "br_bdr",
    "br_future",
    "br_rates",
    "br_etf",
    "commodity_future",
    "macro_context",
]
AssetRole = Literal["tradable", "macro_context"]
BacktestMode = Literal["long_only", "hedge_bova11", "long_short"]


class PathsConfig(BaseModel):
    data_dir: str = "data"
    raw_dir: str = "data/raw"
    manual_dir: str = "data/manual"
    processed_dir: str = "data/processed"
    outputs_dir: str = "data/outputs"
    reports_dir: str = "reports"


class DataConfig(BaseModel):
    start_date: str = "2015-01-01"
    min_history_days: int = Field(default=756, ge=60)
    max_missing_ratio: float = Field(default=0.05, ge=0.0, le=1.0)
    max_stale_days: int = Field(default=5, ge=1)
    max_abs_daily_return: float = Field(default=0.45, gt=0.0)
    max_data_age_days: int = Field(default=10, ge=1)
    fetch_retries: int = Field(default=3, ge=1)
    fetch_backoff_seconds: float = Field(default=1.5, ge=0.0)


class VolatilityConfig(BaseModel):
    short_window: int = Field(default=10, ge=2)
    medium_window: int = Field(default=20, ge=5)
    long_window: int = Field(default=60, ge=10)
    percentile_window: int = Field(default=252, ge=60)
    annualization_factor: int = Field(default=252, ge=1)
    compressed_pct_threshold: float = Field(default=0.15, gt=0.0, lt=0.5)
    stressed_pct_threshold: float = Field(default=0.85, gt=0.5, lt=1.0)
    ratio_expansion_threshold: float = Field(default=1.25, gt=1.0)
    ratio_contraction_threshold: float = Field(default=0.80, gt=0.0, lt=1.0)


class StructureConfig(BaseModel):
    er_short_window: int = Field(default=20, ge=5)
    er_long_window: int = Field(default=60, ge=10)
    vr_window: int = Field(default=60, ge=20)
    vr_horizon: int = Field(default=5, ge=2)
    donchian_window: int = Field(default=60, ge=10)
    zscore_window: int = Field(default=60, ge=10)
    trend_er_threshold: float = Field(default=0.30, gt=0.0, lt=1.0)


class RegimeConfig(BaseModel):
    min_expanding_obs: int = Field(default=252, ge=60)
    stress_prob_threshold: float = Field(default=0.60, gt=0.5, lt=1.0)
    transition_lookback_days: int = Field(default=10, ge=1)


class AsymmetryConfig(BaseModel):
    horizons: list[int] = Field(default_factory=lambda: [10, 20])
    primary_horizon: int = Field(default=10, ge=1)
    embargo_days: int = Field(default=20, ge=1)
    min_event_spacing: int = Field(default=10, ge=1)
    min_samples: int = Field(default=20, ge=5)
    max_fdr_q: float = Field(default=0.10, gt=0.0, lt=1.0)
    min_asymmetry_ratio: float = Field(default=1.30, gt=1.0)
    min_net_median: float = Field(default=0.005, ge=0.0)
    bootstrap_resamples: int = Field(default=1000, ge=100)
    random_seed: int = 42
    allow_short: bool = True
    short_min_samples: int = Field(default=15, ge=5)
    short_max_raw_p: float = Field(default=0.25, gt=0.0, lt=1.0)
    short_min_asymmetry_ratio: float = Field(default=1.15, gt=1.0)
    short_min_net_median: float = Field(default=0.002, ge=0.0)
    short_require_20d_confirm: bool = True

    @model_validator(mode="after")
    def _validate_primary_horizon(self) -> AsymmetryConfig:
        if self.primary_horizon not in self.horizons:
            raise ValueError("primary_horizon deve estar contido em horizons.")
        return self


class RiskConfig(BaseModel):
    target_annual_vol: float = Field(default=0.10, gt=0.0, le=1.0)
    max_position_weight: float = Field(default=0.25, gt=0.0, le=1.0)
    max_class_exposure: float = Field(default=0.50, gt=0.0, le=1.0)
    max_portfolio_exposure: float = Field(default=1.00, gt=0.0, le=3.0)
    cap_short_by_long_equities: bool = True
    invalidation_vol_multiple: float = Field(default=1.5, gt=0.0)


class CostsBpsConfig(BaseModel):
    br_equity: float = Field(default=15.0, ge=0.0)
    br_bdr: float = Field(default=20.0, ge=0.0)
    br_etf: float = Field(default=10.0, ge=0.0)
    br_rates: float = Field(default=8.0, ge=0.0)
    br_future: float = Field(default=6.0, ge=0.0)
    commodity_future: float = Field(default=12.0, ge=0.0)
    default: float = Field(default=15.0, ge=0.0)

    def for_class(self, asset_class: str) -> float:
        return float(getattr(self, asset_class, self.default))


class BacktestConfig(BaseModel):
    mode: BacktestMode = "long_only"
    rebalance_days: int = Field(default=10, ge=1)
    burn_in_days: int = Field(default=504, ge=60)
    execution_lag_days: int = Field(default=1, ge=1)
    remunerate_cash_cdi: bool = True
    fallback_cdi_annual_rate: float = Field(default=0.11, ge=0.0, le=1.0)
    hedge_btc_annual_rate: float = Field(default=0.015, ge=0.0, le=0.20)


class UIConfig(BaseModel):
    host: str = "127.0.0.1"
    port: int = Field(default=8765, ge=1024, le=65535)


class Settings(BaseModel):
    paths: PathsConfig = Field(default_factory=PathsConfig)
    data: DataConfig = Field(default_factory=DataConfig)
    volatility: VolatilityConfig = Field(default_factory=VolatilityConfig)
    structure: StructureConfig = Field(default_factory=StructureConfig)
    regime: RegimeConfig = Field(default_factory=RegimeConfig)
    asymmetry: AsymmetryConfig = Field(default_factory=AsymmetryConfig)
    risk: RiskConfig = Field(default_factory=RiskConfig)
    costs_bps: CostsBpsConfig = Field(default_factory=CostsBpsConfig)
    backtest: BacktestConfig = Field(default_factory=BacktestConfig)
    ui: UIConfig = Field(default_factory=UIConfig)

    def resolve_path(self, path_attr: str, base_dir: Path | None = None) -> Path:
        raw = getattr(self.paths, path_attr)
        p = Path(raw)
        if p.is_absolute():
            return p
        root = base_dir if base_dir is not None else Path.cwd()
        return root / p


class AssetConfig(BaseModel):
    id: str = Field(..., min_length=1)
    ticker_profit: str = Field(..., min_length=1)
    ticker_data: str = Field(..., min_length=1)
    name: str = Field(..., min_length=1)
    asset_class: AssetClass
    role: AssetRole
    currency: str = Field(default="BRL", min_length=1)
    is_proxy: bool = False


class UniverseConfig(BaseModel):
    assets: list[AssetConfig] = Field(..., min_length=1)

    @model_validator(mode="after")
    def _validate_unique_ids(self) -> UniverseConfig:
        seen: set[str] = set()
        for asset in self.assets:
            key = asset.id.upper()
            if key in seen:
                raise ValueError(f"ID de ativo duplicado no universe.yaml: {asset.id}")
            seen.add(key)
        return self

    def tradable_assets(self) -> list[AssetConfig]:
        return [a for a in self.assets if a.role == "tradable"]

    def macro_assets(self) -> list[AssetConfig]:
        return [a for a in self.assets if a.role == "macro_context"]

    def filter_assets(self, selectors: list[str] | None = None) -> list[AssetConfig]:
        if not selectors:
            return list(self.assets)
        wanted = {s.strip().upper() for s in selectors if s.strip()}
        matched = [
            a
            for a in self.assets
            if a.id.upper() in wanted
            or a.ticker_profit.upper() in wanted
            or a.ticker_data.upper() in wanted
        ]
        return matched


def _load_yaml(path: Path) -> dict:
    if not path.exists():
        raise FileNotFoundError(f"Arquivo de configuração não encontrado: {path}")
    with path.open("r", encoding="utf-8") as fh:
        payload = yaml.safe_load(fh)
    if not isinstance(payload, dict):
        raise ValueError(f"Arquivo YAML inválido (esperado mapeamento): {path}")
    return payload


def load_settings(path: Path) -> Settings:
    return Settings.model_validate(_load_yaml(path))


def load_universe(path: Path) -> UniverseConfig:
    return UniverseConfig.model_validate(_load_yaml(path))


def load_config(config_dir: Path | None = None) -> tuple[Settings, UniverseConfig]:
    cfg_dir = config_dir if config_dir is not None else Path.cwd() / "config"
    settings = load_settings(cfg_dir / "settings.yaml")
    universe = load_universe(cfg_dir / "universe.yaml")
    return settings, universe


def config_hash(settings: Settings, universe: UniverseConfig) -> str:
    """Hash determinístico curto para auditoria nos relatórios e outputs."""
    payload = {
        "settings": settings.model_dump(mode="json"),
        "universe": universe.model_dump(mode="json"),
    }
    serialized = json.dumps(payload, sort_keys=True, ensure_ascii=True).encode("utf-8")
    return hashlib.sha256(serialized).hexdigest()[:12]
