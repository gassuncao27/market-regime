(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);

  const actionButtons = Array.from(document.querySelectorAll("[data-action]"));
  const statusDot = $("status-dot");
  const statusText = $("status-text");
  const logDrawer = $("log-drawer");
  const logOutput = $("log-output");
  const dropzone = $("dropzone");
  const csvInput = $("csv-input");
  const uploadFeedback = $("upload-feedback");
  const themeToggle = $("theme-toggle");

  let pollTimer = null;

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
  }

  function setStatus(state, text) {
    statusDot.className = `status-dot ${state}`;
    statusText.textContent = text;
  }

  function renderSignals(analysis) {
    const container = $("signals-container");
    container.replaceChildren();

    if (!analysis) {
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

    const wrap = document.createElement("div");
    wrap.className = "signals-table-wrap";
    const table = document.createElement("table");
    table.className = "signals-table";

    const thead = document.createElement("thead");
    const headRow = document.createElement("tr");
    const cols = [
      { label: "ProfitChart", num: false },
      { label: "Dir.", num: false },
      { label: "Fonte", num: false },
      { label: "Último", num: true },
      { label: "Peso", num: true },
      { label: "Invalidação", num: true },
      { label: "Med 10d", num: true },
      { label: "Assim.", num: true },
      { label: "q-FDR", num: true },
      { label: "Regime", num: false },
    ];
    cols.forEach((c) => {
      const th = document.createElement("th");
      th.textContent = c.label;
      if (c.num) th.className = "num";
      headRow.appendChild(th);
    });
    thead.appendChild(headRow);

    const tbody = document.createElement("tbody");
    analysis.operaveis.forEach((s) => {
      const tr = document.createElement("tr");

      const tdTicker = document.createElement("td");
      tdTicker.className = "mono";
      const b = document.createElement("strong");
      b.textContent = s.ticker_profit;
      tdTicker.appendChild(b);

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

      const tdReg = document.createElement("td");
      tdReg.textContent = s.regime_pt;

      tr.append(tdTicker, tdDir, tdSrc, tdPx, tdW, tdInv, tdMed, tdAsym, tdQ, tdReg);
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

      if (data.fetch && data.fetch.updated_at) {
        const s = data.fetch.summary || {};
        $("fetch-meta").textContent = `Última coleta: ${data.fetch.updated_at} (${s.ok || 0}/${
          s.total || 0
        } OK)`;
      } else {
        $("fetch-meta").textContent = `${data.universe.tradable} ProfitChart • ${data.universe.macro} Macro`;
      }

      const btBar = $("backtest-bar");
      if (data.backtest && data.backtest.cagr !== null && data.backtest.cagr !== undefined) {
        btBar.hidden = false;
        const bt = data.backtest;
        $("backtest-summary").textContent =
          `${bt.start_date} → ${bt.end_date} | CAGR ${fmtPct(bt.cagr, 2, true)} | ` +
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

  async function triggerAction(action) {
    setBusy(true);
    setStatus("running", `Disparando ${action}...`);
    logDrawer.open = true;
    try {
      const res = await fetch(`/api/actions/${encodeURIComponent(action)}`, { method: "POST" });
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
  actionButtons.forEach((btn) => {
    btn.addEventListener("click", () => triggerAction(btn.dataset.action));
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

  refreshAll();
})();
