(function () {
  "use strict";

  const state = {
    view: "live",
    overview: null,
    runs: [],
    compare: null,
    curve: null,
    telemetry: null,
    filterText: "",
    filterProfile: "all",
  };

  function esc(val) {
    return String(val ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function fmt(val, digits = 2, suffix = "") {
    if (val === null || val === undefined || Number.isNaN(Number(val))) {
      return "—";
    }
    return Number(val).toFixed(digits) + suffix;
  }

  function verdictBadge(verdict) {
    const v = String(verdict || "MISSING").toUpperCase();
    if (v === "FEASIBLE" || v === "PASS") return '<span class="badge pass">PASS ✓</span>';
    if (v === "INFEASIBLE" || v === "FAIL") return '<span class="badge fail">FAIL ✗</span>';
    if (v === "INCONCLUSIVE") return '<span class="badge warn">INCONCLUSIVE ?</span>';
    return '<span class="badge missing">MISSING —</span>';
  }

  function provBadge(prov) {
    const p = String(prov || "MISSING").toUpperCase();
    if (p === "MEASURED") return '<span class="pill measured">MEASURED</span>';
    if (p === "DEMO") return '<span class="pill demo">DEMO</span>';
    return '<span class="pill missing">MISSING</span>';
  }

  async function fetchJson(url) {
    const res = await fetch(url, { cache: "no-store" });
    if (!res.ok) throw new Error(`HTTP ${res.status} for ${url}`);
    return res.json();
  }

  function renderHeader() {
    const ov = state.overview;
    if (!ov) return;
    document.getElementById("app-version").textContent = "v" + ov.version;
    const pill = document.getElementById("provenance-pill");
    const p = String(ov.provenance || "MISSING").toUpperCase();
    pill.textContent = p;
    pill.className = "pill " + p.toLowerCase();

    const banner = document.getElementById("notice-banner");
    if (p === "DEMO") {
      banner.hidden = false;
      banner.className = "notice demo";
      banner.textContent = ov.notice || "DEMO DATA — Synthetic fixture for offline preview only.";
    } else if (p === "MISSING") {
      banner.hidden = false;
      banner.className = "notice";
      banner.textContent = ov.notice || "MISSING — No saved runs loaded.";
    } else {
      banner.hidden = true;
    }
  }

  function renderLive() {
    const el = document.getElementById("view-live");
    const ov = state.overview;
    if (!ov || !ov.latest_run) {
      el.innerHTML =
        '<h1>Live Run</h1>' +
        '<p class="subtitle">Latest benchmark status and SLO check.</p>' +
        '<div class="empty">MISSING — No saved runs available. Start a run with <code>slokern bench</code>, pass <code>--runs-dir</code>, or preview with <code>--demo</code>.</div>';
      return;
    }
    const r = ov.latest_run;
    const slo = ov.slo || {};
    const ttftOk = r.ttft_p95_ms != null && slo.ttft_p95_ms != null ? r.ttft_p95_ms <= slo.ttft_p95_ms : null;
    const e2eOk = r.e2e_p95_ms != null && slo.e2e_p95_ms != null ? r.e2e_p95_ms <= slo.e2e_p95_ms : null;

    el.innerHTML = `
      <h1>Live / Latest Run ${verdictBadge(r.verdict)} ${provBadge(r.provenance)}</h1>
      <p class="subtitle">${esc(r.display_name || r.run_id)} · profile: ${esc(r.profile || "—")} · model: ${esc(r.model || ov.environment?.model || "MISSING")}</p>
      <div class="grid-4">
        <div class="card">
          <div class="card-label">Achieved Rate</div>
          <div class="card-value">${fmt(r.achieved_rps, 2, " req/s")}</div>
          <div class="card-note">Offered: ${fmt(r.offered_rps, 2, " req/s")}</div>
        </div>
        <div class="card">
          <div class="card-label">TTFT p95</div>
          <div class="card-value">${fmt(r.ttft_p95_ms, 1, " ms")}</div>
          <div class="card-note">SLO: ≤ ${fmt(slo.ttft_p95_ms, 0, " ms")} ${ttftOk === true ? "· PASS ✓" : ttftOk === false ? "· FAIL ✗" : "· MISSING —"}</div>
        </div>
        <div class="card">
          <div class="card-label">E2E p95</div>
          <div class="card-value">${fmt(r.e2e_p95_ms, 1, " ms")}</div>
          <div class="card-note">SLO: ≤ ${fmt(slo.e2e_p95_ms, 0, " ms")} ${e2eOk === true ? "· PASS ✓" : e2eOk === false ? "· FAIL ✗" : "· MISSING —"}</div>
        </div>
        <div class="card">
          <div class="card-label">Errors</div>
          <div class="card-value">${r.errors ?? "—"} / ${r.count ?? "—"}</div>
          <div class="card-note">Telemetry: ${esc(r.telemetry_status || ov.telemetry_status || "MISSING")}</div>
        </div>
      </div>
      <div class="grid-4">
        <div class="card">
          <div class="card-label">Output Throughput</div>
          <div class="card-value">${fmt(r.output_tok_s, 1, " tok/s")}</div>
          <div class="card-note">Total: ${fmt(r.total_tok_s, 1, " tok/s")}</div>
        </div>
        <div class="card">
          <div class="card-label">ITL p99 / Max</div>
          <div class="card-value">${fmt(r.itl_p99_ms, 1, " ms")}</div>
          <div class="card-note">Max: ${fmt(r.itl_max_ms, 1, " ms")}</div>
        </div>
        <div class="card">
          <div class="card-label">Peak VRAM</div>
          <div class="card-value">${fmt(r.peak_mib, 0, " MiB")}</div>
          <div class="card-note">Power avg: ${fmt(r.avg_watts, 1, " W")}</div>
        </div>
        <div class="card">
          <div class="card-label">Peak Temp</div>
          <div class="card-value">${fmt(r.peak_c, 0, " °C")}</div>
          <div class="card-note">SW_POWER_CAP: ${r.sw_power_cap_frac != null ? fmt(r.sw_power_cap_frac * 100, 1, "%") : "—"}</div>
        </div>
      </div>`;
  }

  function renderHistory() {
    const el = document.getElementById("view-history");
    const all = state.runs || [];
    if (!all.length) {
      el.innerHTML =
        '<h1>Run History</h1><p class="subtitle">Every saved benchmark window with explicit provenance.</p>' +
        '<div class="empty">MISSING — No runs found.</div>';
      return;
    }
    const q = state.filterText.trim().toLowerCase();
    const prof = state.filterProfile;
    const rows = all.filter((r) => {
      if (prof !== "all" && r.profile !== prof) return false;
      if (!q) return true;
      return `${r.run_id} ${r.display_name || ""} ${r.profile || ""} ${r.verdict || ""}`.toLowerCase().includes(q);
    });

    const bodyHtml = rows
      .map(
        (r) => `<tr>
          <td>${esc(r.display_name || r.run_id)}</td>
          <td>${esc(r.profile || "—")}</td>
          <td>${provBadge(r.provenance)}</td>
          <td class="num">${fmt(r.offered_rps, 2)}</td>
          <td class="num">${fmt(r.achieved_rps, 2)}</td>
          <td class="num">${fmt(r.ttft_p95_ms, 1)}</td>
          <td class="num">${fmt(r.e2e_p95_ms, 1)}</td>
          <td class="num">${fmt(r.itl_p99_ms, 1)}</td>
          <td class="num">${fmt(r.peak_mib, 0)}</td>
          <td class="num">${r.errors ?? "—"}</td>
          <td>${verdictBadge(r.verdict)}</td>
        </tr>`
      )
      .join("");

    el.innerHTML = `
      <h1>Run History</h1>
      <p class="subtitle">${rows.length} of ${all.length} window(s) shown. Missing telemetry stays — (never zero-filled).</p>
      <div class="controls">
        <input type="search" id="hist-search" placeholder="Filter run ID or verdict" value="${esc(state.filterText)}" aria-label="Filter runs">
        <select id="hist-profile" aria-label="Filter profile">
          <option value="all"${prof === "all" ? " selected" : ""}>All profiles</option>
          <option value="baseline"${prof === "baseline" ? " selected" : ""}>baseline</option>
          <option value="tuned"${prof === "tuned" ? " selected" : ""}>tuned</option>
          <option value="candidate"${prof === "candidate" ? " selected" : ""}>candidate</option>
        </select>
      </div>
      <div class="table-wrap">
        <table>
          <thead><tr>
            <th>Run</th><th>Profile</th><th>Data</th>
            <th class="num">Offer req/s</th><th class="num">Ach req/s</th>
            <th class="num">TTFT p95 ms</th><th class="num">E2E p95 ms</th>
            <th class="num">ITL p99 ms</th><th class="num">VRAM MiB</th>
            <th class="num">Errors</th><th>Verdict</th>
          </tr></thead>
          <tbody>${bodyHtml || '<tr><td colspan="11">No matching runs.</td></tr>'}</tbody>
        </table>
      </div>`;

    document.getElementById("hist-search").addEventListener("input", (e) => {
      state.filterText = e.target.value;
      renderHistory();
      const inp = document.getElementById("hist-search");
      inp.focus();
      inp.setSelectionRange(inp.value.length, inp.value.length);
    });
    document.getElementById("hist-profile").addEventListener("change", (e) => {
      state.filterProfile = e.target.value;
      renderHistory();
    });
  }

  function fmtStat(stat, digits = 2, suffix = "") {
    if (!stat || stat.mean === null || stat.mean === undefined) return "MISSING —";
    const base = fmt(stat.mean, digits, suffix);
    if (stat.n > 1 && stat.min !== null && stat.max !== null) {
      return `${base} [${fmt(stat.min, digits)}–${fmt(stat.max, digits)}]`;
    }
    return base;
  }

  function renderCompare() {
    const el = document.getElementById("view-compare");
    const cmp = state.compare;
    if (!cmp || !cmp.baseline || !cmp.tuned) {
      el.innerHTML =
        '<h1>Baseline vs Tuned</h1><p class="subtitle">Side-by-side peak feasible comparison with ranges and tradeoffs.</p>' +
        '<div class="empty">MISSING — Need at least one FEASIBLE baseline run and one FEASIBLE tuned run.</div>';
      return;
    }
    const bm = cmp.baseline.metrics;
    const tm = cmp.tuned.metrics;
    const rows = [
      ["Achieved rate (req/s)", "achieved_rps", 2, ""],
      ["Output throughput (tok/s)", "output_tok_s", 1, ""],
      ["Total throughput (tok/s)", "total_tok_s", 1, ""],
      ["TTFT p95 (ms)", "ttft_p95_ms", 2, ""],
      ["E2E p95 (ms)", "e2e_p95_ms", 2, ""],
      ["ITL mean (ms)", "itl_mean_ms", 2, ""],
      ["ITL p95 (ms)", "itl_p95_ms", 2, ""],
      ["ITL p99 (ms)", "itl_p99_ms", 2, ""],
      ["ITL max (ms)", "itl_max_ms", 2, ""],
      ["Peak VRAM (MiB)", "peak_mib", 1, ""],
      ["Avg power (W)", "avg_watts", 2, ""],
      ["Peak temp (°C)", "peak_c", 1, ""],
      ["SW_POWER_CAP share", "sw_power_cap_frac", 3, ""],
    ];

    const trs = rows
      .map(([lbl, key, d, sfx]) => {
        const bv = bm[key]?.mean;
        const tv = tm[key]?.mean;
        let delta = "—";
        if (bv != null && tv != null && bv !== 0) {
          delta = `${((tv - bv) / bv) * 100 >= 0 ? "+" : ""}${(((tv - bv) / bv) * 100).toFixed(1)}% (${(tv / bv).toFixed(2)}×)`;
        }
        return `<tr><td>${esc(lbl)}</td><td class="num">${esc(fmtStat(bm[key], d, sfx))}</td><td class="num">${esc(fmtStat(tm[key], d, sfx))}</td><td class="num">${esc(delta)}</td></tr>`;
      })
      .join("");

    const tradeHtml = (cmp.tradeoffs || []).length
      ? `<div class="tradeoffs"><strong>Observed tradeoffs at higher load:</strong><ul>${cmp.tradeoffs.map((t) => `<li>${esc(t)}</li>`).join("")}</ul></div>`
      : "";

    el.innerHTML = `
      <h1>Baseline vs Tuned ${provBadge(cmp.provenance)}</h1>
      <p class="subtitle">Baseline n=${cmp.baseline.count_runs} · Tuned n=${cmp.tuned.count_runs}. Ranges show [min–max] across repeats.</p>
      <div class="table-wrap">
        <table>
          <thead><tr><th>Metric</th><th class="num">Baseline</th><th class="num">Tuned</th><th class="num">Delta / Ratio</th></tr></thead>
          <tbody>${trs}</tbody>
        </table>
      </div>
      ${tradeHtml}`;
  }

  function svgScatter(title, points, yKey, yLabel, sloY) {
    const W = 520, H = 260, pl = 54, pr = 20, pt = 18, pb = 38;
    const valid = points.filter((p) => p.offered_rps != null && p[yKey] != null);
    if (!valid.length) {
      return `<div class="chart-card"><div class="chart-title"><span>${esc(title)}</span><span class="badge missing">MISSING —</span></div><div class="empty">No observations for ${esc(yLabel)}.</div></div>`;
    }
    const xs = valid.map((p) => p.offered_rps);
    const ys = valid.map((p) => p[yKey]).concat(sloY != null ? [sloY] : []);
    const xmin = Math.min(...xs) * 0.92;
    const xmax = Math.max(...xs) * 1.06;
    const ymin = 0;
    const ymax = Math.max(...ys) * 1.12 || 1;
    const sx = (v) => pl + ((v - xmin) / Math.max(0.001, xmax - xmin)) * (W - pl - pr);
    const sy = (v) => pt + (1 - (v - ymin) / Math.max(0.001, ymax - ymin)) * (H - pt - pb);

    let grid = "";
    for (let i = 0; i <= 4; i++) {
      const yv = ymin + ((ymax - ymin) * i) / 4;
      const yy = sy(yv);
      grid += `<line x1="${pl}" y1="${yy.toFixed(1)}" x2="${W - pr}" y2="${yy.toFixed(1)}" stroke="#202823" stroke-width="1"/>`;
      grid += `<text x="${pl - 8}" y="${(yy + 4).toFixed(1)}" text-anchor="end" fill="#9AA89F" font-size="10" font-family="ui-monospace, monospace">${yv.toFixed(0)}</text>`;
    }
    const groups = { baseline: [], tuned: [], candidate: [] };
    valid.forEach((p) => {
      (groups[p.profile] || groups.candidate).push(p);
    });
    Object.values(groups).forEach((g) => g.sort((a, b) => a.offered_rps - b.offered_rps));

    const colors = { baseline: "#9AA89F", tuned: "#76B900", candidate: "#ECEFE9" };
    let seriesSvg = "";
    for (const [name, arr] of Object.entries(groups)) {
      if (!arr.length) continue;
      const col = colors[name];
      if (arr.length > 1) {
        const pts = arr.map((p) => `${sx(p.offered_rps).toFixed(1)},${sy(p[yKey]).toFixed(1)}`).join(" ");
        seriesSvg += `<polyline points="${pts}" fill="none" stroke="${col}" stroke-width="2"${name === "baseline" ? ' stroke-dasharray="5,3"' : ""}/>`;
      }
      arr.forEach((p) => {
        const fail = p.verdict === "INFEASIBLE";
        const cx = sx(p.offered_rps).toFixed(1);
        const cy = sy(p[yKey]).toFixed(1);
        seriesSvg += `<circle cx="${cx}" cy="${cy}" r="4.5" fill="${fail ? "#F07167" : col}" stroke="#0B0D0C" stroke-width="1.2"><title>${esc(p.display_name)}: ${fmt(p.offered_rps, 2)} req/s, ${fmt(p[yKey], 1)} ms (${esc(p.verdict)})</title></circle>`;
      });
    }

    let sloSvg = "";
    if (sloY != null) {
      const syVal = sy(sloY).toFixed(1);
      sloSvg = `<line x1="${pl}" y1="${syVal}" x2="${W - pr}" y2="${syVal}" stroke="#F07167" stroke-width="1.5" stroke-dasharray="6,4"/>` +
        `<text x="${W - pr - 4}" y="${(Number(syVal) - 5).toFixed(1)}" text-anchor="end" fill="#F07167" font-size="10" font-family="ui-monospace, monospace">SLO ≤ ${sloY} ms</text>`;
    }

    const xTicks = [
      [xmin, "start"],
      [(xmin + xmax) / 2, "middle"],
      [xmax, "end"],
    ]
      .map(([xv, anchor]) => `<text x="${sx(xv).toFixed(1)}" y="${H - 12}" text-anchor="${anchor}" fill="#9AA89F" font-size="10" font-family="ui-monospace, monospace">${xv.toFixed(1)} req/s</text>`)
      .join("");

    return `
      <div class="chart-card">
        <div class="chart-title"><span>${esc(title)}</span><span>${esc(yLabel)}</span></div>
        <svg class="chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(title)}">
          ${grid}${sloSvg}${seriesSvg}${xTicks}
        </svg>
        <div class="legend">
          <span class="legend-item"><span class="swatch baseline"></span>baseline</span>
          <span class="legend-item"><span class="swatch tuned"></span>tuned</span>
          <span class="legend-item"><span class="swatch fail"></span>FAIL / SLO line</span>
        </div>
      </div>`;
  }

  function renderCurve() {
    const el = document.getElementById("view-curve");
    const c = state.curve;
    if (!c || !c.points || !c.points.length) {
      el.innerHTML =
        '<h1>Latency vs Offered Rate</h1><p class="subtitle">p95 TTFT and p95 E2E plotted against offered request rate with SLO lines.</p>' +
        '<div class="empty">MISSING — No rate-sweep observations loaded.</div>';
      return;
    }
    const slo = c.slo || {};
    el.innerHTML = `
      <h1>Latency vs Offered Rate ${provBadge(c.provenance)}</h1>
      <p class="subtitle">Hover any point for exact run, rate, latency, and PASS/FAIL verdict. Red dots indicate INFEASIBLE runs.</p>
      <div class="grid-2">
        ${svgScatter("TTFT p95 vs Offered Rate", c.points, "ttft_p95_ms", "ms", slo.ttft_p95_ms)}
        ${svgScatter("End-to-End p95 vs Offered Rate", c.points, "e2e_p95_ms", "ms", slo.e2e_p95_ms)}
      </div>`;
  }

  function svgLine(title, samples, key, unit, color) {
    const W = 520, H = 190, pl = 54, pr = 16, pt = 16, pb = 30;
    const valid = samples.filter((s) => s.t != null && s[key] != null);
    if (!valid.length) {
      return `<div class="chart-card"><div class="chart-title"><span>${esc(title)}</span><span class="badge missing">MISSING —</span></div><div class="empty">No ${esc(key)} samples recorded.</div></div>`;
    }
    const xs = valid.map((s) => s.t);
    const ys = valid.map((s) => s[key]);
    const xmin = Math.min(...xs);
    const xmax = Math.max(...xs) || xmin + 1;
    const ymin = Math.min(...ys) * 0.95;
    const ymax = Math.max(...ys) * 1.05 || ymin + 1;
    const sx = (v) => pl + ((v - xmin) / Math.max(0.001, xmax - xmin)) * (W - pl - pr);
    const sy = (v) => pt + (1 - (v - ymin) / Math.max(0.001, ymax - ymin)) * (H - pt - pb);
    const pts = valid.map((s) => `${sx(s.t).toFixed(1)},${sy(s[key]).toFixed(1)}`).join(" ");

    let grid = "";
    for (let i = 0; i <= 3; i++) {
      const yv = ymin + ((ymax - ymin) * i) / 3;
      const yy = sy(yv);
      grid += `<line x1="${pl}" y1="${yy.toFixed(1)}" x2="${W - pr}" y2="${yy.toFixed(1)}" stroke="#202823" stroke-width="1"/>`;
      grid += `<text x="${pl - 8}" y="${(yy + 4).toFixed(1)}" text-anchor="end" fill="#9AA89F" font-size="10" font-family="ui-monospace, monospace">${yv.toFixed(0)}</text>`;
    }
    return `
      <div class="chart-card">
        <div class="chart-title"><span>${esc(title)}</span><span>${fmt(ys[ys.length - 1], 1)} ${esc(unit)} (peak ${fmt(Math.max(...ys), 1)})</span></div>
        <svg class="chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(title)}">
          ${grid}
          <polyline points="${pts}" fill="none" stroke="${color}" stroke-width="2"/>
          <text x="${pl}" y="${H - 8}" fill="#9AA89F" font-size="10" font-family="ui-monospace, monospace">${xmin.toFixed(0)} s</text>
          <text x="${W - pr}" y="${H - 8}" text-anchor="end" fill="#9AA89F" font-size="10" font-family="ui-monospace, monospace">${xmax.toFixed(0)} s</text>
        </svg>
      </div>`;
  }

  function renderTelemetry() {
    const el = document.getElementById("view-telemetry");
    const t = state.telemetry;
    if (!t || !t.samples || !t.samples.length) {
      el.innerHTML =
        '<h1>GPU Telemetry</h1><p class="subtitle">Memory, board power, and temperature time series.</p>' +
        '<div class="empty">MISSING — No NVML telemetry samples found in the selected runs directory.</div>';
      return;
    }
    const caps = t.samples.filter((s) => s.sw_power_cap === true).length;
    const capKnown = t.samples.filter((s) => s.sw_power_cap !== null && s.sw_power_cap !== undefined).length;
    const capText = capKnown ? `${((caps / capKnown) * 100).toFixed(1)}% of samples` : "MISSING —";

    el.innerHTML = `
      <h1>GPU Telemetry ${provBadge(t.provenance)}</h1>
      <p class="subtitle">${t.samples.length} NVML samples · SW_POWER_CAP active: ${esc(capText)}</p>
      <div class="grid-2">
        ${svgLine("GPU Memory Used", t.samples, "used_mib", "MiB", "#76B900")}
        ${svgLine("Board Power Draw", t.samples, "watts", "W", "#E2B84A")}
        ${svgLine("GPU Temperature", t.samples, "temp_c", "°C", "#ECEFE9")}
        ${svgLine("SM Clock", t.samples, "sm_mhz", "MHz", "#97D722")}
      </div>`;
  }

  function renderAll() {
    renderHeader();
    renderLive();
    renderHistory();
    renderCompare();
    renderCurve();
    renderTelemetry();
  }

  function activateTab(viewName) {
    state.view = viewName;
    document.querySelectorAll(".tab").forEach((btn) => {
      const on = btn.dataset.view === viewName;
      btn.classList.toggle("active", on);
      btn.setAttribute("aria-selected", on ? "true" : "false");
    });
    document.querySelectorAll(".view").forEach((sec) => {
      sec.classList.toggle("active", sec.id === "view-" + viewName);
    });
  }

  async function refresh() {
    try {
      const [ov, runsResp, cmp, curve, tel] = await Promise.all([
        fetchJson("/api/overview"),
        fetchJson("/api/runs"),
        fetchJson("/api/compare"),
        fetchJson("/api/curve"),
        fetchJson("/api/telemetry"),
      ]);
      state.overview = ov;
      state.runs = runsResp.runs || [];
      state.compare = cmp;
      state.curve = curve;
      state.telemetry = tel;
      renderAll();
    } catch (err) {
      const banner = document.getElementById("notice-banner");
      banner.hidden = false;
      banner.className = "notice demo";
      banner.textContent = "Failed to load dashboard API: " + err.message;
    }
  }

  document.querySelectorAll(".tab").forEach((btn) => {
    btn.addEventListener("click", () => activateTab(btn.dataset.view));
  });

  refresh();
})();
