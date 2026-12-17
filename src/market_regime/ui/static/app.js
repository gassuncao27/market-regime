(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);

  const actionButtons = Array.from(document.querySelectorAll("[data-action]"));
  const btnRunBacktest = $("btn-run-backtest");
  const btModeDialog = $("bt-mode-dialog");
  const btnCloseBtMode = $("btn-close-bt-mode");
  const btModeButtons = Array.from(document.querySelectorAll("[data-bt-mode]"));
  const statusDot = $("status-dot");
  const statusText = $("status-text");
  const logDrawer = $("log-drawer");
  const logOutput = $("log-output");
  const dropzone = $("dropzone");
  const csvInput = $("csv-input");
  const uploadFeedback = $("upload-feedback");
  const themeToggle = $("theme-toggle");
  const backtestDialog = $("backtest-dialog");
  const btnOpenBacktest = $("btn-open-backtest");
  const btnCloseBacktest = $("btn-close-backtest");
  const reportDialog = $("report-dialog");
  const btnCloseReport = $("btn-close-report");
  const tabRepPdf = $("tab-rep-pdf");
  const tabRepMd = $("tab-rep-md");
  const repExternalLink = $("rep-external-link");
  const repViewerBody = $("rep-viewer-body");
  const classFilterButtons = Array.from(document.querySelectorAll("[data-class-filter]"));

  let activeReport = null;
  let latestAnalysis = null;
  let activeClassFilter = "all";
  let signalSort = { key: null, dir: null };

  let pollTimer = null;

  const SIGNAL_COLS = [
    { key: "ticker_profit", label: "ProfitChart", num: false, type: "string" },
    { key: "direction", label: "Dir.", num: false, type: "string" },
    { key: "data_source", label: "Fonte", num: false, type: "string" },
    { key: "last_close", label: "Último", num: true, type: "number" },
    { key: "suggested_weight", label: "Peso", num: true, type: "number" },
    { key: "invalidation_price", label: "Invalidação", num: true, type: "number" },
    { key: "net_median_10d", label: "Med 10d", num: true, type: "number" },
    { key: "asymmetry_ratio", label: "Assim.", num: true, type: "number" },
    { key: "q_value", label: "q-FDR", num: true, type: "number" },
    { key: "fx_corr_60d", label: "FX 60d", num: true, type: "number" },
    { key: "regime_pt", label: "Regime", num: false, type: "string" },
  ];

  function toggleSignalSort(colKey) {
    if (signalSort.key !== colKey) {
      signalSort = { key: colKey, dir: "desc" };
    } else if (signalSort.dir === "desc") {
      signalSort = { key: colKey, dir: "asc" };
    } else {
      signalSort = { key: null, dir: null };
    }
    if (latestAnalysis) renderSignals(latestAnalysis);
  }

  function sortSignals(rows) {
    if (!signalSort.key || !signalSort.dir) return rows;
    const col = SIGNAL_COLS.find((c) => c.key === signalSort.key);
    if (!col) return rows;
    const factor = signalSort.dir === "desc" ? -1 : 1;

    return rows
      .map((item, idx) => ({ item, idx }))
      .sort((a, b) => {
        const va = a.item[col.key];
        const vb = b.item[col.key];
        const aMissing =
          va === null || va === undefined || (col.type === "number" && Number.isNaN(Number(va)));
        const bMissing =
          vb === null || vb === undefined || (col.type === "number" && Number.isNaN(Number(vb)));

        if (aMissing && bMissing) return a.idx - b.idx;
        if (aMissing) return 1;
        if (bMissing) return -1;

        let cmp = 0;
        if (col.type === "number") {
          cmp = Number(va) - Number(vb);
        } else {
          cmp = String(va).localeCompare(String(vb), "pt-BR", { sensitivity: "base" });
        }
        if (cmp !== 0) return cmp * factor;
        return a.idx - b.idx;
      })
      .map((entry) => entry.item);
  }

  const CLASS_LABELS = {
    br_equity: "Ação BR",
    br_bdr: "BDR",
    br_future: "Futuro",
    br_rates: "Juros",
    br_etf: "ETF",
    commodity_future: "Commod.",
  };

  function fmtSignedNum(v, decimals = 2) {
    if (v === null || v === undefined || Number.isNaN(v)) return "—";
    const num = Number(v).toFixed(decimals);
    return v > 0 ? `+${num}` : num;
  }

  function matchesClassFilter(assetClass, filter) {
    if (filter === "all") return true;
    if (filter === "br_equity") return assetClass === "br_equity";
    if (filter === "br_bdr") return assetClass === "br_bdr";
    return assetClass !== "br_equity" && assetClass !== "br_bdr";
  }

  function fmtPct(v, decimals = 1, signed = false) {
    if (v === null || v === undefined || Number.isNaN(v)) return "—";
    const pct = (v * 100).toFixed(decimals);
    return signed && v > 0 ? `+${pct}%` : `${pct}%`;
  }

  function fmtPrice(v, currency = "BRL") {
    if (v === null || v === undefined || Number.isNaN(v)) return "—";
    const formatted = Number(v).toLocaleString("pt-BR", {
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    });
    if (currency === "BRL") return `R$ ${formatted}`;
    if (currency === "USD") return `US$ ${formatted}`;
    return formatted;
  }

  function setBusy(isBusy) {
    actionButtons.forEach((btn) => {
      btn.disabled = isBusy;
    });
    if (btnRunBacktest) btnRunBacktest.disabled = isBusy;
  }

  function setStatus(state, text) {
    statusDot.className = `status-dot ${state}`;
    statusText.textContent = text;
  }

  function renderSignals(analysis) {
    latestAnalysis = analysis;
    const container = $("signals-container");
    const toolbar = $("signals-toolbar");
    const allocBreakdown = $("alloc-breakdown");
    container.replaceChildren();

    if (!analysis) {
      if (toolbar) toolbar.hidden = true;
      const p = document.createElement("p");
      p.className = "muted";
      p.textContent = "Nenhuma análise executada ainda. Clique em Executar Radar.";
      container.appendChild(p);
      return;
    }

    const m = analysis.macro;
    $("macro-headline").textContent = m.headline;
    $("as-of-badge").textContent = analysis.as_of_date;
    $("kpi-stress").textContent = fmtPct(m.pct_in_stress, 0);
    $("kpi-vol").textContent = fmtPct(m.avg_vol_20d_tradable, 1);
    $("kpi-counts").textContent = `${m.operavel_count} / ${m.monitorar_count}`;
    $("kpi-alloc").textContent = `${fmtPct(analysis.total_weight, 0)} / ${fmtPct(
      analysis.cash_weight,
      0
    )}`;

    if (!analysis.operaveis || analysis.operaveis.length === 0) {
      if (toolbar) toolbar.hidden = true;
      const box = document.createElement("div");
      box.className = "empty-state";
      const strong = document.createElement("strong");
      strong.textContent = "Sem assimetria estatística validada nesta quinzena — preservar caixa.";
      const span = document.createElement("span");
      span.textContent =
        "Nenhum ativo operável no ProfitChart superou os filtros de amostra, liquidez líquida e FDR.";
      box.append(strong, span);
      container.appendChild(box);
      return;
    }

    if (toolbar) {
      toolbar.hidden = false;
      const expBr = analysis.operaveis
        .filter((s) => s.asset_class === "br_equity")
        .reduce((acc, s) => acc + (s.suggested_weight || 0), 0);
      const expBdr = analysis.operaveis
        .filter((s) => s.asset_class === "br_bdr")
        .reduce((acc, s) => acc + (s.suggested_weight || 0), 0);
      const expOther = analysis.operaveis
        .filter((s) => s.asset_class !== "br_equity" && s.asset_class !== "br_bdr")
        .reduce((acc, s) => acc + (s.suggested_weight || 0), 0);
      if (allocBreakdown) {
        allocBreakdown.textContent =
          `Ações BR ${fmtPct(expBr, 0)} • BDRs ${fmtPct(expBdr, 0)} • ` +
          `ETFs/Juros ${fmtPct(expOther, 0)} • Caixa ${fmtPct(analysis.cash_weight, 0)}`;
      }
    }

    const filtered = sortSignals(
      analysis.operaveis.filter((s) => matchesClassFilter(s.asset_class, activeClassFilter))
    );

    if (filtered.length === 0) {
      const box = document.createElement("div");
      box.className = "empty-state";
      const strong = document.createElement("strong");
      strong.textContent = "Nenhum ativo operável nesta classe na quinzena atual.";
      const span = document.createElement("span");
      span.textContent = "Selecione 'Todos' ou outro bloco para visualizar os sinais validados.";
      box.append(strong, span);
      container.appendChild(box);
      return;
    }

    const wrap = document.createElement("div");
    wrap.className = "signals-table-wrap";
    const table = document.createElement("table");
    table.className = "signals-table";

    const thead = document.createElement("thead");
    const headRow = document.createElement("tr");
    SIGNAL_COLS.forEach((c) => {
      const th = document.createElement("th");
      const isSorted = signalSort.key === c.key && signalSort.dir !== null;
      th.className = c.num ? "num th-sortable" : "th-sortable";
      th.setAttribute(
        "aria-sort",
        isSorted ? (signalSort.dir === "desc" ? "descending" : "ascending") : "none"
      );

      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = isSorted ? "th-sort-btn is-sorted" : "th-sort-btn";
      btn.dataset.sortKey = c.key;
      btn.title = isSorted
        ? signalSort.dir === "desc"
          ? `Ordenado decrescente por ${c.label} — clique para crescente`
          : `Ordenado crescente por ${c.label} — clique para ordem normal`
        : `Ordenar por ${c.label} (decrescente)`;

      const lbl = document.createElement("span");
      lbl.textContent = c.label;
      const ind = document.createElement("span");
      ind.className = "sort-ind";
      ind.setAttribute("aria-hidden", "true");
      ind.textContent = isSorted ? (signalSort.dir === "desc" ? "↓" : "↑") : "↕";

      if (c.num) {
        btn.append(ind, lbl);
      } else {
        btn.append(lbl, ind);
      }
      btn.addEventListener("click", () => toggleSignalSort(c.key));
      th.appendChild(btn);
      headRow.appendChild(th);
    });
    thead.appendChild(headRow);

    const tbody = document.createElement("tbody");
    filtered.forEach((s) => {
      const tr = document.createElement("tr");

      const tdTicker = document.createElement("td");
      tdTicker.className = "mono";
      const b = document.createElement("strong");
      b.textContent = s.ticker_profit;
      tdTicker.appendChild(b);
      if (s.asset_class) {
        const pill = document.createElement("span");
        pill.className =
          s.asset_class === "br_bdr" ? "class-pill class-pill-bdr" : "class-pill";
        pill.textContent = CLASS_LABELS[s.asset_class] || s.asset_class;
        tdTicker.appendChild(pill);
      }

      const tdDir = document.createElement("td");
      const tag = document.createElement("span");
      tag.className = `tag mono ${s.direction === "SHORT" ? "tag-short" : "tag-long"}`;
      tag.textContent = s.direction;
      tdDir.appendChild(tag);

      const tdSrc = document.createElement("td");
      tdSrc.textContent = s.data_source;

      const tdPx = document.createElement("td");
      tdPx.className = "num mono";
      tdPx.textContent = fmtPrice(s.last_close, s.currency);

      const tdW = document.createElement("td");
      tdW.className = "num mono";
      tdW.textContent = fmtPct(s.suggested_weight, 1);

      const tdInv = document.createElement("td");
      tdInv.className = "num mono";
      tdInv.textContent = fmtPrice(s.invalidation_price, s.currency);

      const tdMed = document.createElement("td");
      tdMed.className = "num mono";
      tdMed.textContent = fmtPct(s.net_median_10d, 1, true);

      const tdAsym = document.createElement("td");
      tdAsym.className = "num mono";
      tdAsym.textContent =
        s.asymmetry_ratio !== null && s.asymmetry_ratio !== undefined
          ? `${s.asymmetry_ratio.toFixed(2)}x`
          : "—";

      const tdQ = document.createElement("td");
      tdQ.className = "num mono";
      tdQ.textContent =
        s.q_value !== null && s.q_value !== undefined ? s.q_value.toFixed(3) : "—";

      const tdFx = document.createElement("td");
      tdFx.className = "num mono";
      tdFx.textContent = fmtSignedNum(s.fx_corr_60d, 2);

      const tdReg = document.createElement("td");
      tdReg.textContent = s.regime_pt;

      tr.append(tdTicker, tdDir, tdSrc, tdPx, tdW, tdInv, tdMed, tdAsym, tdQ, tdFx, tdReg);
      tbody.appendChild(tr);
    });

    table.append(thead, tbody);
    wrap.appendChild(table);
    container.appendChild(wrap);
  }

  function renderReports(reports) {
    const list = $("reports-list");
    list.replaceChildren();
    $("reports-count").textContent = String(reports.length);

    if (!reports.length) {
      const p = document.createElement("p");
      p.className = "muted";
      p.textContent = "Nenhum relatório gerado ainda. Clique em Gerar Relatório ou Executar Radar.";
      list.appendChild(p);
      return;
    }

    reports.forEach((rep) => {
      const row = document.createElement("div");
      row.className = "report-row";

      const info = document.createElement("div");
      const dateEl = document.createElement("div");
      dateEl.className = "report-date mono";
      dateEl.textContent = rep.date;
      const metaEl = document.createElement("div");
      metaEl.className = "report-meta mono";
      metaEl.textContent = rep.pdf_size_kb ? `PDF ${rep.pdf_size_kb} KB` : "Markdown";
      info.append(dateEl, metaEl);

      const links = document.createElement("div");
      links.className = "report-links";

      const btnOpen = document.createElement("button");
      btnOpen.type = "button";
      btnOpen.className = "link-btn-open";
      btnOpen.textContent = "Abrir";
      btnOpen.addEventListener("click", () => openReportModal(rep));
      links.appendChild(btnOpen);

      if (rep.pdf_url) {
        const aPdf = document.createElement("a");
        aPdf.className = "link-btn";
        aPdf.href = rep.pdf_url;
        aPdf.target = "_blank";
        aPdf.rel = "noopener";
        aPdf.textContent = "PDF";
        links.appendChild(aPdf);
      }
      if (rep.md_url) {
        const aMd = document.createElement("a");
        aMd.className = "link-btn";
        aMd.href = rep.md_url;
        aMd.target = "_blank";
        aMd.rel = "noopener";
        aMd.textContent = "MD";
        links.appendChild(aMd);
      }

      row.append(info, links);
      list.appendChild(row);
    });
  }

  function renderManualCsvs(files) {
    const ul = $("manual-csv-list");
    ul.replaceChildren();
    if (!files || !files.length) {
      const li = document.createElement("li");
      li.className = "muted";
      li.textContent = "Nenhum CSV manual importado.";
      ul.appendChild(li);
      return;
    }
    files.forEach((name) => {
      const li = document.createElement("li");
      li.textContent = name;
      ul.appendChild(li);
    });
  }

  async function refreshAll() {
    try {
      const [statusRes, reportsRes] = await Promise.all([
        fetch("/api/status"),
        fetch("/api/reports"),
      ]);
      if (!statusRes.ok || !reportsRes.ok) return;

      const data = await statusRes.json();
      const repData = await reportsRes.json();

      $("meta-pill").textContent = `v${data.version} • ${data.config_hash}`;
      renderSignals(data.analysis);
      renderReports(repData.reports || []);
      renderManualCsvs(data.manual_csvs || []);

      const u = data.universe || {};
      const bdrInfo = u.br_bdr ? ` (${u.br_equity || 0} Ações BR • ${u.br_bdr} BDRs)` : "";
      if (data.fetch && data.fetch.updated_at) {
        const s = data.fetch.summary || {};
        $("fetch-meta").textContent =
          `Universo: ${u.tradable || 0} ProfitChart${bdrInfo} • ` +
          `Última coleta: ${data.fetch.updated_at} (${s.ok || 0}/${s.total || 0} OK)`;
      } else {
        $("fetch-meta").textContent = `${u.tradable || 0} ProfitChart${bdrInfo} • ${u.macro || 0} Macro`;
      }

      const btBar = $("backtest-bar");
      if (data.backtest && data.backtest.cagr !== null && data.backtest.cagr !== undefined) {
        btBar.hidden = false;
        const bt = data.backtest;
        const modeTag =
          bt.mode === "hedge_bova11"
            ? "Hedge 100% BOVA11/IVVB11"
            : bt.mode === "long_short"
              ? "Long & Short"
              : "Long-Only";
        $("backtest-summary").textContent =
          `[${modeTag}] ${bt.start_date} → ${bt.end_date} | CAGR ${fmtPct(bt.cagr, 2, true)} | ` +
          `Sharpe ${Number(bt.sharpe).toFixed(2)} | Max DD ${fmtPct(bt.max_drawdown, 2)} | ` +
          `${bt.n_trades} trades`;
      } else {
        btBar.hidden = true;
      }

      if (data.active_job && data.active_job.status === "running") {
        setBusy(true);
        setStatus("running", data.active_job.message);
        pollJob(data.active_job.job_id);
      }
    } catch (err) {
      setStatus("error", `Falha ao conectar ao servidor local: ${err.message}`);
    }
  }

  function pollJob(jobId) {
    if (pollTimer) clearInterval(pollTimer);
    pollTimer = setInterval(async () => {
      try {
        const res = await fetch(`/api/jobs/${encodeURIComponent(jobId)}`);
        if (!res.ok) return;
        const job = await res.json();
        logOutput.textContent = (job.logs || []).join("\n");

        if (job.status === "running") {
          setStatus("running", `${job.message} (${job.progress}%)`);
        } else {
          clearInterval(pollTimer);
          pollTimer = null;
          setBusy(false);
          if (job.status === "completed") {
            setStatus("ok", job.message);
          } else {
            setStatus("error", job.message);
            logDrawer.open = true;
          }
          await refreshAll();
        }
      } catch (err) {
        clearInterval(pollTimer);
        pollTimer = null;
        setBusy(false);
        setStatus("error", `Erro ao consultar tarefa: ${err.message}`);
      }
    }, 800);
  }

  async function triggerAction(action, queryParams = "") {
    setBusy(true);
    setStatus("running", `Disparando ${action}...`);
    logDrawer.open = true;
    try {
      const url = `/api/actions/${encodeURIComponent(action)}${queryParams}`;
      const res = await fetch(url, { method: "POST" });
      const payload = await res.json();
      if (!res.ok) {
        setBusy(false);
        setStatus("error", payload.detail || "Não foi possível iniciar a ação.");
        return;
      }
      logOutput.textContent = (payload.logs || []).join("\n");
      pollJob(payload.job_id);
    } catch (err) {
      setBusy(false);
      setStatus("error", `Falha de rede local: ${err.message}`);
    }
  }

  async function uploadCsvFile(file) {
    if (!file) return;
    uploadFeedback.className = "upload-feedback";
    uploadFeedback.textContent = `Validando ${file.name}...`;
    const form = new FormData();
    form.append("file", file);
    try {
      const res = await fetch("/api/upload-csv", { method: "POST", body: form });
      const payload = await res.json();
      if (!res.ok) {
        uploadFeedback.className = "upload-feedback err";
        uploadFeedback.textContent = payload.detail || "Falha ao importar CSV.";
        return;
      }
      uploadFeedback.className = "upload-feedback ok";
      uploadFeedback.textContent =
        `${payload.filename} importado (${payload.n_rows} pregões: ` +
        `${payload.start_date} a ${payload.end_date}).`;
      await refreshAll();
    } catch (err) {
      uploadFeedback.className = "upload-feedback err";
      uploadFeedback.textContent = `Erro no upload: ${err.message}`;
    } finally {
      csvInput.value = "";
    }
  }

  // Event bindings
  classFilterButtons.forEach((btn) => {
    btn.addEventListener("click", () => {
      activeClassFilter = btn.dataset.classFilter || "all";
      classFilterButtons.forEach((b) => {
        const isActive = b === btn;
        b.classList.toggle("active", isActive);
        b.setAttribute("aria-selected", isActive ? "true" : "false");
      });
      if (latestAnalysis) renderSignals(latestAnalysis);
    });
  });

  actionButtons.forEach((btn) => {
    btn.addEventListener("click", () => triggerAction(btn.dataset.action));
  });

  if (btnRunBacktest && btModeDialog) {
    btnRunBacktest.addEventListener("click", () => {
      if (typeof btModeDialog.showModal === "function") {
        btModeDialog.showModal();
      } else {
        btModeDialog.setAttribute("open", "");
      }
    });
  }
  if (btnCloseBtMode && btModeDialog) {
    btnCloseBtMode.addEventListener("click", () => btModeDialog.close());
  }
  if (btModeDialog) {
    btModeDialog.addEventListener("click", (e) => {
      if (e.target === btModeDialog) btModeDialog.close();
    });
  }
  btModeButtons.forEach((btn) => {
    btn.addEventListener("click", () => {
      const mode = btn.dataset.btMode;
      if (btModeDialog) btModeDialog.close();
      triggerAction("backtest", `?mode=${encodeURIComponent(mode)}`);
    });
  });

  csvInput.addEventListener("change", (e) => {
    const file = e.target.files && e.target.files[0];
    uploadCsvFile(file);
  });

  ["dragenter", "dragover"].forEach((evt) => {
    dropzone.addEventListener(evt, (e) => {
      e.preventDefault();
      dropzone.classList.add("dragover");
    });
  });

  ["dragleave", "drop"].forEach((evt) => {
    dropzone.addEventListener(evt, (e) => {
      e.preventDefault();
      dropzone.classList.remove("dragover");
    });
  });

  dropzone.addEventListener("drop", (e) => {
    const file = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0];
    uploadCsvFile(file);
  });

  // Theme toggle
  const savedTheme = localStorage.getItem("radar-theme");
  if (savedTheme === "dark" || savedTheme === "light") {
    document.documentElement.dataset.theme = savedTheme;
  }

  themeToggle.addEventListener("click", () => {
    const prefersDark = window.matchMedia("(prefers-color-scheme: dark)").matches;
    const current = document.documentElement.dataset.theme || (prefersDark ? "dark" : "light");
    const next = current === "dark" ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    localStorage.setItem("radar-theme", next);
  });

  // Backtest Modal & Minimalist Inline SVG Equity Curve
  function downsample(arr, maxPoints = 320) {
    if (arr.length <= maxPoints) return arr;
    const step = (arr.length - 1) / (maxPoints - 1);
    const out = [];
    for (let i = 0; i < maxPoints; i += 1) {
      out.push(arr[Math.round(i * step)]);
    }
    return out;
  }

  function renderEquityChart(rawPoints) {
    const wrap = $("bt-chart-wrap");
    const readout = $("bt-hover-readout");
    wrap.replaceChildren();

    if (!rawPoints || rawPoints.length < 2) {
      const p = document.createElement("p");
      p.className = "muted";
      p.textContent = "Curva de capital indisponível. Rode o backtest novamente.";
      wrap.appendChild(p);
      return;
    }

    const pts = downsample(rawPoints, 320);
    const W = 820;
    const H = 260;
    const pad = { top: 14, right: 16, bottom: 28, left: 54 };
    const plotW = W - pad.left - pad.right;
    const plotH = H - pad.top - pad.bottom;

    const allVals = [];
    pts.forEach((p) => {
      ["equity", "bova11", "ivvb11", "cdi"].forEach((k) => {
        if (typeof p[k] === "number" && Number.isFinite(p[k])) allVals.push(p[k]);
      });
    });

    const minV = Math.min(0.95, ...allVals);
    const maxV = Math.max(1.05, ...allVals);
    const spanV = Math.max(maxV - minV, 0.05);

    const xOf = (i) => pad.left + (i / (pts.length - 1)) * plotW;
    const yOf = (v) => pad.top + (1 - (v - minV) / spanV) * plotH;

    const ns = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(ns, "svg");
    svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
    svg.setAttribute("class", "bt-svg");
    svg.setAttribute("role", "img");
    svg.setAttribute("aria-label", "Curva de capital comparada a BOVA11, IVVB11 e CDI");

    // Horizontal gridlines (5 ticks)
    for (let g = 0; g <= 4; g += 1) {
      const val = minV + (spanV * g) / 4;
      const y = yOf(val);
      const line = document.createElementNS(ns, "line");
      line.setAttribute("x1", String(pad.left));
      line.setAttribute("x2", String(W - pad.right));
      line.setAttribute("y1", y.toFixed(1));
      line.setAttribute("y2", y.toFixed(1));
      line.setAttribute("stroke", "currentColor");
      line.setAttribute("stroke-opacity", "0.10");
      line.setAttribute("stroke-width", "1");
      svg.appendChild(line);

      const label = document.createElementNS(ns, "text");
      label.setAttribute("x", String(pad.left - 8));
      label.setAttribute("y", (y + 3.5).toFixed(1));
      label.setAttribute("text-anchor", "end");
      label.setAttribute("fill", "currentColor");
      label.setAttribute("fill-opacity", "0.55");
      label.setAttribute("font-size", "10");
      label.setAttribute("font-family", "ui-monospace, Menlo, monospace");
      label.textContent = `${((val - 1) * 100 >= 0 ? "+" : "")}${((val - 1) * 100).toFixed(0)}%`;
      svg.appendChild(label);
    }

    // X-axis year ticks
    let lastYear = "";
    pts.forEach((p, idx) => {
      const yr = String(p.date).slice(0, 4);
      if (yr !== lastYear && (idx === 0 || idx > 15)) {
        lastYear = yr;
        const x = xOf(idx);
        const t = document.createElementNS(ns, "text");
        t.setAttribute("x", x.toFixed(1));
        t.setAttribute("y", String(H - 8));
        t.setAttribute("text-anchor", "middle");
        t.setAttribute("fill", "currentColor");
        t.setAttribute("fill-opacity", "0.55");
        t.setAttribute("font-size", "10");
        t.setAttribute("font-family", "ui-monospace, Menlo, monospace");
        t.textContent = yr;
        svg.appendChild(t);
      }
    });

    const seriesDefs = [
      { key: "cdi", stroke: "#8e8a83", width: "1.4", dash: "4 3" },
      { key: "ivvb11", stroke: "#059669", width: "1.6", dash: "" },
      { key: "bova11", stroke: "#2563eb", width: "1.6", dash: "" },
      { key: "equity", stroke: "currentColor", width: "2.3", dash: "" },
    ];

    seriesDefs.forEach((def) => {
      const coords = [];
      pts.forEach((p, idx) => {
        if (typeof p[def.key] === "number" && Number.isFinite(p[def.key])) {
          coords.push(`${xOf(idx).toFixed(1)},${yOf(p[def.key]).toFixed(1)}`);
        }
      });
      if (coords.length < 2) return;
      const poly = document.createElementNS(ns, "polyline");
      poly.setAttribute("fill", "none");
      poly.setAttribute("stroke", def.stroke);
      poly.setAttribute("stroke-width", def.width);
      if (def.dash) poly.setAttribute("stroke-dasharray", def.dash);
      poly.setAttribute("stroke-linejoin", "round");
      poly.setAttribute("points", coords.join(" "));
      svg.appendChild(poly);
    });

    // Interactive crosshair
    const guide = document.createElementNS(ns, "line");
    guide.setAttribute("y1", String(pad.top));
    guide.setAttribute("y2", String(H - pad.bottom));
    guide.setAttribute("stroke", "currentColor");
    guide.setAttribute("stroke-opacity", "0.28");
    guide.setAttribute("stroke-dasharray", "2 2");
    guide.setAttribute("visibility", "hidden");
    svg.appendChild(guide);

    const fmtRet = (v) =>
      typeof v === "number" && Number.isFinite(v) ? fmtPct(v - 1, 1, true) : "—";

    const overlay = document.createElementNS(ns, "rect");
    overlay.setAttribute("x", String(pad.left));
    overlay.setAttribute("y", String(pad.top));
    overlay.setAttribute("width", String(plotW));
    overlay.setAttribute("height", String(plotH));
    overlay.setAttribute("fill", "transparent");

    overlay.addEventListener("mousemove", (e) => {
      const rect = svg.getBoundingClientRect();
      const relX = ((e.clientX - rect.left) / rect.width) * W;
      const frac = Math.min(1, Math.max(0, (relX - pad.left) / plotW));
      const idx = Math.round(frac * (pts.length - 1));
      const p = pts[idx];
      const x = xOf(idx);
      guide.setAttribute("x1", x.toFixed(1));
      guide.setAttribute("x2", x.toFixed(1));
      guide.setAttribute("visibility", "visible");
      readout.textContent =
        `${p.date} | Radar ${fmtRet(p.equity)} | BOVA11 ${fmtRet(p.bova11)} | ` +
        `IVVB11 ${fmtRet(p.ivvb11)} | CDI ${fmtRet(p.cdi)} | Exp ${fmtPct(p.exposure, 0)}`;
    });

    overlay.addEventListener("mouseleave", () => {
      guide.setAttribute("visibility", "hidden");
      const last = pts[pts.length - 1];
      readout.textContent =
        `Final (${last.date}): Radar ${fmtRet(last.equity)} | BOVA11 ${fmtRet(last.bova11)} | ` +
        `IVVB11 ${fmtRet(last.ivvb11)} | CDI ${fmtRet(last.cdi)}`;
    });

    svg.appendChild(overlay);
    wrap.appendChild(svg);

    const last = pts[pts.length - 1];
    readout.textContent =
      `Final (${last.date}): Radar ${fmtRet(last.equity)} | BOVA11 ${fmtRet(last.bova11)} | ` +
      `IVVB11 ${fmtRet(last.ivvb11)} | CDI ${fmtRet(last.cdi)}`;
  }

  async function openBacktestModal() {
    try {
      const res = await fetch("/api/backtest");
      if (!res.ok) {
        setStatus("error", "Execute o Backtest primeiro para visualizar a curva.");
        return;
      }
      const data = await res.json();
      const s = data.strategy;

      const modeTitle =
        data.mode === "hedge_bova11"
          ? "Radar Hedge 100% BOVA11 / IVVB11 (Portable Alpha)"
          : data.mode === "long_short"
            ? "Radar Long & Short (CDI)"
            : "Radar Long-Only (CDI)";

      $("bt-dialog-title").textContent = `Curva de Capital — ${modeTitle}`;
      $("bt-dialog-sub").textContent =
        `${s.start_date} a ${s.end_date} • Cadência ${data.rebalance_days}d • ` +
        `Lag D+${data.execution_lag_days} • ${data.cash_assumption}`;

      renderEquityChart(data.equity_curve || []);

      const tbody = $("bt-compare-body");
      tbody.replaceChildren();
      const rows = [
        {
          name: modeTitle,
          total_return: s.total_return,
          cagr: s.cagr,
          annual_vol: s.annual_vol,
          sharpe: s.sharpe,
          max_drawdown: s.max_drawdown,
          highlight: true,
        },
        ...(data.benchmarks || []),
      ];

      rows.forEach((r) => {
        const tr = document.createElement("tr");
        const cells = [
          { text: r.name, num: false, strong: Boolean(r.highlight) },
          { text: fmtPct(r.total_return, 2, true), num: true, strong: Boolean(r.highlight) },
          { text: fmtPct(r.cagr, 2, true), num: true, strong: Boolean(r.highlight) },
          { text: fmtPct(r.annual_vol, 2), num: true, strong: false },
          { text: Number(r.sharpe).toFixed(2), num: true, strong: Boolean(r.highlight) },
          { text: fmtPct(r.max_drawdown, 2), num: true, strong: false },
        ];
        cells.forEach((c) => {
          const td = document.createElement("td");
          if (c.num) td.className = "num mono";
          if (c.strong) {
            const b = document.createElement("strong");
            b.textContent = c.text;
            td.appendChild(b);
          } else {
            td.textContent = c.text;
          }
          tr.appendChild(td);
        });
        tbody.appendChild(tr);
      });

      const ops = $("bt-ops-grid");
      ops.replaceChildren();
      const lTr = s.n_long_trades ?? s.n_trades;
      const sTr = s.n_short_trades ?? 0;
      const corrStr =
        s.corr_bova11 !== null && s.corr_bova11 !== undefined
          ? `${s.corr_bova11 >= 0 ? "+" : ""}${Number(s.corr_bova11).toFixed(2)}`
          : "—";
      const opsItems = [
        ["Operações (L / S)", `${s.n_trades} (${lTr}L / ${sTr}S)`],
        [
          "Hit Rate / Corr BOVA",
          `${fmtPct(s.hit_rate, 1)} / ${corrStr}`,
        ],
        [
          "Exp. Média (L / S)",
          `${fmtPct(s.avg_long_exposure, 1)} / ${fmtPct(s.avg_short_exposure, 1)}`,
        ],
        ["CDI Garantia / Custo", `${fmtPct(s.cash_yield_return, 1, true)} / -${fmtPct(s.total_cost_drag, 2)}`],
      ];
      opsItems.forEach(([lbl, val]) => {
        const cell = document.createElement("div");
        cell.className = "bt-ops-cell";
        const sp = document.createElement("span");
        sp.textContent = lbl;
        const st = document.createElement("strong");
        st.textContent = val;
        cell.append(sp, st);
        ops.appendChild(cell);
      });

      if (typeof backtestDialog.showModal === "function") {
        backtestDialog.showModal();
      } else {
        backtestDialog.setAttribute("open", "");
      }
    } catch (err) {
      setStatus("error", `Erro ao carregar curva de backtest: ${err.message}`);
    }
  }

  if (btnOpenBacktest) {
    btnOpenBacktest.addEventListener("click", openBacktestModal);
  }
  if (btnCloseBacktest) {
    btnCloseBacktest.addEventListener("click", () => backtestDialog.close());
  }
  if (backtestDialog) {
    backtestDialog.addEventListener("click", (e) => {
      if (e.target === backtestDialog) backtestDialog.close();
    });
  }

  // Visualizador Interno de Relatórios (PDF inline + Markdown seguro em DOM)
  function appendInlineMd(parent, text) {
    const tokenRe = /(\*\*[^*]+\*\*|`[^`]+`|\*[^*]+\*)/g;
    let last = 0;
    let match;
    while ((match = tokenRe.exec(text)) !== null) {
      if (match.index > last) {
        parent.appendChild(document.createTextNode(text.slice(last, match.index)));
      }
      const tok = match[0];
      if (tok.startsWith("**") && tok.endsWith("**")) {
        const strong = document.createElement("strong");
        strong.textContent = tok.slice(2, -2);
        parent.appendChild(strong);
      } else if (tok.startsWith("`") && tok.endsWith("`")) {
        const code = document.createElement("code");
        code.textContent = tok.slice(1, -1);
        parent.appendChild(code);
      } else if (tok.startsWith("*") && tok.endsWith("*")) {
        const em = document.createElement("em");
        em.textContent = tok.slice(1, -1);
        parent.appendChild(em);
      }
      last = tokenRe.lastIndex;
    }
    if (last < text.length) {
      parent.appendChild(document.createTextNode(text.slice(last)));
    }
  }

  function renderSafeMarkdownDom(mdText) {
    const root = document.createElement("div");
    root.className = "rep-md-scroll";
    const lines = mdText.split(/\r?\n/);
    let i = 0;

    while (i < lines.length) {
      const line = lines[i].trim();
      if (!line) {
        i += 1;
        continue;
      }
      if (line === "---") {
        root.appendChild(document.createElement("hr"));
        i += 1;
        continue;
      }
      if (line.startsWith("### ")) {
        const h = document.createElement("h3");
        appendInlineMd(h, line.slice(4));
        root.appendChild(h);
        i += 1;
        continue;
      }
      if (line.startsWith("## ")) {
        const h = document.createElement("h2");
        appendInlineMd(h, line.slice(3));
        root.appendChild(h);
        i += 1;
        continue;
      }
      if (line.startsWith("# ")) {
        const h = document.createElement("h1");
        appendInlineMd(h, line.slice(2));
        root.appendChild(h);
        i += 1;
        continue;
      }
      if (line.startsWith("> ")) {
        const bq = document.createElement("blockquote");
        while (i < lines.length && lines[i].trim().startsWith("> ")) {
          const p = document.createElement("p");
          appendInlineMd(p, lines[i].trim().slice(2));
          bq.appendChild(p);
          i += 1;
        }
        root.appendChild(bq);
        continue;
      }
      if (line.startsWith("- ")) {
        const ul = document.createElement("ul");
        while (i < lines.length && lines[i].trim().startsWith("- ")) {
          const li = document.createElement("li");
          appendInlineMd(li, lines[i].trim().slice(2));
          ul.appendChild(li);
          i += 1;
        }
        root.appendChild(ul);
        continue;
      }
      if (line.startsWith("|") && i + 1 < lines.length && lines[i + 1].trim().startsWith("|")) {
        const wrap = document.createElement("div");
        wrap.className = "rep-md-table-wrap";
        const table = document.createElement("table");
        table.className = "rep-md-table";
        const splitRow = (r) =>
          r
            .trim()
            .replace(/^\|/, "")
            .replace(/\|$/, "")
            .split("|")
            .map((c) => c.trim());

        const thead = document.createElement("thead");
        const hr = document.createElement("tr");
        splitRow(lines[i]).forEach((cell) => {
          const th = document.createElement("th");
          appendInlineMd(th, cell);
          hr.appendChild(th);
        });
        thead.appendChild(hr);
        table.appendChild(thead);
        i += 2; // pula linha separadora | :--- |

        const tbody = document.createElement("tbody");
        while (i < lines.length && lines[i].trim().startsWith("|")) {
          const tr = document.createElement("tr");
          splitRow(lines[i]).forEach((cell) => {
            const td = document.createElement("td");
            appendInlineMd(td, cell);
            tr.appendChild(td);
          });
          tbody.appendChild(tr);
          i += 1;
        }
        table.appendChild(tbody);
        wrap.appendChild(table);
        root.appendChild(wrap);
        continue;
      }

      const p = document.createElement("p");
      appendInlineMd(p, line);
      root.appendChild(p);
      i += 1;
    }
    return root;
  }

  async function showReportMode(mode) {
    if (!activeReport) return;
    const isPdf = mode === "pdf" && activeReport.pdf_url;
    tabRepPdf.classList.toggle("active", Boolean(isPdf));
    tabRepPdf.setAttribute("aria-selected", String(Boolean(isPdf)));
    tabRepMd.classList.toggle("active", !isPdf);
    tabRepMd.setAttribute("aria-selected", String(!isPdf));

    repViewerBody.replaceChildren();

    if (isPdf) {
      repExternalLink.href = activeReport.pdf_url;
      const iframe = document.createElement("iframe");
      iframe.className = "rep-pdf-frame";
      iframe.src = activeReport.pdf_url;
      iframe.title = `Relatório PDF ${activeReport.date}`;
      repViewerBody.appendChild(iframe);
      return;
    }

    if (!activeReport.md_url) {
      const p = document.createElement("p");
      p.className = "muted";
      p.style.padding = "18px";
      p.textContent = "Arquivo Markdown não disponível para esta edição.";
      repViewerBody.appendChild(p);
      return;
    }

    repExternalLink.href = activeReport.md_url;
    const loading = document.createElement("p");
    loading.className = "muted";
    loading.style.padding = "18px";
    loading.textContent = "Carregando relatório Markdown...";
    repViewerBody.appendChild(loading);

    try {
      const res = await fetch(activeReport.md_url);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const text = await res.text();
      repViewerBody.replaceChildren(renderSafeMarkdownDom(text));
    } catch (err) {
      loading.textContent = `Erro ao carregar Markdown: ${err.message}`;
    }
  }

  function openReportModal(rep) {
    activeReport = rep;
    $("rep-dialog-title").textContent = `Relatório Quinzenal — ${rep.date}`;
    $("rep-dialog-sub").textContent = rep.pdf_size_kb
      ? `PDF (${rep.pdf_size_kb} KB) • Markdown • Atualizado em ${rep.updated_at}`
      : `Markdown • Atualizado em ${rep.updated_at}`;

    tabRepPdf.disabled = !rep.pdf_url;
    tabRepMd.disabled = !rep.md_url;

    const initialMode = rep.pdf_url ? "pdf" : "md";
    showReportMode(initialMode);

    if (typeof reportDialog.showModal === "function") {
      reportDialog.showModal();
    } else {
      reportDialog.setAttribute("open", "");
    }
  }

  if (tabRepPdf) tabRepPdf.addEventListener("click", () => showReportMode("pdf"));
  if (tabRepMd) tabRepMd.addEventListener("click", () => showReportMode("md"));
  if (btnCloseReport) btnCloseReport.addEventListener("click", () => reportDialog.close());
  if (reportDialog) {
    reportDialog.addEventListener("click", (e) => {
      if (e.target === reportDialog) reportDialog.close();
    });
  }

  refreshAll();
})();
