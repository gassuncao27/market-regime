"""Simulador quinzenal Walk-Forward (sinal em D, execução em D+1, custos por turnover)."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Literal

import numpy as np
import pandas as pd
from pydantic import BaseModel, Field

from market_regime import __version__
from market_regime.config import AssetConfig, BacktestMode, Settings, UniverseConfig, config_hash
from market_regime.data.cdi import build_cdi_daily_series
from market_regime.models.asymmetry import apply_fdr_and_classify, evaluate_asset_asymmetry
from market_regime.models.regime import compute_asset_features

_MODE_LABELS: dict[str, str] = {
    "long_only": "Long-Only (CDI no caixa ocioso)",
    "hedge_bova11": "Hedge 100% BOVA11 / IVVB11 — Portable Alpha (CDI 100% + BTC)",
    "long_short": "Long & Short (Trava ações + CDI no caixa)",
}


class TradeRecord(BaseModel):
    asset_id: str
    ticker_profit: str
    direction: Literal["LONG", "SHORT"]
    entry_date: str
    exit_date: str
    weight: float
    gross_return: float
    net_return: float
    cost_paid: float


class PerformanceMetrics(BaseModel):
    start_date: str
    end_date: str
    n_days: int
    total_return: float
    cagr: float
    annual_vol: float
    sharpe: float
    sortino: float
    max_drawdown: float
    calmar: float
    pct_time_allocated: float
    avg_gross_exposure: float
    avg_long_exposure: float = 0.0
    avg_short_exposure: float = 0.0
    n_trades: int
    n_long_trades: int = 0
    n_short_trades: int = 0
    hit_rate: float | None
    payoff_ratio: float | None
    annual_turnover: float
    total_cost_drag: float
    cash_yield_return: float = 0.0
    long_pnl_contrib: float = 0.0
    short_pnl_contrib: float = 0.0
    corr_bova11: float | None = None


class BenchmarkMetrics(BaseModel):
    name: str
    total_return: float
    cagr: float
    annual_vol: float
    sharpe: float
    max_drawdown: float


class SensitivityRow(BaseModel):
    label: str
    rebalance_days: int
    cost_override_bps: float | None
    cagr: float
    sharpe: float
    max_drawdown: float
    n_trades: int
    annual_turnover: float


class BacktestReport(BaseModel):
    generated_at: str
    config_hash: str
    version: str = __version__
    mode: BacktestMode = "long_only"
    mode_label: str = _MODE_LABELS["long_only"]
    rebalance_days: int
    burn_in_days: int
    execution_lag_days: int
    cost_override_bps: float | None = None
    cash_assumption: str = "Caixa remunerado a 100% CDI"
    n_tradable_assets: int
    strategy: PerformanceMetrics
    benchmarks: list[BenchmarkMetrics] = Field(default_factory=list)
    sensitivity: list[SensitivityRow] = Field(default_factory=list)
    equity_curve: list[dict[str, float | str | None]] = Field(default_factory=list)
    recent_trades: list[TradeRecord] = Field(default_factory=list)


def _compute_return_metrics(
    daily_returns: pd.Series,
    annualization: int = 252,
    rf_daily: pd.Series | None = None,
) -> tuple[float, float, float, float, float, float, float]:
    """Calcula (total_return, cagr, ann_vol, sharpe, sortino, max_dd, calmar).

    Quando `rf_daily` é fornecido, Sharpe e Sortino são calculados sobre o retorno em excesso
    (r - rf), evitando inflar artificialmente o Sharpe ao remunerar caixa parado.
    """
    r = daily_returns.dropna().to_numpy(dtype="float64")
    n = len(r)
    if n == 0:
        return 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0

    equity = np.cumprod(1.0 + r)
    total_ret = float(equity[-1] - 1.0)
    years = n / float(annualization)
    cagr = float(equity[-1] ** (1.0 / years) - 1.0) if (years > 0 and equity[-1] > 0) else -1.0

    std_r = float(np.std(r, ddof=1)) if n > 1 else 0.0
    ann_vol = float(std_r * np.sqrt(annualization))

    if rf_daily is not None:
        rf = rf_daily.reindex(daily_returns.dropna().index).fillna(0.0).to_numpy(dtype="float64")
        excess = r - rf
    else:
        excess = r

    mean_ex = float(np.mean(excess))
    std_ex = float(np.std(excess, ddof=1)) if n > 1 else 0.0
    sharpe = float((mean_ex / std_ex) * np.sqrt(annualization)) if std_ex > 1e-12 else 0.0

    downside = np.minimum(excess, 0.0)
    downside_rms = float(np.sqrt(np.mean(downside * downside)))
    sortino = (
        float((mean_ex / downside_rms) * np.sqrt(annualization)) if downside_rms > 1e-12 else 0.0
    )

    running_max = np.maximum.accumulate(np.concatenate([[1.0], equity]))[1:]
    drawdowns = (equity / running_max) - 1.0
    max_dd = float(np.min(drawdowns)) if len(drawdowns) > 0 else 0.0
    calmar = float(cagr / abs(max_dd)) if abs(max_dd) > 1e-12 else 0.0

    return total_ret, cagr, ann_vol, sharpe, sortino, max_dd, calmar


def _build_master_calendar(price_series: dict[str, pd.Series]) -> pd.DatetimeIndex:
    """Constrói calendário de pregões comum (dias em que >= 50% dos ativos negociam)."""
    if not price_series:
        return pd.DatetimeIndex([])
    if "BOVA11" in price_series and len(price_series["BOVA11"]) >= 60:
        return price_series["BOVA11"].index.sort_values().unique()

    counts: dict[pd.Timestamp, int] = {}
    for s in price_series.values():
        for dt in s.index:
            counts[dt] = counts.get(dt, 0) + 1
    threshold = max(1, len(price_series) // 2)
    dates = sorted(dt for dt, c in counts.items() if c >= threshold)
    return pd.DatetimeIndex(dates)


def _compute_benchmarks(
    close_df: pd.DataFrame,
    oos_dates: pd.DatetimeIndex,
    annualization: int = 252,
    cdi_oos: pd.Series | None = None,
) -> list[BenchmarkMetrics]:
    """Calcula benchmarks passivos sobre a exata mesma janela fora da amostra."""
    if len(oos_dates) < 2:
        return []

    sub = close_df.reindex(oos_dates)
    daily_rets = sub.pct_change().iloc[1:]
    rf_for_sharpe = cdi_oos.iloc[1:] if cdi_oos is not None else None
    benchmarks: list[BenchmarkMetrics] = []

    if cdi_oos is not None and len(cdi_oos) >= 2:
        cdi_r = cdi_oos.iloc[1:].fillna(0.0)
        tot, cagr, vol, _, _, mdd, _ = _compute_return_metrics(cdi_r, annualization)
        benchmarks.append(
            BenchmarkMetrics(
                name="CDI (100% Renda Fixa)",
                total_return=tot,
                cagr=cagr,
                annual_vol=vol,
                sharpe=0.0,
                max_drawdown=mdd,
            )
        )

    for col, label in [
        ("BOVA11", "BOVA11 (Buy & Hold)"),
        ("IVVB11", "IVVB11 (S&P 500 BRL)"),
    ]:
        if col in daily_rets.columns and daily_rets[col].notna().sum() >= 20:
            s = daily_rets[col].fillna(0.0)
            tot, cagr, vol, sharpe, _, mdd, _ = _compute_return_metrics(
                s, annualization, rf_daily=rf_for_sharpe
            )
            benchmarks.append(
                BenchmarkMetrics(
                    name=label,
                    total_return=tot,
                    cagr=cagr,
                    annual_vol=vol,
                    sharpe=sharpe,
                    max_drawdown=mdd,
                )
            )

    # Equal-weight diário de todos os ativos tradable disponíveis em cada data
    ew_ret = daily_rets.mean(axis=1, skipna=True).fillna(0.0)
    if len(ew_ret) >= 20:
        tot, cagr, vol, sharpe, _, mdd, _ = _compute_return_metrics(
            ew_ret, annualization, rf_daily=rf_for_sharpe
        )
        benchmarks.append(
            BenchmarkMetrics(
                name="Equal-Weight Universo",
                total_return=tot,
                cagr=cagr,
                annual_vol=vol,
                sharpe=sharpe,
                max_drawdown=mdd,
            )
        )

    return benchmarks


def simulate_walkforward(
    assets: list[AssetConfig],
    features_by_id: dict[str, pd.DataFrame],
    settings: Settings,
    rebalance_days: int | None = None,
    burn_in_days: int | None = None,
    execution_lag_days: int | None = None,
    cost_override_bps: float | None = None,
    cfg_hash: str = "custom",
    raw_dir: Path | None = None,
    cdi_daily: pd.Series | None = None,
    mode: BacktestMode | None = None,
) -> BacktestReport:
    """Executa simulação walk-forward causal sobre features pré-computadas (100% causais).

    Modos suportados:
    - `long_only`: opera somente compras OPERAVEL LONG (sem alavancagem) + CDI no caixa ocioso.
    - `hedge_bova11`: Portable Alpha real na B3 — opera todas as compras OPERAVEL LONG (excluindo
      BOVA11/WINFUT da ponta comprada) + hedge de 100% vendido em BOVA11, descontando taxa anual
      de aluguel BTC e mantendo 100% do patrimônio em garantia rendendo CDI.
    - `long_short`: opera compras e vendas com trava `W_short <= W_long_equity` sem alavancagem.
    """
    tradable_assets = [a for a in assets if a.role == "tradable" and a.id in features_by_id]
    if not tradable_assets:
        raise ValueError("Nenhum ativo tradable com dados disponíveis para o backtest.")

    resolved_mode: BacktestMode = mode if mode is not None else settings.backtest.mode
    if resolved_mode == "hedge_bova11" and "BOVA11" not in {a.id for a in tradable_assets}:
        raise ValueError("Modo `hedge_bova11` exige o ativo BOVA11 presente no universo.")

    reb_days = rebalance_days if rebalance_days is not None else settings.backtest.rebalance_days
    burn_in = burn_in_days if burn_in_days is not None else settings.backtest.burn_in_days
    lag = (
        execution_lag_days
        if execution_lag_days is not None
        else settings.backtest.execution_lag_days
    )
    ann = settings.volatility.annualization_factor

    # Ajusta horizonte primário e direção conforme o modo escolhido
    sim_settings = settings.model_copy(deep=True)
    if resolved_mode in ("long_only", "hedge_bova11"):
        sim_settings.asymmetry.allow_short = False
    elif resolved_mode == "long_short":
        sim_settings.asymmetry.allow_short = True

    if reb_days != sim_settings.asymmetry.primary_horizon:
        if reb_days not in sim_settings.asymmetry.horizons:
            sim_settings.asymmetry.horizons = [reb_days, max(reb_days * 2, 20)]
        sim_settings.asymmetry.primary_horizon = reb_days
        sim_settings.asymmetry.embargo_days = max(sim_settings.asymmetry.embargo_days, reb_days)

    price_series = {a.id: features_by_id[a.id]["adj_close"] for a in tradable_assets}
    calendar = _build_master_calendar(price_series)
    if len(calendar) <= burn_in + lag + 5:
        raise ValueError(
            f"Calendário insuficiente para burn-in ({len(calendar)} <= {burn_in + lag + 5})."
        )

    # Matriz de fechamentos alinhada ao calendário (ffill apenas após início de cada ativo)
    close_df = pd.DataFrame(index=calendar)
    for a in tradable_assets:
        s = price_series[a.id].reindex(calendar).ffill()
        close_df[a.id] = s

    daily_asset_rets = close_df.pct_change().fillna(0.0)
    asset_map = {a.id: a for a in tradable_assets}

    # Pré-indexa datas por ativo para fatiamento causal rápido (searchsorted)
    feat_dates: dict[str, pd.DatetimeIndex] = {
        a.id: features_by_id[a.id].index for a in tradable_assets
    }

    # Mapeia data de execução (exec_idx) -> pesos alvo gerados no dia de sinal (sig_idx)
    schedule: dict[int, dict[str, float]] = {}
    sig_indices = list(range(burn_in, len(calendar) - lag, reb_days))
    for sig_idx in sig_indices:
        sig_date = calendar[sig_idx]
        period_signals = []
        for a in tradable_assets:
            idx_arr = feat_dates[a.id]
            pos = int(idx_arr.searchsorted(sig_date, side="right"))
            if pos < 120:
                continue
            sliced = features_by_id[a.id].iloc[:pos]
            sig = evaluate_asset_asymmetry(a, sliced, settings=sim_settings)
            period_signals.append(sig)

        classified = apply_fdr_and_classify(period_signals, settings=sim_settings)
        target_weights: dict[str, float] = {}
        max_exp = sim_settings.risk.max_portfolio_exposure

        if resolved_mode == "hedge_bova11":
            # Portable Alpha real: compra todos os ativos OPERAVEL LONG (exceto os próprios
            # índices de hedge) respeitando `max_class_exposure`. BDRs (`br_bdr`) recebem
            # hedge de 100% vendido em IVVB11 (mesmo fator EUA + USD/BRL); demais ativos
            # recebem hedge de 100% vendido em BOVA11.
            has_ivvb = "IVVB11" in asset_map
            excluded_hedge_ids = {"BOVA11", "WINFUT"}
            if has_ivvb:
                excluded_hedge_ids.update({"IVVB11", "WSPFUT"})

            for s in classified:
                if (
                    s.status == "OPERAVEL"
                    and s.direction == "LONG"
                    and s.suggested_weight > 0.0
                    and s.asset_id not in excluded_hedge_ids
                ):
                    target_weights[s.asset_id] = float(s.suggested_weight)

            # Defesa em profundidade: garante teto por classe na ponta comprada
            max_cls_exp = sim_settings.risk.max_class_exposure
            cls_groups: dict[str, list[str]] = {}
            for aid in target_weights:
                cls_groups.setdefault(asset_map[aid].asset_class, []).append(aid)
            for aids in cls_groups.values():
                c_sum = sum(target_weights[aid] for aid in aids)
                if c_sum > max_cls_exp and c_sum > 0.0:
                    sc_c = max_cls_exp / c_sum
                    for aid in aids:
                        target_weights[aid] *= sc_c

            long_sum = sum(target_weights.values())
            if long_sum > max_exp and long_sum > 0.0:
                scale = max_exp / long_sum
                target_weights = {k: v * scale for k, v in target_weights.items()}
                long_sum = max_exp

            bdr_long_sum = sum(
                w for aid, w in target_weights.items() if asset_map[aid].asset_class == "br_bdr"
            )
            other_long_sum = long_sum - bdr_long_sum
            ivvb_ready = has_ivvb and pd.notna(close_df.loc[sig_date, "IVVB11"])

            if bdr_long_sum > 1e-12:
                if ivvb_ready:
                    target_weights["IVVB11"] = -bdr_long_sum
                else:
                    other_long_sum += bdr_long_sum

            if other_long_sum > 1e-12:
                target_weights["BOVA11"] = -other_long_sum
        else:
            for s in classified:
                if s.status == "OPERAVEL" and s.suggested_weight > 0.0:
                    sign = -1.0 if s.direction == "SHORT" else 1.0
                    target_weights[s.asset_id] = sign * float(s.suggested_weight)

            # Defesa em profundidade: trava de venda coberta por ações (W_short <= W_long_equity)
            if resolved_mode == "long_short" and sim_settings.risk.cap_short_by_long_equities:
                long_eq = sum(
                    w
                    for aid, w in target_weights.items()
                    if w > 0.0 and asset_map[aid].asset_class == "br_equity"
                )
                short_sum = sum(-w for w in target_weights.values() if w < 0.0)
                if short_sum > 1e-12:
                    if long_eq <= 1e-12:
                        target_weights = {k: v for k, v in target_weights.items() if v > 0.0}
                    elif short_sum > long_eq:
                        sc_s = long_eq / short_sum
                        target_weights = {
                            k: (v * sc_s if v < 0.0 else v) for k, v in target_weights.items()
                        }

            # Invariante absoluta de exposição bruta <= max_portfolio_exposure (sem alavancagem)
            gross_sum = sum(abs(w) for w in target_weights.values())
            if gross_sum > max_exp and gross_sum > 0.0:
                scale = max_exp / gross_sum
                target_weights = {k: v * scale for k, v in target_weights.items()}

        schedule[sig_idx + lag] = target_weights

    # Loop diário de marcação a mercado fora da amostra
    oos_start_idx = burn_in + lag
    oos_dates = calendar[oos_start_idx:]
    weights: dict[str, float] = {a.id: 0.0 for a in tradable_assets}

    # Série diária de CDI para remuneração de caixa ocioso e comparação de benchmarks
    use_cdi = bool(sim_settings.backtest.remunerate_cash_cdi)
    if use_cdi:
        if cdi_daily is not None:
            cdi_aligned = cdi_daily.reindex(calendar).ffill().fillna(0.0).astype("float64")
            cash_label = "Caixa remunerado a 100% CDI (série informada)"
        else:
            cdi_aligned, cash_label = build_cdi_daily_series(
                calendar=calendar,
                raw_dir=raw_dir,
                fallback_annual_rate=sim_settings.backtest.fallback_cdi_annual_rate,
                annualization=ann,
            )
        if resolved_mode == "hedge_bova11":
            btc_pct = sim_settings.backtest.hedge_btc_annual_rate
            cash_label = (
                f"Portable Alpha: 100% do patrimônio em garantia CDI + "
                f"hedge BOVA11 (BR) / IVVB11 (BDRs) (aluguel BTC {btc_pct:.1%}/ano)"
            )
    else:
        cdi_aligned = pd.Series(0.0, index=calendar, dtype="float64")
        cash_label = "Caixa não remunerado (0% a.a.)"

    btc_daily_rate = (
        sim_settings.backtest.hedge_btc_annual_rate / float(ann)
        if resolved_mode == "hedge_bova11"
        else 0.0
    )

    # Séries normalizadas (base 1.0 em oos_dates[0]) para BOVA11, IVVB11 e CDI no gráfico da UI
    bova_base = (
        float(close_df.loc[oos_dates[0], "BOVA11"])
        if "BOVA11" in close_df.columns and pd.notna(close_df.loc[oos_dates[0], "BOVA11"])
        else None
    )
    ivvb_base = (
        float(close_df.loc[oos_dates[0], "IVVB11"])
        if "IVVB11" in close_df.columns and pd.notna(close_df.loc[oos_dates[0], "IVVB11"])
        else None
    )
    cdi_equity = 1.0

    # Controle de trades abertos para hit rate / payoff ratio
    open_trades: dict[str, dict[str, float | str]] = {}
    closed_trades: list[TradeRecord] = []

    daily_net_rets: list[float] = []
    daily_exposures: list[float] = []
    daily_long_exposures: list[float] = []
    daily_short_exposures: list[float] = []
    equity_curve: list[dict[str, float | str | None]] = []
    equity = 1.0
    total_turnover = 0.0
    total_cost_drag = 0.0
    total_cash_yield = 0.0
    long_pnl_contrib = 0.0
    short_pnl_contrib = 0.0

    for t_idx in range(oos_start_idx, len(calendar)):
        dt = calendar[t_idx]
        dt_str = dt.date().isoformat()
        cdi_today = float(cdi_aligned.iloc[t_idx]) if t_idx > oos_start_idx else 0.0
        cdi_equity *= 1.0 + cdi_today

        # 1. Retorno bruto do dia com os pesos carregados desde t - 1 + CDI no caixa ocioso
        gross_ret = 0.0
        long_exp = sum(w for w in weights.values() if w > 0.0)
        short_exp = sum(-w for w in weights.values() if w < 0.0)
        gross_exp = long_exp + short_exp
        cash_ret = 0.0
        if t_idx > oos_start_idx:
            row_rets = daily_asset_rets.iloc[t_idx]
            for aid, w in weights.items():
                if w > 0.0:
                    r_leg = w * float(row_rets[aid])
                    gross_ret += r_leg
                    long_pnl_contrib += r_leg
                elif w < 0.0:
                    r_leg = w * float(row_rets[aid]) - abs(w) * btc_daily_rate
                    gross_ret += r_leg
                    short_pnl_contrib += r_leg
            # No Portable Alpha (hedge 100% BOVA11), a ponta vendida financia a compra,
            # mantendo 100% do patrimônio líquido em garantia rendendo CDI.
            idle_cash = 1.0 if resolved_mode == "hedge_bova11" else max(0.0, 1.0 - gross_exp)
            cash_ret = idle_cash * cdi_today
            total_cash_yield += cash_ret

        daily_exposures.append(gross_exp)
        daily_long_exposures.append(long_exp)
        daily_short_exposures.append(short_exp)

        # 2. Se hoje é dia de execução (D + lag), aplica novos pesos no fechamento e paga custo
        cost_today = 0.0
        if t_idx in schedule:
            new_targets = schedule[t_idx]
            for aid in weights:
                old_w = weights[aid]
                new_w = float(new_targets.get(aid, 0.0))
                delta = abs(new_w - old_w)
                if delta > 1e-12:
                    rt_bps = (
                        cost_override_bps
                        if cost_override_bps is not None
                        else sim_settings.costs_bps.for_class(asset_map[aid].asset_class)
                    )
                    one_way_rate = (rt_bps / 2.0) / 10_000.0
                    c_asset = delta * one_way_rate
                    cost_today += c_asset
                    total_turnover += delta

                    px_now = float(close_df.loc[dt, aid])

                    # Fecha trade anterior se zerou ou inverteu direção
                    if aid in open_trades and (
                        abs(new_w) < 1e-12 or np.sign(new_w) != np.sign(old_w)
                    ):
                        tr = open_trades.pop(aid)
                        entry_px = float(tr["entry_price"])
                        tr_dir = str(tr["direction"])
                        tr_w = float(tr["weight"])
                        raw_r = (px_now / entry_px) - 1.0 if entry_px > 0 else 0.0
                        dir_r = -raw_r if tr_dir == "SHORT" else raw_r
                        rt_rate = rt_bps / 10_000.0
                        closed_trades.append(
                            TradeRecord(
                                asset_id=aid,
                                ticker_profit=asset_map[aid].ticker_profit,
                                direction="SHORT" if tr_dir == "SHORT" else "LONG",
                                entry_date=str(tr["entry_date"]),
                                exit_date=dt_str,
                                weight=tr_w,
                                gross_return=float(dir_r),
                                net_return=float(dir_r - rt_rate),
                                cost_paid=float(tr_w * rt_rate),
                            )
                        )

                    # Abre novo trade se entrou em posição
                    if abs(new_w) >= 1e-12 and aid not in open_trades:
                        open_trades[aid] = {
                            "entry_date": dt_str,
                            "entry_price": px_now,
                            "direction": "SHORT" if new_w < 0 else "LONG",
                            "weight": abs(new_w),
                        }

                weights[aid] = new_w

        total_cost_drag += cost_today
        net_ret = gross_ret + cash_ret - cost_today
        daily_net_rets.append(net_ret)
        equity *= 1.0 + net_ret

        bova_eq = (
            round(float(close_df.loc[dt, "BOVA11"]) / bova_base, 6)
            if bova_base and pd.notna(close_df.loc[dt, "BOVA11"])
            else None
        )
        ivvb_eq = (
            round(float(close_df.loc[dt, "IVVB11"]) / ivvb_base, 6)
            if ivvb_base and pd.notna(close_df.loc[dt, "IVVB11"])
            else None
        )
        equity_curve.append(
            {
                "date": dt_str,
                "equity": round(equity, 6),
                "bova11": bova_eq,
                "ivvb11": ivvb_eq,
                "cdi": round(cdi_equity, 6),
                "exposure": round(gross_exp, 4),
            }
        )

    # Fecha posições abertas na última data para contabilidade honesta de trades
    last_dt = calendar[-1]
    last_dt_str = last_dt.date().isoformat()
    for aid, tr in list(open_trades.items()):
        entry_px = float(tr["entry_price"])
        px_now = float(close_df.loc[last_dt, aid])
        tr_dir = str(tr["direction"])
        tr_w = float(tr["weight"])
        raw_r = (px_now / entry_px) - 1.0 if entry_px > 0 else 0.0
        dir_r = -raw_r if tr_dir == "SHORT" else raw_r
        rt_bps = (
            cost_override_bps
            if cost_override_bps is not None
            else sim_settings.costs_bps.for_class(asset_map[aid].asset_class)
        )
        rt_rate = rt_bps / 10_000.0
        closed_trades.append(
            TradeRecord(
                asset_id=aid,
                ticker_profit=asset_map[aid].ticker_profit,
                direction="SHORT" if tr_dir == "SHORT" else "LONG",
                entry_date=str(tr["entry_date"]),
                exit_date=last_dt_str,
                weight=tr_w,
                gross_return=float(dir_r),
                net_return=float(dir_r - rt_rate),
                cost_paid=float(tr_w * rt_rate),
            )
        )

    ret_series = pd.Series(daily_net_rets, index=oos_dates, dtype="float64")
    cdi_oos = cdi_aligned.reindex(oos_dates) if use_cdi else None
    tot_ret, cagr, ann_vol, sharpe, sortino, max_dd, calmar = _compute_return_metrics(
        ret_series,
        annualization=ann,
        rf_daily=cdi_oos,
    )

    corr_bova11: float | None = None
    if "BOVA11" in daily_asset_rets.columns:
        bova_r = daily_asset_rets["BOVA11"].reindex(oos_dates)
        if bova_r.std() > 1e-12 and ret_series.std() > 1e-12:
            c_val = float(ret_series.corr(bova_r))
            if np.isfinite(c_val):
                corr_bova11 = c_val

    n_oos = len(oos_dates)
    years = max(n_oos / float(ann), 1e-6)
    annual_turnover = float(total_turnover / years)
    pct_allocated = float(np.mean([e > 1e-6 for e in daily_exposures])) if daily_exposures else 0.0
    avg_exposure = float(np.mean(daily_exposures)) if daily_exposures else 0.0
    avg_long_exp = float(np.mean(daily_long_exposures)) if daily_long_exposures else 0.0
    avg_short_exp = float(np.mean(daily_short_exposures)) if daily_short_exposures else 0.0

    # Estatísticas por trade
    n_trades = len(closed_trades)
    n_long_trades = sum(1 for t in closed_trades if t.direction == "LONG")
    n_short_trades = sum(1 for t in closed_trades if t.direction == "SHORT")
    hit_rate: float | None = None
    payoff_ratio: float | None = None
    if n_trades > 0:
        wins = [t.net_return for t in closed_trades if t.net_return > 0.0]
        losses = [t.net_return for t in closed_trades if t.net_return <= 0.0]
        hit_rate = float(len(wins) / n_trades)
        if wins and losses:
            avg_loss = abs(float(np.mean(losses)))
            payoff_ratio = float(np.mean(wins) / avg_loss) if avg_loss > 1e-12 else 10.0

    strat_metrics = PerformanceMetrics(
        start_date=oos_dates[0].date().isoformat(),
        end_date=oos_dates[-1].date().isoformat(),
        n_days=n_oos,
        total_return=tot_ret,
        cagr=cagr,
        annual_vol=ann_vol,
        sharpe=sharpe,
        sortino=sortino,
        max_drawdown=max_dd,
        calmar=calmar,
        pct_time_allocated=pct_allocated,
        avg_gross_exposure=avg_exposure,
        avg_long_exposure=avg_long_exp,
        avg_short_exposure=avg_short_exp,
        n_trades=n_trades,
        n_long_trades=n_long_trades,
        n_short_trades=n_short_trades,
        hit_rate=hit_rate,
        payoff_ratio=payoff_ratio,
        annual_turnover=annual_turnover,
        total_cost_drag=total_cost_drag,
        cash_yield_return=total_cash_yield,
        long_pnl_contrib=long_pnl_contrib,
        short_pnl_contrib=short_pnl_contrib,
        corr_bova11=corr_bova11,
    )

    benchmarks = _compute_benchmarks(close_df, oos_dates, annualization=ann, cdi_oos=cdi_oos)

    return BacktestReport(
        generated_at=datetime.now().isoformat(timespec="seconds"),
        config_hash=cfg_hash,
        mode=resolved_mode,
        mode_label=_MODE_LABELS[resolved_mode],
        rebalance_days=reb_days,
        burn_in_days=burn_in,
        execution_lag_days=lag,
        cost_override_bps=cost_override_bps,
        cash_assumption=cash_label,
        n_tradable_assets=len(tradable_assets),
        strategy=strat_metrics,
        benchmarks=benchmarks,
        equity_curve=equity_curve,
        recent_trades=closed_trades[-25:],
    )


def _load_or_compute_features(
    settings: Settings,
    universe: UniverseConfig,
    base_dir: Path | None = None,
    tickers: list[str] | None = None,
) -> tuple[list[AssetConfig], dict[str, pd.DataFrame]]:
    raw_dir = settings.resolve_path("raw_dir", base_dir)
    processed_dir = settings.resolve_path("processed_dir", base_dir)

    candidates = [a for a in universe.filter_assets(tickers) if a.role == "tradable"]
    features_by_id: dict[str, pd.DataFrame] = {}
    valid_assets: list[AssetConfig] = []

    for asset in candidates:
        raw_path = raw_dir / f"{asset.id}.parquet"
        proc_path = processed_dir / f"{asset.id}_features.parquet"
        if not raw_path.exists():
            continue

        # Reaproveita cache processado se for mais recente que o raw Parquet
        if proc_path.exists() and proc_path.stat().st_mtime >= raw_path.stat().st_mtime:
            feats = pd.read_parquet(proc_path)
        else:
            df = pd.read_parquet(raw_path)
            if len(df) < 120:
                continue
            feats = compute_asset_features(df, settings=settings)

        features_by_id[asset.id] = feats
        valid_assets.append(asset)

    return valid_assets, features_by_id


def run_sensitivity_analysis(
    assets: list[AssetConfig],
    features_by_id: dict[str, pd.DataFrame],
    settings: Settings,
    cfg_hash: str = "custom",
    raw_dir: Path | None = None,
    mode: BacktestMode | None = None,
) -> list[SensitivityRow]:
    """Roda grade enxuta de sensibilidade (custos 10/20/30 bps e cadências 10/15/20d)."""
    scenarios: list[tuple[str, int, float | None]] = [
        ("Base (10d | custos classe)", settings.backtest.rebalance_days, None),
        ("Custos 10 bps (10d)", settings.backtest.rebalance_days, 10.0),
        ("Custos 20 bps (10d)", settings.backtest.rebalance_days, 20.0),
        ("Custos 30 bps (10d)", settings.backtest.rebalance_days, 30.0),
        ("Cadência 15d (custos classe)", 15, None),
        ("Cadência 20d (custos classe)", 20, None),
    ]
    rows: list[SensitivityRow] = []
    for label, reb, cost_bps in scenarios:
        rep = simulate_walkforward(
            assets=assets,
            features_by_id=features_by_id,
            settings=settings,
            rebalance_days=reb,
            cost_override_bps=cost_bps,
            cfg_hash=cfg_hash,
            raw_dir=raw_dir,
            mode=mode,
        )
        s = rep.strategy
        rows.append(
            SensitivityRow(
                label=label,
                rebalance_days=reb,
                cost_override_bps=cost_bps,
                cagr=s.cagr,
                sharpe=s.sharpe,
                max_drawdown=s.max_drawdown,
                n_trades=s.n_trades,
                annual_turnover=s.annual_turnover,
            )
        )
    return rows


def run_backtest(
    settings: Settings,
    universe: UniverseConfig,
    base_dir: Path | None = None,
    rebalance_days: int | None = None,
    cost_override_bps: float | None = None,
    tickers: list[str] | None = None,
    include_sensitivity: bool = False,
    mode: BacktestMode | None = None,
) -> BacktestReport:
    """Entrypoint de alto nível do backtest walk-forward sobre os dados locais."""
    assets, features_by_id = _load_or_compute_features(
        settings=settings, universe=universe, base_dir=base_dir, tickers=tickers
    )
    raw_dir = settings.resolve_path("raw_dir", base_dir)
    cfg_h = config_hash(settings, universe)
    report = simulate_walkforward(
        assets=assets,
        features_by_id=features_by_id,
        settings=settings,
        rebalance_days=rebalance_days,
        cost_override_bps=cost_override_bps,
        cfg_hash=cfg_h,
        raw_dir=raw_dir,
        mode=mode,
    )
    if include_sensitivity:
        report.sensitivity = run_sensitivity_analysis(
            assets=assets,
            features_by_id=features_by_id,
            settings=settings,
            cfg_hash=cfg_h,
            raw_dir=raw_dir,
            mode=mode,
        )
    return report


def format_backtest_markdown(report: BacktestReport) -> str:
    """Gera relatório sóbrio em Markdown do diagnóstico walk-forward."""
    s = report.strategy
    hit_str = f"{s.hit_rate:.1%}" if s.hit_rate is not None else "-"
    payoff_str = f"{s.payoff_ratio:.2f}x" if s.payoff_ratio is not None else "-"

    lines = [
        f"# Diagnóstico Walk-Forward — Radar de Regimes ({s.start_date} a {s.end_date})",
        "",
        f"- **Gerado em:** {report.generated_at}",
        f"- **Modo:** {report.mode_label}",
        (
            f"- **Config Hash:** `{report.config_hash}` | "
            f"**Ativos ProfitChart:** {report.n_tradable_assets}"
        ),
        (
            f"- **Parâmetros:** Rebalanceamento `{report.rebalance_days}d` | "
            f"Burn-in `{report.burn_in_days}d` | Lag de execução `D+{report.execution_lag_days}`"
        ),
        f"- **Premissa de Caixa:** {report.cash_assumption}",
        "",
        "## 1. Métricas da Estratégia (Fora da Amostra, Líquido de Custos)",
        "",
        "| Métrica | Valor |",
        "| :--- | ---: |",
        f"| Retorno Acumulado | {s.total_return:+.2%} |",
        f"| CAGR | {s.cagr:+.2%} |",
        f"| Volatilidade Anualizada | {s.annual_vol:.2%} |",
        f"| Sharpe Ratio (excesso CDI) | {s.sharpe:.2f} |",
        f"| Sortino Ratio | {s.sortino:.2f} |",
        f"| Max Drawdown | {s.max_drawdown:.2%} |",
        f"| Calmar Ratio | {s.calmar:.2f} |",
        f"| Tempo Alocado (% pregões) | {s.pct_time_allocated:.1%} |",
        (
            f"| Exposição Bruta Média (Long / Short) | "
            f"{s.avg_gross_exposure:.1%} ({s.avg_long_exposure:.1%} / {s.avg_short_exposure:.1%}) |"
        ),
        f"| Contribuição do Caixa (CDI) | {s.cash_yield_return:+.2%} |",
        (
            f"| Contribuição Bruta (Long / Short) | "
            f"{s.long_pnl_contrib:+.2%} / {s.short_pnl_contrib:+.2%} |"
        ),
        (
            f"| Número de Operações (Long / Short) | "
            f"{s.n_trades} ({s.n_long_trades} / {s.n_short_trades}) |"
        ),
        f"| Hit Rate (líquido) | {hit_str} |",
        f"| Payoff Ratio (ganho/perda) | {payoff_str} |",
        f"| Turnover Anual (1-via) | {s.annual_turnover:.2f}x |",
        f"| Impacto Acumulado de Custos | {s.total_cost_drag:.2%} |",
        "",
    ]

    if report.benchmarks:
        lines.extend(
            [
                "## 2. Comparação com Benchmarks (Mesma Janela)",
                "",
                "| Portfólio | Ret. Total | CAGR | Vol Anual | Sharpe | Max DD |",
                "| :--- | ---: | ---: | ---: | ---: | ---: |",
                (
                    f"| **Radar Walk-Forward** | **{s.total_return:+.2%}** | **{s.cagr:+.2%}** | "
                    f"**{s.annual_vol:.2%}** | **{s.sharpe:.2f}** | **{s.max_drawdown:.2%}** |"
                ),
            ]
        )
        for b in report.benchmarks:
            lines.append(
                f"| {b.name} | {b.total_return:+.2%} | {b.cagr:+.2%} | "
                f"{b.annual_vol:.2%} | {b.sharpe:.2f} | {b.max_drawdown:.2%} |"
            )
        lines.append("")

    if report.sensitivity:
        lines.extend(
            [
                "## 3. Análise de Sensibilidade (Robustez)",
                "",
                "| Cenário | CAGR | Sharpe | Max DD | Trades | Turnover/Ano |",
                "| :--- | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for row in report.sensitivity:
            lines.append(
                f"| {row.label} | {row.cagr:+.2%} | {row.sharpe:.2f} | "
                f"{row.max_drawdown:.2%} | {row.n_trades} | {row.annual_turnover:.2f}x |"
            )
        lines.append("")

    return "\n".join(lines)
