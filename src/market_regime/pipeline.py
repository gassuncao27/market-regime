"""Orquestração compartilhada e idempotente do pipeline completo (CLI + Mini UI)."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel

from market_regime.backtest.walkforward import (
    BacktestReport,
    format_backtest_markdown,
    run_backtest,
)
from market_regime.config import BacktestMode, Settings, UniverseConfig, config_hash, load_config
from market_regime.data.cdi import fetch_and_cache_cdi
from market_regime.data.fetcher import FetchResult, fetch_universe
from market_regime.models.asymmetry import AnalysisSnapshot, analyze_universe
from market_regime.reporting.generator import ReportPaths, generate_report

ProgressCallback = Callable[[str, int], None]


class PipelineResult(BaseModel):
    as_of_date: str
    config_hash: str
    fetch_ok: int
    fetch_total: int
    operavel_count: int
    monitorar_count: int
    analysis_json_path: str
    report_paths: ReportPaths


def save_fetch_status(results: list[FetchResult], output_path: Path, cfg_hash: str) -> None:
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
    tmp = output_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(output_path)


def save_analysis_snapshot(snapshot: AnalysisSnapshot, outputs_dir: Path) -> Path:
    outputs_dir.mkdir(parents=True, exist_ok=True)
    out_file = outputs_dir / f"analysis_{snapshot.as_of_date}.json"
    tmp_file = out_file.with_suffix(".json.tmp")
    tmp_file.write_text(
        json.dumps(snapshot.model_dump(mode="json"), indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    tmp_file.replace(out_file)
    return out_file


def save_backtest_artifacts(report: BacktestReport, outputs_dir: Path) -> tuple[Path, Path]:
    outputs_dir.mkdir(parents=True, exist_ok=True)
    end_dt = report.strategy.end_date
    json_path = outputs_dir / f"backtest_{end_dt}.json"
    md_path = outputs_dir / f"backtest_{end_dt}.md"

    json_tmp = json_path.with_suffix(".json.tmp")
    json_tmp.write_text(
        json.dumps(report.model_dump(mode="json"), indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    json_tmp.replace(json_path)

    md_tmp = md_path.with_suffix(".md.tmp")
    md_tmp.write_text(format_backtest_markdown(report), encoding="utf-8")
    md_tmp.replace(md_path)
    return json_path, md_path


def find_latest_analysis(outputs_dir: Path, as_of_date: str | None = None) -> Path | None:
    if not outputs_dir.exists():
        return None
    if as_of_date is not None:
        exact = outputs_dir / f"analysis_{as_of_date}.json"
        return exact if exact.exists() else None
    candidates = sorted(outputs_dir.glob("analysis_*.json"))
    return candidates[-1] if candidates else None


def load_analysis_snapshot(path: Path) -> AnalysisSnapshot:
    payload = json.loads(path.read_text(encoding="utf-8"))
    return AnalysisSnapshot.model_validate(payload)


def execute_fetch(
    settings: Settings,
    universe: UniverseConfig,
    base_dir: Path,
    force: bool = False,
    tickers: list[str] | None = None,
) -> list[FetchResult]:
    results = fetch_universe(
        settings=settings,
        universe=universe,
        base_dir=base_dir,
        force=force,
        tickers=tickers,
    )
    if results:
        status_path = settings.resolve_path("outputs_dir", base_dir) / "fetch_status.json"
        save_fetch_status(results, status_path, config_hash(settings, universe))
    # Atualiza cache oficial do CDI (Dados de Mercado primário -> BCB SGS secundário)
    fetch_and_cache_cdi(
        raw_dir=settings.resolve_path("raw_dir", base_dir),
        start_date=settings.data.start_date,
        force=force,
        base_dir=base_dir,
    )
    return results


def execute_analyze(
    settings: Settings,
    universe: UniverseConfig,
    base_dir: Path,
    as_of_date: str | None = None,
    tickers: list[str] | None = None,
    save_features: bool = True,
) -> tuple[AnalysisSnapshot, Path]:
    snapshot = analyze_universe(
        settings=settings,
        universe=universe,
        base_dir=base_dir,
        as_of_date=as_of_date,
        tickers=tickers,
        save_features=save_features,
    )
    if not snapshot.signals:
        raise RuntimeError("Nenhum ativo pôde ser analisado. Execute `radar fetch` primeiro.")
    out_file = save_analysis_snapshot(snapshot, settings.resolve_path("outputs_dir", base_dir))
    return snapshot, out_file


def execute_report(
    settings: Settings,
    universe: UniverseConfig,
    base_dir: Path,
    as_of_date: str | None = None,
    generate_pdf: bool = True,
) -> tuple[AnalysisSnapshot, ReportPaths]:
    outputs_dir = settings.resolve_path("outputs_dir", base_dir)
    snap_path = find_latest_analysis(outputs_dir, as_of_date=as_of_date)
    if snap_path is not None:
        snapshot = load_analysis_snapshot(snap_path)
    else:
        snapshot, _ = execute_analyze(
            settings=settings,
            universe=universe,
            base_dir=base_dir,
            as_of_date=as_of_date,
            save_features=True,
        )
    paths = generate_report(
        snapshot=snapshot,
        settings=settings,
        base_dir=base_dir,
        generate_pdf=generate_pdf,
    )
    return snapshot, paths


def execute_backtest(
    settings: Settings,
    universe: UniverseConfig,
    base_dir: Path,
    rebalance_days: int | None = None,
    cost_override_bps: float | None = None,
    tickers: list[str] | None = None,
    include_sensitivity: bool = False,
    mode: BacktestMode | None = None,
) -> tuple[BacktestReport, Path, Path]:
    report = run_backtest(
        settings=settings,
        universe=universe,
        base_dir=base_dir,
        rebalance_days=rebalance_days,
        cost_override_bps=cost_override_bps,
        tickers=tickers,
        include_sensitivity=include_sensitivity,
        mode=mode,
    )
    outputs_dir = settings.resolve_path("outputs_dir", base_dir)
    json_path, md_path = save_backtest_artifacts(report, outputs_dir)
    return report, json_path, md_path


def run_full_pipeline(
    base_dir: Path | None = None,
    config_dir: Path | None = None,
    force_fetch: bool = False,
    as_of_date: str | None = None,
    generate_pdf: bool = True,
    on_progress: ProgressCallback | None = None,
) -> PipelineResult:
    """Executa o fluxo quinzenal completo e idempotente: fetch -> analyze -> report."""
    root = base_dir if base_dir is not None else (config_dir.parent if config_dir else Path.cwd())
    settings, universe = load_config(config_dir or (root / "config"))
    cfg_h = config_hash(settings, universe)

    if on_progress:
        on_progress("Etapa 1/3 — Atualizando séries OHLCV (Parquet / ProfitCSV)...", 15)
    fetch_results = execute_fetch(settings, universe, base_dir=root, force=force_fetch)
    ok_count = sum(1 for r in fetch_results if r.ok)
    if ok_count == 0:
        raise RuntimeError("Falha total na coleta de dados — nenhum ativo válido disponível.")

    if on_progress:
        on_progress("Etapa 2/3 — Calculando regimes, assimetria estatística e filtro FDR...", 55)
    snapshot, analysis_path = execute_analyze(
        settings=settings,
        universe=universe,
        base_dir=root,
        as_of_date=as_of_date,
        save_features=True,
    )

    if on_progress:
        on_progress("Etapa 3/3 — Gerando relatório quinzenal (Markdown + PDF)...", 85)
    report_paths = generate_report(
        snapshot=snapshot,
        settings=settings,
        base_dir=root,
        generate_pdf=generate_pdf,
    )

    if on_progress:
        on_progress("Pipeline quinzenal concluído.", 100)

    return PipelineResult(
        as_of_date=snapshot.as_of_date,
        config_hash=cfg_h,
        fetch_ok=ok_count,
        fetch_total=len(fetch_results),
        operavel_count=snapshot.macro.operavel_count,
        monitorar_count=snapshot.macro.monitorar_count,
        analysis_json_path=str(analysis_path),
        report_paths=report_paths,
    )
