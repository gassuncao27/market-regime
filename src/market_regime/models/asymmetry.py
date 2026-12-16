"""Camada 4 — Motor de Assimetria Estatística, Controle FDR e Vol-Target Sizing."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Literal

import numpy as np
import pandas as pd
from pydantic import BaseModel, Field
from scipy import stats

from market_regime import __version__
from market_regime.config import AssetConfig, Settings, UniverseConfig, config_hash
from market_regime.data.dadosdemercado import load_dadosdemercado_credentials
from market_regime.models.regime import compute_asset_features, format_regime_pt

SignalStatus = Literal["OPERAVEL", "MONITORAR", "NEUTRO", "MACRO"]
Direction = Literal["LONG", "SHORT", "NONE"]


class HorizonStats(BaseModel):
    horizon_days: int
    n_samples: int = 0
    median_ret: float | None = None
    mean_ret: float | None = None
    net_median: float | None = None
    net_expectancy: float | None = None
    hit_rate: float | None = None
    p10: float | None = None
    p90: float | None = None
    asymmetry_ratio: float | None = None
    unconditional_median: float | None = None
    p_value: float | None = None
    mwu_p_value: float | None = None


class AssetSignal(BaseModel):
    asset_id: str
    ticker_profit: str
    ticker_data: str
    name: str
    asset_class: str
    role: Literal["tradable", "macro_context"]
    currency: str
    is_proxy: bool
    data_source: str

    as_of_date: str
    last_close: float

    regime_label: str | None = None
    regime_pt: str = "Indefinido"
    structure_state: str | None = None
    vol_state: str | None = None
    vol_10d: float | None = None
    vol_20d: float | None = None
    vol_60d: float | None = None
    vol_ratio: float | None = None
    vol_pct: float | None = None
    er_20: float | None = None
    er_60: float | None = None
    vr_60: float | None = None
    range_pos_60d: float | None = None
    z_robust: float | None = None
    stress_prob: float | None = None
    stress_state: str | None = None
    regime_changed_10d: bool = False
    fx_corr_60d: float | None = None

    direction: Direction = "NONE"
    cost_bps: float = 0.0
    horizon_10d: HorizonStats | None = None
    horizon_20d: HorizonStats | None = None
    raw_p_value: float | None = None
    q_value: float | None = None

    status: SignalStatus = "NEUTRO"
    rationale: str = ""
    suggested_weight: float = 0.0
    invalidation_pct: float | None = None
    invalidation_price: float | None = None


class MacroSummary(BaseModel):
    as_of_date: str
    total_assets: int
    tradable_count: int
    macro_count: int
    operavel_count: int
    monitorar_count: int
    neutro_count: int
    pct_in_stress: float
    pct_vol_compressed: float
    avg_vol_20d_tradable: float | None
    regime_changes_10d_count: int
    exposure_by_class: dict[str, float] = Field(default_factory=dict)
    headline: str


class AnalysisSnapshot(BaseModel):
    generated_at: str
    as_of_date: str
    config_hash: str
    version: str = __version__
    macro: MacroSummary
    signals: list[AssetSignal]
    skipped_assets: list[dict[str, str]] = Field(default_factory=list)


def _safe_float(value: object) -> float | None:
    if value is None or pd.isna(value):
        return None
    f = float(value)
    return f if np.isfinite(f) else None


def compute_causal_fx_corr(
    asset_log_returns: pd.Series,
    fx_log_returns: pd.Series | None,
    window: int = 60,
    min_obs: int = 30,
    return_horizon: int = 5,
) -> float | None:
    """Correlação cambial rolling (60d) estritamente causal contra USD/BRL até a data de corte.

    Usa retornos log acumulados de `return_horizon=5` pregões (semanais) para eliminar o efeito
    de fechamento assíncrono (non-synchronous trading / fuso UTC vs. B3) entre ativos B3 e o
    proxy `BRL=X` do Yahoo Finance, mantendo 100% de causalidade (`index <= as_of_ts`).
    """
    if fx_log_returns is None or asset_log_returns.empty or fx_log_returns.empty:
        return None

    as_of_ts = asset_log_returns.index[-1]
    fx_causal = fx_log_returns.loc[fx_log_returns.index <= as_of_ts]
    if fx_causal.empty:
        return None

    if return_horizon > 1:
        asset_ret = asset_log_returns.rolling(return_horizon, min_periods=return_horizon).sum()
        fx_ret = fx_causal.rolling(return_horizon, min_periods=return_horizon).sum()
    else:
        asset_ret = asset_log_returns
        fx_ret = fx_causal

    joined = pd.concat(
        [asset_ret.rename("asset"), fx_ret.rename("fx")],
        axis=1,
        join="inner",
    ).dropna()
    tail = joined.tail(window)
    if len(tail) < min_obs:
        return None

    a_vals = tail["asset"].to_numpy(dtype="float64")
    f_vals = tail["fx"].to_numpy(dtype="float64")
    if float(np.std(a_vals)) <= 1e-12 or float(np.std(f_vals)) <= 1e-12:
        return None

    corr = float(np.corrcoef(a_vals, f_vals)[0, 1])
    return corr if np.isfinite(corr) else None


def _select_spaced_indices(indices: np.ndarray, min_spacing: int) -> np.ndarray:
    """Subamostra índices em ordem cronológica mantendo espaçamento mínimo entre eventos."""
    if len(indices) == 0:
        return np.array([], dtype=np.int64)
    picked: list[int] = [int(indices[0])]
    last = int(indices[0])
    for idx in indices[1:]:
        i = int(idx)
        if i - last >= min_spacing:
            picked.append(i)
            last = i
    return np.array(picked, dtype=np.int64)


def _compute_asymmetry_ratio(p10: float, p90: float) -> float:
    """Razão de cauda favorável/desfavorável |p90 / p10| sobre retornos direcionais."""
    if p90 <= 0.0:
        return 0.0
    if p10 >= -1e-9:
        # Até o percentil 10 foi positivo ou zero -> assimetria fortemente favorável (limitada)
        return 10.0
    return float(min(10.0, p90 / abs(p10)))


def _wilcoxon_net_pvalue(r_net: np.ndarray, two_sided_selection: bool) -> float:
    """P-valor não-paramétrico (Wilcoxon signed-rank) para retorno líquido > 0.

    Quando `two_sided_selection=True` (long e short permitidos após observar o sinal da mediana),
    aplica correção de dois lados (2x) para evitar viés de seleção de direção.
    """
    nonzero = r_net[np.abs(r_net) > 1e-12]
    if len(nonzero) < 5:
        return 1.0
    try:
        res = stats.wilcoxon(nonzero, alternative="greater", zero_method="wilcox")
        p_one = float(res.pvalue)
    except ValueError:
        return 1.0
    if not np.isfinite(p_one):
        return 1.0
    return float(min(1.0, 2.0 * p_one)) if two_sided_selection else p_one


def _evaluate_horizon(
    prices: np.ndarray,
    regime_labels: np.ndarray,
    current_regime: str,
    horizon: int,
    embargo_days: int,
    min_event_spacing: int,
    cost_decimal: float,
    direction: Direction,
    allow_short: bool,
) -> tuple[HorizonStats, Direction]:
    """Calcula distribuição condicional causal de retornos futuros para um horizonte `h`."""
    n = len(prices)
    max_entry_idx = n - 1 - max(embargo_days, horizon)
    if max_entry_idx < 0:
        return HorizonStats(horizon_days=horizon, n_samples=0), direction

    # Retornos futuros realizados estritamente até a data de corte (n - 1)
    entry_prices = prices[: max_entry_idx + 1]
    exit_prices = prices[horizon : max_entry_idx + 1 + horizon]
    valid_px = (
        np.isfinite(entry_prices)
        & np.isfinite(exit_prices)
        & (entry_prices > 0.0)
        & (exit_prices > 0.0)
    )
    fwd_ret = np.full(max_entry_idx + 1, np.nan, dtype="float64")
    fwd_ret[valid_px] = (exit_prices[valid_px] / entry_prices[valid_px]) - 1.0

    # Ocorrências históricas do mesmo regime (com espaçamento mínimo)
    match_mask = valid_px & (regime_labels[: max_entry_idx + 1] == current_regime)
    match_indices = _select_spaced_indices(np.flatnonzero(match_mask), min_event_spacing)

    if len(match_indices) == 0:
        return HorizonStats(horizon_days=horizon, n_samples=0), direction

    r_raw = fwd_ret[match_indices]
    raw_median = float(np.median(r_raw))
    raw_mean = float(np.mean(r_raw))

    # Define direção se ainda não determinada (horizonte primário)
    resolved_dir = direction
    if resolved_dir == "NONE":
        if raw_median >= 0.0:
            resolved_dir = "LONG"
        elif allow_short:
            resolved_dir = "SHORT"
        else:
            resolved_dir = "NONE"

    sign = -1.0 if resolved_dir == "SHORT" else 1.0
    r_dir = sign * r_raw
    r_net = r_dir - cost_decimal

    net_median = float(np.median(r_net))
    net_expectancy = float(np.mean(r_net))
    hit_rate = float(np.mean(r_net > 0.0))
    p10 = float(np.quantile(r_dir, 0.10))
    p90 = float(np.quantile(r_dir, 0.90))
    asym_ratio = _compute_asymmetry_ratio(p10, p90)

    # Retorno incondicional espaçado (todos os demais regimes válidos) para Mann-Whitney U
    other_mask = valid_px & (regime_labels[: max_entry_idx + 1] != current_regime)
    other_indices = _select_spaced_indices(np.flatnonzero(other_mask), min_event_spacing)
    uncond_all_indices = _select_spaced_indices(np.flatnonzero(valid_px), min_event_spacing)
    uncond_median = (
        float(np.median(sign * fwd_ret[uncond_all_indices]))
        if len(uncond_all_indices) > 0
        else None
    )

    mwu_p: float | None = None
    if len(match_indices) >= 5 and len(other_indices) >= 5:
        try:
            mwu = stats.mannwhitneyu(r_dir, sign * fwd_ret[other_indices], alternative="greater")
            if np.isfinite(mwu.pvalue):
                mwu_p = float(mwu.pvalue)
        except ValueError:
            mwu_p = None

    if resolved_dir == "NONE":
        p_val = 1.0
    else:
        p_val = _wilcoxon_net_pvalue(r_net, two_sided_selection=allow_short)

    return (
        HorizonStats(
            horizon_days=horizon,
            n_samples=int(len(match_indices)),
            median_ret=raw_median,
            mean_ret=raw_mean,
            net_median=net_median,
            net_expectancy=net_expectancy,
            hit_rate=hit_rate,
            p10=p10,
            p90=p90,
            asymmetry_ratio=asym_ratio,
            unconditional_median=uncond_median,
            p_value=p_val,
            mwu_p_value=mwu_p,
        ),
        resolved_dir,
    )


def evaluate_asset_asymmetry(
    asset: AssetConfig,
    features: pd.DataFrame,
    settings: Settings,
    data_source: str = "Direta",
    fx_log_returns: pd.Series | None = None,
) -> AssetSignal:
    """Avalia regime atual e distribuição condicional causal de um único ativo."""
    if features.empty:
        raise ValueError(f"DataFrame de features vazio para {asset.id}.")

    last_row = features.iloc[-1]
    as_of_str = features.index[-1].date().isoformat()
    last_close = float(last_row["adj_close"])

    raw_regime = last_row.get("regime_label")
    regime_label = None if pd.isna(raw_regime) else str(raw_regime)
    struct_state = (
        None if pd.isna(last_row.get("structure_state")) else str(last_row["structure_state"])
    )
    vol_state = None if pd.isna(last_row.get("vol_state")) else str(last_row["vol_state"])
    stress_state = None if pd.isna(last_row.get("stress_state")) else str(last_row["stress_state"])

    cost_bps = settings.costs_bps.for_class(asset.asset_class) if asset.role == "tradable" else 0.0
    fx_corr = (
        compute_causal_fx_corr(features["log_return"], fx_log_returns, window=60)
        if "log_return" in features.columns
        else None
    )

    signal = AssetSignal(
        asset_id=asset.id,
        ticker_profit=asset.ticker_profit,
        ticker_data=asset.ticker_data,
        name=asset.name,
        asset_class=asset.asset_class,
        role=asset.role,
        currency=asset.currency,
        is_proxy=asset.is_proxy,
        data_source=data_source,
        as_of_date=as_of_str,
        last_close=last_close,
        regime_label=regime_label,
        regime_pt=format_regime_pt(regime_label),
        structure_state=struct_state,
        vol_state=vol_state,
        vol_10d=_safe_float(last_row.get("vol_10d")),
        vol_20d=_safe_float(last_row.get("vol_20d")),
        vol_60d=_safe_float(last_row.get("vol_60d")),
        vol_ratio=_safe_float(last_row.get("vol_ratio")),
        vol_pct=_safe_float(last_row.get("vol_pct")),
        er_20=_safe_float(last_row.get("er_20")),
        er_60=_safe_float(last_row.get("er_60")),
        vr_60=_safe_float(last_row.get("vr_60")),
        range_pos_60d=_safe_float(last_row.get("range_pos_60d")),
        z_robust=_safe_float(last_row.get("z_robust")),
        stress_prob=_safe_float(last_row.get("stress_prob")),
        stress_state=stress_state,
        regime_changed_10d=bool(last_row.get("regime_changed_10d", False)),
        fx_corr_60d=fx_corr,
        cost_bps=cost_bps,
    )

    if asset.role == "macro_context":
        signal.status = "MACRO"
        signal.rationale = "Referência macro global (somente termômetro sistêmico)."
        return signal

    if regime_label is None:
        signal.status = "NEUTRO"
        signal.rationale = "Histórico em período de aquecimento (sem regime definido)."
        signal.raw_p_value = 1.0
        return signal

    acfg = settings.asymmetry
    cost_decimal = cost_bps / 10_000.0
    prices = features["adj_close"].to_numpy(dtype="float64")
    labels = features["regime_label"].fillna("").astype(str).to_numpy()

    # Avalia horizonte primário (10d) e secundário (20d)
    h_primary = acfg.primary_horizon
    stats_10, direction = _evaluate_horizon(
        prices=prices,
        regime_labels=labels,
        current_regime=regime_label,
        horizon=h_primary,
        embargo_days=acfg.embargo_days,
        min_event_spacing=acfg.min_event_spacing,
        cost_decimal=cost_decimal,
        direction="NONE",
        allow_short=acfg.allow_short,
    )

    secondary_horizons = [h for h in acfg.horizons if h != h_primary]
    stats_20: HorizonStats | None = None
    if secondary_horizons:
        stats_20, _ = _evaluate_horizon(
            prices=prices,
            regime_labels=labels,
            current_regime=regime_label,
            horizon=secondary_horizons[0],
            embargo_days=acfg.embargo_days,
            min_event_spacing=acfg.min_event_spacing,
            cost_decimal=cost_decimal,
            direction=direction,
            allow_short=acfg.allow_short,
        )

    signal.direction = direction
    signal.horizon_10d = stats_10
    signal.horizon_20d = stats_20

    # P-valor bruto conservador: se não atingiu amostra mínima ou mediana líquida <= 0 -> 1.0
    min_req_samples = (
        acfg.short_min_samples if direction == "SHORT" else acfg.min_samples
    )
    if (
        direction == "NONE"
        or stats_10.n_samples < min_req_samples
        or stats_10.net_median is None
        or stats_10.net_median <= 0.0
        or stats_10.p_value is None
    ):
        signal.raw_p_value = 1.0
    else:
        signal.raw_p_value = float(stats_10.p_value)

    return signal


def apply_fdr_and_classify(
    signals: list[AssetSignal],
    settings: Settings,
) -> list[AssetSignal]:
    """Aplica Benjamini-Hochberg FDR apenas sobre ativos `tradable`, classifica e calcula sizing."""
    acfg = settings.asymmetry
    rcfg = settings.risk
    ann = settings.volatility.annualization_factor

    tradable = [s for s in signals if s.role == "tradable"]
    if tradable:
        pvals = np.array(
            [
                1.0 if s.raw_p_value is None else float(np.clip(s.raw_p_value, 0.0, 1.0))
                for s in tradable
            ],
            dtype="float64",
        )
        qvals = stats.false_discovery_control(pvals, method="bh")
        for sig, qv in zip(tradable, qvals, strict=True):
            sig.q_value = float(qv)

    # Classifica cada ativo tradable e calcula nível de invalidação estatística
    for sig in tradable:
        h10 = sig.horizon_10d
        h20 = sig.horizon_20d
        vol20 = sig.vol_20d
        vol10 = sig.vol_10d

        passes_strict_fdr = (
            sig.direction in ("LONG", "SHORT")
            and h10 is not None
            and h10.n_samples >= acfg.min_samples
            and sig.q_value is not None
            and sig.q_value <= acfg.max_fdr_q
            and h10.net_median is not None
            and h10.net_median >= acfg.min_net_median
            and h10.net_expectancy is not None
            and h10.net_expectancy > 0.0
            and h10.asymmetry_ratio is not None
            and h10.asymmetry_ratio >= acfg.min_asymmetry_ratio
        )

        # Regra dedicada e parcimoniosa para ponta SHORT (compensa drift nominal em BRL
        # exigindo confirmação em 10d + 20d, assimetria favorável e evidência estatística).
        confirm_20d_ok = (
            not acfg.short_require_20d_confirm
            or (h20 is not None and h20.net_median is not None and h20.net_median > 0.0)
        )
        passes_short_rule = (
            acfg.allow_short
            and sig.direction == "SHORT"
            and h10 is not None
            and h10.n_samples >= acfg.short_min_samples
            and sig.raw_p_value is not None
            and sig.raw_p_value <= acfg.short_max_raw_p
            and h10.net_median is not None
            and h10.net_median >= acfg.short_min_net_median
            and h10.net_expectancy is not None
            and h10.net_expectancy > 0.0
            and h10.asymmetry_ratio is not None
            and h10.asymmetry_ratio >= acfg.short_min_asymmetry_ratio
            and confirm_20d_ok
        )

        is_operavel = passes_strict_fdr or passes_short_rule

        if is_operavel:
            sig.status = "OPERAVEL"
            assert h10 is not None
            assert h10.net_median is not None and h10.asymmetry_ratio is not None
            stat_tag = (
                f"q={sig.q_value:.3f}"
                if passes_strict_fdr and sig.q_value is not None
                else f"p={sig.raw_p_value:.3f}, conf. 20d"
            )
            sig.rationale = (
                f"Assimetria {sig.direction} validada (N={h10.n_samples}, "
                f"med líq {h10.net_median:+.2%}, razão {h10.asymmetry_ratio:.2f}x, {stat_tag})."
            )
            if vol20 is not None and vol20 > 1e-6:
                sig.suggested_weight = float(
                    min(rcfg.max_position_weight, rcfg.target_annual_vol / vol20)
                )
            else:
                sig.suggested_weight = 0.0
        else:
            # Critérios de MONITORAR (setup em formação sem edge estatístico fechado)
            reasons: list[str] = []
            if sig.vol_state == "COMPRESSED":
                reasons.append("Volatilidade comprimida (vol squeeze)")
            if (
                sig.regime_changed_10d
                and h10 is not None
                and h10.n_samples >= max(5, acfg.min_samples // 2)
                and h10.net_median is not None
                and h10.net_median > 0.0
                and h10.asymmetry_ratio is not None
                and h10.asymmetry_ratio >= 1.20
            ):
                reasons.append("Transição recente de regime com viés favorável")
            if (
                h10 is not None
                and h10.n_samples >= acfg.min_samples
                and sig.raw_p_value is not None
                and sig.raw_p_value <= acfg.max_fdr_q
                and h10.net_median is not None
                and h10.net_median >= acfg.min_net_median
                and h10.asymmetry_ratio is not None
                and h10.asymmetry_ratio >= acfg.min_asymmetry_ratio
            ):
                reasons.append(
                    f"Passa corte bruto (p={sig.raw_p_value:.3f}), mas bloqueado por FDR"
                )

            if reasons:
                sig.status = "MONITORAR"
                sig.rationale = "; ".join(reasons) + "."
            else:
                sig.status = "NEUTRO"
                if h10 is None or h10.n_samples < acfg.min_samples:
                    n_obs = 0 if h10 is None else h10.n_samples
                    sig.rationale = (
                        f"Amostra insuficiente no regime atual (N={n_obs} < {acfg.min_samples})."
                    )
                else:
                    sig.rationale = "Sem assimetria estatística validada após custos e FDR."
            sig.suggested_weight = 0.0

        # Nível de invalidação estatística baseado na vol realizada de 10d escalada ao horizonte
        if (
            sig.status in ("OPERAVEL", "MONITORAR")
            and sig.direction in ("LONG", "SHORT")
            and vol10 is not None
            and vol10 > 1e-6
        ):
            horizon_vol = vol10 * np.sqrt(acfg.primary_horizon / float(ann))
            inv_pct = float(min(0.35, rcfg.invalidation_vol_multiple * horizon_vol))
            sig.invalidation_pct = inv_pct
            if sig.direction == "LONG":
                sig.invalidation_price = float(sig.last_close * (1.0 - inv_pct))
            else:
                sig.invalidation_price = float(sig.last_close * (1.0 + inv_pct))

    # Teto de exposição por classe de ativo (evita concentração excessiva em um único bloco,
    # ex.: só Big Tech/BDRs ou só ações BR).
    max_cls_exp = rcfg.max_class_exposure
    for direction_key in ("LONG", "SHORT"):
        by_cls: dict[str, list[AssetSignal]] = {}
        for s in tradable:
            if s.status == "OPERAVEL" and s.direction == direction_key and s.suggested_weight > 0.0:
                by_cls.setdefault(s.asset_class, []).append(s)
        for cls_sigs in by_cls.values():
            cls_sum = sum(s.suggested_weight for s in cls_sigs)
            if cls_sum > max_cls_exp and cls_sum > 0.0:
                scale_cls = max_cls_exp / cls_sum
                for s in cls_sigs:
                    s.suggested_weight = float(s.suggested_weight * scale_cls)

    # Trava de venda coberta: financeiro vendido <= financeiro comprado em ações (br_equity)
    if rcfg.cap_short_by_long_equities:
        long_equity_weight = sum(
            s.suggested_weight
            for s in tradable
            if s.status == "OPERAVEL"
            and s.direction == "LONG"
            and s.asset_class == "br_equity"
            and s.suggested_weight > 0.0
        )
        short_ops = [
            s
            for s in tradable
            if s.status == "OPERAVEL" and s.direction == "SHORT" and s.suggested_weight > 0.0
        ]
        short_total = sum(s.suggested_weight for s in short_ops)
        if short_ops:
            if long_equity_weight <= 1e-12:
                for s in short_ops:
                    s.status = "MONITORAR"
                    s.suggested_weight = 0.0
                    s.rationale = (
                        f"{s.rationale} Bloqueado pela trava: sem posição comprada "
                        "em ações para cobrir venda."
                    )
            elif short_total > long_equity_weight:
                scale_short = long_equity_weight / short_total
                for s in short_ops:
                    s.suggested_weight = float(s.suggested_weight * scale_short)

    # Garante teto de exposição nocional total do portfólio (sem alavancagem: W_long + W_short <= 1)
    # Escalar ambos proporcionalmente preserva W_short <= W_long_equity.
    operaveis = [s for s in tradable if s.status == "OPERAVEL" and s.suggested_weight > 0.0]
    total_weight = sum(s.suggested_weight for s in operaveis)
    if total_weight > rcfg.max_portfolio_exposure and total_weight > 0.0:
        scale = rcfg.max_portfolio_exposure / total_weight
        for s in operaveis:
            s.suggested_weight = float(s.suggested_weight * scale)

    return signals


def build_macro_summary(signals: list[AssetSignal]) -> MacroSummary:
    """Resume o termômetro sistêmico e a contagem de sinais da quinzena."""
    if not signals:
        return MacroSummary(
            as_of_date=datetime.now().date().isoformat(),
            total_assets=0,
            tradable_count=0,
            macro_count=0,
            operavel_count=0,
            monitorar_count=0,
            neutro_count=0,
            pct_in_stress=0.0,
            pct_vol_compressed=0.0,
            avg_vol_20d_tradable=None,
            regime_changes_10d_count=0,
            headline="Nenhum ativo analisado.",
        )

    as_of = max(s.as_of_date for s in signals)
    tradable = [s for s in signals if s.role == "tradable"]
    macro = [s for s in signals if s.role == "macro_context"]
    operavel = [s for s in tradable if s.status == "OPERAVEL"]
    monitorar = [s for s in tradable if s.status == "MONITORAR"]
    neutro = [s for s in tradable if s.status == "NEUTRO"]

    in_stress = sum(
        1 for s in signals if s.stress_state == "STRESS" or s.vol_state == "STRESSED"
    )
    in_comp = sum(1 for s in signals if s.vol_state == "COMPRESSED")
    changes = sum(1 for s in signals if s.regime_changed_10d)

    vols = [s.vol_20d for s in tradable if s.vol_20d is not None]
    avg_vol = float(np.mean(vols)) if vols else None

    exp_by_class: dict[str, float] = {}
    for s in operavel:
        if s.suggested_weight > 0.0:
            exp_by_class[s.asset_class] = round(
                exp_by_class.get(s.asset_class, 0.0) + float(s.suggested_weight), 6
            )

    pct_stress = in_stress / len(signals)
    pct_comp = in_comp / len(signals)

    if pct_stress >= 0.50:
        env_label = "Estresse Sistêmico Elevado"
    elif pct_stress >= 0.25:
        env_label = "Estresse Moderado / Seletivo"
    elif pct_comp >= 0.30:
        env_label = "Compressão Ampla de Volatilidade"
    else:
        env_label = "Ambiente Estável / Normal"

    if operavel:
        headline = (
            f"{env_label} ({pct_stress:.0%} em estresse) — "
            f"{len(operavel)} assimetria(s) validada(s) no ProfitChart."
        )
    else:
        headline = (
            f"{env_label} ({pct_stress:.0%} em estresse) — "
            "Sem assimetria estatística validada nesta quinzena; preservar caixa."
        )

    return MacroSummary(
        as_of_date=as_of,
        total_assets=len(signals),
        tradable_count=len(tradable),
        macro_count=len(macro),
        operavel_count=len(operavel),
        monitorar_count=len(monitorar),
        neutro_count=len(neutro),
        pct_in_stress=pct_stress,
        pct_vol_compressed=pct_comp,
        avg_vol_20d_tradable=avg_vol,
        regime_changes_10d_count=changes,
        exposure_by_class=exp_by_class,
        headline=headline,
    )


def _load_fetch_source_map(outputs_dir: Path) -> dict[str, str]:
    """Lê o mapa real de fonte por ativo a partir de `fetch_status.json`."""
    status_path = outputs_dir / "fetch_status.json"
    if not status_path.exists():
        return {}
    try:
        payload = json.loads(status_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}

    label_map = {
        "profitchart_csv": "ProfitCSV",
        "dadosdemercado": "DadosMkt",
        "yfinance_proxy": "Proxy",
        "yfinance": "Direta",
    }
    out: dict[str, str] = {}
    for item in payload.get("results", []):
        aid = item.get("asset_id")
        src = item.get("source")
        if aid and src in label_map:
            out[str(aid)] = label_map[str(src)]
    return out


def _detect_data_source(
    asset: AssetConfig,
    manual_dir: Path,
    base_dir: Path | None = None,
    fetch_sources: dict[str, str] | None = None,
) -> str:
    candidates = [
        manual_dir / f"{asset.ticker_profit}.csv",
        manual_dir / f"{asset.ticker_profit.lower()}.csv",
        manual_dir / f"{asset.id}.csv",
        manual_dir / f"{asset.id.lower()}.csv",
    ]
    if any(p.is_file() for p in candidates):
        return "ProfitCSV"
    if fetch_sources and asset.id in fetch_sources:
        return fetch_sources[asset.id]
    if (
        not asset.is_proxy
        and asset.ticker_data.upper().endswith(".SA")
        and load_dadosdemercado_credentials(base_dir) is not None
    ):
        return "DadosMkt"
    return "Proxy" if asset.is_proxy else "Direta"


def analyze_universe(
    settings: Settings,
    universe: UniverseConfig,
    base_dir: Path | None = None,
    as_of_date: str | None = None,
    tickers: list[str] | None = None,
    save_features: bool = True,
) -> AnalysisSnapshot:
    """Executa o pipeline completo (Camadas 1..4) sobre o universo em cache Parquet."""
    raw_dir = settings.resolve_path("raw_dir", base_dir)
    manual_dir = settings.resolve_path("manual_dir", base_dir)
    processed_dir = settings.resolve_path("processed_dir", base_dir)
    outputs_dir = settings.resolve_path("outputs_dir", base_dir)
    fetch_sources = _load_fetch_source_map(outputs_dir)

    if save_features:
        processed_dir.mkdir(parents=True, exist_ok=True)

    cutoff_ts = pd.Timestamp(as_of_date) if as_of_date is not None else None
    assets = universe.filter_assets(tickers)

    # Carrega série de log-retornos do dólar (WDOFUT) para cálculo causal de fx_corr_60d
    fx_log_returns: pd.Series | None = None
    fx_path = raw_dir / "WDOFUT.parquet"
    if fx_path.exists():
        try:
            fx_df = pd.read_parquet(fx_path)
            if cutoff_ts is not None:
                fx_df = fx_df.loc[fx_df.index <= cutoff_ts]
            if len(fx_df) >= 30:
                fx_adj = fx_df["adj_close"].astype("float64")
                fx_log_returns = np.log(fx_adj / fx_adj.shift(1)).dropna()
        except Exception:  # noqa: BLE001
            fx_log_returns = None

    signals: list[AssetSignal] = []
    skipped: list[dict[str, str]] = []

    for asset in assets:
        parquet_path = raw_dir / f"{asset.id}.parquet"
        if not parquet_path.exists():
            skipped.append({"asset_id": asset.id, "reason": "Cache Parquet não encontrado."})
            continue

        try:
            df = pd.read_parquet(parquet_path)
            if cutoff_ts is not None:
                df = df.loc[df.index <= cutoff_ts]
            if len(df) < 60:
                skipped.append(
                    {"asset_id": asset.id, "reason": f"Histórico insuficiente ({len(df)} pregões)."}
                )
                continue

            feats = compute_asset_features(df, settings=settings)
            if save_features:
                feats.to_parquet(processed_dir / f"{asset.id}_features.parquet", engine="pyarrow")

            src_label = _detect_data_source(
                asset, manual_dir, base_dir=base_dir, fetch_sources=fetch_sources
            )
            sig = evaluate_asset_asymmetry(
                asset,
                feats,
                settings=settings,
                data_source=src_label,
                fx_log_returns=fx_log_returns,
            )
            signals.append(sig)
        except Exception as exc:  # noqa: BLE001
            skipped.append({"asset_id": asset.id, "reason": str(exc)})

    signals = apply_fdr_and_classify(signals, settings=settings)
    macro = build_macro_summary(signals)

    return AnalysisSnapshot(
        generated_at=datetime.now().isoformat(timespec="seconds"),
        as_of_date=macro.as_of_date,
        config_hash=config_hash(settings, universe),
        macro=macro,
        signals=signals,
        skipped_assets=skipped,
    )
