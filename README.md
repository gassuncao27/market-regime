# Radar de Regimes de Mercado no Terminal

Sistema quantitativo enxuto, executado via **CLI**, **agendamento quinzenal (`launchd`/`cron`)** ou **mini interface local minimalista (`radar ui`)**, desenhado para apoiar decisões reais no **ProfitChart (B3)** com **sinal limpo, modelos parcimoniosos e zero ruído visual**.

> **Princípio Operacional:** *"Ficar de fora" é o estado padrão.* O sistema só classifica um ativo como `OPERAVEL` quando a distribuição condicional histórica (com embargo temporal e zero *look-ahead bias*) supera simultaneamente os filtros de amostra mínima, retorno líquido de custos, razão de assimetria de cauda e controle de falsos positivos **Benjamini-Hochberg FDR**.

---

## 1. Metodologia em 4 Camadas

1. **Volatilidade OHLC:** estimador **Yang-Zhang** (fallback causal para Garman-Klass / Close-to-Close) em `10d`, `20d` e `60d`, razão `vol_10d / vol_60d` e percentil rolling de 252 pregões (`COMPRESSED`, `NORMAL`, `STRESSED`).
2. **Estrutura de Range vs. Tendência:** **Kaufman Efficiency Ratio**, **Lo-MacKinlay Variance Ratio**, posição Donchian de 60 pregões e **Z-Score Robusto** (mediana + MAD).
3. **Detecção de Regime:** matriz determinística (`TREND_UP`/`TREND_DOWN`/`RANGE` × volatilidade) + **modelo probabilístico de 2 estados (Calmo vs. Estresse)** via EM determinístico e filtro de Hamilton em janela expansiva 100% causal.
4. **Motor de Assimetria, FDR, Câmbio & Sizing:** retornos futuros `10d`/`20d` com embargo de 20 pregões e espaçamento mínimo de 10 pregões, teste não-paramétrico Wilcoxon + Mann-Whitney U, controle **FDR** restrito aos ativos `tradable`, correlação cambial rolling estritamente causal **`fx_corr_60d`** (retornos log de 5 pregões contra `WDOFUT`), **vol-target sizing nocional** com **teto de concentração por classe (`50%`)** antes do teto global (`100%`) e nível de invalidação estatística.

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
| `.venv/bin/radar backtest` | Roda simulação *walk-forward* quinzenal com lag `D+1`, custos por classe, teto de 50%/classe e CDI oficial (`--mode long_only` ou `--mode hedge_bova11`, `--sensitivity`). |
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
- **Ações individuais:** `Atualizar Dados`, `Analisar Regimes`, `Rodar Backtest` (seletor compacto `Long-Only` vs. `Hedge 100% BOVA11`), `Gerar Relatório` (com trava contra execuções concorrentes).
- **Último Sinal da Quinzena:** resumo macro, quebra de alocação por bloco (`Ações BR` / `BDRs` / `ETFs-Juros` / `Caixa`), filtro segmentado por classe (`Todos | Ações BR | BDRs | Futuros/ETFs`), badges de classe e leitura causal de **`FX 60d`**.
- **Curva de Capital Interativa:** modal SVG comparando o Radar (com CDI oficial no caixa) contra `BOVA11`, `IVVB11` e `CDI`.
- **Upload drag-and-drop de CSV do ProfitChart** com validação imediata antes de salvar em `data/manual/`.
- **Estante de Relatórios:** visualização **dentro da própria interface** (abas **PDF** e **Markdown**) ou abertura em nova aba.

---

## 5. Universo ProfitChart (54 Ativos) e Fontes de Dados

O universo em [`config/universe.yaml`](./config/universe.yaml) reúne **54 ativos** (**47 operáveis no ProfitChart** + **7 macro globais**), separando `ticker_profit` de `ticker_data`:

- **12 Ações Líquidas Brasil (`br_equity`):** `PETR4`, `VALE3`, `ITUB4`, `BBDC4`, `BBAS3`, `WEGE3`, `B3SA3`, `PRIO3`, `EQTL3`, `SUZB3`, `RENT3`, `ABEV3`.
- **20 BDRs Líquidos EUA na B3 (`br_bdr`, custo 20 bps, teto 50%/classe):** `NVDC34`, `AAPL34`, `MSFT34`, `GOGL34`, `AMZO34`, `M1TA34`, `TSLA34`, `NFLX34`, `ORCL34`, `TSMC34`, `A1MD34`, `AVGO34`, `MUTC34`, `ITLC34`, `MELI34`, `ROXO34`, `XPBR31`, `BERK34`, `JPMC34`, `LILY34`.
- **15 Futuros, ETFs e Juros B3 (`br_future`, `br_rates`, `br_etf`, `commodity_future`):** `WINFUT`, `WDOFUT`, `WSPFUT`, `BITFUT`, `IMAB11`, `B5P211`, `IRFM11`, `BOVA11`, `SMAL11`, `IVVB11`, `NASD11`, `GOLD11`, `CCMFUT`, `ICFFUT`, `SJC`.
- **7 Contexto Macro Global (`macro_context`, somente leitura):** `VIX`, `US10Y`, `DXY`, `BRENT`, `GOLD`, `HYG`, `EWZ`.

### Prioridade de Fontes
1. **CSV nativo do ProfitChart** (`data/manual/<TICKER>.csv`, suportando `;` e vírgula decimal `,` — ideal para futuros contínuos puros como `WINFUT`, `WDOFUT`, `CCMFUT`).
2. **API Dados de Mercado** (opcional, configurando `ENDPOINT` e `TOKEN` no `.env` local — nunca versionado; fornece preços B3 ajustados e CDI diário oficial via `/macro/cdi-daily`, com guarda automática contra splits não ajustados em BDRs).
3. **`yfinance` ajustado** (fallback automático gratuito e séries globais/proxies).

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
