"""Gerador de relatórios quinzenais sóbrios em Markdown e PDF (WeasyPrint)."""

from market_regime.reporting.generator import (
    ReportPaths,
    build_report_context,
    generate_report,
    render_html,
    render_markdown,
)

__all__ = [
    "ReportPaths",
    "build_report_context",
    "generate_report",
    "render_html",
    "render_markdown",
]
