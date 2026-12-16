"""Testes do gerador de relatórios sóbrios (Markdown + PDF via WeasyPrint) e CLI `radar report`."""

from __future__ import annotations

import json
from pathlib import Path

import yaml
from typer.testing import CliRunner

from market_regime.cli import app
from market_regime.config import AssetConfig, Settings, UniverseConfig
from market_regime.models.asymmetry import (
    AnalysisSnapshot,
    AssetSignal,
    HorizonStats,
    MacroSummary,
)
from market_regime.reporting.generator import (
    build_report_context,
    generate_report,
    render_html,
    render_markdown,
)


def _sample_snapshot(with_operavel: bool = True) -> AnalysisSnapshot:
    signals = [
        AssetSignal(
            asset_id="EQTL3",
            ticker_profit="EQTL3",
            ticker_data="EQTL3.SA",
            name="Equatorial Energia ON",
            asset_class="br_equity",
            role="tradable",
            currency="BRL",
            is_proxy=False,
            data_source="Direta",
            as_of_date="2026-12-12",
            last_close=34.84,
            regime_label="RANGE__NORMAL",
            regime_pt="Lateral/Range + Vol Normal",
            structure_state="RANGE",
            vol_state="NORMAL",
            vol_10d=0.34,
            vol_20d=0.40,
            vol_60d=0.50,
            vol_ratio=0.68,
            vol_pct=0.79,
            er_20=0.08,
            er_60=0.08,
            vr_60=1.46,
            range_pos_60d=0.19,
            z_robust=-0.52,
            stress_prob=0.08,
            stress_state="CALM",
            regime_changed_10d=True,
            fx_corr_60d=-0.68,
            direction="LONG" if with_operavel else "NONE",
            cost_bps=15.0,
            horizon_10d=HorizonStats(
                horizon_days=10,
                n_samples=192,
                median_ret=0.0102,
                mean_ret=0.0142,
                net_median=0.0087 if with_operavel else -0.001,
                net_expectancy=0.0127 if with_operavel else -0.002,
                hit_rate=0.615 if with_operavel else 0.45,
                p10=-0.0499,
                p90=0.0702,
                asymmetry_ratio=1.41 if with_operavel else 0.90,
                p_value=0.0012 if with_operavel else 0.90,
                mwu_p_value=0.105,
            ),
            horizon_20d=HorizonStats(
                horizon_days=20,
                n_samples=192,
                net_median=0.0217,
                hit_rate=0.599,
                asymmetry_ratio=2.07,
                mwu_p_value=0.029,
            ),
            raw_p_value=0.0012 if with_operavel else 0.90,
            q_value=0.032 if with_operavel else 0.95,
            status="OPERAVEL" if with_operavel else "NEUTRO",
            rationale=(
                "Assimetria LONG validada (N=192, med líq +0.87%, razão 1.41x, q=0.032)."
                if with_operavel
                else "Sem assimetria estatística validada após custos e FDR."
            ),
            suggested_weight=0.25 if with_operavel else 0.0,
            invalidation_pct=0.1025 if with_operavel else None,
            invalidation_price=31.27 if with_operavel else None,
        ),
        AssetSignal(
            asset_id="BERK34",
            ticker_profit="BERK34",
            ticker_data="BERK34.SA",
            name="Berkshire Hathaway BDR",
            asset_class="br_bdr",
            role="tradable",
            currency="BRL",
            is_proxy=False,
            data_source="Direta",
            as_of_date="2026-12-12",
            last_close=159.80,
            regime_label="RANGE__STRESSED",
            regime_pt="Lateral/Range + Vol Estressada",
            structure_state="RANGE",
            vol_state="STRESSED",
            vol_10d=0.28,
            vol_20d=0.31,
            vol_60d=0.26,
            vol_ratio=1.08,
            vol_pct=0.88,
            er_20=0.12,
            er_60=0.15,
            vr_60=1.10,
            range_pos_60d=0.35,
            z_robust=-0.40,
            stress_prob=0.72,
            stress_state="STRESS",
            regime_changed_10d=True,
            fx_corr_60d=0.61,
            direction="LONG" if with_operavel else "NONE",
            cost_bps=20.0,
            horizon_10d=HorizonStats(
                horizon_days=10,
                n_samples=64,
                median_ret=0.029,
                mean_ret=0.031,
                net_median=0.027 if with_operavel else -0.001,
                net_expectancy=0.029 if with_operavel else -0.002,
                hit_rate=0.68 if with_operavel else 0.45,
                p10=-0.034,
                p90=0.082,
                asymmetry_ratio=2.43 if with_operavel else 0.90,
                p_value=0.0005 if with_operavel else 0.90,
                mwu_p_value=0.04,
            ),
            raw_p_value=0.0005 if with_operavel else 0.90,
            q_value=0.005 if with_operavel else 0.95,
            status="OPERAVEL" if with_operavel else "NEUTRO",
            rationale=(
                "Assimetria LONG validada (N=64, med líq +2.70%, razão 2.43x, q=0.005)."
                if with_operavel
                else "Sem assimetria estatística validada após custos e FDR."
            ),
            suggested_weight=0.20 if with_operavel else 0.0,
            invalidation_pct=0.067 if with_operavel else None,
            invalidation_price=149.04 if with_operavel else None,
        ),
        AssetSignal(
            asset_id="VIX",
            ticker_profit="VIX",
            ticker_data="^VIX",
            name="CBOE Volatility Index",
            asset_class="macro_context",
            role="macro_context",
            currency="PTS",
            is_proxy=False,
            data_source="Direta",
            as_of_date="2026-12-12",
            last_close=23.25,
            regime_label="RANGE__STRESSED",
            regime_pt="Lateral/Range + Vol Estressada",
            structure_state="RANGE",
            vol_state="STRESSED",
            vol_20d=2.10,
            vol_pct=0.99,
            stress_prob=0.99,
            stress_state="STRESS",
            regime_changed_10d=True,
            status="MACRO",
            rationale="Referência macro global.",
        ),
    ]

    macro = MacroSummary(
        as_of_date="2026-12-12",
        total_assets=3,
        tradable_count=2,
        macro_count=1,
        operavel_count=2 if with_operavel else 0,
        monitorar_count=0,
        neutro_count=0 if with_operavel else 2,
        pct_in_stress=0.67,
        pct_vol_compressed=0.0,
        avg_vol_20d_tradable=0.355,
        regime_changes_10d_count=3,
        exposure_by_class={"br_equity": 0.25, "br_bdr": 0.20} if with_operavel else {},
        headline=(
            "Estresse Moderado — 2 assimetrias validadas no ProfitChart."
            if with_operavel
            else "Estresse Moderado — Sem assimetria estatística validada; preservar caixa."
        ),
    )

    return AnalysisSnapshot(
        generated_at="2026-12-12T09:00:00",
        as_of_date="2026-12-12",
        config_hash="abc123def456",
        macro=macro,
        signals=signals,
    )


def test_generate_report_markdown_and_pdf_idempotent(tmp_path: Path) -> None:
    settings = Settings()
    snap = _sample_snapshot(with_operavel=True)

    paths1 = generate_report(snap, settings, base_dir=tmp_path, generate_pdf=True)
    md_path = Path(paths1.markdown_path)
    pdf_path = Path(paths1.pdf_path or "")

    assert md_path.exists()
    assert pdf_path.exists()
    md_text = md_path.read_text(encoding="utf-8")
    assert "EQTL3" in md_text
    assert "BERK34" in md_text
    assert "31.27" in md_text
    assert "abc123def456" in md_text
    assert "BDRs Líquidos (EUA na B3)" in md_text
    assert "Contexto Macro Global" in md_text
    assert "+0.61" in md_text
    assert "-0.68" in md_text
    assert "BDRs `20.0`" in md_text
    assert "Teto por classe `50%`" in md_text

    # Valida contexto HTML segmentado (bloco BDR + FX 60d + quebra por bloco)
    html_text = render_html(build_report_context(snap, settings))
    assert "BDRs Líquidos (EUA na B3)" in html_text
    assert "class-br_bdr" in html_text
    assert "+0.61" in html_text
    assert "Ações Brasil" in html_text
    assert "BDRs EUA" in html_text

    # Valida assinatura real de PDF gerado pelo WeasyPrint
    pdf_bytes = pdf_path.read_bytes()
    assert pdf_bytes.startswith(b"%PDF-")
    assert len(pdf_bytes) > 5_000

    # Idempotência: reexecutar na mesma data sobrescreve sem deixar arquivos .tmp
    paths2 = generate_report(snap, settings, base_dir=tmp_path, generate_pdf=True)
    assert paths2.markdown_path == paths1.markdown_path
    assert paths2.pdf_path == paths1.pdf_path
    assert not list(Path(paths2.report_dir).glob("*.tmp"))


def test_empty_operaveis_renders_cash_preservation_callout() -> None:
    settings = Settings()
    snap = _sample_snapshot(with_operavel=False)
    ctx = build_report_context(snap, settings)
    md = render_markdown(ctx)
    html = render_html(ctx)

    assert "Nenhuma assimetria estatística validada nesta quinzena" in md
    assert "Nenhuma assimetria estatística validada nesta quinzena" in html


def test_cli_report_command_end_to_end(tmp_path: Path) -> None:
    cfg_dir = tmp_path / "config"
    out_dir = tmp_path / "data" / "outputs"
    cfg_dir.mkdir(parents=True)
    out_dir.mkdir(parents=True)

    settings = Settings()
    universe = UniverseConfig(
        assets=[
            AssetConfig(
                id="EQTL3",
                ticker_profit="EQTL3",
                ticker_data="EQTL3.SA",
                name="Equatorial Energia ON",
                asset_class="br_equity",
                role="tradable",
                currency="BRL",
            )
        ]
    )
    (cfg_dir / "settings.yaml").write_text(
        yaml.safe_dump(settings.model_dump(mode="json")), encoding="utf-8"
    )
    (cfg_dir / "universe.yaml").write_text(
        yaml.safe_dump(universe.model_dump(mode="json")), encoding="utf-8"
    )

    snap = _sample_snapshot(with_operavel=True)
    (out_dir / "analysis_2026-12-12.json").write_text(
        json.dumps(snap.model_dump(mode="json")), encoding="utf-8"
    )

    runner = CliRunner()
    res = runner.invoke(app, ["report", "--config-dir", str(cfg_dir)])
    assert res.exit_code == 0
    assert (tmp_path / "reports" / "2026-12-12" / "radar_2026-12-12.md").exists()
    assert (tmp_path / "reports" / "2026-12-12" / "radar_2026-12-12.pdf").exists()
