"""Montagem de contexto editorial e renderização Markdown + HTML/PDF (WeasyPrint)."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, select_autoescape
from pydantic import BaseModel

from market_regime.config import Settings
from market_regime.models.asymmetry import AnalysisSnapshot, AssetSignal

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"

_CLASS_LABELS: list[tuple[str, str]] = [
    ("br_equity", "Ações Líquidas Brasil (B3)"),
    ("br_bdr", "BDRs Líquidos (EUA na B3)"),
    ("br_future", "Futuros Financeiros B3"),
    ("br_rates", "Juros & Inflação Brasil (B3)"),
    ("br_etf", "ETFs de Índice & Macro (B3)"),
    ("commodity_future", "Futuros de Commodities (B3 / Proxies)"),
    ("macro_context", "Contexto Macro Global (Somente Leitura)"),
]

_SHORT_CLASS_LABELS: dict[str, str] = {
    "br_equity": "Ação BR",
    "br_bdr": "BDR",
    "br_future": "Futuro",
    "br_rates": "Juros",
    "br_etf": "ETF",
    "commodity_future": "Commod.",
    "macro_context": "Macro",
}

_MACRO_BENCHMARK_IDS = [
    "WINFUT",
    "WDOFUT",
    "BOVA11",
    "IVVB11",
    "VIX",
    "US10Y",
    "DXY",
    "BRENT",
    "EWZ",
]


class ReportPaths(BaseModel):
    as_of_date: str
    report_dir: str
    markdown_path: str
    pdf_path: str | None = None


def _fmt_pct(val: float | None, decimals: int = 1) -> str:
    if val is None:
        return "—"
    return f"{val * 100:.{decimals}f}%"


def _fmt_signed_pct(val: float | None, decimals: int = 1) -> str:
    if val is None:
        return "—"
    return f"{val * 100:+.{decimals}f}%"


def _fmt_num(val: float | None, decimals: int = 2) -> str:
    if val is None:
        return "—"
    return f"{val:.{decimals}f}"


def _fmt_signed_num(val: float | None, decimals: int = 2) -> str:
    if val is None:
        return "—"
    return f"{val:+.{decimals}f}"


def _fmt_class_short(asset_class: str) -> str:
    return _SHORT_CLASS_LABELS.get(asset_class, asset_class)


def _fmt_price(val: float | None, currency: str = "BRL") -> str:
    if val is None:
        return "—"
    formatted = f"{val:,.2f}" if abs(val) >= 1000 else f"{val:.2f}"
    if currency == "BRL":
        return f"R$ {formatted}"
    if currency == "USD":
        return f"US$ {formatted}"
    return formatted


def _make_jinja_env(autoescape_html: bool) -> Environment:
    env = Environment(
        loader=FileSystemLoader(str(TEMPLATES_DIR)),
        autoescape=select_autoescape(["html", "xml"]) if autoescape_html else False,
        trim_blocks=True,
        lstrip_blocks=True,
    )
    env.filters["pct"] = _fmt_pct
    env.filters["signed_pct"] = _fmt_signed_pct
    env.filters["num"] = _fmt_num
    env.filters["signed_num"] = _fmt_signed_num
    env.filters["class_short"] = _fmt_class_short
    env.filters["price"] = _fmt_price
    return env


def _load_fetch_warnings(outputs_dir: Path) -> list[dict[str, str]]:
    """Carrega avisos de qualidade da última coleta (se existir fetch_status.json)."""
    status_file = outputs_dir / "fetch_status.json"
    if not status_file.exists():
        return []
    try:
        payload = json.loads(status_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []

    warnings: list[dict[str, str]] = []
    for item in payload.get("results", []):
        val = item.get("validation") or {}
        if val.get("status") in ("WARN", "ERROR") or not item.get("ok", True):
            msgs = list(val.get("issues") or []) + list(val.get("warnings") or [])
            if item.get("error"):
                msgs.insert(0, str(item["error"]))
            warnings.append(
                {
                    "ticker_profit": str(item.get("ticker_profit", item.get("asset_id", "?"))),
                    "status": str(val.get("status", "ERROR")),
                    "detail": "; ".join(msgs[:2]) if msgs else "Falha na coleta.",
                }
            )
    return warnings


def build_report_context(
    snapshot: AnalysisSnapshot,
    settings: Settings,
    fetch_warnings: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """Constrói contexto estruturado e pronto para renderização dos templates .md e .html."""
    signals = snapshot.signals
    operaveis = sorted(
        [s for s in signals if s.status == "OPERAVEL"],
        key=lambda x: (x.q_value if x.q_value is not None else 1.0, -(x.suggested_weight)),
    )
    monitorar = sorted(
        [s for s in signals if s.status == "MONITORAR"],
        key=lambda x: (
            0 if x.vol_state == "COMPRESSED" else 1,
            x.raw_p_value if x.raw_p_value is not None else 1.0,
        ),
    )

    # Transições recentes nos últimos 10 pregões (priorizando operáveis e monitoramento)
    status_order = {"OPERAVEL": 0, "MONITORAR": 1, "NEUTRO": 2, "MACRO": 3}
    transicoes = sorted(
        [s for s in signals if s.regime_changed_10d],
        key=lambda x: (status_order.get(x.status, 9), -(x.stress_prob or 0.0)),
    )

    # Fichas detalhadas: todos OPERAVEL + top 6 MONITORAR mais relevantes
    detailed_cards: list[AssetSignal] = list(operaveis) + monitorar[:6]

    # Agrupamento completo do universo por classe
    by_class: dict[str, list[AssetSignal]] = {}
    for sig in signals:
        by_class.setdefault(sig.asset_class, []).append(sig)

    universe_groups: list[dict[str, Any]] = []
    for cls_key, cls_title in _CLASS_LABELS:
        items = by_class.get(cls_key, [])
        if items:
            universe_groups.append(
                {
                    "key": cls_key,
                    "title": cls_title,
                    "signals": items,
                }
            )

    sig_by_id = {s.asset_id: s for s in signals}
    macro_highlights = [sig_by_id[aid] for aid in _MACRO_BENCHMARK_IDS if aid in sig_by_id]

    total_weight = sum(s.suggested_weight for s in operaveis)
    cash_weight = max(0.0, 1.0 - total_weight)

    exp_br_equity = sum(s.suggested_weight for s in operaveis if s.asset_class == "br_equity")
    exp_br_bdr = sum(s.suggested_weight for s in operaveis if s.asset_class == "br_bdr")
    exp_other = sum(
        s.suggested_weight for s in operaveis if s.asset_class not in ("br_equity", "br_bdr")
    )
    allocation_blocks = [
        {"key": "br_equity", "label": "Ações Brasil", "weight": exp_br_equity},
        {"key": "br_bdr", "label": "BDRs EUA", "weight": exp_br_bdr},
        {"key": "other", "label": "ETFs / Juros / Futuros", "weight": exp_other},
        {"key": "cash", "label": "Caixa / CDI", "weight": cash_weight},
    ]

    bdr_count = len(by_class.get("br_bdr", []))
    br_equity_count = len(by_class.get("br_equity", []))

    return {
        "snapshot": snapshot,
        "macro": snapshot.macro,
        "settings": settings,
        "operaveis": operaveis,
        "monitorar": monitorar,
        "transicoes": transicoes,
        "detailed_cards": detailed_cards,
        "universe_groups": universe_groups,
        "macro_highlights": macro_highlights,
        "total_weight": total_weight,
        "cash_weight": cash_weight,
        "allocation_blocks": allocation_blocks,
        "bdr_count": bdr_count,
        "br_equity_count": br_equity_count,
        "fetch_warnings": fetch_warnings or [],
        "css_inline": (TEMPLATES_DIR / "report.css").read_text(encoding="utf-8"),
    }


def render_markdown(context: dict[str, Any]) -> str:
    env = _make_jinja_env(autoescape_html=False)
    template = env.get_template("report.md.j2")
    return template.render(**context)


def render_html(context: dict[str, Any]) -> str:
    env = _make_jinja_env(autoescape_html=True)
    template = env.get_template("report.html.j2")
    return template.render(**context)


def _import_weasyprint() -> Any:
    """Importa WeasyPrint configurando path nativo do Homebrew no macOS se necessário."""
    if sys.platform == "darwin":
        fallback = "/opt/homebrew/lib:/usr/local/lib"
        current = os.environ.get("DYLD_FALLBACK_LIBRARY_PATH", "")
        if "/opt/homebrew/lib" not in current:
            os.environ["DYLD_FALLBACK_LIBRARY_PATH"] = (
                f"{fallback}:{current}" if current else fallback
            )
    try:
        import weasyprint  # type: ignore[import-untyped]
    except OSError as exc:
        raise RuntimeError(
            "Não foi possível carregar as bibliotecas nativas do WeasyPrint (pango/glib/cairo). "
            "No macOS, instale com `brew install pango` e garanta "
            "`DYLD_FALLBACK_LIBRARY_PATH=/opt/homebrew/lib`."
        ) from exc
    return weasyprint


def generate_report(
    snapshot: AnalysisSnapshot,
    settings: Settings,
    base_dir: Path | None = None,
    generate_pdf: bool = True,
) -> ReportPaths:
    """Gera relatório quinzenal idempotente em `reports/YYYY-MM-DD/radar_YYYY-MM-DD.{md,pdf}`."""
    as_of = snapshot.as_of_date
    reports_root = settings.resolve_path("reports_dir", base_dir)
    outputs_dir = settings.resolve_path("outputs_dir", base_dir)
    report_dir = reports_root / as_of
    report_dir.mkdir(parents=True, exist_ok=True)

    fetch_warnings = _load_fetch_warnings(outputs_dir)
    context = build_report_context(snapshot, settings, fetch_warnings=fetch_warnings)

    md_content = render_markdown(context)
    md_path = report_dir / f"radar_{as_of}.md"
    md_tmp = md_path.with_suffix(".md.tmp")
    md_tmp.write_text(md_content, encoding="utf-8")
    md_tmp.replace(md_path)

    pdf_path_str: str | None = None
    if generate_pdf:
        html_content = render_html(context)
        weasyprint = _import_weasyprint()
        pdf_path = report_dir / f"radar_{as_of}.pdf"
        pdf_tmp = pdf_path.with_suffix(".pdf.tmp")
        weasyprint.HTML(string=html_content, base_url=str(TEMPLATES_DIR)).write_pdf(str(pdf_tmp))
        pdf_tmp.replace(pdf_path)
        pdf_path_str = str(pdf_path)

    return ReportPaths(
        as_of_date=as_of,
        report_dir=str(report_dir),
        markdown_path=str(md_path),
        pdf_path=pdf_path_str,
    )
