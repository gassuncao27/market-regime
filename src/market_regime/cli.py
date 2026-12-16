"""Interface de linha de comando do Radar de Regimes de Mercado."""

from __future__ import annotations

import threading
import time
import webbrowser
from pathlib import Path
from typing import Annotated

import typer
import uvicorn

from market_regime import __version__
from market_regime.backtest.walkforward import BacktestReport
from market_regime.config import BacktestMode, config_hash, load_config
from market_regime.data.fetcher import FetchResult
from market_regime.models.asymmetry import AnalysisSnapshot, AssetSignal
from market_regime.pipeline import (
    execute_analyze,
    execute_backtest,
    execute_fetch,
    execute_report,
    run_full_pipeline,
)
from market_regime.ui.server import create_app

app = typer.Typer(
    name="radar",
    help="Radar de Regimes de Mercado no Terminal — sinal limpo e foco em assimetria estatística.",
    no_args_is_help=True,
    add_completion=False,
)


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"radar {__version__}")
        raise typer.Exit()


@app.callback()
def main(
    version: Annotated[
        bool,
        typer.Option(
            "--version",
            "-V",
            callback=_version_callback,
            is_eager=True,
            help="Exibe a versão do Radar e sai.",
        ),
    ] = False,
) -> None:
    """Radar de Regimes de Mercado no Terminal."""


def _format_source_label(result: FetchResult) -> str:
    if result.source == "profitchart_csv":
        return "ProfitCSV"
    if result.source == "dadosdemercado":
        return "DadosMkt"
    if result.source == "yfinance_proxy":
        return "Proxy"
    return "Direta"


def _print_fetch_table(results: list[FetchResult], cfg_hash: str) -> None:
    typer.echo(f"\nRADAR DE REGIMES v{__version__}  |  Coleta de Dados  |  Config: {cfg_hash}")
    typer.echo("-" * 96)
    header = (
        f"{'PROFIT':<10} {'FONTE':<10} {'CLASSE':<16} {'ACAO':<11} "
        f"{'LINHAS':>7} {'ULTIMO':<12} {'STATUS':<7} {'OBS'}"
    )
    typer.echo(header)
    typer.echo("-" * 96)

    for r in results:
        n_rows = r.validation.n_rows if r.validation else 0
        last_dt = r.validation.end_date if (r.validation and r.validation.end_date) else "-"
        status = r.validation.status if r.validation else "ERROR"
        obs = ""
        if r.error:
            obs = r.error
        elif r.validation and r.validation.warnings:
            obs = r.validation.warnings[0]
        if len(obs) > 36:
            obs = obs[:33] + "..."

        row = (
            f"{r.ticker_profit:<10} {_format_source_label(r):<10} {r.asset_class:<16} "
            f"{r.cache_action:<11} {n_rows:>7} {last_dt:<12} {status:<7} {obs}"
        )
        typer.echo(row)

    ok_cnt = sum(1 for r in results if r.validation and r.validation.status == "OK")
    warn_cnt = sum(1 for r in results if r.validation and r.validation.status == "WARN")
    err_cnt = len(results) - ok_cnt - warn_cnt
    typer.echo("-" * 96)
    typer.echo(
        f"Resumo: {len(results)} ativos | OK: {ok_cnt} | WARN: {warn_cnt} | ERROR: {err_cnt}\n"
    )


@app.command()
def fetch(
    force: Annotated[
        bool,
        typer.Option("--force", help="Ignora o cache local e baixa a série completa novamente."),
    ] = False,
    ticker: Annotated[
        list[str] | None,
        typer.Option(
            "--ticker",
            "-t",
            help="Filtra por ID, código ProfitChart ou ticker de dados (pode repetir).",
        ),
    ] = None,
    config_dir: Annotated[
        Path | None,
        typer.Option("--config-dir", help="Diretório contendo settings.yaml e universe.yaml."),
    ] = None,
) -> None:
    """Baixa, atualiza e valida as séries históricas OHLCV em cache Parquet."""
    base_dir = config_dir.parent if config_dir is not None else Path.cwd()
    settings, universe = load_config(config_dir)
    cfg_hash = config_hash(settings, universe)

    results = execute_fetch(
        settings=settings,
        universe=universe,
        base_dir=base_dir,
        force=force,
        tickers=ticker,
    )
    if not results:
        typer.echo("Nenhum ativo corresponde ao filtro informado.", err=True)
        raise typer.Exit(code=1)

    _print_fetch_table(results, cfg_hash)

    if all(not r.ok for r in results):
        raise typer.Exit(code=1)


def _fmt_pct(val: float | None, signed: bool = False) -> str:
    if val is None:
        return "-"
    return f"{val:+.1%}" if signed else f"{val:.1%}"


def _fmt_num(val: float | None, decimals: int = 2) -> str:
    if val is None:
        return "-"
    return f"{val:.{decimals}f}"


def _print_analysis_summary(snapshot: AnalysisSnapshot) -> None:
    m = snapshot.macro
    typer.echo(
        f"\nRADAR DE REGIMES v{snapshot.version}  |  Análise Quinzenal ({snapshot.as_of_date})  "
        f"|  Config: {snapshot.config_hash}"
    )
    typer.echo("=" * 102)
    typer.echo(f"RESUMO: {m.headline}")
    typer.echo(
        f"Macro : Estresse {_fmt_pct(m.pct_in_stress)} | Vol Comprimida "
        f"{_fmt_pct(m.pct_vol_compressed)} | Vol20 média {_fmt_pct(m.avg_vol_20d_tradable)} "
        f"| Transições(10d): {m.regime_changes_10d_count}"
    )
    typer.echo("=" * 102)

    operaveis: list[AssetSignal] = [s for s in snapshot.signals if s.status == "OPERAVEL"]
    monitorar: list[AssetSignal] = [s for s in snapshot.signals if s.status == "MONITORAR"]

    typer.echo("\n[1] ASSIMETRIAS OPERÁVEIS (ProfitChart)")
    typer.echo("-" * 102)
    if not operaveis:
        typer.echo(
            "  Nenhuma assimetria estatística validada nesta quinzena — "
            "manter caixa / postura defensiva."
        )
    else:
        typer.echo(
            f"{'PROFIT':<9} {'DIR':<6} {'FONTE':<9} {'N':>4} {'MED10':>7} {'P10':>7} "
            f"{'P90':>7} {'ASSIM':>6} {'Q-FDR':>6} {'PESO':>6} {'INVAL':>9}  REGIME"
        )
        typer.echo("-" * 102)
        for s in sorted(operaveis, key=lambda x: x.q_value or 1.0):
            h10 = s.horizon_10d
            typer.echo(
                f"{s.ticker_profit:<9} {s.direction:<6} {s.data_source:<9} "
                f"{(h10.n_samples if h10 else 0):>4} "
                f"{_fmt_pct(h10.net_median if h10 else None, signed=True):>7} "
                f"{_fmt_pct(h10.p10 if h10 else None, signed=True):>7} "
                f"{_fmt_pct(h10.p90 if h10 else None, signed=True):>7} "
                f"{_fmt_num(h10.asymmetry_ratio if h10 else None):>6} "
                f"{_fmt_num(s.q_value, 3):>6} "
                f"{_fmt_pct(s.suggested_weight):>6} "
                f"{_fmt_num(s.invalidation_price, 2):>9}  {s.regime_pt}"
            )

    typer.echo("\n[2] MONITORAMENTO (Setups em Formação)")
    typer.echo("-" * 102)
    if not monitorar:
        typer.echo("  Nenhum ativo em monitoramento prioritário.")
    else:
        typer.echo(
            f"{'PROFIT':<9} {'FONTE':<9} {'VOL20':>7} {'VPCT':>6} {'P_STR':>6} "
            f"{'REGIME':<34} MOTIVO"
        )
        typer.echo("-" * 102)
        for s in monitorar:
            motivo = s.rationale if len(s.rationale) <= 34 else s.rationale[:31] + "..."
            typer.echo(
                f"{s.ticker_profit:<9} {s.data_source:<9} {_fmt_pct(s.vol_20d):>7} "
                f"{_fmt_pct(s.vol_pct):>6} {_fmt_pct(s.stress_prob):>6} "
                f"{s.regime_pt:<34} {motivo}"
            )

    typer.echo("-" * 102)
    typer.echo(
        f"Totais: {m.total_assets} analisados ({m.tradable_count} ProfitChart, "
        f"{m.macro_count} macro) | OPERAVEL: {m.operavel_count} | "
        f"MONITORAR: {m.monitorar_count} | NEUTRO: {m.neutro_count}"
    )
    if snapshot.skipped_assets:
        typer.echo(f"Ignorados: {len(snapshot.skipped_assets)} ativo(s) sem dados suficientes.")
    typer.echo("")


@app.command()
def analyze(
    as_of: Annotated[
        str | None,
        typer.Option("--as-of", help="Data de corte causal (YYYY-MM-DD). Padrão: último pregão."),
    ] = None,
    ticker: Annotated[
        list[str] | None,
        typer.Option(
            "--ticker",
            "-t",
            help="Filtra por ID, código ProfitChart ou ticker de dados (pode repetir).",
        ),
    ] = None,
    config_dir: Annotated[
        Path | None,
        typer.Option("--config-dir", help="Diretório contendo settings.yaml e universe.yaml."),
    ] = None,
    save_features: Annotated[
        bool,
        typer.Option(
            "--save-features/--no-save-features",
            help="Salva séries de features calculadas em data/processed/.",
        ),
    ] = True,
) -> None:
    """Executa modelos de regime, assimetria estatística, filtro FDR e vol-target sizing."""
    base_dir = config_dir.parent if config_dir is not None else Path.cwd()
    settings, universe = load_config(config_dir)

    try:
        snapshot, out_file = execute_analyze(
            settings=settings,
            universe=universe,
            base_dir=base_dir,
            as_of_date=as_of,
            tickers=ticker,
            save_features=save_features,
        )
    except RuntimeError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=1) from exc

    _print_analysis_summary(snapshot)
    typer.echo(f"Snapshot salvo em: {out_file}")


def _print_backtest_summary(report: BacktestReport) -> None:
    s = report.strategy
    typer.echo(
        f"\nRADAR DE REGIMES v{report.version}  |  Backtest Walk-Forward "
        f"({s.start_date} a {s.end_date})  |  Config: {report.config_hash}"
    )
    typer.echo("=" * 98)
    typer.echo(
        f"Modo: {report.mode_label} | Cadência: {report.rebalance_days}d | "
        f"Lag: D+{report.execution_lag_days} | Ativos ProfitChart: {report.n_tradable_assets}"
    )
    typer.echo(f"Premissa: {report.cash_assumption}")
    typer.echo("=" * 98)

    hit_str = _fmt_pct(s.hit_rate)
    payoff_str = f"{s.payoff_ratio:.2f}x" if s.payoff_ratio is not None else "-"
    typer.echo("\n[1] DESEMPENHO DA ESTRATÉGIA (FORA DA AMOSTRA, LÍQUIDO DE CUSTOS)")
    typer.echo("-" * 98)
    typer.echo(
        f"  Retorno Total : {s.total_return:+8.2%}   |   CAGR         : {s.cagr:+8.2%}   "
        f"|   Vol Anual : {s.annual_vol:7.2%}"
    )
    typer.echo(
        f"  Sharpe(ex.CDI): {s.sharpe:8.2f}   |   Sortino      : {s.sortino:8.2f}   "
        f"|   Calmar    : {s.calmar:7.2f}"
    )
    typer.echo(
        f"  Max Drawdown  : {s.max_drawdown:8.2%}   |   Tempo Aloc.  : {s.pct_time_allocated:8.1%}"
        f"   |   Exp Média : {s.avg_gross_exposure:7.1%}"
    )
    typer.echo(
        f"  Operações     : {s.n_trades:8d} ({s.n_long_trades}L/{s.n_short_trades}S) "
        f"| Hit Rate: {hit_str:>7} | Payoff: {payoff_str:>6}"
    )
    typer.echo(
        f"  Exp Long/Short: {s.avg_long_exposure:6.1%} / {s.avg_short_exposure:5.1%} "
        f"| PnL L/S : {s.long_pnl_contrib:+7.1%} / {s.short_pnl_contrib:+6.1%} "
        f"| CDI: {s.cash_yield_return:+6.1%}"
    )
    typer.echo(
        f"  Turnover/Ano  : {s.annual_turnover:7.2f}x   |   Custo Acum.  : {s.total_cost_drag:8.2%}"
    )

    if report.benchmarks:
        typer.echo("\n[2] COMPARAÇÃO COM BENCHMARKS (MESMA JANELA)")
        typer.echo("-" * 98)
        typer.echo(
            f"{'PORTFÓLIO':<28} {'RET TOTAL':>10} {'CAGR':>9} "
            f"{'VOL ANUAL':>10} {'SHARPE':>8} {'MAX DD':>10}"
        )
        typer.echo("-" * 98)
        typer.echo(
            f"{'Radar Walk-Forward':<28} {s.total_return:>+10.2%} {s.cagr:>+9.2%} "
            f"{s.annual_vol:>10.2%} {s.sharpe:>8.2f} {s.max_drawdown:>10.2%}"
        )
        for b in report.benchmarks:
            typer.echo(
                f"{b.name:<28} {b.total_return:>+10.2%} {b.cagr:>+9.2%} "
                f"{b.annual_vol:>10.2%} {b.sharpe:>8.2f} {b.max_drawdown:>10.2%}"
            )

    if report.sensitivity:
        typer.echo("\n[3] ANÁLISE DE SENSIBILIDADE")
        typer.echo("-" * 98)
        typer.echo(
            f"{'CENÁRIO':<32} {'CAGR':>9} {'SHARPE':>8} {'MAX DD':>10} "
            f"{'TRADES':>8} {'TURN/ANO':>10}"
        )
        typer.echo("-" * 98)
        for row in report.sensitivity:
            typer.echo(
                f"{row.label:<32} {row.cagr:>+9.2%} {row.sharpe:>8.2f} "
                f"{row.max_drawdown:>10.2%} {row.n_trades:>8d} {row.annual_turnover:>9.2f}x"
            )
    typer.echo("-" * 98)


@app.command()
def backtest(
    mode: Annotated[
        BacktestMode | None,
        typer.Option(
            "--mode",
            "-m",
            help="Modo do backtest: long_only | hedge_bova11 (Portable Alpha) | long_short.",
        ),
    ] = None,
    rebalance_days: Annotated[
        int | None,
        typer.Option("--rebalance-days", "-r", help="Cadência em pregões (padrão: settings.yaml)."),
    ] = None,
    cost_bps: Annotated[
        float | None,
        typer.Option(
            "--cost-bps",
            help="Sobrescreve custo round-trip em bps para todos os ativos (teste de estresse).",
        ),
    ] = None,
    sensitivity: Annotated[
        bool,
        typer.Option(
            "--sensitivity/--no-sensitivity",
            help="Executa grade de sensibilidade (custos 10/20/30 bps e cadências 10/15/20d).",
        ),
    ] = False,
    ticker: Annotated[
        list[str] | None,
        typer.Option("--ticker", "-t", help="Filtra subconjunto de ativos tradable."),
    ] = None,
    config_dir: Annotated[
        Path | None,
        typer.Option("--config-dir", help="Diretório contendo settings.yaml e universe.yaml."),
    ] = None,
) -> None:
    """Executa backtest walk-forward quinzenal com lag D+1 e custos reais."""
    base_dir = config_dir.parent if config_dir is not None else Path.cwd()
    settings, universe = load_config(config_dir)

    report, json_path, md_path = execute_backtest(
        settings=settings,
        universe=universe,
        base_dir=base_dir,
        rebalance_days=rebalance_days,
        cost_override_bps=cost_bps,
        tickers=ticker,
        include_sensitivity=sensitivity,
        mode=mode,
    )

    _print_backtest_summary(report)
    typer.echo(f"Resumo Markdown salvo em: {md_path}")
    typer.echo(f"Diagnóstico JSON salvo em: {json_path}\n")


@app.command()
def report(
    as_of: Annotated[
        str | None,
        typer.Option("--as-of", help="Data do snapshot (YYYY-MM-DD). Padrão: mais recente."),
    ] = None,
    pdf: Annotated[
        bool,
        typer.Option("--pdf/--no-pdf", help="Compila PDF editorial via WeasyPrint além do .md."),
    ] = True,
    config_dir: Annotated[
        Path | None,
        typer.Option("--config-dir", help="Diretório contendo settings.yaml e universe.yaml."),
    ] = None,
) -> None:
    """Gera o relatório quinzenal sóbrio em Markdown e PDF (WeasyPrint)."""
    base_dir = config_dir.parent if config_dir is not None else Path.cwd()
    settings, universe = load_config(config_dir)

    try:
        snapshot, paths = execute_report(
            settings=settings,
            universe=universe,
            base_dir=base_dir,
            as_of_date=as_of,
            generate_pdf=pdf,
        )
    except RuntimeError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=1) from exc

    typer.echo(f"\nRelatório quinzenal gerado ({snapshot.as_of_date}):")
    typer.echo(f"  Markdown : {paths.markdown_path}")
    if paths.pdf_path:
        typer.echo(f"  PDF      : {paths.pdf_path}")
    typer.echo("")


@app.command()
def run(
    force: Annotated[
        bool,
        typer.Option("--force", help="Ignora cache Parquet e baixa séries completas novamente."),
    ] = False,
    as_of: Annotated[
        str | None,
        typer.Option("--as-of", help="Data de corte causal (YYYY-MM-DD). Padrão: último pregão."),
    ] = None,
    pdf: Annotated[
        bool,
        typer.Option("--pdf/--no-pdf", help="Compila PDF editorial via WeasyPrint além do .md."),
    ] = True,
    config_dir: Annotated[
        Path | None,
        typer.Option("--config-dir", help="Diretório contendo settings.yaml e universe.yaml."),
    ] = None,
) -> None:
    """Executa o pipeline quinzenal completo e idempotente: fetch -> analyze -> report."""
    base_dir = config_dir.parent if config_dir is not None else Path.cwd()

    def _on_progress(msg: str, pct: int) -> None:
        typer.echo(f"[{pct:3d}%] {msg}")

    try:
        result = run_full_pipeline(
            base_dir=base_dir,
            config_dir=config_dir,
            force_fetch=force,
            as_of_date=as_of,
            generate_pdf=pdf,
            on_progress=_on_progress,
        )
    except Exception as exc:  # noqa: BLE001
        typer.echo(f"Erro no pipeline: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    typer.echo("\n" + "=" * 78)
    typer.echo(
        f"RADAR CONCLUÍDO ({result.as_of_date})  |  Config: {result.config_hash}  |  "
        f"Coleta: {result.fetch_ok}/{result.fetch_total} OK"
    )
    typer.echo(
        f"Sinais ProfitChart: {result.operavel_count} OPERAVEL | "
        f"{result.monitorar_count} MONITORAR"
    )
    typer.echo(f"Markdown : {result.report_paths.markdown_path}")
    if result.report_paths.pdf_path:
        typer.echo(f"PDF      : {result.report_paths.pdf_path}")
    typer.echo("=" * 78 + "\n")


@app.command()
def ui(
    host: Annotated[
        str | None,
        typer.Option("--host", help="Host local de escuta (padrão: 127.0.0.1)."),
    ] = None,
    port: Annotated[
        int | None,
        typer.Option("--port", "-p", help="Porta local (padrão: settings.yaml -> 8765)."),
    ] = None,
    open_browser: Annotated[
        bool,
        typer.Option("--open/--no-open", help="Abre o navegador automaticamente ao iniciar."),
    ] = True,
    config_dir: Annotated[
        Path | None,
        typer.Option("--config-dir", help="Diretório contendo settings.yaml e universe.yaml."),
    ] = None,
) -> None:
    """Inicia a mini interface local minimalista em http://127.0.0.1:8765."""
    base_dir = config_dir.parent if config_dir is not None else Path.cwd()
    settings, _ = load_config(config_dir)

    bind_host = host if host is not None else settings.ui.host
    bind_port = port if port is not None else settings.ui.port
    url = f"http://{bind_host}:{bind_port}"

    typer.echo(f"Iniciando Radar UI em {url} (Ctrl+C para encerrar)...")
    if open_browser:
        def _open_later() -> None:
            time.sleep(0.8)
            webbrowser.open(url)

        threading.Thread(target=_open_later, daemon=True).start()

    fastapi_app = create_app(base_dir=base_dir, config_dir=config_dir)
    uvicorn.run(fastapi_app, host=bind_host, port=bind_port, log_level="warning")


if __name__ == "__main__":
    app()
