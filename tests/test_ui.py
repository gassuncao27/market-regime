"""Testes da mini interface local (`radar ui`): API REST, upload CSV, segurança e lock."""

from __future__ import annotations

import json
import time
from pathlib import Path

import yaml
from fastapi.testclient import TestClient

from market_regime.config import AssetConfig, Settings, UniverseConfig
from market_regime.models.asymmetry import (
    AnalysisSnapshot,
    AssetSignal,
    HorizonStats,
    MacroSummary,
)
from market_regime.ui.server import create_app


def _setup_workspace(tmp_path: Path) -> Path:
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
            ),
            AssetConfig(
                id="BERK34",
                ticker_profit="BERK34",
                ticker_data="BERK34.SA",
                name="Berkshire Hathaway BDR",
                asset_class="br_bdr",
                role="tradable",
                currency="BRL",
            ),
            AssetConfig(
                id="VIX",
                ticker_profit="VIX",
                ticker_data="^VIX",
                name="VIX",
                asset_class="macro_context",
                role="macro_context",
                currency="PTS",
            ),
        ]
    )
    (cfg_dir / "settings.yaml").write_text(
        yaml.safe_dump(settings.model_dump(mode="json")), encoding="utf-8"
    )
    (cfg_dir / "universe.yaml").write_text(
        yaml.safe_dump(universe.model_dump(mode="json")), encoding="utf-8"
    )

    snap = AnalysisSnapshot(
        generated_at="2026-12-12T10:00:00",
        as_of_date="2026-12-12",
        config_hash="112233445566",
        macro=MacroSummary(
            as_of_date="2026-12-12",
            total_assets=3,
            tradable_count=2,
            macro_count=1,
            operavel_count=2,
            monitorar_count=0,
            neutro_count=0,
            pct_in_stress=0.5,
            pct_vol_compressed=0.0,
            avg_vol_20d_tradable=0.35,
            regime_changes_10d_count=1,
            exposure_by_class={"br_equity": 0.25, "br_bdr": 0.20},
            headline="Estresse Moderado — 2 assimetrias validadas no ProfitChart.",
        ),
        signals=[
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
                fx_corr_60d=-0.68,
                direction="LONG",
                horizon_10d=HorizonStats(
                    horizon_days=10,
                    n_samples=150,
                    net_median=0.009,
                    asymmetry_ratio=1.45,
                ),
                q_value=0.03,
                status="OPERAVEL",
                suggested_weight=0.25,
                invalidation_price=31.27,
                invalidation_pct=0.10,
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
                fx_corr_60d=0.61,
                direction="LONG",
                horizon_10d=HorizonStats(
                    horizon_days=10,
                    n_samples=64,
                    net_median=0.027,
                    asymmetry_ratio=2.43,
                ),
                q_value=0.005,
                status="OPERAVEL",
                suggested_weight=0.20,
                invalidation_price=149.04,
                invalidation_pct=0.067,
            ),
        ],
    )
    (out_dir / "analysis_2026-12-12.json").write_text(
        json.dumps(snap.model_dump(mode="json")), encoding="utf-8"
    )
    return cfg_dir


def test_ui_serves_static_and_status(tmp_path: Path) -> None:
    cfg_dir = _setup_workspace(tmp_path)
    client = TestClient(create_app(base_dir=tmp_path, config_dir=cfg_dir))

    r_html = client.get("/")
    assert r_html.status_code == 200
    assert "Radar de Regimes" in r_html.text
    assert 'data-bt-mode="long_only"' in r_html.text
    assert 'data-bt-mode="hedge_bova11"' in r_html.text
    assert 'data-class-filter="all"' in r_html.text
    assert 'data-class-filter="br_equity"' in r_html.text
    assert 'data-class-filter="br_bdr"' in r_html.text
    assert 'data-class-filter="other"' in r_html.text

    assert client.get("/static/styles.css").status_code == 200
    r_js = client.get("/static/app.js")
    assert r_js.status_code == 200
    assert "toggleSignalSort" in r_js.text
    assert "sortSignals" in r_js.text

    r_status = client.get("/api/status")
    assert r_status.status_code == 200
    data = r_status.json()
    assert data["universe"]["tradable"] == 2
    assert data["universe"]["br_equity"] == 1
    assert data["universe"]["br_bdr"] == 1
    assert data["universe"]["macro"] == 1
    assert data["analysis"]["as_of_date"] == "2026-12-12"
    assert len(data["analysis"]["operaveis"]) == 2
    by_ticker = {item["ticker_profit"]: item for item in data["analysis"]["operaveis"]}
    assert by_ticker["EQTL3"]["asset_class"] == "br_equity"
    assert by_ticker["EQTL3"]["fx_corr_60d"] == -0.68
    assert by_ticker["BERK34"]["asset_class"] == "br_bdr"
    assert by_ticker["BERK34"]["fx_corr_60d"] == 0.61


def test_ui_csv_upload_validation_and_security(tmp_path: Path) -> None:
    cfg_dir = _setup_workspace(tmp_path)
    client = TestClient(create_app(base_dir=tmp_path, config_dir=cfg_dir))

    valid_csv = (
        "Data;Abertura;Máxima;Mínima;Fechamento;Volume\n"
        "09/12/2026;128.100,00;129.500,50;127.800,00;129.200,25;1,5M\n"
        "10/12/2026;129.200,25;130.000,00;128.900,00;129.850,75;2,3M\n"
    ).encode()

    res_ok = client.post(
        "/api/upload-csv",
        files={"file": ("winfut.csv", valid_csv, "text/csv")},
    )
    assert res_ok.status_code == 200
    body = res_ok.json()
    assert body["filename"] == "WINFUT.csv"
    assert body["n_rows"] == 2
    assert (tmp_path / "data" / "manual" / "WINFUT.csv").exists()

    # Extensão inválida deve ser bloqueada
    res_ext = client.post(
        "/api/upload-csv",
        files={"file": ("script.sh", b"echo hi", "text/plain")},
    )
    assert res_ext.status_code == 400

    # Nome inválido / tentativa maliciosa
    res_bad_name = client.post(
        "/api/upload-csv",
        files={"file": ("bad name!.csv", valid_csv, "text/csv")},
    )
    assert res_bad_name.status_code == 400

    # Conteúdo CSV corrompido sem colunas obrigatórias deve ser rejeitado
    res_corrupt = client.post(
        "/api/upload-csv",
        files={"file": ("BAD.csv", b"colA;colB\n1;2\n", "text/csv")},
    )
    assert res_corrupt.status_code == 400
    assert not (tmp_path / "data" / "manual" / "BAD.csv").exists()


def test_ui_action_report_and_path_traversal_protection(tmp_path: Path) -> None:
    cfg_dir = _setup_workspace(tmp_path)
    client = TestClient(create_app(base_dir=tmp_path, config_dir=cfg_dir))

    # Dispara geração de relatório via API
    r_start = client.post("/api/actions/report")
    assert r_start.status_code == 202
    job_id = r_start.json()["job_id"]

    # Aguarda conclusão da thread de background
    job_state = None
    for _ in range(50):
        jr = client.get(f"/api/jobs/{job_id}")
        assert jr.status_code == 200
        job_state = jr.json()
        if job_state["status"] != "running":
            break
        time.sleep(0.1)

    assert job_state is not None
    assert job_state["status"] == "completed", job_state.get("error")

    # Lista e serve relatórios
    r_list = client.get("/api/reports")
    assert r_list.status_code == 200
    reports = r_list.json()["reports"]
    assert len(reports) == 1
    assert reports[0]["date"] == "2026-12-12"

    r_pdf = client.get(reports[0]["pdf_url"])
    assert r_pdf.status_code == 200
    assert r_pdf.headers["content-type"].startswith("application/pdf")
    assert "inline" in r_pdf.headers.get("content-disposition", "").lower()
    assert r_pdf.content.startswith(b"%PDF-")

    r_md = client.get(reports[0]["md_url"])
    assert r_md.status_code == 200
    assert "EQTL3" in r_md.text
    assert "BERK34" in r_md.text
    assert "BDRs Líquidos (EUA na B3)" in r_md.text
    assert "+0.61" in r_md.text

    # Proteção contra path traversal e arquivos fora da lista permitida
    assert client.get("/api/reports/2026-12-12/..%2F..%2Fconfig%2Fsettings.yaml").status_code in (
        400,
        404,
    )
    assert client.get("/api/reports/invalid-date/radar_2026-12-12.pdf").status_code == 400
    assert client.get("/api/reports/2026-12-12/secrets.env").status_code == 400


def test_ui_backtest_endpoint_returns_404_then_payload(tmp_path: Path) -> None:
    cfg_dir = _setup_workspace(tmp_path)
    client = TestClient(create_app(base_dir=tmp_path, config_dir=cfg_dir))

    assert client.get("/api/backtest").status_code == 404

    sample_bt = {
        "rebalance_days": 10,
        "execution_lag_days": 1,
        "cash_assumption": "Caixa remunerado a 100% CDI",
        "strategy": {
            "start_date": "2017-01-16",
            "end_date": "2026-12-11",
            "total_return": 1.85,
            "cagr": 0.115,
            "annual_vol": 0.12,
            "sharpe": 0.45,
            "max_drawdown": -0.18,
            "n_trades": 200,
        },
        "benchmarks": [],
        "equity_curve": [
            {"date": "2017-01-16", "equity": 1.0, "bova11": 1.0, "ivvb11": 1.0, "cdi": 1.0},
            {"date": "2026-12-11", "equity": 2.85, "bova11": 2.62, "ivvb11": 5.97, "cdi": 2.45},
        ],
    }
    (tmp_path / "data" / "outputs" / "backtest_2026-12-11.json").write_text(
        json.dumps(sample_bt), encoding="utf-8"
    )
    res = client.get("/api/backtest")
    assert res.status_code == 200
    payload = res.json()
    assert len(payload["equity_curve"]) == 2
    assert payload["equity_curve"][-1]["bova11"] == 2.62
