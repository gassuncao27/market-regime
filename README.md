# Radar de Regimes de Mercado no Terminal

Sistema quantitativo enxuto, executado via **CLI**, **agendamento quinzenal (`launchd`/`cron`)** ou **mini interface local minimalista (`radar ui`)**, desenhado para apoiar decisões reais no **ProfitChart (B3)** com **sinal limpo, modelos parcimoniosos e zero ruído visual**.

> **Princípio Operacional:** *"Ficar de fora" é o estado padrão.* O sistema só classifica um ativo como `OPERAVEL` quando a distribuição condicional histórica (com embargo temporal e zero *look-ahead bias*) supera simultaneamente os filtros de amostra mínima, retorno líquido de custos, razão de assimetria de cauda e controle de falsos positivos **Benjamini-Hochberg FDR**.

---

## 1. Metodologia em 4 Camadas

1. **Volatilidade OHLC:** estimador **Yang-Zhang** (fallback causal para Garman-Klass / Close-to-Close) em `10d`, `20d` e `60d`, razão `vol_10d / vol_60d` e percentil rolling de 252 pregões (`COMPRESSED`, `NORMAL`, `STRESSED`).
2. **Estrutura de Range vs. Tendência:** **Kaufman Efficiency Ratio**, **Lo-MacKinlay Variance Ratio**, posição Donchian de 60 pregões e **Z-Score Robusto** (mediana + MAD).
3. **Detecção de Regime:** matriz determinística (`TREND_UP`/`TREND_DOWN`/`RANGE` × volatilidade) + **modelo probabilístico de 2 estados (Calmo vs. Estresse)** via EM determinístico e filtro de Hamilton em janela expansiva 100% causal.
4. **Motor de Assimetria, FDR & Sizing:** retornos futuros `10d`/`20d` com embargo de 20 pregões e espaçamento mínimo de 10 pregões, teste não-paramétrico Wilcoxon (correção bidirecional 2x) + Mann-Whitney U, controle **FDR** restrito aos ativos `tradable`, **vol-target sizing nocional** com teto de exposição total e nível de invalidação estatística.

Para detalhes completos da arquitetura e premissas, consulte [`PLANO_DO_PROJETO.md`](./PLANO_DO_PROJETO.md) e [`PASSOS_DE_EXECUCAO.md`](./PASSOS_DE_EXECUCAO.md).

---

## 2. Instalação (macOS e Linux)

### Pré-requisitos
- **Python 3.11+**
- **Bibliotecas nativas do WeasyPrint** (para compilação de PDF):
  - **macOS (Homebrew):**
    ```bash
    brew install pango
    ```
    *(O Radar já injeta automaticamente `/opt/homebrew/lib` no `DYLD_FALLBACK_LIBRARY_PATH` em tempo de execução no macOS.)*
  - **Ubuntu / Debian:**
    ```bash
    sudo apt-get install -y libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0 libgdk-pixbuf-2.0-0
    ```

### Setup do ambiente local
```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
```

---

## 3. Uso via Terminal (CLI)

| Comando | O que faz |
| :--- | :--- |
| `.venv/bin/radar run` | **Pipeline completo e idempotente:** `fetch -> analyze -> report` (gera `.md` e `.pdf` em `reports/YYYY-MM-DD/`). |
| `.venv/bin/radar fetch` | Baixa/atualiza séries OHLCV em cache Parquet incremental (`data/raw/`), com detecção automática de splits/proventos retroativos. |
| `.venv/bin/radar analyze` | Executa as 4 camadas causais, aplica FDR nos ativos ProfitChart e grava `data/outputs/analysis_YYYY-MM-DD.json`. |
| `.venv/bin/radar backtest` | Roda simulação *walk-forward* quinzenal com lag `D+1` e custos por classe (`--sensitivity` inclui grade de custos e cadências). |
| `.venv/bin/radar report` | Compila o relatório sóbrio em Markdown e PDF (WeasyPrint) a partir do snapshot mais recente. |
| `.venv/bin/radar ui` | Sobe a **mini interface local minimalista** em `http://127.0.0.1:8765`. |

### Exemplos práticos
```bash
# Fluxo quinzenal completo
.venv/bin/radar run

# Análise histórica em data de corte específica (sem vazamento futuro)
.venv/bin/radar analyze --as-of 2025-06-30 --no-save-features

# Backtest walk-forward com grade de sensibilidade (10/20/30 bps e 10/15/20d)
.venv/bin/radar backtest --sensitivity

# Abrir painel minimalista no navegador
.venv/bin/radar ui --open
```

---

## 4. Mini Interface Minimalista (`radar ui`)

Executando `.venv/bin/radar ui`, o servidor local (`127.0.0.1:8765`, acessível apenas na sua máquina) disponibiliza um painel de comando editorial sem gráficos poluídos:

- **Executar Radar** em 1 clique com status em tempo real e log recolhível.
- **Ações individuais:** `Atualizar Dados`, `Analisar Regimes`, `Rodar Backtest`, `Gerar Relatório` (com trava contra execuções concorrentes).
- **Último Sinal da Quinzena:** resumo macro e lista de códigos ProfitChart `OPERAVEL` (ou aviso explícito de preservação de caixa).
- **Upload drag-and-drop de CSV do ProfitChart** com validação imediata antes de salvar em `data/manual/`.
- **Estante de Relatórios:** abertura em 1 clique das edições em **PDF** e **Markdown**.

---

## 5. Universo ProfitChart e CSVs Nativos da B3

O universo é configurado em [`config/universe.yaml`](./config/universe.yaml) separando `ticker_profit` (código exato no ProfitChart) de `ticker_data` (série de coleta) e dividindo os instrumentos em `role: tradable` e `role: macro_context`.

Para contratos futuros contínuos da B3 (`WINFUT`, `WDOFUT`, `DI1FUT`, `CCMFUT`, `BGIFUT`) ou ETFs de renda fixa (`IMAB11`, `B5P211`, `IRFM11`, que apresentam janelas congeladas no Yahoo Finance), você pode exportar o histórico diário direto do **ProfitChart** em CSV e colocá-lo em `data/manual/<TICKER>.csv` (ou arrastá-lo na mini interface `radar ui`). O pipeline dá prioridade automática ao CSV nativo (suportando `;` e vírgula decimal `,`) e identifica a origem como `ProfitCSV` no relatório.

---

## 6. Agendamento Quinzenal Automático

### macOS (`launchd` — recomendado)
```bash
chmod +x scripts/run_radar.sh
cp scripts/com.marketregime.radar.plist.example ~/Library/LaunchAgents/com.marketregime.radar.plist
# Edite o arquivo copiado substituindo /CAMINHO/PARA/market-regime pelo caminho real
launchctl load ~/Library/LaunchAgents/com.marketregime.radar.plist
```

### Linux / macOS (`cron`)
Consulte [`scripts/crontab.example`](./scripts/crontab.example) e instale com `crontab -e`:
```cron
0 8 1,15 * * /CAMINHO/PARA/market-regime/scripts/run_radar.sh
```

---

## 7. Testes e Qualidade

```bash
.venv/bin/pytest
.venv/bin/ruff check src tests
```

Todos os dados locais (`data/`, `reports/`, `logs/`, `.venv/`, `*.csv`, `*.parquet`, `*.pdf`) estão protegidos no [`.gitignore`](./.gitignore) para uso seguro em repositório público.
