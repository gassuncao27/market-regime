"""Servidor FastAPI ultraleve (127.0.0.1) para a mini interface minimalista `radar ui`."""

from __future__ import annotations

import json
import re
import tempfile
import threading
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles

from market_regime import __version__
from market_regime.config import BacktestMode, config_hash, load_config
from market_regime.data.fetcher import parse_profitchart_csv
from market_regime.pipeline import (
    execute_analyze,
    execute_backtest,
    execute_fetch,
    execute_report,
    find_latest_analysis,
    load_analysis_snapshot,
    run_full_pipeline,
)

STATIC_DIR = Path(__file__).resolve().parent / "static"

ActionName = Literal["run", "fetch", "analyze", "backtest", "report"]

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_REPORT_FILE_RE = re.compile(r"^[A-Za-z0-9_.-]+\.(pdf|md)$")
_CSV_NAME_RE = re.compile(r"^[A-Za-z0-9_-]+\.csv$", re.IGNORECASE)
_MAX_CSV_BYTES = 20 * 1024 * 1024  # 20 MB


class _JobManager:
    """Controlador simples de tarefas em background com trava contra execução concorrente."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._jobs: dict[str, dict[str, Any]] = {}
        self._active_job_id: str | None = None

    def start(self, action: ActionName, worker_fn: Any) -> dict[str, Any]:
        with self._lock:
            if self._active_job_id is not None:
                active = self._jobs.get(self._active_job_id)
                if active and active["status"] == "running":
                    raise HTTPException(
                        status_code=409,
                        detail=(
                            f"Já existe uma ação em andamento ({active['action']}). "
                            "Aguarde finalizar."
                        ),
                    )

            job_id = uuid.uuid4().hex[:10]
            job: dict[str, Any] = {
                "job_id": job_id,
                "action": action,
                "status": "running",
                "progress": 5,
                "message": f"Iniciando `{action}`...",
                "logs": [f"[{datetime.now().strftime('%H:%M:%S')}] Ação `{action}` iniciada."],
                "started_at": datetime.now().isoformat(timespec="seconds"),
                "finished_at": None,
                "result": None,
                "error": None,
            }
            self._jobs[job_id] = job
            self._active_job_id = job_id

        def _runner() -> None:
            def _progress(msg: str, pct: int) -> None:
                with self._lock:
                    job["message"] = msg
                    job["progress"] = pct
                    job["logs"].append(f"[{datetime.now().strftime('%H:%M:%S')}] {msg}")

            try:
                res = worker_fn(_progress)
                with self._lock:
                    job["status"] = "completed"
                    job["progress"] = 100
                    job["result"] = res
                    job["finished_at"] = datetime.now().isoformat(timespec="seconds")
                    job["message"] = f"Ação `{action}` concluída com sucesso."
                    job["logs"].append(
                        f"[{datetime.now().strftime('%H:%M:%S')}] Concluído com sucesso."
                    )
            except Exception as exc:  # noqa: BLE001
                with self._lock:
                    job["status"] = "failed"
                    job["error"] = str(exc)
                    job["finished_at"] = datetime.now().isoformat(timespec="seconds")
                    job["message"] = f"Erro em `{action}`: {exc}"
                    job["logs"].append(f"[{datetime.now().strftime('%H:%M:%S')}] ERRO: {exc}")
            finally:
                with self._lock:
                    if self._active_job_id == job_id:
                        self._active_job_id = None

        thread = threading.Thread(target=_runner, daemon=True)
        thread.start()
        return dict(job)

    def get(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(job_id)
            return dict(job) if job is not None else None

    def active(self) -> dict[str, Any] | None:
        with self._lock:
            if self._active_job_id is None:
                return None
            job = self._jobs.get(self._active_job_id)
            return dict(job) if job is not None else None


def _list_manual_csvs(manual_dir: Path) -> list[str]:
    if not manual_dir.exists():
        return []
    return sorted(
        p.name for p in manual_dir.iterdir() if p.is_file() and p.suffix.lower() == ".csv"
    )


def _list_reports(reports_root: Path) -> list[dict[str, Any]]:
    if not reports_root.exists():
        return []
    editions: list[dict[str, Any]] = []
    for sub in sorted(reports_root.iterdir(), reverse=True):
        if not sub.is_dir() or not _DATE_RE.match(sub.name):
            continue
        pdf_file = sub / f"radar_{sub.name}.pdf"
        md_file = sub / f"radar_{sub.name}.md"
        if not pdf_file.exists() and not md_file.exists():
            continue
        stat_src = pdf_file if pdf_file.exists() else md_file
        has_pdf = pdf_file.exists()
        has_md = md_file.exists()
        editions.append(
            {
                "date": sub.name,
                "pdf_url": f"/api/reports/{sub.name}/{pdf_file.name}" if has_pdf else None,
                "md_url": f"/api/reports/{sub.name}/{md_file.name}" if has_md else None,
                "pdf_size_kb": round(pdf_file.stat().st_size / 1024, 1) if has_pdf else None,
                "updated_at": datetime.fromtimestamp(stat_src.stat().st_mtime).isoformat(
                    timespec="minutes"
                ),
            }
        )
    return editions


def _load_latest_backtest_summary(outputs_dir: Path) -> dict[str, Any] | None:
    if not outputs_dir.exists():
        return None
    files = sorted(outputs_dir.glob("backtest_*.json"))
    if not files:
        return None
    try:
        payload = json.loads(files[-1].read_text(encoding="utf-8"))
        strat = payload.get("strategy", {})
        return {
            "mode": payload.get("mode", "long_only"),
            "mode_label": payload.get("mode_label", "Long-Only"),
            "start_date": strat.get("start_date"),
            "end_date": strat.get("end_date"),
            "cagr": strat.get("cagr"),
            "sharpe": strat.get("sharpe"),
            "max_drawdown": strat.get("max_drawdown"),
            "hit_rate": strat.get("hit_rate"),
            "payoff_ratio": strat.get("payoff_ratio"),
            "n_trades": strat.get("n_trades"),
        }
    except (OSError, json.JSONDecodeError):
        return None


def create_app(
    base_dir: Path | None = None,
    config_dir: Path | None = None,
) -> FastAPI:
    """Cria instância FastAPI isolada (ideal para `radar ui` e `TestClient`)."""
    root = base_dir if base_dir is not None else (config_dir.parent if config_dir else Path.cwd())
    cfg_dir = config_dir if config_dir is not None else (root / "config")
    jobs = _JobManager()

    api = FastAPI(
        title="Radar de Regimes — Painel Minimalista",
        version=__version__,
        docs_url=None,
        redoc_url=None,
    )
    api.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @api.get("/", response_class=HTMLResponse)
    def index() -> HTMLResponse:
        html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
        return HTMLResponse(content=html)

    @api.get("/api/status")
    def get_status() -> dict[str, Any]:
        settings, universe = load_config(cfg_dir)
        cfg_h = config_hash(settings, universe)
        outputs_dir = settings.resolve_path("outputs_dir", root)
        manual_dir = settings.resolve_path("manual_dir", root)
        reports_root = settings.resolve_path("reports_dir", root)

        fetch_info: dict[str, Any] | None = None
        fetch_status_path = outputs_dir / "fetch_status.json"
        if fetch_status_path.exists():
            try:
                raw_fetch = json.loads(fetch_status_path.read_text(encoding="utf-8"))
                fetch_info = {
                    "updated_at": raw_fetch.get("updated_at"),
                    "summary": raw_fetch.get("summary"),
                }
            except (OSError, json.JSONDecodeError):
                fetch_info = None

        latest_analysis: dict[str, Any] | None = None
        snap_path = find_latest_analysis(outputs_dir)
        if snap_path is not None:
            try:
                snap = load_analysis_snapshot(snap_path)
                operaveis = [
                    {
                        "ticker_profit": s.ticker_profit,
                        "name": s.name,
                        "asset_class": s.asset_class,
                        "direction": s.direction,
                        "data_source": s.data_source,
                        "last_close": s.last_close,
                        "currency": s.currency,
                        "suggested_weight": s.suggested_weight,
                        "invalidation_price": s.invalidation_price,
                        "invalidation_pct": s.invalidation_pct,
                        "net_median_10d": s.horizon_10d.net_median if s.horizon_10d else None,
                        "asymmetry_ratio": s.horizon_10d.asymmetry_ratio if s.horizon_10d else None,
                        "q_value": s.q_value,
                        "fx_corr_60d": s.fx_corr_60d,
                        "regime_pt": s.regime_pt,
                    }
                    for s in snap.signals
                    if s.status == "OPERAVEL"
                ]
                total_w = sum(x["suggested_weight"] for x in operaveis)
                latest_analysis = {
                    "as_of_date": snap.as_of_date,
                    "generated_at": snap.generated_at,
                    "macro": snap.macro.model_dump(mode="json"),
                    "total_weight": total_w,
                    "cash_weight": max(0.0, 1.0 - total_w),
                    "operaveis": operaveis,
                }
            except Exception:  # noqa: BLE001
                latest_analysis = None

        return {
            "version": __version__,
            "config_hash": cfg_h,
            "universe": {
                "total": len(universe.assets),
                "tradable": len(universe.tradable_assets()),
                "br_equity": sum(1 for a in universe.assets if a.asset_class == "br_equity"),
                "br_bdr": sum(1 for a in universe.assets if a.asset_class == "br_bdr"),
                "macro": len(universe.macro_assets()),
            },
            "manual_csvs": _list_manual_csvs(manual_dir),
            "fetch": fetch_info,
            "analysis": latest_analysis,
            "backtest": _load_latest_backtest_summary(outputs_dir),
            "reports_count": len(_list_reports(reports_root)),
            "active_job": jobs.active(),
        }

    @api.post("/api/actions/{action}", status_code=202)
    def trigger_action(action: ActionName, mode: BacktestMode | None = None) -> dict[str, Any]:
        settings, universe = load_config(cfg_dir)

        def _worker(progress: Any) -> dict[str, Any]:
            if action == "run":
                res = run_full_pipeline(
                    base_dir=root,
                    config_dir=cfg_dir,
                    generate_pdf=True,
                    on_progress=progress,
                )
                return res.model_dump(mode="json")

            if action == "fetch":
                progress("Baixando e validando séries OHLCV do universo...", 30)
                results = execute_fetch(settings, universe, base_dir=root)
                ok = sum(1 for r in results if r.ok)
                progress(f"Coleta finalizada: {ok}/{len(results)} ativos válidos.", 95)
                return {"total": len(results), "ok": ok}

            if action == "analyze":
                progress("Calculando volatilidade, regimes, assimetria e FDR...", 35)
                snap, out_file = execute_analyze(settings, universe, base_dir=root)
                progress(
                    f"Análise concluída ({snap.macro.operavel_count} operáveis, "
                    f"{snap.macro.monitorar_count} monitorar).",
                    95,
                )
                return {
                    "as_of_date": snap.as_of_date,
                    "operavel_count": snap.macro.operavel_count,
                    "analysis_json": str(out_file),
                }

            if action == "backtest":
                chosen = mode if mode is not None else settings.backtest.mode
                progress(
                    f"Simulando walk-forward ({chosen}) com lag D+1, custos e CDI...",
                    35,
                )
                rep, json_p, md_p = execute_backtest(
                    settings,
                    universe,
                    base_dir=root,
                    include_sensitivity=False,
                    mode=chosen,
                )
                progress(
                    f"Backtest ({rep.mode_label}) concluído: CAGR {rep.strategy.cagr:+.2%}, "
                    f"Sharpe {rep.strategy.sharpe:.2f}, Max DD {rep.strategy.max_drawdown:.2%}.",
                    95,
                )
                return {
                    "mode": rep.mode,
                    "mode_label": rep.mode_label,
                    "cagr": rep.strategy.cagr,
                    "sharpe": rep.strategy.sharpe,
                    "max_drawdown": rep.strategy.max_drawdown,
                    "json_path": str(json_p),
                    "md_path": str(md_p),
                }

            if action == "report":
                progress("Renderizando relatório editorial (Markdown + PDF WeasyPrint)...", 40)
                snap, paths = execute_report(settings, universe, base_dir=root, generate_pdf=True)
                progress(f"Relatório {snap.as_of_date} gerado.", 95)
                return paths.model_dump(mode="json")

            raise HTTPException(status_code=400, detail=f"Ação inválida: {action}")

        return jobs.start(action, _worker)

    @api.get("/api/jobs/{job_id}")
    def get_job(job_id: str) -> dict[str, Any]:
        job = jobs.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Tarefa não encontrada.")
        return job

    @api.post("/api/upload-csv")
    async def upload_profitchart_csv(file: UploadFile = File(...)) -> dict[str, Any]:
        raw_name = Path(file.filename or "").name
        if not raw_name or not _CSV_NAME_RE.match(raw_name):
            raise HTTPException(
                status_code=400,
                detail=(
                    "Nome de arquivo inválido. Use apenas letras, números, '_' ou '-' "
                    "terminando em .csv (ex.: WINFUT.csv)."
                ),
            )

        content = await file.read()
        if not content:
            raise HTTPException(status_code=400, detail="Arquivo CSV vazio.")
        if len(content) > _MAX_CSV_BYTES:
            raise HTTPException(status_code=413, detail="Arquivo CSV excede o limite de 20 MB.")

        settings, _ = load_config(cfg_dir)
        manual_dir = settings.resolve_path("manual_dir", root)
        manual_dir.mkdir(parents=True, exist_ok=True)

        # Valida em arquivo temporário antes de gravar definitivamente em data/manual/
        with tempfile.NamedTemporaryFile(suffix=".csv", delete=False) as tmp:
            tmp.write(content)
            tmp_path = Path(tmp.name)

        try:
            parsed = parse_profitchart_csv(tmp_path)
            if parsed.empty:
                raise ValueError("Nenhuma linha OHLCV válida encontrada no CSV.")
        except Exception as exc:  # noqa: BLE001
            tmp_path.unlink(missing_ok=True)
            raise HTTPException(
                status_code=400,
                detail=f"CSV do ProfitChart inválido: {exc}",
            ) from exc

        normalized_name = raw_name.upper().removesuffix(".CSV") + ".csv"
        dest = (manual_dir / normalized_name).resolve()
        if not dest.is_relative_to(manual_dir.resolve()):
            tmp_path.unlink(missing_ok=True)
            raise HTTPException(status_code=400, detail="Destino de arquivo inválido.")

        dest.write_bytes(content)
        tmp_path.unlink(missing_ok=True)

        return {
            "filename": normalized_name,
            "n_rows": int(len(parsed)),
            "start_date": parsed.index[0].date().isoformat(),
            "end_date": parsed.index[-1].date().isoformat(),
        }

    @api.get("/api/backtest")
    def get_latest_backtest() -> dict[str, Any]:
        settings, _ = load_config(cfg_dir)
        outputs_dir = settings.resolve_path("outputs_dir", root)
        if not outputs_dir.exists():
            raise HTTPException(status_code=404, detail="Nenhum backtest executado ainda.")
        files = sorted(outputs_dir.glob("backtest_*.json"))
        if not files:
            raise HTTPException(status_code=404, detail="Nenhum backtest executado ainda.")
        try:
            return json.loads(files[-1].read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise HTTPException(status_code=500, detail=f"Falha ao ler backtest: {exc}") from exc

    @api.get("/api/reports")
    def list_reports() -> dict[str, Any]:
        settings, _ = load_config(cfg_dir)
        reports_root = settings.resolve_path("reports_dir", root)
        return {"reports": _list_reports(reports_root)}

    @api.get("/api/reports/{report_date}/{filename}")
    def serve_report(report_date: str, filename: str) -> FileResponse:
        if not _DATE_RE.match(report_date) or not _REPORT_FILE_RE.match(filename):
            raise HTTPException(status_code=400, detail="Caminho de relatório inválido.")

        settings, _ = load_config(cfg_dir)
        reports_root = settings.resolve_path("reports_dir", root).resolve()
        target = (reports_root / report_date / filename).resolve()

        if not target.is_relative_to(reports_root) or not target.is_file():
            raise HTTPException(status_code=404, detail="Relatório não encontrado.")

        media_type = (
            "application/pdf" if target.suffix.lower() == ".pdf" else "text/markdown; charset=utf-8"
        )
        return FileResponse(
            path=str(target),
            media_type=media_type,
            filename=target.name,
            content_disposition_type="inline",
        )

    return api
