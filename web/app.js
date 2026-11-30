(() => {
  const state = {
    data: null,
    chartMode: "readiness_sleep",
    contextMode: "full",
  };

  const $ = (id) => document.getElementById(id);

  // ---------- Theme ----------
  function applyTheme(theme) {
    if (theme === "light") {
      document.documentElement.setAttribute("data-theme", "light");
      $("theme-icon").textContent = "☾";
    } else {
      document.documentElement.removeAttribute("data-theme");
      $("theme-icon").textContent = "☀";
    }
    localStorage.setItem("bwg-theme", theme);
  }

  applyTheme(localStorage.getItem("bwg-theme") || "dark");

  $("btn-theme").addEventListener("click", () => {
    const current = document.documentElement.getAttribute("data-theme") === "light" ? "light" : "dark";
    applyTheme(current === "light" ? "dark" : "light");
  });

  // ---------- Toast ----------
  let toastTimer = null;
  function showToast(message, type = "ok") {
    const el = $("status-banner");
    el.textContent = message;
    el.className = `toast ${type}`;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.add("hidden"), 5500);
  }

  // ---------- Helpers ----------
  function fmtNum(val, suffix = "") {
    if (val === null || val === undefined) return "—";
    const num = typeof val === "number" ? val.toLocaleString() : String(val);
    return `${num}${suffix}`;
  }

  function fmtSport(type) {
    if (!type) return "Activity";
    return type
      .replace(/_/g, " ")
      .replace(/\b\w/g, (c) => c.toUpperCase());
  }

  function fmtDuration(mins) {
    if (mins === null || mins === undefined) return "—";
    const total = Math.round(mins);
    const h = Math.floor(total / 60);
    const m = total % 60;
    return h > 0 ? `${h}h ${m}m` : `${m} min`;
  }

  function hrvPillClass(status) {
    if (!status) return "pill";
    const s = status.toUpperCase();
    if (s === "BALANCED") return "pill pill-green";
    if (s === "UNBALANCED" || s === "LOW") return "pill pill-amber";
    if (s === "POOR") return "pill pill-rose";
    return "pill pill-accent";
  }

  function readinessColor(score) {
    if (score === null || score === undefined) return "var(--text-faint)";
    if (score >= 75) return "var(--green)";
    if (score >= 50) return "var(--accent)";
    if (score >= 25) return "var(--amber)";
    return "var(--rose)";
  }

  function el(tag, attrs = {}, children = []) {
    const node = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (k === "class") node.className = v;
      else if (k === "text") node.textContent = v;
      else if (k === "style") node.setAttribute("style", v);
      else node.setAttribute(k, v);
    }
    for (const child of children) {
      if (typeof child === "string") node.appendChild(document.createTextNode(child));
      else if (child) node.appendChild(child);
    }
    return node;
  }

  function svgEl(tag, attrs = {}) {
    const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [k, v] of Object.entries(attrs)) {
      node.setAttribute(k, String(v));
    }
    return node;
  }

  // ---------- Safe Markdown renderer (no raw innerHTML injection) ----------
  function appendInlineMarkdown(parent, text) {
    const tokenRe = /(\*\*[^*]+\*\*|`[^`]+`|\*[^*]+\*)/g;
    let last = 0;
    let match;
    while ((match = tokenRe.exec(text)) !== null) {
      if (match.index > last) {
        parent.appendChild(document.createTextNode(text.slice(last, match.index)));
      }
      const tok = match[0];
      if (tok.startsWith("**")) {
        parent.appendChild(el("strong", { text: tok.slice(2, -2) }));
      } else if (tok.startsWith("`")) {
        parent.appendChild(el("code", { text: tok.slice(1, -1) }));
      } else if (tok.startsWith("*")) {
        parent.appendChild(el("em", { text: tok.slice(1, -1) }));
      }
      last = tokenRe.lastIndex;
    }
    if (last < text.length) {
      parent.appendChild(document.createTextNode(text.slice(last)));
    }
  }

  function renderMarkdown(container, markdown) {
    container.replaceChildren();
    const lines = (markdown || "").replace(/\r\n/g, "\n").split("\n");
    let ul = null;

    const flushList = () => {
      if (ul) {
        container.appendChild(ul);
        ul = null;
      }
    };

    for (const rawLine of lines) {
      const line = rawLine.trim();
      if (!line) {
        flushList();
        continue;
      }
      if (/^[-*•]\s+/.test(line)) {
        if (!ul) ul = el("ul");
        const li = el("li");
        appendInlineMarkdown(li, line.replace(/^[-*•]\s+/, ""));
        ul.appendChild(li);
        continue;
      }
      flushList();
      if (/^#{1,4}\s+/.test(line)) {
        const h = el("h4");
        appendInlineMarkdown(h, line.replace(/^#{1,4}\s+/, ""));
        container.appendChild(h);
      } else {
        const p = el("p");
        appendInlineMarkdown(p, line);
        container.appendChild(p);
      }
    }
    flushList();
  }

  // ---------- Render Hero ----------
  function renderHero(data) {
    const m = data.latest_metrics;
    const eff = data.effective_date;
    const today = data.today;

    if (!eff || !m) {
      $("date-subtitle").textContent = "No metrics synced yet — click Sync Garmin";
      $("hero-readiness").textContent = "—";
      $("hero-date-pill").textContent = "No data";
      $("hero-hrv-pill").textContent = "HRV: —";
      $("hero-feedback").textContent = "Run Sync Garmin to populate your dashboard";
      $("hero-meta").textContent = "Local SQLite database is currently empty.";
      return;
    }

    const isFallback = eff !== today;
    $("date-subtitle").textContent = isFallback
      ? `Showing latest synced day (${eff} — ${today} not synced yet)`
      : `Metrics for today (${eff})`;

    $("hero-date-pill").textContent = isFallback ? `${eff} (latest)` : `${eff} (today)`;
    $("hero-hrv-pill").className = hrvPillClass(m.hrv_status);
    $("hero-hrv-pill").textContent = `HRV: ${m.hrv_status || "N/A"}`;

    const score = m.training_readiness;
    $("hero-readiness").textContent = score !== null && score !== undefined ? String(score) : "—";
    const circumference = 2 * Math.PI * 50;
    const pct = score !== null && score !== undefined ? Math.max(0, Math.min(100, score)) / 100 : 0;
    const arc = $("readiness-arc");
    arc.style.strokeDashoffset = String(circumference * (1 - pct));
    arc.style.stroke = readinessColor(score);

    $("hero-feedback").textContent = m.dsw_prompt || "Readiness feedback not available for this day";
    $("hero-meta").textContent = `${data.daily_metrics.length} days of metrics · ${data.activities.length} activities · updated ${data.generated_at}`;
  }

  // ---------- Render KPI Cards ----------
  function renderKpis(data) {
    const grid = $("kpi-grid");
    grid.replaceChildren();
    const m = data.latest_metrics || {};

    const stepsPct = m.steps != null && m.steps_goal ? Math.min(100, Math.round((m.steps / m.steps_goal) * 100)) : null;
    const imPct = m.intensity_minutes_weekly != null && m.intensity_minutes_weekly_goal
      ? Math.min(100, Math.round((m.intensity_minutes_weekly / m.intensity_minutes_weekly_goal) * 100))
      : null;

    const cards = [
      {
        label: "Sleep Score",
        value: m.sleep_score ?? "—",
        unit: m.sleep_score != null ? "/ 100" : "",
        sub: m.sleep_score >= 80 ? "Strong recovery night" : m.sleep_score != null ? "Watch sleep consistency" : "Not available",
        bar: m.sleep_score != null ? Math.min(100, m.sleep_score) : null,
        color: "var(--violet)",
      },
      {
        label: "Resting Heart Rate",
        value: m.rhr ?? "—",
        unit: m.rhr != null ? "bpm" : "",
        sub: "Daily resting baseline",
      },
      {
        label: "Acute Training Load",
        value: m.acute_load != null ? Math.round(m.acute_load) : "—",
        unit: "",
        sub: "7-day rolling exercise load",
      },
      {
        label: "Body Battery",
        value: m.body_battery_charged != null ? `+${m.body_battery_charged}` : "—",
        unit: m.body_battery_drained != null ? `/ -${m.body_battery_drained}` : "",
        sub: "Charged vs. drained today",
      },
      {
        label: "Stress Level",
        value: m.stress_avg ?? "—",
        unit: m.stress_avg != null ? "avg" : "",
        sub: m.stress_max != null ? `Peak max: ${m.stress_max} / 100` : "0–100 all-day scale",
        bar: m.stress_avg != null ? Math.min(100, m.stress_avg) : null,
        color: m.stress_avg > 50 ? "var(--amber)" : "var(--green)",
      },
      {
        label: "Steps",
        value: m.steps != null ? m.steps.toLocaleString() : "—",
        unit: "",
        sub: m.steps_goal ? `Goal: ${m.steps_goal.toLocaleString()} (${stepsPct ?? 0}%)` : "No step goal recorded",
        bar: stepsPct,
        color: "var(--accent)",
      },
      {
        label: "Intensity Minutes",
        value: m.intensity_minutes_weekly ?? "—",
        unit: m.intensity_minutes_weekly != null ? "min" : "",
        sub: m.intensity_minutes_weekly_goal
          ? `Weekly goal: ${m.intensity_minutes_weekly_goal} min (${imPct ?? 0}%)`
          : "Week-to-date total",
        bar: imPct,
        color: "var(--green)",
      },
      {
        label: "HRV Status",
        value: m.hrv_status || "—",
        unit: "",
        sub: "Autonomic recovery balance",
      },
    ];

    for (const c of cards) {
      const valueEl = el("div", { class: "kpi-value" }, [
        String(c.value),
        c.unit ? el("span", { class: "kpi-unit", text: c.unit }) : null,
      ]);
      const children = [
        el("div", { class: "kpi-label", text: c.label }),
        valueEl,
        el("div", { class: "kpi-sub", text: c.sub }),
      ];
      if (c.bar !== null && c.bar !== undefined) {
        children.push(
          el("div", { class: "progress-track" }, [
            el("div", {
              class: "progress-bar",
              style: `width: ${c.bar}%; background: ${c.color || "var(--accent)"};`,
            }),
          ])
        );
      }
      grid.appendChild(el("div", { class: "kpi-card" }, children));
    }
  }

  // ---------- Interactive SVG Chart ----------
  const CHART_CONFIGS = {
    readiness_sleep: {
      subtitle: "Training Readiness & Sleep Score (0–100)",
      type: "line",
      fixedMax: 100,
      series: [
        { key: "training_readiness", label: "Readiness", color: "#38bdf8" },
        { key: "sleep_score", label: "Sleep Score", color: "#a78bfa" },
      ],
    },
    rhr_stress: {
      subtitle: "Resting Heart Rate (bpm) & Avg Stress",
      type: "line",
      series: [
        { key: "rhr", label: "RHR (bpm)", color: "#fb7185" },
        { key: "stress_avg", label: "Avg Stress", color: "#fbbf24" },
      ],
    },
    steps: {
      subtitle: "Daily Steps vs. Goal",
      type: "bar",
      series: [{ key: "steps", label: "Steps", color: "#34d399" }],
    },
    acute_load: {
      subtitle: "Acute Training Load",
      type: "line",
      series: [{ key: "acute_load", label: "Acute Load", color: "#38bdf8" }],
    },
  };

  function renderChart(data) {
    const stage = $("chart-stage");
    const legend = $("chart-legend");
    stage.replaceChildren();
    legend.replaceChildren();

    const cfg = CHART_CONFIGS[state.chartMode];
    $("chart-sub").textContent = cfg.subtitle;

    const rows = data.daily_metrics || [];
    if (!rows.length) {
      stage.appendChild(el("p", { class: "empty-state", text: "No daily metrics synced yet." }));
      return;
    }

    const values = [];
    for (const r of rows) {
      for (const s of cfg.series) {
        if (r[s.key] != null) values.push(Number(r[s.key]));
      }
      if (state.chartMode === "steps" && r.steps_goal != null) {
        values.push(Number(r.steps_goal));
      }
    }

    if (!values.length) {
      stage.appendChild(el("p", { class: "empty-state", text: "No readings recorded for this metric yet." }));
      return;
    }

    const W = 680;
    const H = 240;
    const pad = { top: 16, right: 18, bottom: 32, left: 46 };
    const plotW = W - pad.left - pad.right;
    const plotH = H - pad.top - pad.bottom;

    const minVal = cfg.type === "bar" ? 0 : Math.max(0, Math.floor(Math.min(...values) * 0.88));
    const maxVal = cfg.fixedMax || Math.ceil(Math.max(...values) * 1.1) || 100;
    const span = Math.max(1, maxVal - minVal);

    const xAt = (i) =>
      rows.length === 1
        ? pad.left + plotW / 2
        : pad.left + (i / (rows.length - 1)) * plotW;
    const yAt = (v) => pad.top + plotH - ((v - minVal) / span) * plotH;

    const svg = svgEl("svg", {
      class: "chart-svg",
      viewBox: `0 0 ${W} ${H}`,
      role: "img",
      "aria-label": cfg.subtitle,
    });

    // Horizontal grid lines & Y axis labels
    const ticks = 4;
    for (let t = 0; t <= ticks; t++) {
      const val = Math.round(minVal + (span * t) / ticks);
      const y = yAt(val);
      svg.appendChild(svgEl("line", { class: "chart-grid-line", x1: pad.left, x2: W - pad.right, y1: y, y2: y }));
      const label = svgEl("text", { class: "chart-axis-text", x: pad.left - 8, y: y + 4, "text-anchor": "end" });
      label.textContent = val >= 1000 ? `${(val / 1000).toFixed(1)}k` : String(val);
      svg.appendChild(label);
    }

    // X axis labels (show up to 6 evenly spaced dates)
    const step = Math.max(1, Math.ceil(rows.length / 6));
    rows.forEach((r, i) => {
      if (i % step === 0 || i === rows.length - 1) {
        const lbl = svgEl("text", {
          class: "chart-axis-text",
          x: xAt(i),
          y: H - 8,
          "text-anchor": i === 0 ? "start" : i === rows.length - 1 ? "end" : "middle",
        });
        lbl.textContent = r.date.slice(5);
        svg.appendChild(lbl);
      }
    });

    // Tooltip element
    const tooltip = el("div", { class: "chart-tooltip hidden" });
    stage.appendChild(tooltip);

    const showTip = (evt, text) => {
      tooltip.textContent = text;
      tooltip.classList.remove("hidden");
      const rect = stage.getBoundingClientRect();
      const left = Math.min(rect.width - 170, Math.max(8, evt.clientX - rect.left + 12));
      const top = Math.max(8, evt.clientY - rect.top - 36);
      tooltip.style.left = `${left}px`;
      tooltip.style.top = `${top}px`;
    };
    const hideTip = () => tooltip.classList.add("hidden");

    if (cfg.type === "bar") {
      const s = cfg.series[0];
      const barSlot = plotW / Math.max(rows.length, 1);
      const barW = Math.min(36, Math.max(8, barSlot * 0.62));
      rows.forEach((r, i) => {
        const v = r[s.key];
        if (v == null) return;
        const cx = rows.length === 1 ? pad.left + plotW / 2 : pad.left + barSlot * i + barSlot / 2;
        const y = yAt(v);
        const h = Math.max(2, pad.top + plotH - y);
        const rect = svgEl("rect", {
          x: cx - barW / 2,
          y,
          width: barW,
          height: h,
          rx: 4,
          fill: s.color,
          opacity: "0.88",
        });
        rect.addEventListener("mousemove", (e) =>
          showTip(e, `${r.date}: ${Number(v).toLocaleString()} steps`)
        );
        rect.addEventListener("mouseleave", hideTip);
        svg.appendChild(rect);
      });

      // Goal dashed reference line if available
      const goalRow = [...rows].reverse().find((r) => r.steps_goal != null);
      if (goalRow) {
        const gy = yAt(goalRow.steps_goal);
        svg.appendChild(
          svgEl("line", {
            x1: pad.left,
            x2: W - pad.right,
            y1: gy,
            y2: gy,
            stroke: "#fbbf24",
            "stroke-width": 1.5,
            "stroke-dasharray": "5 5",
          })
        );
        legend.appendChild(
          el("span", { class: "legend-item" }, [
            el("span", { class: "legend-dot", style: "background: #fbbf24;" }),
            `Goal (${goalRow.steps_goal.toLocaleString()})`,
          ])
        );
      }
    } else {
      for (const s of cfg.series) {
        const pts = [];
        rows.forEach((r, i) => {
          if (r[s.key] != null) {
            pts.push({ x: xAt(i), y: yAt(Number(r[s.key])), date: r.date, val: Number(r[s.key]) });
          }
        });
        if (pts.length > 1) {
          const d = pts.map((p, idx) => `${idx === 0 ? "M" : "L"}${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(" ");
          svg.appendChild(
            svgEl("path", {
              d,
              fill: "none",
              stroke: s.color,
              "stroke-width": 2.4,
              "stroke-linecap": "round",
              "stroke-linejoin": "round",
            })
          );
        }
        for (const p of pts) {
          const dot = svgEl("circle", {
            cx: p.x,
            cy: p.y,
            r: 4.2,
            fill: s.color,
            stroke: "var(--bg-card)",
            "stroke-width": 1.8,
          });
          dot.addEventListener("mousemove", (e) =>
            showTip(e, `${p.date} · ${s.label}: ${Math.round(p.val * 10) / 10}`)
          );
          dot.addEventListener("mouseleave", hideTip);
          svg.appendChild(dot);
        }
      }
    }

    for (const s of cfg.series) {
      legend.prepend(
        el("span", { class: "legend-item" }, [
          el("span", { class: "legend-dot", style: `background: ${s.color};` }),
          s.label,
        ])
      );
    }

    stage.prepend(svg);
  }

  // ---------- Render Activities ----------
  function makeTeCell(val, color) {
    if (val === null || val === undefined) {
      return el("td", { text: "—" });
    }
    const pct = Math.min(100, Math.round((Number(val) / 5) * 100));
    return el("td", {}, [
      el("div", { class: "te-bar-wrap" }, [
        el("div", { class: "te-track" }, [
          el("div", { class: "te-fill", style: `width: ${pct}%; background: ${color};` }),
        ]),
        el("span", { text: Number(val).toFixed(1) }),
      ]),
    ]);
  }

  function renderActivities(data) {
    const all = data.activities || [];
    const sportSelect = $("filter-sport");
    const prevSport = sportSelect.value;

    const types = [...new Set(all.map((a) => a.type).filter(Boolean))].sort();
    sportSelect.replaceChildren(el("option", { value: "", text: "All sports" }));
    for (const t of types) {
      sportSelect.appendChild(el("option", { value: t, text: fmtSport(t) }));
    }
    if (types.includes(prevSport)) sportSelect.value = prevSport;

    applyActivityFilter();
  }

  function applyActivityFilter() {
    const all = state.data?.activities || [];
    const sport = $("filter-sport").value;
    const query = $("filter-search").value.trim().toLowerCase();

    const filtered = all.filter((a) => {
      if (sport && a.type !== sport) return false;
      if (query) {
        const hay = `${a.date || ""} ${a.type || ""} ${fmtSport(a.type)}`.toLowerCase();
        if (!hay.includes(query)) return false;
      }
      return true;
    });

    $("activities-sub").textContent = `${filtered.length} of ${all.length} logged sessions`;
    const tbody = $("activities-tbody");
    tbody.replaceChildren();

    if (!filtered.length) {
      tbody.appendChild(el("tr", {}, [el("td", { colspan: "5", class: "empty-cell", text: "No matching activities." })]));
      return;
    }

    for (const a of filtered) {
      tbody.appendChild(
        el("tr", {}, [
          el("td", { text: a.date || "—" }),
          el("td", {}, [el("span", { class: "pill pill-accent", text: fmtSport(a.type) })]),
          el("td", { class: "num", text: fmtDuration(a.duration_mins) }),
          makeTeCell(a.aerobic_te, "var(--accent)"),
          makeTeCell(a.anaerobic_te, "var(--violet)"),
        ])
      );
    }
  }

  // ---------- Render Bottom Cards ----------
  function renderRacePredictions(data) {
    const container = $("race-predictions");
    container.replaceChildren();
    const rp = data.race_predictions;
    if (!rp) {
      $("race-pred-sub").textContent = "Not synced yet";
      container.appendChild(el("p", { class: "empty-state", text: "No race predictions available." }));
      return;
    }

    $("race-pred-sub").textContent = `Computed on ${rp.date}`;
    const items = [
      ["5K", rp.time_5k],
      ["10K", rp.time_10k],
      ["Half Marathon", rp.time_half_marathon],
      ["Marathon", rp.time_marathon],
    ];
    for (const [dist, time] of items) {
      container.appendChild(
        el("div", { class: "race-tile" }, [
          el("div", { class: "race-dist", text: dist }),
          el("div", { class: "race-time", text: time || "—" }),
        ])
      );
    }
  }

  function renderPersonalRecords(data) {
    const container = $("pr-list");
    container.replaceChildren();
    const prs = data.personal_records || [];
    $("pr-sub").textContent = `${prs.length} stored records`;
    if (!prs.length) {
      container.appendChild(el("p", { class: "empty-state", text: "No personal records synced yet." }));
      return;
    }

    for (const pr of prs) {
      const subParts = [pr.activity_type ? fmtSport(pr.activity_type) : null, pr.pr_date].filter(Boolean);
      container.appendChild(
        el("div", { class: "list-row" }, [
          el("div", {}, [
            el("div", { class: "list-title", text: pr.label }),
            el("div", { class: "list-sub", text: subParts.join(" · ") || "Garmin PR" }),
          ]),
          el("div", { class: "list-val", text: pr.formatted_value }),
        ])
      );
    }
  }

  function renderEvents(data) {
    const container = $("events-list");
    container.replaceChildren();
    const events = data.events || [];
    const upcoming = events.filter((e) => e.is_upcoming);
    $("events-sub").textContent = `${upcoming.length} upcoming · ${events.length} total`;

    if (!events.length) {
      container.appendChild(el("p", { class: "empty-state", text: "No calendar events scheduled in Garmin Connect." }));
      return;
    }

    for (const ev of events) {
      const meta = [
        ev.date,
        ev.distance_km != null ? `${ev.distance_km} km` : null,
        ev.location,
      ].filter(Boolean).join(" · ");
      container.appendChild(
        el("div", { class: "list-row" }, [
          el("div", {}, [
            el("div", { class: "list-title", text: ev.title || "Untitled event" }),
            el("div", { class: "list-sub", text: meta }),
          ]),
          el("span", {
            class: ev.is_race ? "pill pill-green" : "pill",
            text: ev.is_race ? "RACE" : "Event",
          }),
        ])
      );
    }
  }

  function renderDailyTable(data) {
    const tbody = $("daily-tbody");
    tbody.replaceChildren();
    const rows = [...(data.daily_metrics || [])].reverse();
    $("daily-table-count").textContent = `${rows.length} days`;

    for (const m of rows) {
      const bb = m.body_battery_charged != null || m.body_battery_drained != null
        ? `+${m.body_battery_charged ?? "?"} / -${m.body_battery_drained ?? "?"}`
        : "—";
      const stress = m.stress_avg != null ? `${m.stress_avg} (max ${m.stress_max ?? "?"})` : "—";
      tbody.appendChild(
        el("tr", {}, [
          el("td", { text: m.date }),
          el("td", { class: "num", text: fmtNum(m.training_readiness) }),
          el("td", { class: "num", text: fmtNum(m.sleep_score) }),
          el("td", { class: "num", text: fmtNum(m.rhr, m.rhr != null ? " bpm" : "") }),
          el("td", { text: m.hrv_status || "—" }),
          el("td", { class: "num", text: m.acute_load != null ? String(Math.round(m.acute_load)) : "—" }),
          el("td", { class: "num", text: bb }),
          el("td", { class: "num", text: stress }),
          el("td", { class: "num", text: fmtNum(m.steps) }),
          el("td", { class: "num", text: fmtNum(m.intensity_minutes_weekly) }),
        ])
      );
    }
  }

  // ---------- Load dashboard ----------
  async function loadDashboard() {
    try {
      const res = await fetch("/api/dashboard?days=30&activities=100");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      state.data = await res.json();
      renderHero(state.data);
      renderKpis(state.data);
      renderChart(state.data);
      renderActivities(state.data);
      renderRacePredictions(state.data);
      renderPersonalRecords(state.data);
      renderEvents(state.data);
      renderDailyTable(state.data);
    } catch (err) {
      showToast(`Failed to load dashboard data: ${err.message}`, "err");
    }
  }

  // ---------- Sync Garmin ----------
  $("btn-sync").addEventListener("click", async () => {
    const btn = $("btn-sync");
    const icon = btn.querySelector(".sync-icon");
    const label = $("btn-sync-label");
    btn.disabled = true;
    icon.classList.add("spin");
    label.textContent = "Syncing…";

    try {
      const res = await fetch("/api/sync", { method: "POST" });
      const payload = await res.json();
      if (!res.ok) throw new Error(payload.error || `HTTP ${res.status}`);
      showToast(
        `Sync complete: ${payload.new_activities} new activities` +
          (payload.backfilled_days?.length ? `, backfilled ${payload.backfilled_days.length} day(s)` : ""),
        "ok"
      );
      await loadDashboard();
    } catch (err) {
      showToast(`Garmin sync failed: ${err.message}`, "err");
    } finally {
      btn.disabled = false;
      icon.classList.remove("spin");
      label.textContent = "Sync Garmin";
    }
  });

  // ---------- Gemini Coach ----------
  async function askGemini(body, loadingLabel) {
    const out = $("coach-output");
    out.replaceChildren(el("p", { class: "empty-state", text: loadingLabel }));
    try {
      const res = await fetch("/api/ask", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const payload = await res.json();
      if (!res.ok) throw new Error(payload.error || `HTTP ${res.status}`);
      renderMarkdown(out, payload.answer);
    } catch (err) {
      out.replaceChildren(el("p", { class: "empty-state", text: `Error: ${err.message}` }));
    }
  }

  $("btn-dsw").addEventListener("click", () => {
    askGemini({ action: "dsw" }, "Asking Gemini to explain today's readiness…");
  });

  $("btn-hero-dsw").addEventListener("click", () => {
    $("coach-output").scrollIntoView({ behavior: "smooth", block: "center" });
    askGemini({ action: "dsw" }, "Asking Gemini to explain today's readiness…");
  });

  $("form-swap").addEventListener("submit", (e) => {
    e.preventDefault();
    const activity = $("input-swap").value.trim();
    if (!activity) return;
    askGemini({ action: "swap", activity }, `Calculating an equivalent ${activity} workout…`);
  });

  $("form-ask").addEventListener("submit", (e) => {
    e.preventDefault();
    const question = $("input-ask").value.trim();
    if (!question) return;
    askGemini({ action: "ask", question }, "Asking Gemini about your training history…");
  });

  // ---------- Chart tabs & activity filters ----------
  $("chart-tabs").addEventListener("click", (e) => {
    const btn = e.target.closest("[data-chart]");
    if (!btn) return;
    state.chartMode = btn.dataset.chart;
    for (const b of $("chart-tabs").querySelectorAll(".seg-btn")) {
      const active = b === btn;
      b.classList.toggle("active", active);
      b.setAttribute("aria-selected", String(active));
    }
    if (state.data) renderChart(state.data);
  });

  $("filter-sport").addEventListener("change", applyActivityFilter);
  $("filter-search").addEventListener("input", applyActivityFilter);

  // ---------- Gemini Context Modal ----------
  async function loadContext(mode) {
    state.contextMode = mode;
    $("context-pre").textContent = "Loading…";
    for (const b of $("context-mode-tabs").querySelectorAll(".seg-btn")) {
      b.classList.toggle("active", b.dataset.mode === mode);
    }
    try {
      const res = await fetch(`/api/context?mode=${encodeURIComponent(mode)}`);
      const payload = await res.json();
      $("context-pre").textContent = payload.context || "";
    } catch (err) {
      $("context-pre").textContent = `Error: ${err.message}`;
    }
  }

  $("btn-context").addEventListener("click", () => {
    $("context-dialog").showModal();
    loadContext(state.contextMode);
  });

  $("btn-close-context").addEventListener("click", () => $("context-dialog").close());
  $("context-dialog").addEventListener("click", (e) => {
    if (e.target === $("context-dialog")) $("context-dialog").close();
  });

  $("context-mode-tabs").addEventListener("click", (e) => {
    const btn = e.target.closest("[data-mode]");
    if (btn) loadContext(btn.dataset.mode);
  });

  $("btn-copy-context").addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText($("context-pre").textContent);
      showToast("Copied Gemini prompt context to clipboard.", "ok");
    } catch {
      showToast("Could not copy to clipboard.", "err");
    }
  });

  loadDashboard();
})();
