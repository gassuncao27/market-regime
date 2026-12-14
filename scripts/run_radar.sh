#!/usr/bin/env bash
# Wrapper seguro e idempotente para execução agendada (cron / launchd) do Radar de Regimes.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
LOG_DIR="${PROJECT_DIR}/logs"
mkdir -p "${LOG_DIR}"

DATE_TAG="$(date +%Y-%m-%d)"
LOG_FILE="${LOG_DIR}/radar_${DATE_TAG}.log"

# Garante bibliotecas nativas do WeasyPrint (pango/glib/cairo) no macOS Homebrew
if [[ "$(uname -s)" == "Darwin" ]]; then
  export DYLD_FALLBACK_LIBRARY_PATH="/opt/homebrew/lib:/usr/local/lib:${DYLD_FALLBACK_LIBRARY_PATH:-}"
fi

cd "${PROJECT_DIR}"

{
  echo "============================================================"
  echo "[$(date -Iseconds)] Iniciando execução quinzenal do Radar"
  "${PROJECT_DIR}/.venv/bin/radar" run
  echo "[$(date -Iseconds)] Execução concluída com sucesso."
} >> "${LOG_FILE}" 2>&1
