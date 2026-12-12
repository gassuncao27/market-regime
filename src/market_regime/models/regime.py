"""Camada 3 — Detecção de Regime Híbrida (Matriz 2x2 + Modelo 2-Estados Causal em NumPy/SciPy)."""

from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.special import logsumexp

from market_regime.config import RegimeConfig, Settings
from market_regime.models.structure import compute_structure_features
from market_regime.models.volatility import compute_volatility_features

_STRUCTURE_PT = {
    "TREND_UP": "Tendência Alta",
    "TREND_DOWN": "Tendência Baixa",
    "RANGE": "Lateral/Range",
}

_VOL_PT = {
    "COMPRESSED": "Vol Comprimida",
    "NORMAL": "Vol Normal",
    "STRESSED": "Vol Estressada",
}

_MIN_VAR = 1e-3
_EM_MAX_ITER = 25
_EM_TOL = 1e-4
_REFIT_STEP = 20
_LOG_2PI = float(np.log(2.0 * np.pi))


def format_regime_pt(regime_label: str | None) -> str:
    """Converte rótulo técnico (ex.: TREND_UP__COMPRESSED) em texto legível para relatórios."""
    if not regime_label or "__" not in str(regime_label):
        return "Indefinido"
    struct, vol = str(regime_label).split("__", maxsplit=1)
    return f"{_STRUCTURE_PT.get(struct, struct)} + {_VOL_PT.get(vol, vol)}"


def _diag_gaussian_logpdf(
    x: np.ndarray,
    mean: np.ndarray,
    var: np.ndarray,
) -> np.ndarray:
    """Log-densidade de Gaussiana diagonal multivariada (x: [..., D], mean/var: [D])."""
    d = mean.shape[0]
    safe_var = np.maximum(var, _MIN_VAR)
    diff = x - mean
    quad = np.sum((diff * diff) / safe_var, axis=-1)
    log_det = np.sum(np.log(safe_var))
    return -0.5 * (d * _LOG_2PI + log_det + quad)


def _fit_two_state_model(
    obs_raw: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Ajusta modelo 2-estados (Calmo vs. Estresse) via EM determinístico em NumPy/SciPy.

    obs_raw: matriz (N, 2) com colunas [|log_return|, log(vol_10d)].
    Retorna: (scaler_mean, scaler_std, means[2,2], vars[2,2], trans_matrix[2,2]).
    Estado 0 = CALM, Estado 1 = STRESS (label switching guard por log-volatilidade).
    """
    scaler_mean = obs_raw.mean(axis=0)
    scaler_std = obs_raw.std(axis=0)
    scaler_std = np.where(scaler_std > 1e-8, scaler_std, 1.0)
    x = (obs_raw - scaler_mean) / scaler_std

    # Inicialização determinística por quantil de log-vol (sem aleatoriedade)
    vol_col = x[:, 1]
    q75 = float(np.quantile(vol_col, 0.75))
    is_high = vol_col >= q75
    if is_high.sum() < 5 or (~is_high).sum() < 5:
        # Fallback caso a série esteja muito plana (ex.: janela flat)
        means = np.array([[-0.3, -0.3], [0.8, 0.8]], dtype="float64")
        variances = np.array([[0.5, 0.5], [1.5, 1.5]], dtype="float64")
        weights = np.array([0.80, 0.20], dtype="float64")
    else:
        means = np.vstack([x[~is_high].mean(axis=0), x[is_high].mean(axis=0)])
        variances = np.vstack(
            [
                np.maximum(x[~is_high].var(axis=0), _MIN_VAR),
                np.maximum(x[is_high].var(axis=0), _MIN_VAR),
            ]
        )
        weights = np.array([float((~is_high).mean()), float(is_high.mean())], dtype="float64")

    prev_ll = -np.inf
    resp = np.zeros((x.shape[0], 2), dtype="float64")
    for _ in range(_EM_MAX_ITER):
        log_p0 = np.log(max(weights[0], 1e-6)) + _diag_gaussian_logpdf(x, means[0], variances[0])
        log_p1 = np.log(max(weights[1], 1e-6)) + _diag_gaussian_logpdf(x, means[1], variances[1])
        stacked = np.column_stack([log_p0, log_p1])
        log_norm = logsumexp(stacked, axis=1)
        ll = float(log_norm.sum())

        resp = np.exp(stacked - log_norm[:, None])
        nk = np.maximum(resp.sum(axis=0), 1e-6)
        weights = np.clip(nk / x.shape[0], 0.05, 0.95)
        weights /= weights.sum()

        for k in range(2):
            means[k] = (resp[:, k : k + 1] * x).sum(axis=0) / nk[k]
            diff = x - means[k]
            variances[k] = np.maximum(
                (resp[:, k : k + 1] * (diff * diff)).sum(axis=0) / nk[k],
                _MIN_VAR,
            )

        if abs(ll - prev_ll) < _EM_TOL:
            break
        prev_ll = ll

    # Label switching guard: Estado 1 (STRESS) tem sempre maior média de log-vol
    # (em caso de empate, maior média de |retorno|).
    if (means[0, 1] > means[1, 1]) or (
        np.isclose(means[0, 1], means[1, 1]) and means[0, 0] > means[1, 0]
    ):
        means = means[[1, 0]]
        variances = variances[[1, 0]]
        resp = resp[:, [1, 0]]

    # Estima matriz de transição Markoviana empírica com prior Dirichlet de persistência
    # (evita oscilação ruidosa dia a dia mantendo parcimônia).
    hard_states = (resp[:, 1] >= 0.5).astype(int)
    prior = np.array([[9.0, 1.0], [1.0, 9.0]], dtype="float64")
    counts = prior.copy()
    if len(hard_states) > 1:
        trans_idx = hard_states[:-1] * 2 + hard_states[1:]
        counts += np.bincount(trans_idx, minlength=4).reshape(2, 2)
    trans = counts / counts.sum(axis=1, keepdims=True)
    # Limita persistência a [0.70, 0.985] para manter responsividade a choques
    trans[0, 0] = float(np.clip(trans[0, 0], 0.70, 0.985))
    trans[0, 1] = 1.0 - trans[0, 0]
    trans[1, 1] = float(np.clip(trans[1, 1], 0.70, 0.985))
    trans[1, 0] = 1.0 - trans[1, 1]

    return scaler_mean, scaler_std, means, variances, trans


def fit_predict_stress_regime(
    log_return: pd.Series,
    vol_10d: pd.Series,
    min_expanding_obs: int = 252,
    refit_step: int = _REFIT_STEP,
) -> pd.Series:
    """Calcula P(Estresse_t | F_t) via filtro de Hamilton + EM em janela expansiva causal.

    Invariante de causalidade:
    - O refit ocorre a cada `refit_step` observações válidas usando estritamente obs[:k+1].
    - Entre refits, avança o filtro recursivo de Hamilton passo a passo sem usar dados futuros.
    """
    n = len(log_return)
    abs_ret = log_return.abs().to_numpy(dtype="float64")
    vol_arr = vol_10d.to_numpy(dtype="float64")
    log_vol = np.log(np.maximum(vol_arr, 1e-6))
    valid_mask = (~np.isnan(abs_ret)) & (~np.isnan(vol_arr))

    stress_prob = np.full(n, np.nan, dtype="float64")
    valid_indices = np.flatnonzero(valid_mask)
    if len(valid_indices) < min_expanding_obs:
        return pd.Series(stress_prob, index=log_return.index, dtype="float64")

    obs_valid = np.column_stack([abs_ret[valid_indices], log_vol[valid_indices]])

    # Parâmetros correntes (sempre ajustados apenas com passado <= k)
    scaler_mean: np.ndarray | None = None
    scaler_std: np.ndarray | None = None
    means: np.ndarray | None = None
    variances: np.ndarray | None = None
    trans: np.ndarray | None = None
    filtered = np.array([0.85, 0.15], dtype="float64")

    for k in range(min_expanding_obs - 1, len(valid_indices)):
        if (k == min_expanding_obs - 1) or ((k - (min_expanding_obs - 1)) % refit_step == 0):
            scaler_mean, scaler_std, means, variances, trans = _fit_two_state_model(
                obs_valid[: k + 1]
            )

        assert scaler_mean is not None
        assert scaler_std is not None
        assert means is not None
        assert variances is not None
        assert trans is not None

        # Passo de previsão do filtro de Hamilton: P(S_t | F_{t-1}) = P(S_{t-1} | F_{t-1}) @ A
        pred = filtered @ trans
        pred = np.clip(pred, 1e-6, 1.0)
        pred /= pred.sum()

        # Passo de atualização com observação atual padronizada causalmente
        x_t = (obs_valid[k] - scaler_mean) / scaler_std
        ll0 = float(_diag_gaussian_logpdf(x_t, means[0], variances[0]))
        ll1 = float(_diag_gaussian_logpdf(x_t, means[1], variances[1]))

        log_post = np.array([np.log(pred[0]) + ll0, np.log(pred[1]) + ll1], dtype="float64")
        log_post -= float(logsumexp(log_post))
        filtered = np.exp(log_post)

        stress_prob[valid_indices[k]] = filtered[1]

    return pd.Series(stress_prob, index=log_return.index, dtype="float64")


def compute_regime_features(
    vol_df: pd.DataFrame,
    struct_df: pd.DataFrame,
    cfg: RegimeConfig | None = None,
) -> pd.DataFrame:
    """Combina Camadas 1 e 2 na Matriz Determinística + Modelo Probabilístico de 2 Estados."""
    rcfg = cfg if cfg is not None else RegimeConfig()
    idx = vol_df.index

    # 1. Matriz determinística interpretável
    regime_label = pd.Series(pd.NA, index=idx, dtype="object")
    valid_matrix = struct_df["structure_state"].notna() & vol_df["vol_state"].notna()
    regime_label.loc[valid_matrix] = (
        struct_df.loc[valid_matrix, "structure_state"].astype(str)
        + "__"
        + vol_df.loc[valid_matrix, "vol_state"].astype(str)
    )

    # 2. Probabilidade filtrada causal de estresse
    stress_prob = fit_predict_stress_regime(
        log_return=vol_df["log_return"],
        vol_10d=vol_df["vol_10d"],
        min_expanding_obs=rcfg.min_expanding_obs,
    )

    stress_state = pd.Series(pd.NA, index=idx, dtype="object")
    valid_stress = stress_prob.notna()
    stress_state.loc[valid_stress] = "CALM"
    stress_state.loc[valid_stress & (stress_prob >= rcfg.stress_prob_threshold)] = "STRESS"

    # 3. Transição de regime nos últimos N pregões (estritamente causal)
    prev_regime = regime_label.shift(1)
    regime_flip = regime_label.notna() & prev_regime.notna() & (regime_label != prev_regime)

    prev_stress = stress_state.shift(1)
    stress_flip = stress_state.notna() & prev_stress.notna() & (stress_state != prev_stress)

    any_transition = (regime_flip | stress_flip).astype(int)
    regime_changed_10d = (
        any_transition.rolling(window=rcfg.transition_lookback_days, min_periods=1).max().gt(0)
    )

    return pd.DataFrame(
        {
            "regime_label": regime_label,
            "stress_prob": stress_prob,
            "stress_state": stress_state,
            "regime_transition": any_transition.astype(bool),
            "regime_changed_10d": regime_changed_10d,
        },
        index=idx,
    )


def compute_asset_features(df: pd.DataFrame, settings: Settings | None = None) -> pd.DataFrame:
    """Pipeline unificado causal das Camadas 1, 2 e 3 para um ativo OHLCV normalizado."""
    cfg = settings if settings is not None else Settings()
    vol_df = compute_volatility_features(df, cfg=cfg.volatility)
    struct_df = compute_structure_features(df, cfg=cfg.structure)
    regime_df = compute_regime_features(vol_df, struct_df, cfg=cfg.regime)

    base = pd.DataFrame({"adj_close": df["adj_close"].astype("float64")}, index=df.index)
    return pd.concat([base, vol_df, struct_df, regime_df], axis=1)
