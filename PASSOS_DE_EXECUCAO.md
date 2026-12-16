# Passos de Execução — Radar de Regimes de Mercado

> **Instrução para Agentes de IA:** Leia [`PLANO_DO_PROJETO.md`](./PLANO_DO_PROJETO.md) e este arquivo antes de executar qualquer tarefa. Trabalhe **um passo por vez** (salvo instrução explícita do usuário). Não avance para o próximo passo sem cumprir todos os **Critérios de Aceitação** do passo atual e atualizar os checkboxes abaixo + a seção de Registro de Progresso ao final.

---

## Visão Geral do Progresso

### Fase 1 — Core Quantitativo, ProfitChart (Brasil + Macro/Futuros), Relatórios e Mini UI
- [x] **Passo 1:** Fundação do Projeto, Configuração e Pipeline de Dados Líquidos
- [x] **Passo 2:** Modelos Parcimoniosos de Volatilidade, Range e Detecção de Regime
- [x] **Passo 3:** Motor de Assimetria Estatística, Filtros FDR e Sizing
- [x] **Passo 4:** Backtest Walk-Forward de Sanidade e Diagnóstico Quantitativo
- [x] **Passo 5:** Relatório Quinzenal Sóbrio (Markdown + PDF/WeasyPrint), Mini Interface Minimalista (`radar ui`) e Automação CLI/Cron

### Fase 2 — Expansão para os 20 Principais BDRs Líquidos (B3 / ProfitChart)
- [x] **Passo 2.1:** Universo dos 20 BDRs Líquidos (`br_bdr`), Custos e Validação Empírica de Dados
- [x] **Passo 2.2:** Controle de Concentração por Classe, Diagnóstico Cambial (`fx_corr_60d`) e Backtest Walk-Forward
- [x] **Passo 2.3:** Relatório Quinzenal e Mini UI Segmentados (Brasil vs. BDRs) + Validação Ponta a Ponta. Relatório gerado na interface também.

---

## Passo 1 — Fundação do Projeto, Configuração e Pipeline de Dados Líquidos

**Status:** `[x] Concluído`

### Objetivo
Estruturar o projeto Python limpo, configurar o universo de ativos líquidos operáveis no **ProfitChart (B3)** + referências macro/futuros e construir uma camada de coleta (`yfinance` + suporte opcional a CSV exportado do ProfitChart), validação e cache local incremental em Parquet, acessível via CLI.

### Entregáveis (Arquivos)
- `.gitignore` (ignorar `data/`, `.venv/`, `__pycache__/`, `.pytest_cache/`, `*.pyc`)
- `pyproject.toml` (dependências mínimas: `pandas`, `numpy`, `scipy`, `pyarrow`, `yfinance`, `pyyaml`, `pydantic`, `typer`, `jinja2`, `weasyprint`, `fastapi`, `uvicorn`, `python-multipart`; dev: `pytest`, `ruff`, `httpx`; entrypoint `radar = "market_regime.cli:app"`)
- `config/settings.yaml` (parâmetros de janelas, custos por classe — ações/ETFs vs. futuros, vol-target, thresholds, paths)
- `config/universe.yaml` (universo líquido focado no ProfitChart: Ações BR `.SA`, Futuros Financeiros B3 `WINFUT`/`WDOFUT`/`WSPFUT`/`BITFUT`, Juros/ETFs B3 `IMAB11`/`B5P211`/`IRFM11`/`BOVA11`/`SMAL11`/`IVVB11`/`NASD11`/`GOLD11`, Futuros Commodities `CCMFUT`/`ICFFUT`/`SJC`, e bloco `macro_context` para `^VIX`, `^TNX`, `DX-Y.NYB`, `CL=F`, `GC=F`, `HYG`, `EWZ` — cada ativo com `ticker_profit`, `ticker_data`, `asset_class`, `role`, `is_proxy`)
- `src/market_regime/__init__.py`
- `src/market_regime/config.py` (modelos Pydantic carregando e validando ambos os YAMLs + hash determinístico da configuração)
- `src/market_regime/data/fetcher.py` (download OHLCV via `yfinance` com *retry/backoff*, leitor opcional de CSV exportado do ProfitChart em `data/manual/<ticker_profit>.csv` com prioridade automática quando presente, ajuste de splits/proventos, normalização de índice temporal e cache incremental em `data/raw/<id>.parquet`)
- `src/market_regime/data/validator.py` (validação de qualidade: histórico mínimo, detecção de nulos, preços estagnados/stale, gaps anômalos, `High < Low`, outliers de retorno diário)
- `src/market_regime/cli.py` (comando `radar fetch` com flags `--force` e `--ticker` opcional, imprimindo resumo limpo no terminal com código ProfitChart e origem dos dados)
- `tests/test_data.py`

### Tarefas Técnicas
1. Criar o ambiente virtual local (`.venv`) e instalar o pacote em modo editável (`pip install -e ".[dev]"`).
2. Padronizar o schema de todo DataFrame OHLCV salvo em Parquet: índice `DatetimeIndex` ordenado, sem duplicatas, colunas `open`, `high`, `low`, `close`, `adj_close`, `volume` (`float64`).
3. Suportar importação opcional de CSV diário exportado pelo ProfitChart (`data/manual/<ticker_profit>.csv`, lidando com formato brasileiro `;` e vírgula decimal `,`, além de CSV padrão) para séries contínuas puras da B3 (`WINFUT`, `WDOFUT`, `DI1FUT`, `CCMFUT`, `BGIFUT`).
4. Garantir falha graciosa (*graceful degradation*): se um ativo falhar no download, registrar o erro no relatório de qualidade sem abortar todo o pipeline.
5. Implementar testes unitários com dados sintéticos/mockados para `config.py`, `validator.py`, parser CSV ProfitChart e lógica de cache incremental do `fetcher.py` (sem depender de internet para rodar `pytest`).

### Critérios de Aceitação (Definition of Done)
- [x] `pytest tests/test_data.py` passa 100% offline.
- [x] `ruff check src tests` passa sem erros.
- [x] Execução real de `radar fetch` baixa e armazena o cache Parquet em `data/raw/` para o universo configurado e exibe tabela limpa de status/qualidade no terminal.

---

## Passo 2 — Modelos Parcimoniosos de Volatilidade, Range e Detecção de Regime

**Status:** `[x] Concluído`

### Objetivo
Implementar as Camadas 1, 2 e 3 da metodologia quantitativa com rigor matemático, parcimônia e garantia automatizada de **zero *look-ahead bias***.

### Entregáveis (Arquivos)
- `src/market_regime/models/volatility.py`
- `src/market_regime/models/structure.py`
- `src/market_regime/models/regime.py`
- `tests/test_models.py`
- `tests/test_no_lookahead.py`

### Tarefas Técnicas
1. **Volatilidade (`volatility.py`):**
   - Implementar volatilidade anualizada *Close-to-Close* e estimador OHLC **Yang-Zhang** (com fallback automático para **Garman-Klass** ou Close-to-Close caso o ativo não tenha `open/high/low` válidos, como alguns índices/FX).
   - Calcular `vol_10d`, `vol_20d`, `vol_60d`, `vol_ratio = vol_10d / vol_60d`, e `vol_pct` (percentil rolling de `vol_20d` em janela de 252 pregões, usando exclusivamente passado).
2. **Estrutura de Range vs. Tendência (`structure.py`):**
   - Implementar **Kaufman Efficiency Ratio** (`er_20`, `er_60`).
   - Implementar **Lo-MacKinlay Variance Ratio** rolling (horizonte `q=5` ou `10`, janela `60d`) usando `numpy`/`scipy`.
   - Implementar posição no range Donchian (`range_pos_60d`) e **Z-Score Robusto** (`z_robust`: distância à mediana móvel de 60d normalizada por MAD/volatilidade).
3. **Detecção de Regime (`regime.py`):**
   - Implementar a **Matriz Determinística de Regime**: combina estrutura (`TREND_UP`, `TREND_DOWN`, `RANGE`) × volatilidade (`COMPRESSED`, `NORMAL`, `STRESSED`), gerando `regime_label` claro e legível.
   - Implementar o **Modelo Probabilístico de 2 Estados (Calmo vs. Estresse)** em `numpy`/`scipy` (Mistura Gaussiana 2-estados / filtro recursivo tipo Markov-Switching sobre retorno padronizado e log-volatilidade), ajustado **estritamente em janela expansiva/rolling causal** (sem vazar dados futuros) e com identificação consistente de rótulo (*label switching guard*: o estado de maior variância é sempre `STRESS`).
   - Calcular `stress_prob` ($P(\text{Estresse}_t \mid \mathcal{F}_t)$) e flag booleana `regime_changed_10d` (mudança de regime nos últimos 10 pregões).
4. **Invariante de Causalidade (`tests/test_no_lookahead.py`):**
   - Criar teste que executa todo o pipeline de features e regimes em uma série truncada até a data $T$ e novamente na série completa até $T + 30$, afirmando com `assert_frame_equal` que os valores em todas as datas $\le T$ são **numericamente idênticos**.

### Critérios de Aceitação (Definition of Done)
- [x] `pytest tests/test_models.py tests/test_no_lookahead.py` passa 100%.
- [x] Teste de causalidade prova matematicamente **zero *look-ahead bias*** em todos os estimadores (incluindo o modelo de 2 estados).
- [x] `ruff check src tests` passa sem erros.

---

## Passo 3 — Motor de Assimetria Estatística, Filtros FDR e Sizing

**Status:** `[x] Concluído`

### Objetivo
Transformar os regimes calculados em **sinais acionáveis com evidência estatística real**, controlando falsos positivos via FDR e gerando dimensionamento de posição conservador (*vol-targeting*) + nível de invalidação.

### Entregáveis (Arquivos)
- `src/market_regime/models/asymmetry.py`
- Atualização de `src/market_regime/cli.py` (adicionar comando `radar analyze`)
- `tests/test_asymmetry.py`

### Tarefas Técnicas
1. **Distribuição Condicional Causal (`asymmetry.py`):**
   - Para a data de corte $T$ e o regime atual de cada ativo, coletar ocorrências históricas do mesmo regime **com embargo temporal** ($\le T - 20$ pregões) e subamostragem/espaçamento mínimo (ex.: mínimo de 10 pregões entre eventos) para reduzir autocorrelação de janelas sobrepostas.
   - Calcular para horizontes `10d` (principal/quinzenal) e `20d` (confirmação): `n_samples`, `median_ret`, `mean_ret`, `hit_rate`, `p10`, `p90`, `asymmetry_ratio` (`|p90 / p10|` para long ou `|p10 / p90|` para short), e `net_expectancy` (descontando custo round-trip de `settings.yaml`).
2. **Testes de Significância e Controle de Falsos Positivos:**
   - Calcular $p$-valor via teste não-paramétrico (**Mann-Whitney U** ou **Wilcoxon / Bootstrap de blocos** com seed fixa para reprodutibilidade via `scipy.stats`), avaliando se o retorno condicional líquido difere significativamente de zero / do retorno incondicional.
   - Aplicar correção **Benjamini-Hochberg FDR** (`scipy.stats.false_discovery_control`) exclusivamente sobre o conjunto de ativos `role == "tradable"` (evitando que indicadores `macro_context` distorçam o controle de múltiplos testes), obtendo `q_value`.
3. **Classificação Acionável e Gestão de Risco:**
   - Classificar cada ativo `tradable` em `OPERAVEL`, `MONITORAR` ou `NEUTRO` conforme regras transparentes configuradas em `settings.yaml` (`min_samples`, `max_fdr_q`, `min_asymmetry_ratio`, `min_net_median`). Ativos `macro_context` recebem apenas diagnóstico de regime (sem sinal operacional).
   - Calcular `suggested_weight` (exposição nocional em % do capital — inclusive para futuros) via *vol-targeting* ($\min(\text{peso\_max}, \sigma_{\text{alvo}} / \text{Vol}_{20d})$) e `invalidation_level` (baseado em múltiplo de $\text{Vol}_{10d}$ a partir do último fechamento).
4. **Snapshot e CLI (`radar analyze`):**
   - Persistir resultado estruturado em `data/outputs/analysis_YYYY-MM-DD.json` e `data/processed/<ticker>_features.parquet`.
   - Exibir no terminal um resumo limpo dos sinais `OPERAVEL` e `MONITORAR` (ou mensagem clara de ausência de edge).

### Critérios de Aceitação (Definition of Done)
- [x] `pytest tests/test_asymmetry.py` passa 100% (incluindo testes com série sintética de ruído puro provando que o motor classifica como `NEUTRO` e série com assimetria real provando detecção como `OPERAVEL`).
- [x] `radar analyze` executa sobre os dados reais baixados no Passo 1 e gera `data/outputs/analysis_YYYY-MM-DD.json` válido.
- [x] `ruff check src tests` passa sem erros.

---

## Passo 4 — Backtest Walk-Forward de Sanidade e Diagnóstico Quantitativo

**Status:** `[x] Concluído`

### Objetivo
Validar historicamente se as regras do Radar entregam valor econômico real após custos e sem vazamento futuro, fornecendo métricas honestas de desempenho e sensibilidade antes do uso com capital real.

### Entregáveis (Arquivos)
- `src/market_regime/backtest/walkforward.py`
- Atualização de `src/market_regime/cli.py` (adicionar comando `radar backtest`)
- `tests/test_backtest.py`

### Tarefas Técnicas
1. **Simulador Quinzenal Walk-Forward (`walkforward.py`):**
   - Operar exclusivamente ativos com `role == "tradable"` (ProfitChart), com rebalanceamento a cada `10` pregões úteis (cadência quinzenal) sobre histórico mínimo configurável (ex.: após *burn-in* de 504 pregões para haver amostra histórica suficiente).
   - **Execução realista:** sinal calculado com dados até o fechamento de $D$; entrada executada em $D+1$ (fechamento ou abertura, configurável) com desconto explícito de custo transacional proporcional ao *turnover* (`cost_bps` por classe de ativo em `settings.yaml`).
   - Posição alocada conforme *vol-targeting* nocional do Passo 3 (com limite máximo de exposição total de portfólio, ex.: 100%, mantendo o restante em caixa/CDI ou zero-yield explícito).
2. **Métricas de Diagnóstico:**
   - Calcular e reportar: **CAGR**, **Volatilidade Anualizada**, **Sharpe Ratio**, **Sortino Ratio**, **Max Drawdown**, **Calmar Ratio**, **% do Tempo Alocado** (exposição média), **Número de Operações**, **Hit Rate**, **Payoff Ratio**, **Turnover Anual** e **Impacto Total de Custos**.
   - Comparar contra benchmarks simples (ex.: `BOVA11.SA`, `SPY` ou carteira *equal-weight* do universo).
3. **Sanidade & Robustez:**
   - Suportar modo de verificação rápida de sensibilidade (ex.: testar variação de custos `10/20/30 bps` e horizonte `10d/15d/20d`) para garantir que o resultado não dependa de um único parâmetro frágil.
   - Salvar resumo do backtest em `data/outputs/backtest_YYYY-MM-DD.md` e `.json`.

### Critérios de Aceitação (Definition of Done)
- [x] `pytest tests/test_backtest.py` passa 100% (validando cálculo de custos, lag `D -> D+1`, proteção contra exposição > limite e coerência matemática das métricas).
- [x] `radar backtest` roda de ponta a ponta sobre o universo local em tempo razoável e imprime tabela de diagnóstico clara no terminal + arquivo Markdown de resumo.
- [x] `ruff check src tests` passa sem erros.

---

## Passo 5 — Relatório Quinzenal Sóbrio (Markdown + PDF/WeasyPrint), Mini Interface Minimalista (`radar ui`) e Automação CLI/Cron

**Status:** `[x] Concluído`

### Objetivo
Construir o gerador de relatórios quinzenais (Markdown e PDF com estética editorial limpa via WeasyPrint), entregar uma **mini interface local moderna e minimalista (`radar ui`)** para executar as ações leves do sistema, unificar o pipeline em `radar run`, preparar o agendamento automático (`cron`/`launchd`) e fechar a documentação operacional.

### Entregáveis (Arquivos)
- `src/market_regime/reporting/generator.py`
- `src/market_regime/reporting/templates/report.md.j2`
- `src/market_regime/reporting/templates/report.html.j2`
- `src/market_regime/reporting/templates/report.css`
- `src/market_regime/ui/server.py` (servidor FastAPI local em `127.0.0.1:8765`, endpoints REST leves + lock contra execução simultânea + serving seguro dos relatórios)
- `src/market_regime/ui/static/index.html` (painel de comando minimalista em HTML semântico)
- `src/market_regime/ui/static/styles.css` (estética moderna editorial/suíça, modo claro/escuro sóbrio, tipografia limpa + monospace)
- `src/market_regime/ui/static/app.js` (ações assíncronas, feedback de progresso, drag-and-drop CSV ProfitChart e abertura de relatórios)
- Atualização de `src/market_regime/cli.py` (comandos `radar report`, `radar run` completo/idempotente e `radar ui --port 8765 --open`)
- `scripts/run_radar.sh` (wrapper seguro para cron/launchd com logging)
- `scripts/com.marketregime.radar.plist.example` (template `launchd` para macOS, quinzenal)
- `scripts/crontab.example` (template `cron` quinzenal)
- `README.md` (guia completo de instalação no macOS/Linux, inclusive dependências de sistema do WeasyPrint, uso da CLI, mini interface `radar ui` e rotina operacional quinzenal)
- `tests/test_reporting.py`
- `tests/test_ui.py`

### Tarefas Técnicas
1. **Templates Sóbrios (`report.md.j2`, `report.html.j2`, `report.css`):**
   - Design editorial institucional: fundo branco, tipografia limpa (serif/sans neutra + monospace alinhada à direita para tabelas numéricas), margens generosas (`@page` A4 com cabeçalho e número de página), alto contraste, paleta restrita (preto/cinza carvão + acentos discretos apenas para `OPERAVEL` / `MONITORAR` / `ESTRESSE`).
   - Implementar todas as 5 seções definidas no `PLANO_DO_PROJETO.md`: Resumo Executivo, Transições de Regime, Fichas Detalhadas dos Sinais (destacando o **código ProfitChart** e indicando se a série é direta B3, proxy ou CSV ProfitChart), Painel Completo do Universo (incluindo bloco separado de Contexto Macro Global) e Rodapé de Auditoria.
   - Tratar graciosamente o cenário "zero sinais operáveis" com bloco de destaque claro reforçando preservação de capital.
2. **Compilação PDF via WeasyPrint (`generator.py`):**
   - Gerar `reports/YYYY-MM-DD/radar_YYYY-MM-DD.md` e `reports/YYYY-MM-DD/radar_YYYY-MM-DD.pdf`.
   - Validar que o ambiente local possui as bibliotecas nativas necessárias para o WeasyPrint no macOS (`pango`, `glib`, `cairo` — documentar claramente no `README.md` se precisar de `brew install pango` ou `DYLD_FALLBACK_LIBRARY_PATH`).
3. **Mini Interface Minimalista (`ui/server.py` + `ui/static/`):**
   - Implementar endpoints locais enxutos (`GET /api/status`, `POST /api/actions/{run|fetch|analyze|backtest|report}`, `GET /api/jobs/{id}`, `POST /api/upload-csv`, `GET /api/reports`, `GET /api/reports/{date}/{filename}`) chamando diretamente os módulos Python do projeto, com `asyncio.Lock` / controle de fila simples para impedir tarefas concorrentes e sanitização estrita contra *path traversal*.
   - Construir interface de página única limpa e responsiva em HTML/CSS/JS puros (sem frameworks/build):
     - Cabeçalho minimalista com status do sistema e botão principal **Executar Radar**.
     - Barra discreta de ações leves (`Atualizar Dados`, `Analisar`, `Backtest`, `Gerar Relatório`) com feedback visual calmo e log recolhível.
     - Cartão de resumo da última quinzena (regime macro BR/Global + lista curta de códigos ProfitChart `OPERAVEL` ou estado *Sem Edge*).
     - Dropzone limpa para upload de CSV exportado do ProfitChart direto para `data/manual/` (validando parser imediatamente).
     - Estante de relatórios quinzenais com abertura em 1 clique do **PDF** e **Markdown**.
   - Comando `radar ui` sobe o servidor em `127.0.0.1:8765` (com flag `--open` para abrir o navegador automaticamente).
4. **Pipeline Unificado e Automação (`radar run` + `scripts/`):**
   - `radar run` executa sequencialmente `fetch -> analyze -> report`, com logging limpo e códigos de saída adequados para automação.
   - Garantir idempotência: rodar `radar run` duas vezes no mesmo dia atualiza os artefatos da pasta `reports/YYYY-MM-DD/` sem corromper dados.

### Critérios de Aceitação (Definition of Done)
- [x] `pytest` completo (toda a suíte, incluindo `tests/test_reporting.py` e `tests/test_ui.py`) passa 100%.
- [x] `ruff check src tests` passa sem erros.
- [x] `radar run` executa de ponta a ponta sem intervenção manual, gerando tanto `reports/YYYY-MM-DD/radar_YYYY-MM-DD.md` quanto `reports/YYYY-MM-DD/radar_YYYY-MM-DD.pdf` válidos e legíveis.
- [x] `radar ui` abre a mini interface minimalista em `http://127.0.0.1:8765`, permite acionar as ações leves com feedback de status, aceita upload de CSV ProfitChart e abre os relatórios PDF/Markdown gerados (validado também via testes de API com `TestClient` + proteção contra *path traversal*).
- [x] `README.md` documenta instalação, comandos CLI, uso da mini interface `radar ui`, configuração do universo ProfitChart e ativação do agendamento quinzenal (`launchd` no macOS e `cron`).

---

## Fase 2 — Expansão para BDRs Líquidos (B3 / ProfitChart)

### Passo 2.1 — Universo dos 20 BDRs Líquidos (`br_bdr`), Custos e Validação Empírica de Dados

**Status:** `[x] Concluído`

#### Objetivo
Adicionar a nova classe `br_bdr` com os **20 principais BDRs líquidos da B3/ProfitChart**, custos transacionais conservadores (`20 bps`) e validação empírica real da qualidade das séries históricas (Dados de Mercado + fallback automático para `yfinance` em caso de split não ajustado).

#### Entregáveis (Arquivos)
- Atualização de `src/market_regime/config.py` (`"br_bdr"` em `AssetClass`, `br_bdr: 20.0` em `CostsBpsConfig`, `max_class_exposure: 0.50` em `RiskConfig`)
- Atualização de `config/settings.yaml` (`costs_bps.br_bdr: 20.0` e `risk.max_class_exposure: 0.50`)
- Atualização de `config/universe.yaml` (20 BDRs `tradable` ranqueados por volume financeiro real na B3: `NVDC34`, `AAPL34`, `MSFT34`, `GOGL34`, `AMZO34`, `M1TA34`, `TSLA34`, `NFLX34`, `ORCL34`, `TSMC34`, `A1MD34`, `AVGO34`, `MUTC34`, `ITLC34`, `MELI34`, `ROXO34`, `XPBR31`, `BERK34`, `JPMC34`, `LILY34`)
- Atualização de `src/market_regime/data/fetcher.py` (guarda automática contra splits não ajustados `|ret| > 75%` em BDRs) e `tests/test_data.py`

#### Critérios de Aceitação (Definition of Done)
- [x] `pytest tests/test_data.py` passa 100% validando a classe `br_bdr` e os 20 ativos.
- [x] `ruff check src tests` passa sem erros.
- [x] `radar fetch` baixa e valida todos os 54 ativos (47 ProfitChart + 7 macro) com `0 ERROR` e os 20 BDRs auditados empiricamente em `data/raw/`.

---

### Passo 2.2 — Controle de Concentração por Classe, Diagnóstico Cambial (`fx_corr_60d`) e Backtest Walk-Forward

**Status:** `[x] Concluído`

#### Objetivo
Proteger a carteira contra concentração excessiva em um único bloco (ex.: só Big Tech/Dólar ou só Brasil), expor a sensibilidade cambial causal (`fx_corr_60d`) de cada ativo e validar o ganho (ou custo) real da inclusão dos 20 BDRs via backtest *walk-forward* com CDI no caixa.

#### Entregáveis (Arquivos)
- Atualização de `src/market_regime/models/asymmetry.py` (aplicação do teto `max_class_exposure` por `asset_class` antes do teto global de portfólio + campo `fx_corr_60d: float | None` em `AssetSignal` + resumo de alocação por bloco no `MacroSummary`)
- Atualização de `src/market_regime/backtest/walkforward.py` (garantir respeito ao `max_class_exposure` no rebalanceamento walk-forward)
- Atualização de `tests/test_no_lookahead.py` (provar causalidade estrita da correlação cambial rolling `fx_corr_60d`)
- Atualização de `tests/test_asymmetry.py` e `tests/test_backtest.py` (testar teto por classe `max_class_exposure`, isolamento de custos `br_bdr` e comportamento do portfólio combinado)

#### Tarefas Técnicas
1. **Correlação Cambial Causal (`fx_corr_60d`):** calcular correlação rolling de 60 pregões entre os log-retornos de 5 pregões (semanais, evitando distorção de fechamento assíncrono UTC vs. B3) do ativo e a série do dólar (`WDOFUT` / `BRL=X`) alinhada estritamente em datas `<= as_of_date`, retornando `None` se a série de dólar não estiver disponível (degradação graciosa em testes isolados).
2. **Teto de Exposição por Classe (`max_class_exposure`):** dentro de `apply_fdr_and_classify`, após calcular os pesos individuais por *vol-targeting*, escalar proporcionalmente qualquer `asset_class` cuja soma de pesos `OPERAVEL` ultrapasse `settings.risk.max_class_exposure` (ex.: `50%`) — e em seguida aplicar o teto global `max_portfolio_exposure` (`100%`).
3. **Validação Walk-Forward Empírica:** rodar `radar analyze` e `radar backtest --sensitivity` sobre o universo expandido (47 ativos `tradable` com CDI oficial no caixa) e comparar objetivamente CAGR, Sharpe (ex. CDI), Volatilidade, Max Drawdown, Hit Rate e Payoff contra o baseline da Fase 1.

#### Critérios de Aceitação (Definition of Done)
- [x] `pytest` completo passa 100% (incluindo prova de zero *look-ahead bias* para `fx_corr_60d` e teste unitário do teto por classe `max_class_exposure`).
- [x] `ruff check src tests` passa sem erros.
- [x] `radar analyze` e `radar backtest` executam sobre os 54 ativos reais (47 ProfitChart + 7 macro) e os resultados comparativos Fase 1 vs. Fase 2 ficam registrados na tabela de progresso abaixo.

---

### Passo 2.3 — Relatório Quinzenal e Mini UI Segmentados (Brasil vs. BDRs) + Validação Ponta a Ponta

**Status:** `[x] Concluído`

#### Objetivo
Integrar o bloco de BDRs com total clareza editorial no relatório quinzenal (Markdown + PDF WeasyPrint) e na mini interface (`radar ui`), mantendo zero ruído visual e fechando a documentação atualizada.

#### Entregáveis (Arquivos)
- Atualização de `src/market_regime/reporting/generator.py` (registrar `"br_bdr": "BDRs Líquidos (EUA na B3)"` em `_CLASS_LABELS`, adicionar resumo de alocação por bloco Brasil/BDRs/Futuros-ETFs/Caixa no contexto e incluir custo `br_bdr` na auditoria)
- Atualização de `src/market_regime/reporting/templates/report.md.j2` e `src/market_regime/reporting/templates/report.html.j2` (exibir bloco dedicado de BDRs no painel do universo, `FX 60d` nas fichas/tabelas e quebra de alocação por bloco no Resumo Executivo)
- Atualização de `src/market_regime/ui/server.py`, `src/market_regime/ui/static/index.html`, `styles.css` e `app.js` (expor `asset_class` e `fx_corr_60d` no `/api/status`, adicionar filtro limpo `Todos | Ações BR | BDRs | Futuros/ETFs` no cartão de sinais e exibir contagem de BDRs no resumo do universo)
- Atualização de `README.md`, `tests/test_reporting.py` e `tests/test_ui.py`

#### Tarefas Técnicas
1. **Relatório Sóbrio:** garantir que o PDF gerado pelo WeasyPrint continue limpo, legível e bem paginado com os 46 ativos (sem estourar largura de tabela nem quebrar fichas no meio da página).
2. **Mini UI Minimalista:** adicionar filtro segmentado discreto (mesmo padrão visual do seletor `PDF | Markdown`) no painel de sinais `OPERAVEL` e badge discreto indicando a classe (`Ação BR`, `BDR`, `Futuro`, `ETF`) + leitura de `FX 60d` para BDRs.
3. **Validação End-to-End:** rodar `radar run` completo e confirmar geração limpa de `reports/YYYY-MM-DD/radar_YYYY-MM-DD.{md,pdf}` com os 46 ativos e abertura funcional dentro do visualizador interno da UI.

#### Critérios de Aceitação (Definition of Done)
- [x] `pytest` completo (toda a suíte) passa 100%.
- [x] `ruff check src tests` passa sem erros.
- [x] `radar run` / `radar report` executa de ponta a ponta com os 54 ativos (47 ProfitChart + 7 macro), gerando `.md` e `.pdf` válidos contendo o bloco **BDRs Líquidos (EUA na B3)** e correlação cambial `FX 60d`.
- [x] `radar ui` exibe filtro por classe nos sinais (`Todos | Ações BR | BDRs | Futuros/ETFs`), badges de classe, `FX 60d`, curva de backtest atualizada e geração/visualização interna do novo relatório.
- [x] `README.md` atualizado refletindo o universo expandido (12 Ações BR + 20 BDRs + 15 Futuros/ETFs/Juros + 7 Macro).

---

## Registro de Progresso e Decisões

> **Regra:** Ao finalizar cada passo, o agente deve adicionar uma linha abaixo com a data, resumo do que foi entregue, eventuais decisões técnicas relevantes e confirmação dos testes executados.

| Data | Passo | Status | Resumo / Decisões Técnicas | Testes |
| :--- | :---: | :---: | :--- | :--- |
| 2026-12-12 | 0 | Concluído | Criação de `PLANO_DO_PROJETO.md` e `PASSOS_DE_EXECUCAO.md` com universo adaptado para ProfitChart (Ações BR, Futuros B3, ETFs/Juros B3 + Macro Global) e mini interface minimalista local (`radar ui`) | N/A |
| 2026-12-12 | 1 | Concluído | `.gitignore` robusto para repo público, `pyproject.toml`, `config/settings.yaml` e `universe.yaml` (34 ativos), `config.py`, `validator.py`, `fetcher.py` (cache Parquet incremental com detecção de split/provento retroativo + parser CSV ProfitChart) e CLI `radar fetch`. Ajustes empíricos: `ELET3` → `EQTL3` (404 no Yahoo) e `CL=F` → `BZ=F` (Brent sem fechamento negativo). Nota: `IMAB11`/`B5P211`/`IRFM11` possuem janela flat 2022–2025 no Yahoo (recomendado CSV ProfitChart em `data/manual/`). | `pytest tests/test_data.py` (8 passed), `ruff check` (0 erros), `radar fetch` (34 ativos: 27 OK, 7 WARN, 0 ERROR) |
| 2026-12-12 | 2 | Concluído | Modelos parcimoniosos implementados em `volatility.py` (Yang-Zhang com fallback causal Garman-Klass/Close-to-Close, `vol_ratio`, `vol_pct`), `structure.py` (Kaufman ER, Lo-MacKinlay Variance Ratio, Donchian range, z-score robusto) e `regime.py` (matriz determinística + modelo 2-estados EM + filtro de Hamilton em janela expansiva causal com *label switching guard*). Validado sobre os 34 ativos reais sem `inf`/erros. | `pytest` (22 passed, incluindo 6 testes de zero *look-ahead bias*), `ruff check` (0 erros) |
| 2026-12-12 | 3 | Concluído | Motor de assimetria causal em `asymmetry.py` (distribuição condicional 10d/20d com embargo de 20d e espaçamento mínimo de 10d, teste Wilcoxon com correção 2x para seleção bidirecional, Mann-Whitney U diagnóstico, Benjamini-Hochberg FDR restrito a ativos `tradable`, classificação `OPERAVEL`/`MONITORAR`/`NEUTRO`/`MACRO`, *vol-target sizing* com cap de portfólio e nível de invalidação estatística) + comando CLI `radar analyze` exportando JSON e Parquet de features. | `pytest` (27 passed), `ruff check` (0 erros), `radar analyze` nos 34 ativos reais (`analysis_2026-12-12.json` gerado) |
| 2026-12-12 | 4 | Concluído | Simulador walk-forward causal em `backtest/walkforward.py` (somente `tradable`, rebalanceamento configurável, lag `D+1`, custos por classe proporcionais ao turnover, caixa 0% conservador, comparação com `BOVA11`/`IVVB11`/Equal-Weight e grade de sensibilidade) + CLI `radar backtest` gerando `.md` e `.json`. Resultado real OOS 2017–2026 (10d): CAGR +7.74%, Vol 12.17%, Sharpe 0.67, Max DD -21.85% (vs BOVA11 -46.93%), Hit Rate 54.4%, Payoff 1.50x; sensibilidade revelou forte ganho em cadências 15d (Sharpe 1.40, CAGR +24.66%) e 20d (Sharpe 1.19, CAGR +22.62%). | `pytest` (31 passed), `ruff check` (0 erros), `radar backtest --sensitivity` (`backtest_2026-12-11.md/.json`) |
| 2026-12-14 | 5 | Concluído | Gerador de relatórios editorial sóbrio (`reporting/generator.py` + templates `report.md.j2`, `report.html.j2`, `report.css` com auto-configuração de `DYLD_FALLBACK_LIBRARY_PATH` para WeasyPrint no macOS), pipeline unificado idempotente (`pipeline.py`), mini interface minimalista local (`ui/server.py` + HTML/CSS/JS puros com modo claro/escuro, trava contra concorrência, upload validado de CSV ProfitChart e proteção contra *path traversal*), CLI completa (`radar report`, `radar run`, `radar ui`), scripts `run_radar.sh` / `launchd` / `cron` e `README.md`. | `pytest` (37 passed), `ruff check` (0 erros), `radar run` ponta a ponta (`34/34 OK`, `radar_2026-12-14.md` e `.pdf` gerados) |
| 2026-12-14 | 5+ | Concluído | Melhorias pós-Fase 1: remuneração de caixa ocioso em 100% CDI (`data/cdi.py` com BCB SGS 12 + fallback histórico anual BR, Sharpe em excesso sobre CDI -> CAGR `+12.86%`, Sharpe `0.32`, Max DD `-17.03%` vs BOVA11 `+10.38%` / `0.16` / `-46.93%`), modal com gráfico SVG interativo da curva de capital (`Radar` vs `BOVA11`/`IVVB11`/`CDI`) e visualizador interno de relatórios PDF/Markdown na mini UI. | `pytest` (39 passed), `ruff check` (0 erros) |
| 2026-12-14 | F2-Plan | Concluído | Adição da **Fase 2** (expansão para os 12 principais BDRs líquidos na B3/ProfitChart, teto por classe, correlação cambial causal `fx_corr_60d` e segmentação no relatório/UI) em `PLANO_DO_PROJETO.md` e em 3 passos (`2.1`, `2.2`, `2.3`) no `PASSOS_DE_EXECUCAO.md`. | N/A |
| 2026-12-16 | 2.1 | Concluído | Integração da API paga **Dados de Mercado** (`dadosdemercado.py`, CDI diário oficial `/macro/cdi-daily`, correção de `/data/` no `.gitignore`) + cadastro da classe `br_bdr` (`costs_bps.br_bdr=20`, `max_class_exposure=0.50`) com os **20 BDRs mais líquidos da B3** (universo total: 54 ativos = 47 ProfitChart + 7 macro). Auditoria empírica detectou splits/paridades não ajustados em 10 BDRs no Dados de Mercado (`NFLX34`, `AVGO34`, `AMZO34`, etc.) -> implementada guarda automática de integridade (`|ret|>75%`) em `fetcher.py` com fallback automático para `yfinance` ajustado. Todos os 20 BDRs validados com `>=833` pregões e `0 ERROR`. | `pytest` (42 passed), `ruff check` (0 erros), `radar fetch` (54 ativos, `0 ERROR`) |
| 2026-12-16 | 2.2 | Concluído | Controle de concentração por classe (`max_class_exposure=0.50` aplicado antes do teto global em `asymmetry.py` e `walkforward.py`), `exposure_by_class` no `MacroSummary` e diagnóstico cambial estritamente causal `fx_corr_60d` (`compute_causal_fx_corr` com log-retornos de 5 pregões contra `WDOFUT`, imune ao fechamento assíncrono UTC vs. B3: `IMAB11 -0.72`, `BOVA11 -0.67`, `BERK34 +0.61`, `IVVB11 +0.54`). **Comparativo Walk-Forward OOS (2017–2026, CDI oficial):** **Long-Only** Fase 1 (27 ativos: CAGR `+18.29%`, Vol `15.09%`, Sharpe `0.60`, Max DD `-19.17%`, Calmar `0.95`) → **Fase 2 (47 ativos c/ 20 BDRs: CAGR `+18.41%`, Vol `14.41%`, Sharpe `0.62`, Max DD `-14.95%`, Calmar `1.23`, 490 trades)**; **Hedge 100% BOVA11** Fase 1 (CAGR `+12.96%`, Vol `9.91%`, Sharpe `0.38`, Max DD `-10.04%`) → Fase 2 (CAGR `+13.57%`, Vol `13.73%`, Sharpe `0.34`, Max DD `-26.81%`, evidenciando descasamento de beta BRL vs. USD ao fazer hedge exclusivo em BOVA11 contra carteira com BDRs). | `pytest` (44 passed, inclui zero look-ahead `fx_corr_60d` e cap por classe), `ruff check` (0 erros), `radar analyze` (54 ativos, 15 `OPERAVEL`), `radar backtest --sensitivity` (`long_only` + `hedge_bova11`) |
| 2026-12-16 | 2.3 | Concluído | **Fase 2 finalizada!** Relatório editorial segmentado (`generator.py`, `report.md.j2`, `report.html.j2`, `report.css`) com bloco dedicado **BDRs Líquidos (EUA na B3)**, quebra de alocação por bloco (Brasil/BDRs/ETFs-Juros/Caixa), tags de classe, coluna causal `FX 60d` e auditoria atualizada (`Teto classe 50%`, `BDRs 20.0 bps`). Mini interface `radar ui` (`server.py`, `index.html`, `styles.css`, `app.js?v=4`) atualizada com exposição de `asset_class`/`fx_corr_60d`/`universe.br_bdr`, filtro segmentado (`Todos \| Ações BR \| BDRs \| Futuros/ETFs`), barra de alocação por bloco, badges de classe, coluna `FX 60d` e geração/visualização interna do novo relatório (PDF e Markdown). `README.md`, `test_reporting.py` e `test_ui.py` atualizados. | `pytest` (44 passed), `ruff check` (0 erros), `radar report` (`radar_2026-12-16.md` + `.pdf` 138.8 KB c/ 54 ativos) + validação ponta a ponta da API `radar ui` |
