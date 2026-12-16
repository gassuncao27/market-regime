# Plano do Projeto — Radar de Regimes de Mercado no Terminal

> **Contexto para Agentes de IA:** Este arquivo (`PLANO_DO_PROJETO.md`) e o arquivo [`PASSOS_DE_EXECUCAO.md`](./PASSOS_DE_EXECUCAO.md) são a fonte única de verdade deste repositório. Antes de escrever código, propor mudanças ou executar qualquer tarefa, leia ambos na íntegra e respeite todas as premissas estatísticas, arquiteturais e operacionais definidas aqui.

---

## 1. Visão Geral e Objetivo

O **Radar de Regimes de Mercado** é um sistema quantitativo enxuto, executado via terminal (CLI / cron / launchd), projetado para apoiar **decisões reais de operação (trading/alocação tática)** com foco em **sinal limpo, rigor estatístico e zero ruído visual**.

### Proposta de Valor
- **Cadência quinzenal (10 pregões úteis):** elimina ruído intradiário, reduz custos operacionais e evita *overtrading*.
- **Ativos líquidos (Brasil + Global):** opera apenas instrumentos com liquidez institucional e *spread* reduzido, permitindo execução fiel ao modelo.
- **Modelos parcimoniosos:** volatilidade, estrutura de *range*/tendência e detecção de regime com poucos parâmetros e interpretação econômica clara — sem caixas-pretas ou *overfitting*.
- **Foco em assimetria estatística real:** o sistema não tenta prever preço; ele identifica **onde a distribuição condicional de retornos futuros (10d/20d) apresenta assimetria favorável, estatisticamente validada e líquida de custos**.
- **Entrega sóbria e operação sem atrito:** relatório quinzenal em **Markdown e PDF (WeasyPrint)** com estética de *research* institucional, acompanhado de uma **mini interface local minimalista (`radar ui`)** para disparar as ações leves do sistema com um clique, importar CSVs do ProfitChart e abrir os relatórios — sem dashboards poluídos.

### Princípio Operacional Fundamental
**"Ficar de fora" é o estado padrão.** Se não houver assimetria estatística validada na quinzena, o relatório deve declarar isso explicitamente em vez de forçar operações.

---

## 2. Stack Tecnológica e Restrições

### Stack Obrigatória
- **Linguagem:** Python 3.11+
- **Dados e Cálculo Científico:** `pandas`, `numpy`, `scipy`
- **Armazenamento Local (Cache/Séries):** `pyarrow` (formato Parquet)
- **Coleta de Dados:** `yfinance` (fonte primária OHLCV ajustado para Brasil e Global) + suporte opcional a API pública do Banco Central (`BCB/SGS`) para contexto macro BR
- **Configuração e Validação:** `pyyaml`, `pydantic`
- **CLI:** `typer` (comandos `fetch`, `analyze`, `backtest`, `report`, `run`, `ui`)
- **Relatórios:** `jinja2` + `weasyprint` (HTML/CSS editorial → PDF sóbrio) + geração nativa em Markdown
- **Mini Interface Local (Opcional / Sob Demanda):** `fastapi` + `uvicorn` + `python-multipart` servindo HTML/CSS/JS nativos ultraleves (zero Node.js, zero bundler) em `http://127.0.0.1:8765`
- **Qualidade e Testes:** `pytest`, `ruff`, `httpx` (para `TestClient` da mini interface)

### O Que NÃO Deve Entrar no Projeto (Anti-Escopo)
- Dashboards analíticos poluídos cheios de gráficos intradiários/widgets (Streamlit, Dash, Grafana) ou frontends pesados com build Node/React/Tailwind. A mini interface é estritamente um **painel de comando minimalista** para ações leves e leitura dos relatórios.
- Modelos pesados de *machine learning* / *deep learning* (PyTorch, TensorFlow, XGBoost com dezenas de features).
- Execução automatizada de ordens em corretora na v1 (o sistema gera **sinal auditável e plano operacional**; a execução é consciente/manual no ProfitChart ou etapa futura separada).
- Dezenas de indicadores técnicos redundantes (RSI + Estocástico + MACD + CCI etc.).

---

## 3. Universo de Ativos Líquidos — Foco ProfitChart (B3) + Macro/Futuros

O universo reside em `config/universe.yaml` e é desenhado especificamente para execução real no **ProfitChart (B3)**. Cada instrumento possui:
- `ticker_profit`: código exato para consulta/execução no ProfitChart (ex.: `PETR4`, `WINFUT`, `WDOFUT`, `WSPFUT`, `IMAB11`, `GOLD11`).
- `ticker_data`: fonte de série histórica para coleta automatizada (`yfinance` ou CSV exportado do ProfitChart em `data/manual/` para séries contínuas puras da B3 quando desejado).
- `role`:
  - `tradable` — instrumento operável no ProfitChart; passa pelo motor de assimetria e pode gerar sinal `OPERAVEL` / `MONITORAR` com *sizing* e invalidação.
  - `macro_context` — referência macro global (ex.: `^VIX`, `^TNX`, `DX-Y.NYB`, `HYG`) usada apenas no **Termômetro Macro** e leitura de estresse sistêmico, sem sugerir compra fora do ProfitChart.

| Grupo | Papel (`role`) | Código ProfitChart (Execução B3) | Série de Dados (`ticker_data` / Proxy) | Função no Radar |
| :--- | :---: | :--- | :--- | :--- |
| **Ações Líquidas Brasil (B3)** | `tradable` | `PETR4`, `VALE3`, `ITUB4`, `BBDC4`, `BBAS3`, `WEGE3`, `B3SA3`, `PRIO3`, `EQTL3`, `SUZB3`, `RENT3`, `ABEV3` | Mesmos códigos com sufixo `.SA` (`PETR4.SA`, `VALE3.SA`, ...) | Ações *blue chips* de maior liquidez da B3 |
| **Futuros Financeiros B3** | `tradable` | `WINFUT` (Mini Índice), `WDOFUT` (Mini Dólar), `WSPFUT` (Mini S&P 500 B3), `BITFUT` (Futuro Bitcoin B3) | `^BVSP` (ou `BOVA11.SA`), `USDBRL=X`, `ES=F` (ou `IVVB11.SA`), `BTC-USD` — *ou CSV contínuo do ProfitChart* | Direcional macro e alavancagem líquida na B3 |
| **Juros & Inflação Brasil** | `tradable` | `IMAB11`, `B5P211`, `IRFM11` (proxies líquidos de `DI1FUT` / curva NTN-B) | `IMAB11.SA`, `B5P211.SA`, `IRFM11.SA` *(+ suporte a CSV de `DI1`)* | Ciclo de juros reais e nominais Brasil |
| **ETFs de Índice & Macro na B3** | `tradable` | `BOVA11`, `SMAL11`, `IVVB11`, `NASD11`, `GOLD11` | `BOVA11.SA`, `SMAL11.SA`, `IVVB11.SA`, `NASD11.SA`, `GOLD11.SA` | Exposição limpa a índices BR, EUA e Ouro direto na B3 |
| **Futuros de Commodities (B3 / Proxies)** | `tradable` | `CCMFUT` (Milho B3), `ICFFUT` (Café Arábica B3), `SJC` (Soja B3), `BGIFUT` (Boi Gordo — via CSV) | `ZC=F`, `KC=F`, `ZS=F` *(alerta explícito de proxy USD/base no relatório; suporta CSV nativo do ProfitChart para série local pura)* | Descorrelação de portfólio via agro/commodities |
| **Contexto Macro Global** | `macro_context` | *(Somente leitura)* | `^VIX` (Vol EUA), `^TNX` (Treasury 10Y), `DX-Y.NYB` (DXY), `BZ=F` (Petróleo Brent), `GC=F` (Ouro Spot/Fut), `HYG` (Crédito High Yield), `EWZ` (Brasil USD) | Termômetro de estresse sistêmico e regime global |

> **Regras de Liquidez e Equivalência:**
> 1. Todo ativo `tradable` deve ter histórico mínimo de **3 anos (~756 pregões)** e alta liquidez diária no ProfitChart (evitar *small caps* ilíquidas ou contratos futuros sem book).
> 2. Quando um futuro B3 usar proxy internacional/spot no `yfinance` (ex.: `WINFUT` via `^BVSP`, `WDOFUT` via `USDBRL=X`, `CCMFUT` via `ZC=F`), o relatório deve indicar claramente o **código ProfitChart** e sinalizar se a série veio de **proxy** ou de **CSV nativo do ProfitChart** (que reflete rolagem/juros locais com exatidão).
> 3. **Alavancagem em Futuros:** para contratos futuros (`WINFUT`, `WDOFUT`, `WSPFUT`, `CCMFUT`, `ICFFUT`), o *sizing* por *vol-targeting* expressa a **exposição nocional alvo** em % do capital (nunca margem), evitando subestimar risco de alavancagem.

---

## 4. Metodologia Quantitativa (Modelos Parcimoniosos)

O pipeline estatístico é dividido em **4 camadas ortogonais**. Todas respeitam estritamente a causalidade temporal (**zero *look-ahead bias***).

### Camada 1 — Regime de Volatilidade
Mede o nível, a direção e a compressão do risco:
1. **Volatilidade Realizada (OHLC):** estimador **Yang-Zhang** (ou **Garman-Klass** como fallback quando `Open` for inconsistente), anualizado ($\sqrt{252}$), em janelas de `10d`, `20d` e `60d`, complementado por volatilidade *Close-to-Close*.
2. **Razão de Volatilidade (`vol_ratio`):** $\text{Vol}_{10d} / \text{Vol}_{60d}$ — identifica aceleração (> 1.25) ou contração (< 0.80) de risco.
3. **Percentil Histórico Rolling (`vol_pct`):** posição percentílica da $\text{Vol}_{20d}$ nos últimos 252 (ou 504) pregões:
   - `<= 15%`: **Compressão (Vol Squeeze)** — atenção para rompimentos / compras baratas de convexidade.
   - `15% a 85%`: **Normal**.
   - `>= 85%`: **Estresse / Expansão** — redução de tamanho de posição ou janela de reversão extrema.

### Camada 2 — Estrutura de Range vs. Tendência
Define se o ativo favorece continuidade (*momentum/breakout*) ou reversão à média:
1. **Kaufman Efficiency Ratio (`er_20`, `er_60`):** razão entre deslocamento líquido e caminho total percorrido ($[0, 1]$). Valores altos indicam tendência limpa; valores baixos indicam ruído/lateralidade.
2. **Teste de Razão de Variância (Lo-MacKinlay Variance Ratio via SciPy):** avalia se a série exibe persistência ($VR > 1$) ou reversão à média ($VR < 1$) em horizonte de 5–10 pregões.
3. **Posição no Range & Esticamento:**
   - **Donchian Percentile (`range_pos_60d`):** posição do fechamento no canal de 60 pregões ($[0, 1]$).
   - **Z-Score Robusto (`z_robust`):** distância do preço à mediana móvel (ou EWMA de 60d) normalizada pela volatilidade realizada (ou MAD), identificando desvios estatísticos extremos ($|z| \ge 2.0$).

### Camada 3 — Detecção de Regime (Híbrida e Interpretável)
Combina clareza operacional com inferência probabilística parcimoniosa:
1. **Matriz Determinística de Regime (Interpretável):**
   - **Direção/Estrutura:** `Tendência Alta`, `Tendência Baixa`, `Lateral/Range` (baseada em ER + inclinação/posição relativa à média de 60d).
   - **Volatilidade:** `Comprimida`, `Normal`, `Estressada`.
   - Gera estados nominais claros (ex.: `Tendência Alta + Vol Comprimida`, `Lateral + Vol Estressada`).
2. **Modelo Probabilístico de 2 Estados (Calmo vs. Estresse):**
   - Modelo de mistura gaussiana / *Markov-Switching* de 2 estados ajustado sobre retornos e log-volatilidade usando apenas `numpy`/`scipy` (algoritmo EM / filtro de Hamilton), treinado em **janela expansiva** (somente dados $\le t$).
   - Entrega a probabilidade filtrada atual $P(\text{Estresse}_t \mid \mathcal{F}_t)$ e detecta **transições de regime** nos últimos 10 pregões.

### Camada 4 — Motor de Assimetria Estatística, Filtros e Sizing
Converte o diagnóstico de regime em decisão operacional objetiva:
1. **Distribuição Condicional Histórica:** para cada ativo no seu regime atual, coleta todos os episódios históricos do mesmo regime (usando apenas dados $\le t - 20$ pregões para garantir embargo total dos retornos futuros) e mede o retorno futuro em `10d` (quinzena) e `20d` (mês):
   - Amostra independente $N$ (evitando sobreposição excessiva por subamostragem/blocos ou espaçamento mínimo de 10 pregões).
   - Retorno mediano, retorno médio, taxa de acerto (*hit rate*), `p10` (risco de cauda), `p90` (potencial favorável), **Razão de Assimetria (`|p90 / p10|`)** e *Expectancy* líquida de custos estimados (ex.: 15 bps round-trip).
2. **Validação Estatística e Controle de Falsos Positivos:**
   - Teste não-paramétrico (**Mann-Whitney U** ou **Bootstrap em blocos** via `scipy.stats`) comparando o retorno condicional do regime contra o retorno incondicional (ou contra zero líquido de custos).
   - **Correção de Múltiplos Testes (Benjamini-Hochberg FDR via `scipy.stats.false_discovery_control`):** aplicada sobre todo o universo varrido na data de corte, bloqueando falsos sinais gerados por *data snooping*.
3. **Classificação Acionável (3 Estados):**
   - **`OPERAVEL` (Assimetria Validada):** $N \ge N_{\min}$ (ex.: 20 ocorrências), $q\text{-valor (FDR)} \le 0.10$, mediana e expectativa líquidas positivas (ou negativas para *short*, se habilitado) e razão de assimetria favorável (`>= 1.3`).
   - **`MONITORAR` (Setup em Formação):** compressão extrema de volatilidade (`vol_pct <= 15%`), transição recente de regime, ou sinal próximo do corte estatístico.
   - **`NEUTRO` (Sem Edge):** todos os demais casos.
4. **Gestão de Risco e Sizing Sugerido (Vol-Targeting):**
   - Tamanho de posição inversamente proporcional à volatilidade realizada do ativo:
     $$\text{Peso}_i = \min\left(\text{Peso}_{\max},\; \frac{\sigma_{\text{alvo}}}{\text{Vol}_{20d, i}}\right)$$
   - Nível de invalidação estatística sugerido (ex.: $1.5 \times \text{Vol}_{10d}$ contra a tese), definindo risco máximo claro por operação.

---

## 5. Arquitetura do Repositório

```text
market-regime/
├── PLANO_DO_PROJETO.md          # Este documento (visão, quant, arquitetura, regras)
├── PASSOS_DE_EXECUCAO.md        # Roteiro em 5 passos com critérios de aceitação e checklist
├── README.md                    # Guia rápido de uso, instalação e agendamento (criado no Passo 5)
├── pyproject.toml               # Dependências, metadados e entrypoint CLI (`radar`)
├── config/
│   ├── settings.yaml            # Parâmetros globais (janelas, thresholds, custos, vol-target)
│   └── universe.yaml            # Lista de ativos líquidos (Brasil + Global) e metadados
├── data/                        # Ignorado pelo git (.gitignore)
│   ├── manual/                  # Opcional: CSVs exportados do ProfitChart (WINFUT, WDOFUT, DI1, BGI)
│   ├── raw/                     # Cache Parquet OHLCV por ativo
│   ├── processed/               # Séries limpas, indicadores e regimes calculados
│   └── outputs/                 # Snapshots JSON/Parquet de sinais e backtests
├── reports/                     # Saídas quinzenais versionadas por data (YYYY-MM-DD/)
├── scripts/                     # Templates de cron / launchd (macOS)
├── src/
│   └── market_regime/
│       ├── __init__.py
│       ├── cli.py               # Interface CLI (`radar fetch|analyze|backtest|report|run|ui`)
│       ├── config.py            # Loader tipado (Pydantic) de settings.yaml e universe.yaml
│       ├── data/
│       │   ├── fetcher.py       # Coleta OHLCV (yfinance + CSV ProfitChart) e cache Parquet
│       │   └── validator.py     # Checagem de qualidade (nulos, gaps, staleness, outliers)
│       ├── models/
│       │   ├── volatility.py    # Yang-Zhang, Garman-Klass, Close-to-Close, vol_ratio, vol_pct
│       │   ├── structure.py     # Kaufman ER, Variance Ratio, Donchian range, z-score robusto
│       │   ├── regime.py        # Matriz determinística + Markov/GMM 2-estados (expanding)
│       │   └── asymmetry.py     # Retornos condicionais, testes SciPy, FDR, classificação, sizing
│       ├── backtest/
│       │   └── walkforward.py   # Simulador quinzenal walk-forward com custos e lag D+1
│       ├── reporting/
│       │   ├── generator.py     # Montagem do contexto e renderização Markdown + HTML/PDF
│       │   └── templates/
│       │       ├── report.md.j2
│       │       ├── report.html.j2
│       │       └── report.css   # Estética editorial sóbria (WeasyPrint)
│       └── ui/
│           ├── server.py        # Mini servidor local FastAPI (`127.0.0.1:8765`, zero shell injection)
│           └── static/
│               ├── index.html   # Painel de comando minimalista (HTML semântico)
│               ├── styles.css   # Design moderno, editorial e limpo (CSS nativo)
│               └── app.js       # Ações assíncronas, status em tempo real e upload CSV
└── tests/
    ├── test_data.py
    ├── test_models.py
    ├── test_no_lookahead.py     # Teste obrigatório de causalidade temporal
    ├── test_asymmetry.py
    ├── test_backtest.py
    ├── test_reporting.py
    └── test_ui.py               # Testes de API e segurança da mini interface local
```

---

## 6. Design do Relatório Quinzenal (Sinal Limpo, Zero Ruído)

Gerado em `reports/YYYY-MM-DD/radar_YYYY-MM-DD.md` e `reports/YYYY-MM-DD/radar_YYYY-MM-DD.pdf`:

1. **Cabeçalho & Resumo Executivo (Página 1):**
   - Data de corte, versão da configuração, status da coleta de dados.
   - Termômetro Macro (Brasil vs. Global): proporção de ativos em estresse, nível de volatilidade média, regime de `WINFUT`/`BOVA11`, `WDOFUT`/`USDBRL`, `ES=F`/`IVVB11`, `^VIX`, `^TNX` e `DX-Y.NYB`.
   - **Tabela de Decisão — Assimetrias Operáveis (ProfitChart):** lista curta apenas com ativos `tradable` classificados como `OPERAVEL`, mostrando o **código exato do ProfitChart** (ou caixa de destaque explícita: *"Nenhuma assimetria estatística validada nesta quinzena — manter caixa/posições defensivas"*).
2. **Transições de Regime (Últimos 10 Pregões):**
   - Ativos que mudaram de estado (ex.: saída de compressão de volatilidade, entrada em estresse ou quebra de lateralidade).
3. **Fichas Detalhadas dos Sinais (`OPERAVEL` e `MONITORAR` — somente `tradable`):**
   - Código ProfitChart + indicação da fonte de série (direta B3, proxy ou CSV ProfitChart), regime atual + $P(\text{Estresse})$.
   - Evidência estatística: $N$ histórico, mediana 10d/20d, `p10` / `p90`, razão de assimetria, $p$-valor bruto e $q$-valor (FDR).
   - Parâmetros operacionais: viés, exposição nocional sugerida (vol-target), nível de invalidação estatística.
4. **Painel Completo do Universo (Tabela Sóbria):**
   - Todos os ativos agrupados por classe (Ações BR, Futuros B3, Juros/ETFs B3, Commodities e Contexto Macro Global), com métricas essenciais em uma linha por ativo (sem cores gritantes, uso contido de tipografia monospace para números e acentos sutis de cor apenas para sinalizar status).
5. **Rodapé de Auditoria:**
   - Hash da configuração, custos assumidos, ativos descartados por falha de dados (se houver) e lembrete de disciplina operacional.

### 6.2 Mini Interface Minimalista de Comando (`radar ui`)
Uma interface web local ultraleve, moderna e sóbria — aberta sob demanda via `radar ui` em `http://127.0.0.1:8765` — pensada exclusivamente para executar as ações leves do dia a dia sem abrir o terminal, mantendo **100% da filosofia de zero ruído visual**:

- **Estética e UX:** Design minimalista estilo editorial/suíço (fundo *off-white* `#FAFAF9` com opção discreta de modo escuro, tipografia limpa + monospace para tickers/números, bordas finas `1px`, micro-transições sutis, bastante espaço negativo, zero gráficos poluídos).
- **Ações Leves Suportadas:**
  1. **Botão Principal — Executar Radar Quinzenal (`run`):** dispara `fetch → analyze → report` com indicador de etapa atual e log compacto recolhível.
  2. **Ações Individuais Rápidas:** `Atualizar Dados`, `Analisar Regimes`, `Rodar Backtest` e `Gerar Relatório` (com trava contra execuções concorrentes).
  3. **Cartão de Sinal da Última Quinzena:** resumo limpo em poucos números (data de corte, termômetro macro BR/Global e lista enxuta de códigos ProfitChart `OPERAVEL` — ou aviso explícito de *"Sem assimetria validada — preservar caixa"*).
  4. **Upload de CSV do ProfitChart:** área minimalista de *drag-and-drop* para soltar CSVs exportados do ProfitChart (`WINFUT.csv`, `WDOFUT.csv`, `DI1FUT.csv`, `BGIFUT.csv`) diretamente em `data/manual/` com validação imediata.
  5. **Estante de Relatórios:** lista cronológica limpa das edições geradas em `reports/`, com abertura direta do **PDF** e leitura/download do **Markdown**.
- **Arquitetura e Segurança Local:** Bind estrito em `127.0.0.1`, zero dependências de frontend externo/CDN obrigatória, chamadas diretas às funções Python do pacote (sem *shell injection*) e sanitização estrita de nomes de arquivo no upload de CSV.

---

## 7. Invariantes e Protocolo para Agentes de IA

Qualquer agente que atuar neste projeto **DEVE** seguir estas regras sem exceção:

1. **Leitura Obrigatória Inicial:** Sempre ler `PLANO_DO_PROJETO.md` e `PASSOS_DE_EXECUCAO.md` antes de iniciar qualquer trabalho.
2. **Zero Look-Ahead Bias (Invariante Absoluta):** Nenhuma feature, percentil, parâmetro de regime ou estatística condicional no dia $t$ pode usar informação de $t+1$ em diante. Toda adição de modelo deve ser coberta em `tests/test_no_lookahead.py`.
3. **Parcimônia Acima de Complexidade:** Antes de adicionar um novo indicador ou dependência, verifique se ele traz informação ortogonal às 4 camadas existentes. Se não trouxer, não adicione.
4. **Custos e Realismo Sempre Presentes:** Toda métrica de retorno condicional e backtest deve considerar custos transacionais configuráveis e execução com atraso mínimo de 1 pregão (`D -> D+1`).
5. **Reprodutibilidade e Parametrização:** Nenhum *magic number* no código — todos os parâmetros de janelas, thresholds e custos devem viver em `config/settings.yaml` e ser validados via `config.py`.
6. **Testes Antes de Concluir:** Todo passo ou alteração só é considerado concluído após `pytest` passar 100% e o código estar limpo (`ruff check`).
7. **Manutenção do Progresso:** Ao concluir qualquer etapa ou subitem, atualizar os checkboxes (`[x]`) e o breve registro de decisões/notas no final de `PASSOS_DE_EXECUCAO.md`.

---

## 8. Fase 2 — Expansão para 20 BDRs Líquidos na B3 (ProfitChart)

Com a **Fase 1 concluída** (34 ativos + integração da API **Dados de Mercado** para ativos B3 e CDI diário oficial, backtest *walk-forward* `Long-Only` e `Hedge 100% BOVA11 / Portable Alpha`, relatório PDF/Markdown e mini interface `radar ui`), a **Fase 2** expande o universo operável para incluir os **20 BDRs mais líquidos da B3** (selecionados empiricamente por volume financeiro diário na B3 via Dados de Mercado + histórico mínimo de 3 anos).

### 8.1 Tese e Diversificação Real no ProfitChart
- Permite capturar regimes e assimetrias estatísticas nas maiores empresas globais **diretamente no ProfitChart (em BRL, sem conta no exterior)**, descorrelacionando o portfólio do risco puramente doméstico Brasil.
- O universo total passa de **34** para **54 ativos** (**47 `tradable`** + **7 `macro_context`**).

### 8.2 Universo de 20 BDRs Líquidos (`asset_class: br_bdr`, `role: tradable`)

| Código ProfitChart | Série (`ticker_data`) | Empresa | Setor / Papel |
| :--- | :--- | :--- | :--- |
| `NVDC34` | `NVDC34.SA` | NVIDIA Corp | Semicondutores & IA |
| `AAPL34` | `AAPL34.SA` | Apple Inc | Big Tech / Hardware & Serviços |
| `MSFT34` | `MSFT34.SA` | Microsoft Corp | Big Tech / Cloud & Software |
| `GOGL34` | `GOGL34.SA` | Alphabet (Google) | Big Tech / Busca, Cloud & IA |
| `AMZO34` | `AMZO34.SA` | Amazon.com | Big Tech / Cloud & E-commerce |
| `M1TA34` | `M1TA34.SA` | Meta Platforms | Big Tech / Publicidade Digital |
| `TSLA34` | `TSLA34.SA` | Tesla Inc | Veículos Elétricos / Alta Beta |
| `NFLX34` | `NFLX34.SA` | Netflix Inc | Mídia & Streaming |
| `ORCL34` | `ORCL34.SA` | Oracle Corp | Cloud & Banco de Dados |
| `TSMC34` | `TSMC34.SA` | Taiwan Semiconductor | Foundry / Semicondutores |
| `A1MD34` | `A1MD34.SA` | AMD Inc | Semicondutores |
| `AVGO34` | `AVGO34.SA` | Broadcom Inc | Semicondutores & Infraestrutura |
| `MUTC34` | `MUTC34.SA` | Micron Technology | Memória & Semicondutores |
| `ITLC34` | `ITLC34.SA` | Intel Corp | Semicondutores |
| `MELI34` | `MELI34.SA` | MercadoLibre | E-commerce & Fintech LatAm |
| `ROXO34` | `ROXO34.SA` | Nu Holdings (Nubank) | Fintech / Bancos Digitais LatAm |
| `XPBR31` | `XPBR31.SA` | XP Inc | Serviços Financeiros BR/Global |
| `BERK34` | `BERK34.SA` | Berkshire Hathaway | Holding Diversificada / Valor |
| `JPMC34` | `JPMC34.SA` | JPMorgan Chase | Bancos & Juros EUA |
| `LILY34` | `LILY34.SA` | Eli Lilly & Co | Saúde & Farmacêutica |

> **Regra Empírica de Qualidade (Guarda de Splits em BDRs):** O `fetcher.py` consulta primeiro a API **Dados de Mercado**; caso detecte desdobramento/paridade não ajustado retroativamente em `adj_close` (`|retorno| > 75%` em 1 pregão), aciona automaticamente o fallback para `yfinance` (`auto_adjust=True`), garantindo séries limpas sem artefatos de split.

### 8.3 Rigor Quantitativo Específico de BDRs
BDRs negociados na B3 em reais carregam **dupla exposição (ativo EUA + câmbio USD/BRL)** e *spread* ligeiramente maior que blue chips locais. Para evitar armadilhas reais de alocação:

1. **Custos Dedicados (`costs_bps.br_bdr`):** configurar `20.0 bps` round-trip em `config/settings.yaml` (mais conservador que os `15.0 bps` de `br_equity`), exigindo edge líquido genuíno acima do *spread* de BDRs.
2. **Diagnóstico de Sensibilidade Cambial (`fx_corr_60d`):** calcular de forma **100% causal** a correlação rolling de 60 pregões entre os log-retornos do ativo e o câmbio (`WDOFUT` / `USDBRL=X`), exibida nas fichas e tabelas de BDRs para evidenciar quando o movimento está sendo puxado pelo dólar.
3. **Teto de Exposição por Classe (`risk.max_class_exposure`):** adicionar limite máximo configurável por classe de ativo (ex.: `50%` máximo em `br_bdr` e `50%` máximo em `br_equity`), impedindo que uma alta sincronizada de Big Techs ou de dólar concentre 100% da carteira em um único fator de risco — mantendo o teto global (`max_portfolio_exposure: 1.00`) e o controle **Benjamini-Hochberg FDR** sobre todos os 39 ativos `tradable`.
4. **Visibilidade Segmentada (Relatório + Mini UI):**
   - Novo bloco dedicado **"BDRs Líquidos (EUA na B3)"** no relatório Markdown/PDF e resumo de alocação por bloco (`Brasil` vs. `BDRs` vs. `Futuros/ETFs` vs. `Caixa`).
   - Filtro rápido de classe (`Todos` | `Ações BR` | `BDRs` | `Futuros/ETFs`) na tabela de sinais da mini interface `radar ui` e indicador de alocação por bloco.
