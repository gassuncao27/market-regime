"""Ingestão resiliente de séries OHLCV (yfinance + CSV ProfitChart) com cache Parquet."""

from __future__ import annotations

import csv
import io
import re
import time
import unicodedata
from collections.abc import Callable
from datetime import date, timedelta
from pathlib import Path
from typing import Literal

import numpy as np
import pandas as pd
import yfinance as yf
from pydantic import BaseModel

from market_regime.config import AssetConfig, Settings, UniverseConfig
from market_regime.data.dadosdemercado import (
    download_dadosdemercado_quotes,
    load_dadosdemercado_credentials,
)
from market_regime.data.validator import ValidationReport, normalize_ohlcv, validate_ohlcv

DownloaderFn = Callable[[str, str, str | None, int, float], pd.DataFrame]

_OVERLAP_DAYS = 7
_OVERLAP_RTOL = 1e-3
_SPLIT_CORRUPTION_THRESHOLD = 0.75  # salto >75% em 1 dia em BDR indica split não ajustado


def _has_unadjusted_split_artifact(df: pd.DataFrame) -> bool:
    """Detecta saltos anômalos (>75% em 1 pregão) típicos de split/paridade não ajustados."""
    if df.empty or len(df) < 2:
        return False
    rets = df["adj_close"].pct_change().dropna()
    return bool((rets.abs() > _SPLIT_CORRUPTION_THRESHOLD).any())


class FetchResult(BaseModel):
    asset_id: str
    ticker_profit: str
    ticker_data: str
    asset_class: str
    role: str
    ok: bool
    source: Literal["dadosdemercado", "yfinance", "yfinance_proxy", "profitchart_csv", "cache"]
    cache_action: Literal["manual_csv", "full_fetch", "incremental", "up_to_date", "failed"]
    parquet_path: str | None = None
    validation: ValidationReport | None = None
    error: str | None = None


def _strip_accents(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch))


def _parse_br_or_us_number(val: object) -> float:
    """Converte strings numéricas no formato BR (1.234,56 / 12,3M) ou US (1,234.56)."""
    if val is None or (isinstance(val, float) and np.isnan(val)):
        return np.nan
    if isinstance(val, (int, float, np.number)):
        return float(val)

    text = str(val).strip()
    if not text or text in ("-", "--", "N/A", "nan", "NaN"):
        return np.nan

    # Remove símbolos de moeda e espaços
    text = text.replace("R$", "").replace("$", "").replace(" ", "")

    multiplier = 1.0
    suffix_match = re.search(r"([KMBkmb])$", text)
    if suffix_match:
        suffix = suffix_match.group(1).upper()
        multiplier = {"K": 1e3, "M": 1e6, "B": 1e9}[suffix]
        text = text[:-1]

    has_comma = "," in text
    has_dot = "." in text

    if has_comma and has_dot:
        # Se a vírgula vem depois do último ponto -> formato BR (1.234,56)
        if text.rfind(",") > text.rfind("."):
            text = text.replace(".", "").replace(",", ".")
        else:
            # Formato US (1,234.56)
            text = text.replace(",", "")
    elif has_comma:
        # Formato BR sem separador de milhar (123,45)
        text = text.replace(",", ".")

    try:
        return float(text) * multiplier
    except ValueError:
        return np.nan


def parse_profitchart_csv(path: Path) -> pd.DataFrame:
    """Lê CSV diário exportado do ProfitChart (formato BR ';' ou padrão ',') para schema OHLCV."""
    if not path.exists():
        raise FileNotFoundError(f"Arquivo CSV não encontrado: {path}")

    raw_text: str | None = None
    for encoding in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            raw_text = path.read_text(encoding=encoding)
            break
        except UnicodeDecodeError:
            continue

    if raw_text is None or not raw_text.strip():
        raise ValueError(f"Não foi possível decodificar ou arquivo CSV vazio: {path}")

    sample_lines = [line for line in raw_text.splitlines()[:10] if line.strip()]
    sample = "\n".join(sample_lines)
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=";,\t")
        sep = dialect.delimiter
    except csv.Error:
        sep = ";" if sample_lines[0].count(";") >= sample_lines[0].count(",") else ","

    raw_df = pd.read_csv(
        io.StringIO(raw_text),
        sep=sep,
        dtype=str,
        on_bad_lines="skip",
    )
    if raw_df.empty:
        raise ValueError(f"CSV sem linhas válidas: {path}")

    col_aliases = {
        "data": "date",
        "date": "date",
        "datetime": "date",
        "abertura": "open",
        "open": "open",
        "maxima": "high",
        "maximo": "high",
        "high": "high",
        "minima": "low",
        "minimo": "low",
        "low": "low",
        "fechamento": "close",
        "ultimo": "close",
        "close": "close",
        "adj_close": "adj_close",
        "fechamento_ajustado": "adj_close",
        "volume": "volume",
        "vol": "volume",
        "quantidade": "volume",
        "negocios": "volume_fallback",
    }

    renamed: dict[str, str] = {}
    used_targets: set[str] = set()
    for col in raw_df.columns:
        key = _strip_accents(str(col)).strip().lower().replace(" ", "_")
        target = col_aliases.get(key)
        if target and target not in used_targets:
            renamed[col] = target
            used_targets.add(target)

    df = raw_df.rename(columns=renamed)
    if "volume" not in df.columns and "volume_fallback" in df.columns:
        df = df.rename(columns={"volume_fallback": "volume"})

    if "date" not in df.columns or "close" not in df.columns:
        raise ValueError(
            f"CSV do ProfitChart precisa conter colunas de Data e Fechamento ({path.name})."
        )

    # Detecta formato de data (DD/MM/YYYY vs YYYY-MM-DD)
    first_date = str(df["date"].dropna().iloc[0]).strip()
    if re.match(r"^\d{2}/\d{2}/\d{4}", first_date):
        dates = pd.to_datetime(df["date"], dayfirst=True, errors="coerce")
    else:
        dates = pd.to_datetime(df["date"], errors="coerce")

    parsed = pd.DataFrame(index=dates)
    for col in ("open", "high", "low", "close", "adj_close", "volume"):
        if col in df.columns:
            parsed[col] = df[col].map(_parse_br_or_us_number).to_numpy()

    if "adj_close" not in parsed.columns or parsed["adj_close"].isna().all():
        parsed["adj_close"] = parsed["close"]

    return normalize_ohlcv(parsed)


def download_yfinance(
    ticker_data: str,
    start_date: str,
    end_date: str | None = None,
    retries: int = 3,
    backoff_seconds: float = 1.5,
) -> pd.DataFrame:
    """Baixa OHLCV ajustado por splits e proventos via yfinance com retry/backoff."""
    last_err: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            df = yf.download(
                tickers=ticker_data,
                start=start_date,
                end=end_date,
                interval="1d",
                auto_adjust=True,
                actions=False,
                progress=False,
                threads=False,
            )
            norm = normalize_ohlcv(df)
            if not norm.empty:
                return norm
            last_err = ValueError(f"yfinance retornou DataFrame vazio para {ticker_data}.")
        except Exception as exc:  # noqa: BLE001
            last_err = exc

        if attempt < retries and backoff_seconds > 0:
            time.sleep(backoff_seconds * attempt)

    raise RuntimeError(
        f"Falha ao baixar {ticker_data} após {retries} tentativa(s): {last_err}"
    )


def _find_manual_csv(asset: AssetConfig, manual_dir: Path) -> Path | None:
    if not manual_dir.exists():
        return None
    candidates = [
        manual_dir / f"{asset.ticker_profit}.csv",
        manual_dir / f"{asset.ticker_profit.lower()}.csv",
        manual_dir / f"{asset.id}.csv",
        manual_dir / f"{asset.id.lower()}.csv",
    ]
    for path in candidates:
        if path.is_file():
            return path
    return None


def _write_parquet_atomic(df: pd.DataFrame, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(".parquet.tmp")
    df.to_parquet(tmp_path, engine="pyarrow")
    tmp_path.replace(path)


def _overlap_is_consistent(cached: pd.DataFrame, fetched: pd.DataFrame) -> bool:
    """Verifica se preços no overlap batem (detecta provento/split retroativo)."""
    common_idx = cached.index.intersection(fetched.index)
    if common_idx.empty:
        return True
    old_vals = cached.loc[common_idx, "adj_close"].to_numpy(dtype="float64")
    new_vals = fetched.loc[common_idx, "adj_close"].to_numpy(dtype="float64")
    return bool(np.allclose(old_vals, new_vals, rtol=_OVERLAP_RTOL, atol=1e-6, equal_nan=True))


def _is_b3_direct_asset(asset: AssetConfig) -> bool:
    """Identifica ativos listados diretamente na B3 elegíveis à API Dados de Mercado."""
    return (not asset.is_proxy) and asset.ticker_data.upper().endswith(".SA")


def fetch_asset(
    asset: AssetConfig,
    settings: Settings,
    base_dir: Path | None = None,
    force: bool = False,
    downloader: DownloaderFn | None = None,
    reference_date: date | None = None,
) -> FetchResult:
    """Coleta/atualiza série OHLCV de um ativo.

    Ordem de prioridade:
    1. CSV manual exportado do ProfitChart (`data/manual/<TICKER>.csv`).
    2. API Dados de Mercado (ativos B3 `.SA` quando `ENDPOINT` e `TOKEN` estão no `.env`).
    3. `yfinance` (ativos globais/proxies e fallback automático).
    """
    raw_dir = settings.resolve_path("raw_dir", base_dir)
    manual_dir = settings.resolve_path("manual_dir", base_dir)
    parquet_path = raw_dir / f"{asset.id}.parquet"

    use_dadosdemercado = (
        downloader is None
        and _is_b3_direct_asset(asset)
        and load_dadosdemercado_credentials(base_dir) is not None
    )

    source_name: Literal[
        "dadosdemercado", "yfinance", "yfinance_proxy", "profitchart_csv", "cache"
    ]
    if use_dadosdemercado:
        source_name = "dadosdemercado"
        fetch_symbol = asset.ticker_profit

        def dl(
            sym: str,
            start: str,
            end: str | None,
            retries: int,
            backoff: float,
        ) -> pd.DataFrame:
            return download_dadosdemercado_quotes(
                ticker_profit=sym,
                start_date=start,
                end_date=end,
                retries=max(retries, 4),
                backoff_seconds=max(backoff, 2.0),
                base_dir=base_dir,
            )
    else:
        source_name = "yfinance_proxy" if asset.is_proxy else "yfinance"
        fetch_symbol = asset.ticker_data
        dl = downloader if downloader is not None else download_yfinance

    try:
        # 1. Prioridade máxima: CSV exportado manualmente do ProfitChart
        manual_csv = _find_manual_csv(asset, manual_dir)
        if manual_csv is not None:
            df = parse_profitchart_csv(manual_csv)
            _write_parquet_atomic(df, parquet_path)
            validation = validate_ohlcv(
                df, asset, settings, source="profitchart_csv", reference_date=reference_date
            )
            return FetchResult(
                asset_id=asset.id,
                ticker_profit=asset.ticker_profit,
                ticker_data=str(manual_csv.name),
                asset_class=asset.asset_class,
                role=asset.role,
                ok=validation.status != "ERROR",
                source="profitchart_csv",
                cache_action="manual_csv",
                parquet_path=str(parquet_path),
                validation=validation,
                error="; ".join(validation.issues) if validation.issues else None,
            )

        # 2. Cache incremental (se existir e não for --force)
        cache_action: Literal["manual_csv", "full_fetch", "incremental", "up_to_date", "failed"]
        if parquet_path.exists() and not force:
            cached = normalize_ohlcv(pd.read_parquet(parquet_path))
            if not cached.empty:
                last_dt = cached.index[-1].date()
                ref_dt = reference_date if reference_date is not None else date.today()
                if last_dt >= ref_dt:
                    df = cached
                    cache_action = "up_to_date"
                else:
                    inc_start = (last_dt - timedelta(days=_OVERLAP_DAYS)).isoformat()
                    fetched = normalize_ohlcv(
                        dl(
                            fetch_symbol,
                            inc_start,
                            None,
                            settings.data.fetch_retries,
                            settings.data.fetch_backoff_seconds,
                        )
                    )
                    if _overlap_is_consistent(cached, fetched):
                        combined = pd.concat([cached, fetched], axis=0)
                        df = normalize_ohlcv(combined)
                        cache_action = "incremental"
                    else:
                        # Provento/split retroativo detectado -> recarrega série completa
                        df = normalize_ohlcv(
                            dl(
                                fetch_symbol,
                                settings.data.start_date,
                                None,
                                settings.data.fetch_retries,
                                settings.data.fetch_backoff_seconds,
                            )
                        )
                        cache_action = "full_fetch"
            else:
                df = normalize_ohlcv(
                    dl(
                        fetch_symbol,
                        settings.data.start_date,
                        None,
                        settings.data.fetch_retries,
                        settings.data.fetch_backoff_seconds,
                    )
                )
                cache_action = "full_fetch"
        else:
            df = normalize_ohlcv(
                dl(
                    fetch_symbol,
                    settings.data.start_date,
                    None,
                    settings.data.fetch_retries,
                    settings.data.fetch_backoff_seconds,
                )
            )
            cache_action = "full_fetch"

        # Guarda de integridade para BDRs: se a série do Dados de Mercado tiver split/paridade
        # não ajustado (>75% em 1 dia), faz fallback automático para yfinance (auto_adjust=True).
        if (
            use_dadosdemercado
            and asset.asset_class == "br_bdr"
            and _has_unadjusted_split_artifact(df)
        ):
            return fetch_asset(
                asset=asset,
                settings=settings,
                base_dir=base_dir,
                force=True,
                downloader=download_yfinance,
                reference_date=reference_date,
            )

        _write_parquet_atomic(df, parquet_path)
        validation = validate_ohlcv(
            df, asset, settings, source=source_name, reference_date=reference_date
        )
        return FetchResult(
            asset_id=asset.id,
            ticker_profit=asset.ticker_profit,
            ticker_data=fetch_symbol,
            asset_class=asset.asset_class,
            role=asset.role,
            ok=validation.status != "ERROR",
            source=source_name,
            cache_action=cache_action,
            parquet_path=str(parquet_path),
            validation=validation,
            error="; ".join(validation.issues) if validation.issues else None,
        )
    except LookupError:
        # Ticker B3 não encontrado no Dados de Mercado -> fallback automático para yfinance
        if use_dadosdemercado:
            return fetch_asset(
                asset=asset,
                settings=settings,
                base_dir=base_dir,
                force=force,
                downloader=download_yfinance,
                reference_date=reference_date,
            )
        raise
    except Exception as exc:  # noqa: BLE001
        return FetchResult(
            asset_id=asset.id,
            ticker_profit=asset.ticker_profit,
            ticker_data=fetch_symbol,
            asset_class=asset.asset_class,
            role=asset.role,
            ok=False,
            source=source_name,
            cache_action="failed",
            parquet_path=str(parquet_path) if parquet_path.exists() else None,
            validation=None,
            error=str(exc),
        )


def fetch_universe(
    settings: Settings,
    universe: UniverseConfig,
    base_dir: Path | None = None,
    force: bool = False,
    tickers: list[str] | None = None,
    downloader: DownloaderFn | None = None,
    reference_date: date | None = None,
) -> list[FetchResult]:
    """Executa coleta e validação para todos os ativos (ou subconjunto selecionado)."""
    assets = universe.filter_assets(tickers)
    results: list[FetchResult] = []
    for asset in assets:
        results.append(
            fetch_asset(
                asset=asset,
                settings=settings,
                base_dir=base_dir,
                force=force,
                downloader=downloader,
                reference_date=reference_date,
            )
        )
    return results
