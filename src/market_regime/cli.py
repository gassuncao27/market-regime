"""Interface de linha de comando do Radar de Regimes de Mercado."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Annotated

import typer

from market_regime import __version__
from market_regime.config import config_hash, load_config
from market_regime.data.fetcher import FetchResult, fetch_universe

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


def _save_fetch_status(results: list[FetchResult], output_path: Path, cfg_hash: str) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "updated_at": datetime.now().isoformat(timespec="seconds"),
        "config_hash": cfg_hash,
        "summary": {
            "total": len(results),
            "ok": sum(1 for r in results if r.validation and r.validation.status == "OK"),
            "warn": sum(1 for r in results if r.validation and r.validation.status == "WARN"),
            "error": sum(
                1 for r in results if not r.validation or r.validation.status == "ERROR"
            ),
        },
        "results": [r.model_dump(mode="json") for r in results],
    }
    output_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")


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

    results = fetch_universe(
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
    status_path = settings.resolve_path("outputs_dir", base_dir) / "fetch_status.json"
    _save_fetch_status(results, status_path, cfg_hash)

    if all(not r.ok for r in results):
        raise typer.Exit(code=1)


if __name__ == "__main__":
    app()
