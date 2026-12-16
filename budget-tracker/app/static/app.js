// Family Budget frontend: plain JavaScript, no framework.
// Pattern: fetch JSON from the FastAPI endpoints, keep it in `state`,
// and re-render the parts of the page that depend on it.

const state = {
  config: null,     // GET /config  — categories + optional income/fixed costs
  months: [],       // GET /months  — one row per month, for the trend chart
  month: null,      // selected "YYYY-MM"
  summary: null,    // GET /summary/{month}
  txs: [],          // GET /transactions?month=
  filter: "",       // "" = all, "__uncat", "__oneoff", or a category name
  search: "",
  sort: "date-desc", // transactions order: date|amount, desc|asc
  period: "month",   // Overview: "month" or "ytd" (year to date)
  tab: "overview",  // which tab is showing
};

const TAXES = "Taxes";  // a set-aside, never charged to the card
// "Fixed" is Auna (and similar) charged on the card: show a clearer name.
const catLabel = (c) => (c === "Fixed" ? "Fixed on card (Auna)" : c);
const FLAG_PCT = 30;    // same threshold the API uses for over_target

// ---------- small helpers ----------
const $ = (sel) => document.querySelector(sel);
const usd0 = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD", maximumFractionDigits: 0 });
const usd2 = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });
const money = (n) => usd0.format(n);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const monthName = (m, style = "short") =>
  new Date(`${m}-15T12:00:00`).toLocaleDateString("en-US", { month: style, year: style === "long" ? "numeric" : undefined });
const shortDate = (d) => new Date(`${d}T12:00:00`).toLocaleDateString("en-US", { month: "short", day: "numeric" });

async function api(path, options) {
  const res = await fetch(path, options);
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(body.detail || `${res.status} ${res.statusText}`);
  return body;
}

// Status badge: always an icon + words, so it never relies on color alone.
function badge(variancePct) {
  if (variancePct == null) return "";
  const pct = Math.abs(Math.round(variancePct));
  if (variancePct > FLAG_PCT) return `<span class="badge critical">▲ ${pct}% over</span>`;
  if (variancePct > 0) return `<span class="badge warning">▲ ${pct}% over</span>`;
  return `<span class="badge good">✓ ${pct}% under</span>`;
}

// ---------- tooltip ----------
const tip = $("#tooltip");
function showTip(evt, html) {
  tip.innerHTML = html;
  tip.hidden = false;
  const pad = 12, w = tip.offsetWidth, h = tip.offsetHeight;
  let x = evt.clientX + pad, y = evt.clientY - h - pad;
  if (x + w > window.innerWidth - 8) x = evt.clientX - w - pad;
  if (y < 8) y = evt.clientY + pad;
  tip.style.left = `${x}px`;
  tip.style.top = `${y}px`;
}
const hideTip = () => { tip.hidden = true; };

// ---------- loading ----------
async function init() {
  [state.config, state.months] = await Promise.all([api("/config"), api("/months")]);
  if (state.config.user) $("#who").textContent = `Hi, ${state.config.user}`;
  if (state.config.assistant_enabled) {
    $('#tabs [data-tab="ask"]').hidden = false;
    loadChat();
  }
  // The address remembers month and tab, e.g. #2026-08/categories
  const [fromHash, tabFromHash] = location.hash.slice(1).split("/");
  if (!state.months.length) {
    $("#hero").innerHTML = `<div class="hero-empty"><div class="hero-main"><div class="label">Welcome</div>
      <div class="big">No data yet</div><div class="yearly">Import your Chase CSVs to see your budget.</div></div></div>`;
    renderFilterOptions();
    showTab("import");
    return;
  }
  showTab(tabFromHash || "overview");
  const known = state.months.map((m) => m.month);
  await selectMonth(known.includes(fromHash) ? fromHash : known[known.length - 1]);
}

async function selectMonth(month) {
  state.month = month;
  history.replaceState(null, "", `#${month}/${state.tab}`);
  [state.summary, state.txs] = await Promise.all([
    api(`/summary/${month}`),
    api(`/transactions?month=${month}`),
  ]);
  renderMonthSelect();
  renderTiles();
  renderTrend();
  renderCategories();
  renderOneoffs();
  renderFilterOptions();
  renderTransactions();
  if (state.tab === "insights") renderInsights();
}

async function refreshAll() {
  state.refunds = null;
  state.months = await api("/months");
  const known = state.months.map((m) => m.month);
  await selectMonth(known.includes(state.month) ? state.month : known[known.length - 1]);
}

// ---------- header + tiles ----------
function renderMonthSelect() {
  $("#month-select").innerHTML = [...state.months].reverse()
    .map((m) => `<option value="${m.month}" ${m.month === state.month ? "selected" : ""}>${monthName(m.month)} ${m.month.slice(0, 4)}</option>`)
    .join("");
}

// Partial months: the first month (data starts mid-month) and the latest one
// (still in progress). Their totals aren't comparable, so we label them.
function partialNote(month) {
  const row = state.months.find((m) => m.month === month);
  if (!row) return "";
  const [y, mo] = month.split("-").map(Number);
  const lastDay = new Date(y, mo, 0).getDate();
  const isFirst = row === state.months[0], isLatest = row === state.months.at(-1);
  if (isFirst && Number(row.first_date.slice(8, 10)) > 3) return `partial — data starts ${shortDate(row.first_date)}`;
  if (isLatest && Number(row.last_date.slice(8, 10)) < lastDay) return `in progress — through ${shortDate(row.last_date)}`;
  return "";
}

// ---------- tabs ----------
function showTab(name) {
  const button = $(`#tabs [data-tab="${name}"]`);
  if (!button || button.hidden) name = "overview";
  state.tab = name;
  document.querySelectorAll(".view").forEach((v) => { v.hidden = v.dataset.view !== name; });
  document.querySelectorAll("#tabs button").forEach((b) => b.setAttribute("aria-selected", b.dataset.tab === name));
  if (state.month) history.replaceState(null, "", `#${state.month}/${name}`);
  if (name === "insights" && state.summary) renderInsights();
  window.scrollTo({ top: 0 });
}

// ---------- headline card ----------
// Two views of the same money flow, switched by the Month / Year-to-date
// toggle: Income − Fixed − Card spending − Tax set-aside − One-offs = Saved.
// periodFigures() builds the numbers for either view; the card and "Where the
// money goes" only draw them.

// Months of the selected year up to the selected month, with data.
function ytdMonths() {
  const month = state.summary.month, year = month.slice(0, 4);
  return state.months.filter((m) => m.month.startsWith(year) && m.month <= month);
}

function oneoffsYearToDate() {
  return ytdMonths().reduce((sum, m) => sum + m.oneoff_total, 0);
}

function periodFigures() {
  const s = state.summary, c = state.config;
  const ytd = state.period === "ytd";
  const months = ytd ? ytdMonths() : [state.months.find((m) => m.month === s.month)];
  const n = months.length;
  const sum = (key) => months.reduce((t, m) => t + (m?.[key] ?? 0), 0);
  const f = {
    ytd, n,
    title: ytd ? `${monthName(months[0].month)}–${monthName(s.month)} ${s.month.slice(0, 4)}` : monthName(s.month, "long"),
    card: ytd ? sum("variable_total") : s.variable_total,
    cardTarget: s.variable_target * n,
    oneoffs: ytd ? sum("oneoff_total") : s.oneoff_total,
    allCard: ytd ? sum("card_total") : s.variable_total + s.oneoff_total,
    partials: months.map((m) => partialNote(m.month) && `${monthName(m.month)} ${partialNote(m.month)}`).filter(Boolean),
  };
  if (c.monthly_net_income != null && c.monthly_fixed_costs != null) {
    f.income = c.monthly_net_income * n;
    f.fixed = c.monthly_fixed_costs * n;
    f.tax = c.monthly_tax_setaside * n;
    f.saved = f.income - f.fixed - f.card - f.tax - f.oneoffs;
    f.goal = c.yearly_savings_goal ? (c.yearly_savings_goal / 12) * n : null;
    // Yearly pace: regular items × 12, minus one-offs actually paid this year
    // (× 12 would turn one movers bill into twelve).
    const regular = (f.income - f.fixed - f.card - f.tax) / n;
    f.perYear = regular * 12 - oneoffsYearToDate();
  }
  return f;
}

function renderTiles() {
  const s = state.summary, c = state.config;
  const f = periodFigures();
  const uncatCount = state.txs.filter((t) => !t.category).length;
  const variance = f.cardTarget ? ((f.card - f.cardTarget) / f.cardTarget) * 100 : null;
  const per = f.ytd ? "avg / month" : "/ year";
  const scaled = (v) => money(f.ytd ? v / f.n : v * 12);  // the small line under each number

  const stat = (label, value, sub) => `<div class="stat">
      <div class="label">${label}</div>
      <div class="value">${value}</div>
      <div class="sub">${sub}</div>
    </div>`;
  const notes = f.partials.length ? `<div class="note">${f.ytd ? "Includes partial months: " : "Month "}${f.partials.join(" · ")}</div>` : "";

  let main;
  if (f.saved != null) {
    let goalHtml = "";
    if (f.goal) {
      // Month: compare the yearly pace with the yearly goal.
      // Year to date: compare what was saved with the goal for those months.
      const have = f.ytd ? f.saved : f.perYear, want = f.ytd ? f.goal : c.yearly_savings_goal;
      const pct = Math.max(0, Math.min(100, (have / want) * 100));
      const status = have >= want
        ? `<span class="badge good">✓ on track</span>`
        : `<span class="badge ${have >= 0 ? "warning" : "critical"}">▼ ${money(want - have)} short</span>`;
      goalHtml = `<div class="goal">
          <div class="goal-track" role="img" aria-label="${Math.round(pct)}% of goal"><div class="goal-fill" style="width:${pct}%"></div></div>
          <div class="goal-text"><span>${f.ytd ? `Goal so far ${money(want)}` : `Goal ${money(want)} / year`}</span>${status}</div>
        </div>`;
    }
    main = `<div class="hero-main">
        <div class="label">Saved · ${f.title}</div>
        <div class="big">${money(f.saved)}</div>
        <div class="yearly">${f.ytd ? `${money(f.saved / f.n)} avg / month · ≈ ${money(f.perYear)} for the year at this pace` : `≈ ${money(f.perYear)} / year at this pace`}</div>
        ${goalHtml}${notes}
      </div>`;
  } else {
    main = `<div class="hero-main">
        <div class="label">Card spending · ${f.title}</div>
        <div class="big">${money(f.card)}</div>
        <div class="yearly">target ${money(f.cardTarget)} · ${badge(variance)}</div>
        ${notes}
      </div>`;
  }

  const stats = [];
  if (f.saved != null) {
    const nSources = (c.income_sources || []).length;
    stats.push(stat("Income (net)", money(f.income), `${scaled(f.income)} ${per}` + (nSources > 1 ? ` · ${nSources} sources` : "")));
    stats.push(stat("Fixed costs", money(f.fixed),
      `${scaled(f.fixed)} ${per}` + (c.fixed_costs.length ? ` · <a href="#" id="see-fixed">details</a>` : "")));
  }
  stats.push(stat("Card spending", money(f.card),
    `target ${money(f.cardTarget)} · ${badge(variance)}` +
    (!f.ytd && uncatCount ? `<br>${money(s.uncategorized_total)} uncategorized · <a href="#" id="fix-uncat">fix</a>` : "")));
  stats.push(stat("One-offs", money(f.oneoffs),
    f.ytd ? `all card spending ${money(f.allCard)}` : `${money(oneoffsYearToDate())} so far in ${s.month.slice(0, 4)} · not in averages`));

  $("#hero").innerHTML = main + `<div class="hero-stats">${stats.join("")}</div>`;
  const fix = $("#fix-uncat");
  if (fix) fix.onclick = (e) => { e.preventDefault(); setFilter("__uncat"); showTab("transactions"); };
  const seeFixed = $("#see-fixed");
  if (seeFixed) seeFixed.onclick = (e) => { e.preventDefault(); $("#fixed-details").open = true; $("#flow").scrollIntoView({ behavior: "smooth" }); };
  document.querySelectorAll("#period button").forEach((b) => b.setAttribute("aria-pressed", b.dataset.period === state.period));
  renderFlow(f);
}

// "Where the money goes": the same flow as the card, one line per step, with
// fixed costs itemized. Month view: month + per year. Year to date: total +
// average per month.
function renderFlow(f) {
  const c = state.config;
  const card = $("#flow");
  if (f.saved == null) { card.hidden = true; return; }
  card.hidden = false;
  const second = (v) => (f.ytd ? v / f.n : v * 12);
  // Deductions are shown as positive amounts; the "−" is in the label.
  const row = (label, a, b, cls = "") =>
    `<div class="flow-row ${cls}"><span>${label}</span><span class="num">${money(a)}</span><span class="num yr">${money(b)}</span></div>`;
  const wasOpen = $("#fixed-details")?.open;
  const fixedItems = c.fixed_costs.map((i) =>
    `<div class="flow-row item"><span>${esc(i.name)}</span><span class="num">${money(i.amount * (f.ytd ? f.n : 1))}</span><span class="num yr">${money(i.amount * (f.ytd ? 1 : 12))}</span></div>`).join("");
  const fixedRow = row("− Fixed costs", f.fixed, second(f.fixed));
  const incomeOpen = $("#income-details")?.open;
  const incomeItems = (c.income_sources || []).map((i) =>
    `<div class="flow-row item"><span>${esc(i.name)}</span><span class="num">${money(i.amount * (f.ytd ? f.n : 1))}</span><span class="num yr">${money(i.amount * (f.ytd ? 1 : 12))}</span></div>`).join("");
  const year = state.summary.month.slice(0, 4);
  $("#flow-note").textContent = f.ytd
    ? `Tap fixed costs for each item · ${f.n} month${f.n === 1 ? "" : "s"} with data, income and fixed costs counted per month`
    : "Tap fixed costs for each item · per year = month × 12, except one-offs";
  $("#flow-body").innerHTML = `
    <div class="flow-row head"><span></span><span class="num">${f.ytd ? f.title : monthName(state.summary.month)}</span><span class="num yr">${f.ytd ? "Avg / month" : "Per year"}</span></div>
    ${(c.income_sources || []).length > 1
      ? `<details id="income-details" ${incomeOpen ? "open" : ""}><summary>${row("Income (net)", f.income, second(f.income), "strong")}</summary>${incomeItems}</details>`
      : row("Income (net)", f.income, second(f.income), "strong")}
    ${c.fixed_costs.length
      ? `<details id="fixed-details" ${wasOpen ? "open" : ""}><summary>${fixedRow}</summary>${fixedItems}</details>`
      : fixedRow}
    ${row("− Card spending (excl. one-offs)", f.card, second(f.card))}
    ${row("− Tax set-aside", f.tax, second(f.tax))}
    ${f.ytd ? row("− One-offs", f.oneoffs, f.oneoffs / f.n)
            : row(`− One-offs <span class="hint">year = paid so far in ${year}</span>`, f.oneoffs, oneoffsYearToDate())}
    ${row("= Saved", f.saved, f.ytd ? f.saved / f.n : f.perYear, "total")}
    ${f.goal ? row("Goal", f.goal, f.ytd ? f.goal / f.n : c.yearly_savings_goal, "goal") : ""}`;
}

// ---------- insights ----------
// Built on the server from plain rules over the month's transactions
// (GET /insights/{month}); this only lays them out.
const KIND_LABEL = { headline: "Summary", oneoff: "One-off", habit: "Habit", over: "Over budget", watch: "Worth a look", win: "Going well" };

async function renderInsights() {
  if (!state.month) return;
  const month = state.month;
  const d = await api(`/insights/${month}`);
  if (month !== state.month) return;  // the user switched months meanwhile
  const [headline, ...themes] = d.themes;
  $("#ins-summary").innerHTML = `<div class="ins-kicker">${esc(headline.title)}</div><p class="ins-headline">${esc(headline.detail)}</p>` +
    (d.compared_with.length ? `<p class="muted">Averages compare with ${d.compared_with.map((m) => monthName(m)).join(", ")}.</p>` : "");
  $("#ins-themes").innerHTML = themes.map((t) => `<article class="ins-card ${t.kind}">
      <div class="ins-kind">${KIND_LABEL[t.kind] || ""}</div>
      <h3>${esc(t.title)}</h3>
      <p>${esc(t.detail)}</p>
    </article>`).join("");

  const p = d.plan;
  const parts = [];
  if (p.overspend > 0) parts.push(`${money(p.overspend)} over target`);
  if (p.oneoff_share > 0) parts.push(`${money(p.oneoff_share)} a month toward this month's one-offs`);
  $("#ins-plan-note").textContent = p.to_cover > 0 ? `To make up: ${parts.join(" + ")} = ${money(p.to_cover)}` : "Nothing to make up: you were on target.";
  let running = 0;
  const rows = p.levers.map((lv) => {
    running += lv.saving;
    return `<li class="${lv.covered ? "covered" : ""}">
        <div><b>${esc(lv.title)}</b><span class="muted">${esc(lv.detail)}</span>` +
          (lv.budget != null ? `<span class="ins-budget">New budget: ${money(lv.budget)} a month</span>` : "") + `</div>
        <div class="num">saves ${money(lv.saving)}<span class="muted">total ${money(running)}${lv.covered ? " ✓" : ""}</span></div>
      </li>`;
  }).join("");
  const short = p.to_cover - p.total_saving;
  $("#ins-plan").innerHTML = (rows ? `<ol class="ins-levers">${rows}</ol>` : `<p class="muted">No obvious cuts this month.</p>`) +
    (p.to_cover > 0 && short > 1
      ? `<p class="ins-short"><span class="badge warning">▼ ${money(short)} still to find</span> These cuts don't cover it all; the rest has to come from savings or a lighter month.</p>`
      : p.to_cover > 0 ? `<p class="ins-short"><span class="badge good">✓ Covered</span> Doing the ticked cuts makes up for this month.</p>` : "");
  $("#ins-questions").innerHTML = d.questions.map((q) => `<li>${esc(q)}</li>`).join("") || `<li class="muted">Nothing pressing this month.</li>`;
}

// ---------- charts (hand-built SVG) ----------
// One bar-chart function, used twice:
//  - "All card spending": each bar stacks regular spending + one-offs
//  - "Card spending excl. one-offs": one series against the target line
// The selected month is full strength with a value label; others are dimmed.
// Hover any column for details, click it to open that month.
function renderTrend() {
  const data = state.months;
  barChart($("#all-chart"), {
    segments: [
      { cls: "bar", value: (d) => d.variable_total, label: "Regular" },
      { cls: "bar s2", value: (d) => d.oneoff_total, label: "One-offs" },
      { cls: "bar s3", value: (d) => d.yearly_total || 0, label: "Yearly & birthdays" },
    ],
    total: (d) => d.card_total,
    tip: (d) => `<b>${monthName(d.month, "long")}</b><br>All card spending ${money(d.card_total)}` +
      `<br>Regular ${money(d.variable_total)} · One-offs ${money(d.oneoff_total)}` +
      (d.yearly_total ? `<br>Yearly bills & birthdays ${money(d.yearly_total)} (planned in fixed costs)` : ""),
    aria: "All card spending per month, regular spending plus one-offs",
  });
  $("#legend-yearly").hidden = !data.some((d) => d.yearly_total > 0);
  const target = data[0]?.variable_target ?? 0;
  barChart($("#trend-chart"), {
    segments: [{ cls: "bar", value: (d) => d.variable_total }],
    total: (d) => d.variable_total,
    target,
    tip: (d) => {
      const pct = target ? Math.round(((d.variable_total - target) / target) * 100) : 0;
      return `<b>${monthName(d.month, "long")}</b><br>Card spending ${money(d.variable_total)} (${pct >= 0 ? "+" : ""}${pct}% vs target)` +
        (d.oneoff_total ? `<br>One-offs ${money(d.oneoff_total)} not included` : "");
    },
    aria: "Card spending excluding one-offs per month, versus target",
  });
  $("#trend-note").textContent = `Target ${money(target)} = your category targets, incl. Auna and the ${money(state.config.monthly_tax_setaside)} tax set-aside`;
}

function barChart(el, { segments, total, target = 0, tip, aria }) {
  const data = state.months;
  const W = Math.max(el.clientWidth, 300), H = 220;
  const m = { top: 18, right: 8, bottom: 24, left: 44 };
  const iw = W - m.left - m.right, ih = H - m.top - m.bottom;

  // y-scale: 0 .. a "nice" max above both the data and the target
  const rawMax = Math.max(target, 1, ...data.map(total)) * 1.08;
  const step = niceStep(rawMax / 4);
  const yMax = Math.ceil(rawMax / step) * step;
  const y = (v) => m.top + ih - (v / yMax) * ih;

  const band = iw / data.length;
  const barW = Math.min(44, band * 0.6);
  const x = (i) => m.left + band * i + (band - barW) / 2;

  let svg = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${aria}">
    <defs><pattern id="partial-hatch" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
      <line x1="0" y1="0" x2="0" y2="6" class="hatch-line"/></pattern></defs>`;
  for (let v = 0; v <= yMax; v += step) {
    svg += `<line class="grid-line" x1="${m.left}" x2="${W - m.right}" y1="${y(v)}" y2="${y(v)}"/>`;
    svg += `<text class="axis-label" x="${m.left - 6}" y="${y(v) + 4}" text-anchor="end">${v >= 1000 ? `$${v / 1000}k` : `$${v}`}</text>`;
  }
  data.forEach((d, i) => {
    const sel = d.month === state.month;
    // Stack segments bottom-up; only the top one gets rounded corners, and a
    // 2px gap separates them.
    const parts = segments.map((sg) => ({ ...sg, v: Math.max(0, sg.value(d)) })).filter((p) => p.v > 0);
    let base = 0;
    parts.forEach((p, k) => {
      const gap = k > 0 ? 2 : 0;
      const yBase = y(base) - gap, h = Math.max(0, y(base) - y(base + p.v) - gap);
      const shape = k === parts.length - 1 ? topRoundedBar(x(i), yBase, barW, h, 4) : `M${x(i)},${yBase} h${barW} v${-h} h${-barW} Z`;
      svg += `<path class="${p.cls} ${sel ? "" : "dim"}" d="${shape}"/>`;
      base += p.v;
    });
    const partial = partialNote(d.month);
    const top = y(Math.max(0, total(d)));
    if (partial) svg += `<path class="bar-partial" d="${topRoundedBar(x(i), y(0), barW, y(0) - top, 4)}"/>`;
    svg += `<text class="axis-label" x="${x(i) + barW / 2}" y="${H - 6}" text-anchor="middle">${monthName(d.month)}${partial ? "*" : ""}</text>`;
    if (sel) svg += `<text class="value-label" x="${x(i) + barW / 2}" y="${top - 6}" text-anchor="middle">${money(total(d))}</text>`;
    // invisible full-height hit area: easier to hover/tap than the bar itself
    svg += `<rect class="hit" data-i="${i}" x="${m.left + band * i}" y="${m.top}" width="${band}" height="${ih}"/>`;
  });
  if (target) {
    svg += `<line class="target-line" x1="${m.left}" x2="${W - m.right}" y1="${y(target)}" y2="${y(target)}"/>`;
    // Label sits at the left end, where the (partial) first month is short.
    svg += `<text class="target-label" x="${m.left + 4}" y="${y(target) - 6}">Target ${money(target)}</text>`;
  }
  el.innerHTML = svg + "</svg>";

  el.querySelectorAll(".hit").forEach((r) => {
    const d = data[Number(r.dataset.i)];
    r.addEventListener("mousemove", (e) => showTip(e, tip(d) +
      (partialNote(d.month) ? `<br><i>* ${partialNote(d.month)}</i>` : "")));
    r.addEventListener("mouseleave", hideTip);
    r.addEventListener("click", () => { hideTip(); selectMonth(d.month); });
  });
}

function niceStep(raw) {
  const p = 10 ** Math.floor(Math.log10(raw));
  return [1, 2, 2.5, 5, 10].map((k) => k * p).find((s) => s >= raw);
}

// A bar with 4px rounded top corners, flat on the baseline.
function topRoundedBar(x, base, w, h, r) {
  if (h <= 0) return "";
  r = Math.min(r, h, w / 2);
  return `M${x},${base} V${base - h + r} Q${x},${base - h} ${x + r},${base - h} H${x + w - r} Q${x + w},${base - h} ${x + w},${base - h + r} V${base} Z`;
}

// ---------- categories ----------
function renderCategories() {
  const s = state.summary;
  const rows = s.categories.filter((c) => c.category !== TAXES && (c.target || c.actual));
  if (s.uncategorized_total) {
    rows.push({ category: "Uncategorized", target: 0, actual: s.uncategorized_total, variance_pct: null, key: "__uncat" });
  }
  const max = Math.max(1, ...rows.map((r) => Math.max(r.actual, r.target)));
  $("#categories").innerHTML = rows.map((r) => {
    const key = r.key || r.category;
    const pct = (v) => `${Math.min(100, (Math.max(0, v) / max) * 100)}%`;
    return `<li class="cat-row ${state.filter === key ? "active" : ""}" data-key="${esc(key)}" tabindex="0">
        <span class="name">${esc(catLabel(r.category))}</span>
        <span class="nums"><b>${money(r.actual)}</b>${r.target ? ` / ${money(r.target)}` : ""} ${badge(r.variance_pct)}</span>
        <span class="meter" aria-hidden="true">
          <span class="fill" style="width:${pct(r.actual)}"></span>
          ${r.target ? `<span class="tick" style="left:calc(${pct(r.target)} - 1px)"></span>` : ""}
        </span>
      </li>`;
  }).join("");
  $("#categories").querySelectorAll(".cat-row").forEach((li) => {
    const go = () => { setFilter(li.dataset.key); showTab("transactions"); };
    li.addEventListener("click", go);
    li.addEventListener("keydown", (e) => { if (e.key === "Enter") go(); });
  });
}

// ---------- one-offs ----------
function renderOneoffs() {
  const list = state.summary.oneoffs;
  $("#oneoffs").innerHTML = list.length
    ? list.map((o) => `<li><span class="desc">${esc(o.description)}<span class="date">${shortDate(o.date)} · ${esc(o.category)}</span></span><b>${usd2.format(o.amount)}</b></li>`).join("")
    : `<li class="muted">None this month</li>`;
}

// ---------- transactions ----------
function setFilter(key) {
  state.filter = key;
  $("#cat-filter").value = key;
  renderCategories();
  renderTransactions();
}

function renderFilterOptions() {
  const cats = state.config.categories;
  $("#cat-filter").innerHTML =
    `<option value="">All categories</option><option value="__uncat">Uncategorized</option><option value="__oneoff">One-offs</option>` +
    `<option value="__refunds">Refunds &amp; returns (all months)</option>` +
    cats.map((c) => `<option value="${esc(c)}">${esc(catLabel(c))}</option>`).join("");
  $("#cat-filter").value = state.filter;
}

function visibleTxs() {
  const q = state.search.trim().toLowerCase();
  return state.txs.filter((t) => {
    // A charge refunded in full (and its refund) nets to zero: listed only
    // under "Refunds & returns".
    if (t.refund_pair_id != null) return false;
    if (state.filter === "__uncat" && t.category) return false;
    if (state.filter === "__oneoff" && !t.is_oneoff) return false;
    // A category filter shows what counts toward that category's bar.
    if (state.filter && !state.filter.startsWith("__") && (t.category !== state.filter || (t.is_oneoff && state.filter !== "One-off"))) return false;
    return !q || t.description.toLowerCase().includes(q);
  });
}

function renderTransactions() {
  if (state.filter === "__refunds") return renderRefunds();
  const [key, dir] = state.sort.split("-");
  const sign = dir === "asc" ? 1 : -1;
  const rows = visibleTxs().slice().sort((a, b) =>
    key === "amount"
      ? sign * (a.amount - b.amount) || b.date.localeCompare(a.date)
      : sign * a.date.localeCompare(b.date) || b.amount - a.amount);
  $("#tx-sort").value = state.sort;
  document.querySelectorAll(".sort-btn").forEach((btn) => {
    const active = btn.dataset.sort === key;
    btn.classList.toggle("active", active);
    btn.dataset.arrow = active ? (dir === "asc" ? " ▲" : " ▼") : "";
  });
  const options = (current) =>
    `<option value="" ${!current ? "selected" : ""}>— Uncategorized —</option>` +
    state.config.categories.map((c) => `<option value="${esc(c)}" ${c === current ? "selected" : ""}>${esc(catLabel(c))}</option>`).join("");

  $("#tx-table tbody").innerHTML = rows.map((t) => {
    const flags = [t.is_oneoff && "one-off", t.is_fixed && "fixed",
      t.category === "Yearly bill" && `yearly bill: counted as ${money(t.amount / 12)} a month in fixed costs`,
      t.category === "Birthdays" && "birthday: paid from the $3,000 a year planned in fixed costs"]
      .filter(Boolean).join(" · ");
    return `<tr data-id="${t.id}" class="${t.amount < 0 ? "refund" : ""}">
        <td class="date">${shortDate(t.date)}</td>
        <td>${esc(t.description)}${flags ? `<span class="flag">${flags}</span>` : ""}</td>
        <td class="num">${t.amount < 0 ? "−" : ""}${usd2.format(Math.abs(t.amount))}</td>
        <td><select class="${t.category ? "" : "uncat"}" aria-label="Category for ${esc(t.description)}">${options(t.category)}</select></td>
      </tr>`;
  }).join("");

  const total = rows.reduce((sum, t) => sum + t.amount, 0);
  const netted = state.txs.filter((t) => t.refund_pair_id != null && t.amount > 0).length;
  $("#tx-count").innerHTML = `${rows.length} transaction${rows.length === 1 ? "" : "s"} · ${usd2.format(total)}` +
    (netted ? ` · ${netted} charge${netted === 1 ? "" : "s"} refunded in full, not shown · <a href="#" id="see-refunds">see refunds</a>` : "");
  const seeRefunds = $("#see-refunds");
  if (seeRefunds) seeRefunds.onclick = (e) => { e.preventDefault(); setFilter("__refunds"); };

  $("#tx-table tbody").querySelectorAll("select").forEach((sel) => {
    sel.addEventListener("change", () => openRuleForm(sel));
  });
}

// "Refunds & returns": every refund or credit from all months, each next to
// the charge it cancels. Full refunds are netted out of every total; partial
// or unmatched credits stay and lower their month.
async function renderRefunds() {
  if (!state.refunds) {
    $("#tx-table tbody").innerHTML = `<tr><td colspan="4" class="muted">Loading…</td></tr>`;
    state.refunds = await api("/refunds");
  }
  const [key, dir] = state.sort.split("-");
  const sign = dir === "asc" ? 1 : -1;
  const q = state.search.trim().toLowerCase();
  const rows = state.refunds
    .filter((r) => !q || r.description.toLowerCase().includes(q))
    .sort((a, b) => key === "amount"
      ? sign * (Math.abs(a.amount) - Math.abs(b.amount))
      : sign * a.date.localeCompare(b.date));
  $("#tx-table tbody").innerHTML = rows.map((r) => {
    const diff = r.matched ? r.charge_amount + r.amount : 0;  // > 0: refund was smaller
    const detail = r.matched
      ? `Refund of the ${shortDate(r.charge_date)} charge of ${usd2.format(r.charge_amount)}` +
        (Math.abs(diff) >= 0.01 ? ` (${usd2.format(Math.abs(diff))} ${diff > 0 ? "less" : "more"}, exchange rate)` : "")
      : /TRAVEL CREDIT/i.test(r.description)
        ? "Card travel credit: lowers your Travel spending"
        : "Partial refund or credit: no single matching charge";
    const status = r.matched
      ? `<span class="badge good">✓ Netted out</span>`
      : `<span class="badge warning">Counted as a credit</span>`;
    return `<tr class="refund">
        <td class="date">${shortDate(r.date)}</td>
        <td>${esc(r.description)}<span class="flag">${esc(detail)}</span></td>
        <td class="num">−${usd2.format(Math.abs(r.amount))}</td>
        <td>${status}</td>
      </tr>`;
  }).join("") || `<tr><td colspan="4" class="muted">No refunds yet.</td></tr>`;
  const matched = rows.filter((r) => r.matched);
  $("#tx-count").textContent = `${rows.length} refunds & credits · ${matched.length} full refunds netted out ` +
    `(${usd2.format(matched.reduce((t, r) => t - r.amount, 0))}) · all months`;
}

// Changing a category doesn't edit one row: it creates a merchant rule, so the
// same merchant is fixed in every month (past and future). The pattern is
// pre-filled with the cleaned merchant name and can be shortened or widened.
function openRuleForm(select) {
  const tr = select.closest("tr");
  const tx = state.txs.find((t) => String(t.id) === tr.dataset.id);
  document.querySelectorAll(".rule-row").forEach((r) => r.remove());
  if (!select.value) { select.value = tx.category || ""; return; }  // can't "un-categorize" via a rule

  const row = document.createElement("tr");
  row.className = "rule-row";
  row.innerHTML = `<td colspan="4"><div class="rule-form">
      <span>Every transaction containing</span>
      <input value="${esc(tx.merchant_normalized || tx.description)}" aria-label="Pattern">
      <span>→ <b>${esc(select.value)}</b></span>
      <button class="primary">Save rule</button>
      <button class="cancel">Cancel</button>
      <span class="msg muted"></span>
    </div></td>`;
  tr.after(row);
  const input = row.querySelector("input");
  input.focus();
  input.select();

  row.querySelector(".cancel").onclick = () => { select.value = tx.category || ""; row.remove(); };
  row.querySelector(".primary").onclick = async () => {
    const msg = row.querySelector(".msg");
    try {
      const res = await api("/merchant-map", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ pattern: input.value, category: select.value }),
      });
      msg.textContent = `Saved · ${res.transactions_updated} transactions updated`;
      await refreshAll();
    } catch (err) {
      msg.textContent = err.message;
    }
  };
}

// ---------- import ----------
async function importFiles(files) {
  if (!files.length) return;
  const out = $("#import-result");
  out.innerHTML = `<p class="muted">Importing ${files.length} file${files.length === 1 ? "" : "s"}…</p>`;
  const form = new FormData();
  [...files].forEach((f) => form.append("files", f));
  try {
    const r = await api("/import", { method: "POST", body: form });
    const flagged = r.flagged.slice().sort((a, b) => b.amount - a.amount);
    out.innerHTML = `
      <p><b>${r.imported}</b> imported · ${r.duplicates} duplicates skipped · ${r.uncategorized} uncategorized · ${r.oneoffs} one-offs</p>
      ${flagged.length ? `<p class="muted">Worth a look: one-offs and single charges over $200</p>
      <ul class="plain-list">${flagged.map((f) => `<li><span class="desc">${esc(f.description)}<span class="date">${shortDate(f.date)} · ${esc(f.category || "Uncategorized")} · ${esc(f.reason)}</span></span><b>${usd2.format(f.amount)}</b></li>`).join("")}</ul>
      ${state.config.assistant_enabled ? `<button class="primary" id="ask-flagged" type="button">Ask the assistant about these</button>` : ""}` : ""}`;
    const askFlagged = $("#ask-flagged");
    if (askFlagged) askFlagged.onclick = () => {
      const list = flagged.map((f) => `${f.date} ${f.description} $${f.amount}`).join("; ");
      showTab("ask");
      askAssistant(`I just imported new charges. These were flagged (one-offs or over $200): ${list}. Anything I should look at or recategorize?`);
    };
    await (state.months.length ? refreshAll() : init());
  } catch (err) {
    out.innerHTML = `<p class="badge critical">✕ ${esc(err.message)}</p>`;
  }
}

// ---------- assistant chat ----------
const CHIPS = [
  "Why is food so high this month?",
  "Break down my Amazon charges",
  "Health this month vs last month",
  "Where can we cut to hit our savings goal?",
];

// Tiny, safe formatter for the assistant's replies: escape everything first,
// then allow **bold** and "- " bullet lists. No raw HTML ever gets through.
function formatReply(text) {
  const blocks = [];
  let list = null;
  for (const raw of esc(text).split("\n")) {
    const line = raw.replace(/\*\*(.+?)\*\*/g, "<b>$1</b>");
    if (/^\s*[-•]\s+/.test(line)) {
      if (!list) { list = []; blocks.push(list); }
      list.push(line.replace(/^\s*[-•]\s+/, ""));
    } else {
      list = null;
      if (line.trim()) blocks.push(line);
    }
  }
  return blocks.map((b) => Array.isArray(b) ? `<ul>${b.map((i) => `<li>${i}</li>`).join("")}</ul>` : `<p>${b}</p>`).join("");
}

function addMessage(role, text, extra = "") {
  const div = document.createElement("div");
  div.className = `msg ${role}`;
  div.innerHTML = role === "assistant" ? formatReply(text) + extra : esc(text);
  $("#chat-log").append(div);
  $("#chat-log").scrollTop = $("#chat-log").scrollHeight;
  $("#chat-clear").hidden = false;
  return div;
}

async function loadChat() {
  $("#chat-chips").innerHTML = CHIPS.map((q) => `<button type="button">${esc(q)}</button>`).join("");
  $("#chat-chips").querySelectorAll("button").forEach((b) => b.onclick = () => askAssistant(b.textContent));
  try {
    const history = await api("/chat");
    $("#chat-log").innerHTML = "";
    history.forEach((m) => addMessage(m.role, m.content));
    $("#chat-clear").hidden = !history.length;
  } catch { /* chat history is optional; the page works without it */ }
}

// The assistant sees the selected month as context, so "this month" means
// the month you're looking at.
async function askAssistant(question) {
  question = question.trim();
  if (!question) return;
  const monthNote = state.month ? ` (I'm looking at ${monthName(state.month, "long")}.)` : "";
  addMessage("user", question);
  const pending = addMessage("assistant thinking", "Looking at your transactions…");
  $("#chat-input").value = "";
  $("#chat-form button").disabled = true;
  try {
    const r = await api("/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message: question + monthNote }),
    });
    pending.remove();
    addMessage("assistant", r.reply);
    // A rule saved from chat changes categories: refresh the numbers.
    if (r.tools_used.includes("set_merchant_category")) await refreshAll();
  } catch (err) {
    pending.className = "msg error";
    pending.textContent = err.message;
  } finally {
    $("#chat-form button").disabled = false;
  }
}

$("#chat-form").addEventListener("submit", (e) => { e.preventDefault(); askAssistant($("#chat-input").value); });
$("#chat-clear").addEventListener("click", async () => {
  await api("/chat", { method: "DELETE" });
  $("#chat-log").innerHTML = "";
  $("#chat-clear").hidden = true;
});

// ---------- wire up ----------
document.querySelectorAll("#tabs button").forEach((b) => b.addEventListener("click", () => showTab(b.dataset.tab)));
$("#month-select").addEventListener("change", (e) => selectMonth(e.target.value));
$("#cat-filter").addEventListener("change", (e) => setFilter(e.target.value));
$("#search").addEventListener("input", (e) => { state.search = e.target.value; renderTransactions(); });
document.querySelectorAll("#period button").forEach((b) => b.addEventListener("click", () => {
  state.period = b.dataset.period;
  renderTiles();
}));
$("#tx-sort").addEventListener("change", (e) => { state.sort = e.target.value; renderTransactions(); });
// Clicking a column header sorts by it; clicking again flips the order.
document.querySelectorAll(".sort-btn").forEach((btn) => btn.addEventListener("click", () => {
  const [key, dir] = state.sort.split("-");
  state.sort = `${btn.dataset.sort}-${key === btn.dataset.sort && dir === "desc" ? "asc" : "desc"}`;
  renderTransactions();
}));

const drop = $("#dropzone");
$("#file-input").addEventListener("change", (e) => importFiles(e.target.files));
drop.addEventListener("dragover", (e) => { e.preventDefault(); drop.classList.add("over"); });
drop.addEventListener("dragleave", () => drop.classList.remove("over"));
drop.addEventListener("drop", (e) => { e.preventDefault(); drop.classList.remove("over"); importFiles(e.dataTransfer.files); });

// Redraw the chart when its width changes (phone rotation, window resize).
const resize = new ResizeObserver(() => { if (state.months.length) renderTrend(); });
resize.observe($("#trend-chart"));
resize.observe($("#all-chart"));

init().catch((err) => { $("#hero").innerHTML = `<div class="hero-empty"><div class="hero-main"><div class="label">Couldn't load</div><div class="yearly">${esc(err.message)}</div></div></div>`; });
