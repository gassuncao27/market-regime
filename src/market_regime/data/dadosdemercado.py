"""Cliente HTTP para a API Dados de Mercado (https://www.dadosdemercado.com.br/api/docs).

Lê `ENDPOINT` e `TOKEN` das variáveis de ambiente ou do arquivo `.env` local (ignorado pelo git).
Nunca registra ou imprime o valor do token em logs ou exceções.
"""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path

import numpy as np
import pandas as pd
import requests

from market_regime.data.validator import normalize_ohlcv

_RATE_LOCK = threading.Lock()
_LAST_REQUEST_TS = 0.0
_MIN_REQUEST_INTERVAL = 0.75  # espaçamento conservador para evitar HTTP 429


def _parse_dotenv(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key:
            values[key] = val
    return values


def load_dadosdemercado_credentials(
    base_dir: Path | None = None,
) -> tuple[str, str] | None:
    """Retorna `(endpoint, token)` se configurados via env ou `.env`, senão `None`."""
    root = base_dir if base_dir is not None else Path.cwd()
    dotenv_vals = _parse_dotenv(root / ".env")

    endpoint = (os.environ.get("ENDPOINT") or dotenv_vals.get("ENDPOINT") or "").strip().rstrip("/")
    token = (os.environ.get("TOKEN") or dotenv_vals.get("TOKEN") or "").strip()

    if not endpoint or not token:
        return None
    return endpoint, token


def _wait_rate_limit(min_interval: float = _MIN_REQUEST_INTERVAL) -> None:
    global _LAST_REQUEST_TS
    with _RATE_LOCK:
        now = time.monotonic()
        elapsed = now - _LAST_REQUEST_TS
        if elapsed < min_interval:
            time.sleep(min_interval - elapsed)
        _LAST_REQUEST_TS = time.monotonic()


def _request_json(
    url: str,
    token: str,
    params: dict[str, str] | None = None,
    retries: int = 4,
    backoff_seconds: float = 2.0,
    timeout: float = 20.0,
) -> list[dict]:
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
    }
    last_err: Exception | None = None
    for attempt in range(1, retries + 1):
        _wait_rate_limit()
        try:
            resp = requests.get(url, headers=headers, params=params, timeout=timeout)
            if resp.status_code == 200:
                payload = resp.json()
                if isinstance(payload, list):
                    return payload
                raise ValueError("Resposta inesperada da API Dados de Mercado (esperado array).")
            if resp.status_code == 429:
                retry_after = resp.headers.get("Retry-After")
                wait = float(retry_after) if retry_after and retry_after.isdigit() else (
                    backoff_seconds * attempt
                )
                last_err = RuntimeError("HTTP 429 (Rate limit) na API Dados de Mercado.")
                if attempt < retries:
                    time.sleep(wait)
                    continue
            elif resp.status_code in (401, 403):
                raise PermissionError(
                    f"Autenticação rejeitada pela API Dados de Mercado (HTTP {resp.status_code}). "
                    "Verifique TOKEN no .env."
                )
            elif resp.status_code == 404:
                raise LookupError(f"Recurso/ticker não encontrado na API Dados de Mercado: {url}")
            else:
                last_err = RuntimeError(f"HTTP {resp.status_code} na API Dados de Mercado.")
        except (PermissionError, LookupError):
            raise
        except Exception as exc:  # noqa: BLE001
            last_err = exc

        if attempt < retries and backoff_seconds > 0:
            time.sleep(backoff_seconds * attempt)

    raise RuntimeError(
        f"Falha ao consultar API Dados de Mercado após {retries} tentativa(s): {last_err}"
    )


def quotes_payload_to_ohlcv(rows: list[dict]) -> pd.DataFrame:
    """Converte resposta JSON `/tickers/:ticker/quotes` em DataFrame OHLCV ajustado canônico.

    Aplica o fator `adj_close / close` sobre `open`, `high` (`max`), `low` (`min`) e `close`
    para eliminar saltos artificiais de proventos/splits no estimador Yang-Zhang.
    """
    if not rows:
        return normalize_ohlcv(pd.DataFrame())

    raw = pd.DataFrame(rows)
    if "date" not in raw.columns or "close" not in raw.columns:
        raise ValueError("Payload de cotações sem colunas obrigatórias `date` e `close`.")

    dates = pd.to_datetime(raw["date"], errors="coerce")
    df = pd.DataFrame(index=dates)
    df["open"] = pd.to_numeric(raw.get("open"), errors="coerce").to_numpy(dtype="float64")
    df["high"] = pd.to_numeric(raw.get("max"), errors="coerce").to_numpy(dtype="float64")
    df["low"] = pd.to_numeric(raw.get("min"), errors="coerce").to_numpy(dtype="float64")
    df["close"] = pd.to_numeric(raw.get("close"), errors="coerce").to_numpy(dtype="float64")
    if "adj_close" in raw.columns:
        df["adj_close"] = pd.to_numeric(raw["adj_close"], errors="coerce").to_numpy(dtype="float64")
    else:
        df["adj_close"] = df["close"].to_numpy(dtype="float64")
    df["volume"] = pd.to_numeric(raw.get("volume"), errors="coerce").to_numpy(dtype="float64")

    # Ajusta OHLC pelo fator contínuo de proventos/splits (adj_close / close)
    valid_factor = (
        df["close"].notna()
        & df["adj_close"].notna()
        & (df["close"] > 0.0)
        & (df["adj_close"] > 0.0)
    )
    factor = pd.Series(1.0, index=df.index, dtype="float64")
    factor.loc[valid_factor] = df.loc[valid_factor, "adj_close"] / df.loc[valid_factor, "close"]

    for col in ("open", "high", "low", "close"):
        df[col] = df[col] * factor

    return normalize_ohlcv(df)


def download_dadosdemercado_quotes(
    ticker_profit: str,
    start_date: str,
    end_date: str | None = None,
    retries: int = 4,
    backoff_seconds: float = 2.0,
    base_dir: Path | None = None,
) -> pd.DataFrame:
    """Baixa histórico diário OHLCV ajustado de um ativo B3 via API Dados de Mercado."""
    creds = load_dadosdemercado_credentials(base_dir)
    if creds is None:
        raise RuntimeError("Credenciais ENDPOINT/TOKEN do Dados de Mercado não configuradas.")
    endpoint, token = creds

    ticker_clean = ticker_profit.strip().upper().removesuffix(".SA")
    url = f"{endpoint}/tickers/{ticker_clean}/quotes"
    params: dict[str, str] = {"period_init": start_date}
    if end_date:
        params["period_end"] = end_date

    rows = _request_json(
        url=url,
        token=token,
        params=params,
        retries=retries,
        backoff_seconds=backoff_seconds,
    )
    norm = quotes_payload_to_ohlcv(rows)
    if norm.empty:
        raise ValueError(f"Dados de Mercado retornou série vazia para {ticker_clean}.")
    return norm


def download_dadosdemercado_cdi(
    start_date: str = "2015-01-01",
    base_dir: Path | None = None,
) -> pd.Series:
    """Baixa série diária oficial do CDI (% ao dia em decimal) via `/macro/cdi-daily`."""
    creds = load_dadosdemercado_credentials(base_dir)
    if creds is None:
        raise RuntimeError("Credenciais ENDPOINT/TOKEN do Dados de Mercado não configuradas.")
    endpoint, token = creds

    rows = _request_json(url=f"{endpoint}/macro/cdi-daily", token=token)
    if not rows:
        raise RuntimeError("Dados de Mercado retornou lista vazia em /macro/cdi-daily.")

    df = pd.DataFrame(rows)
    dates = pd.to_datetime(df["date"], errors="coerce")
    vals = pd.to_numeric(df["value"], errors="coerce").to_numpy(dtype="float64") / 100.0
    series = pd.Series(vals, index=dates, name="cdi_daily", dtype="float64")
    series = series[series.index.notna() & np.isfinite(series)].sort_index()
    series = series[~series.index.duplicated(keep="last")]
    series = series.loc[series.index >= pd.Timestamp(start_date)]
    series.index.name = "date"
    return series
