// TechCorp Financial RAG: web front end for the FastAPI backend.
// Endpoints: POST /ask, GET /coverage, /trend, /page (PNG of a 10-K page), /pdf.
(() => {
  "use strict";

  // ---------------------------------------------------------------- constants
  const STATUS = {
    sec_verified: ["Matches SEC", true],
    sec_only: ["SEC data", true],
    pdf_verified: ["Checked", true],
    pdf_unchecked: ["Unchecked", false],
  };
  const ERRORS = {
    no_model: "The demo's free language-model quota is used up for now. Ask again later; the example questions on the welcome page still answer at once.",
    rate_limited: "You have asked a lot of questions in a short time. The demo runs on a free model quota, so please wait a minute. The example questions on the welcome page still answer at once.",
    network: "The language model provider did not respond. Ask again.",
    too_large: "This question needs more context than the model accepts per minute. Ask about one company or one year.",
  };
  const STEPS = ["Finding the right filings", "Reading the passages", "Checking figures against SEC data", "Writing the answer"];
  const METRICS = { revenue: "Revenue", net_income: "Net income", operating_income: "Operating income", gross_profit: "Gross profit",
    eps_diluted: "Diluted EPS", total_assets: "Total assets", total_liabilities: "Total liabilities", equity: "Shareholders' equity",
    cash: "Cash and cash equivalents", operating_cash_flow: "Operating cash flow", capex: "Capital expenditures", rnd: "R&D expense" };
  const PEERS = { "Apple": "Microsoft", "Microsoft": "Apple", "Alphabet (Google)": "Meta Platforms", "Meta Platforms": "Alphabet (Google)",
    "Amazon": "Walmart", "Walmart": "Costco", "Costco": "Walmart", "Intel": "AMD", "AMD": "Nvidia", "Nvidia": "AMD",
    "Adobe": "Salesforce", "Salesforce": "ServiceNow", "ServiceNow": "Workday", "Workday": "ServiceNow", "Intuit": "Adobe",
    "PayPal": "Block", "Block": "PayPal", "eBay": "Amazon", "Netflix": "Meta Platforms", "Dell": "Apple",
    "Palo Alto Networks": "ServiceNow", "Boeing": "Lockheed Martin", "Lockheed Martin": "Northrop Grumman",
    "Northrop Grumman": "Lockheed Martin", "Caterpillar": "Parker Hannifin", "Home Depot": "Walmart", "Starbucks": "Chipotle Mexican Grill",
    "Chipotle Mexican Grill": "Starbucks", "Colgate-Palmolive": "Kimberly-Clark", "Kimberly-Clark": "Colgate-Palmolive",
    "3M": "Emerson Electric", "Emerson Electric": "Rockwell Automation", "Rockwell Automation": "Emerson Electric", "Ametek": "Roper Technologies",
    "Roper Technologies": "Ametek", "Graco": "Nordson", "Nordson": "Graco", "Donaldson": "Parker Hannifin", "Parker Hannifin": "Donaldson",
    "Pentair": "Xylem", "Xylem": "Pentair", "Watts Water Technologies": "Xylem", "Franklin Electric": "Pentair", "Kennametal": "Carlisle",
    "Carlisle": "3M", "Woodward": "Parker Hannifin", "Southwest": "Union Pacific", "Union Pacific": "Southwest", "Nike": "Starbucks",
    "Chevron": "Union Pacific" };
  const ROMAN_URDU = /\b(kya|kia|hai|hain|hen|ha|ka|ki|ke|ko|mein|ma|batao|bataen|kitna|kitni|kitne|kaun|kon|kab|kyun|kaise|kese|mughy|mujhe|apne|apki|aur|thi|tha|saal|wala|wali)\b/gi;

  const $ = (s) => document.querySelector(s);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const store = {
    get(k, d) { try { return JSON.parse(localStorage.getItem(k)) ?? d; } catch (e) { return d; } },
    set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch (e) { /* storage blocked */ } },
  };
  let coverage = [];

  // ---------------------------------------------------------------- markdown (small and safe)
  function inline(s) {
    return esc(s)
      .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
      .replace(/(^|[^*])\*(?!\s)(.+?)\*(?!\*)/g, "$1<em>$2</em>")
      .replace(/\[([SD]\d+)\]/g, '<button type="button" class="cite" data-tag="$1" aria-label="Open source $1">$1</button>');
  }
  function markdown(text) {
    const lines = String(text || "").replace(/\r/g, "").split("\n");
    const out = [];
    const isRow = (l) => /^\s*\|.*\|\s*$/.test(l);
    let i = 0;
    while (i < lines.length) {
      const line = lines[i];
      if (isRow(line) && i + 1 < lines.length && /^\s*\|[\s:|-]+\|\s*$/.test(lines[i + 1])) {
        const cells = (l) => l.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());
        const head = cells(line); i += 2;
        const rows = [];
        while (i < lines.length && isRow(lines[i])) rows.push(cells(lines[i++]));
        out.push('<table class="md"><thead><tr>' + head.map((h) => `<th>${inline(h)}</th>`).join("") + "</tr></thead><tbody>" +
          rows.map((r) => "<tr>" + r.map((c) => `<td>${inline(c)}</td>`).join("") + "</tr>").join("") + "</tbody></table>");
        continue;
      }
      const bullet = /^\s*[-*]\s+/, num = /^\s*\d+[.)]\s+/;
      if (bullet.test(line) || num.test(line)) {
        const re = bullet.test(line) ? bullet : num, tag = re === bullet ? "ul" : "ol";
        const items = [];
        while (i < lines.length && re.test(lines[i])) items.push(lines[i++].replace(re, ""));
        out.push(`<${tag}>` + items.map((t) => `<li>${inline(t)}</li>`).join("") + `</${tag}>`);
        continue;
      }
      if (!line.trim()) { i++; continue; }
      const para = [];
      while (i < lines.length && lines[i].trim() && !bullet.test(lines[i]) && !num.test(lines[i]) && !isRow(lines[i])) para.push(lines[i++].replace(/^#+\s*/, ""));
      out.push(`<p>${para.map(inline).join("<br>")}</p>`);     // a single line break in the answer is kept
    }
    return out.join("");
  }

  // ---------------------------------------------------------------- helpers over an answer
  const figuresOf = (d) => (d.sources || []).filter((s) => s.rows && s.rows.length).flatMap((s) => s.rows.map((r) => ({ ...r, tag: s.tag })));
  const passagesOf = (d) => (d.sources || []).filter((s) => !(s.rows && s.rows.length));
  const name = (r) => r.company_display || r.company;
  const isRomanUrdu = (q) => (q.match(ROMAN_URDU) || []).length >= 2;
  const pct = (a, b) => (a > 0 && b > 0 ? ((a - b) / b) * 100 : null);
  const lc = (label) => String(label || "").replace(/^[A-Z](?=[a-z])/, (c) => c.toLowerCase());   // "Diluted EPS" -> "diluted EPS"

  // ---------------------------------------------------------------- the thread
  const thread = $("#thread"), welcome = $("#welcome"), tpl = $("#turn-tpl");
  const input = $("#q"), form = $("#ask"), send = $("#send");

  async function ask(question) {
    question = String(question || "").replace(/\s+/g, " ").trim();
    if (question.length < 2) return;
    closeDrawer(); setRail("ask");
    welcome.hidden = true;
    input.blur();
    thread.querySelectorAll(".turn").forEach((t) => t.classList.add("old"));
    const turn = tpl.content.firstElementChild.cloneNode(true);
    turn.querySelector(".q").textContent = question;
    turn.querySelector(".lang").textContent = isRomanUrdu(question) ? "asked in Roman Urdu" : "asked";
    const ans = turn.querySelector(".ans");
    ans.innerHTML = `<ol class="steps">${STEPS.map((t, i) => `<li class="${i ? "" : "now"}">${t}</li>`).join("")}</ol>`;
    thread.prepend(turn);
    window.scrollTo({ top: 0, behavior: "smooth" });
    let step = 0;
    const timer = setInterval(() => {
      const li = ans.querySelectorAll(".steps li");
      if (!li.length || step >= li.length - 1) return;
      li[step].className = "done"; li[++step].className = "now";
    }, 1300);
    send.disabled = true;
    try {
      const res = await fetch("/ask", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ question }) });
      const data = await res.json().catch(() => ({}));
      if (res.ok) renderTurn(turn, data);
      else ans.innerHTML = `<p class="problem">${esc(ERRORS[data.error] || (res.status === 422 ? "Ask a question between 3 and 500 characters." : `The server answered ${res.status}. Ask again.`))}</p>`;
    } catch (e) {
      ans.innerHTML = '<p class="problem">The server could not be reached. Check that it is running and ask again.</p>';
    } finally {
      clearInterval(timer);
      send.disabled = false;
    }
  }

  function renderTurn(turn, data) {
    turn._data = data;
    turn.classList.remove("old");
    const ans = turn.querySelector(".ans");
    ans.innerHTML = markdown(data.answer);
    const figs = figuresOf(data), passages = passagesOf(data);

    // verification trail
    const trail = turn.querySelector(".trail");
    if (data.model === "index catalog") {
      trail.innerHTML = `<div><b>50</b>companies</div><div><b>500</b>annual reports</div><div><b>0.0 s</b>answered from the index</div>`;
    } else {
      const ok = figs.filter((r) => (STATUS[r.status] || [])[1]).length;
      const cited = (data.sources || []).filter((s) => s.cited);
      const page = (figs.find((r) => r.pdf_page) || {}).pdf_page || ((cited.find((s) => s.pages && s.pages.length) || {}).pages || [])[0];
      trail.innerHTML = [
        `<div><b>${passages.length}</b>passages read</div>`,
        figs.length ? `<div><b class="good">${ok} / ${figs.length}</b>figures match SEC</div>` : `<div><b>${cited.length}</b>sources cited</div>`,
        page ? `<div><b>p. ${esc(page)}</b>page cited</div>` : "",
        `<div><b>${(data.seconds ?? 0).toFixed(1)} s</b>${esc((data.model || "").replace(/^groq:/, "") || "answer")}${data.cached ? " · cached" : ""}</div>`,
      ].join("");
    }
    trail.hidden = data.model === "front door";        // greeting, off-topic, advice: no sources to show

    // KPI cards: one series per company and metric, so a change is only ever against the same line's previous
    // year (a calculation brings several lines; current assets were compared with current liabilities before).
    // One series: its last three years, newest highlighted. Several: the latest year of each, up to four.
    const kpis = turn.querySelector(".kpis");
    if (figs.length) {
      const bySeries = {};
      figs.forEach((r) => (bySeries[`${r.company}|${r.metric}`] = bySeries[`${r.company}|${r.metric}`] || []).push(r));
      Object.values(bySeries).forEach((a) => a.sort((x, y) => x.fiscal_year - y.fiscal_year));
      const groups = Object.values(bySeries);
      const multi = groups.length > 1;
      const shown = multi ? groups.map((a) => a[a.length - 1]).slice(0, 4) : groups[0].slice(-3);
      const best = multi ? null : shown[shown.length - 1];
      kpis.innerHTML = shown.map((r) => {
        const series = bySeries[`${r.company}|${r.metric}`], prev = series[series.indexOf(r) - 1];
        const ch = prev ? pct(r.value, prev.value) : null;
        const [lab, good] = STATUS[r.status] || [r.status, false];
        const delta = ch !== null ? `${ch >= 0 ? "+" : ""}${ch.toFixed(1)}% · ` : "";
        return `<button type="button" class="k${r === best ? " hi" : ""}" data-key="${esc(r.company)}|${r.fiscal_year}|${esc(r.metric)}">
          <small>${esc(name(r))}, FY${r.fiscal_year} ${esc(lc(r.label))}</small><div class="v">${esc(r.display)}</div>
          <span class="d${good ? "" : " plain"}">${delta}${good ? "✓ " : ""}${esc(lab)}</span></button>`;
      }).join("");
      kpis.hidden = false;
      kpis.querySelectorAll(".k").forEach((b) => b.addEventListener("click", () => openViewer(turn, null, b.dataset.key)));
      drawChart(turn, figs);
    }

    // follow-up questions
    const next = turn.querySelector(".next");
    const sugg = followUps(data, figs, passages, turn.querySelector(".q").textContent);
    if (sugg.length) {
      next.innerHTML = sugg.map((s) => `<button type="button">${esc(s)}</button>`).join("");
      next.querySelectorAll("button").forEach((b) => b.addEventListener("click", () => ask(b.textContent)));
      next.hidden = false;
    }

    // save
    const star = turn.querySelector(".star");
    const saved = store.get("saved", []);
    if (saved.some((s) => s.q === data.question)) { star.classList.add("on"); star.textContent = "★"; }
    star.addEventListener("click", () => toggleSave(star, data));

    // citations open the viewer
    ans.querySelectorAll(".cite").forEach((c) => c.addEventListener("click", () => openViewer(turn, c.dataset.tag)));
    turn.querySelector(".qa").addEventListener("click", (e) => { if (!e.target.closest("button")) openViewer(turn); });
    openViewer(turn);
  }

  function followUps(data, figs, passages, q) {
    if (data.model === "index catalog" || data.model === "front door") return ["Apple revenue 2016 to 2025", "Compare Intel and AMD revenue in 2023", "What risks did Boeing report in 2024?"];
    const co = figs.length ? name(figs[0]) : (passages[0] || {}).company;
    if (!co) return [];
    const year = figs.length ? Math.max(...figs.map((r) => r.fiscal_year)) : (passages[0] || {}).fiscal_year;
    const peer = PEERS[co];
    const out = [];
    if (figs.length) {
      const lab = lc(figs[0].label);
      out.push(`Why did ${co}'s ${lab} change in fiscal ${year}?`);
      if (peer && !figs.some((r) => name(r) === peer)) out.push(`Compare ${co} and ${peer}'s ${lab} in ${year}.`);
      out.push(`What risks did ${co} report in ${year}?`);
    } else {
      out.push(`How much revenue did ${co} report in ${year}?`);
      if (peer) out.push(`Compare ${co} and ${peer}'s net income in ${year}.`);
      out.push(`Who audited ${co}'s financial statements for ${year}?`);
    }
    return out.filter((s) => s.toLowerCase() !== q.toLowerCase()).slice(0, 3);
  }

  // ---------------------------------------------------------------- chart (ten years from /trend)
  async function drawChart(turn, figs) {
    const box = turn.querySelector(".chart");
    const metric = figs[0].metric;
    const cos = [...new Set(figs.map((r) => r.company))].slice(0, 2);
    const series = (await Promise.all(cos.map((c) => fetch(`/trend?company=${encodeURIComponent(c)}&metric=${encodeURIComponent(metric)}`)
      .then((r) => (r.ok ? r.json() : null)).catch(() => null)))).filter((s) => s && s.points && s.points.length > 1);
    if (!series.length) return;
    const W = 560, H = 150, P = { l: 22, r: 48, t: 16, b: 20 };
    const years = [...new Set(series.flatMap((s) => s.points.map((p) => p.fiscal_year)))].sort((a, b) => a - b);
    const vals = series.flatMap((s) => s.points.map((p) => p.value));
    const lo = Math.min(0, ...vals), hi = Math.max(...vals);
    const x = (y) => P.l + ((y - years[0]) / Math.max(1, years[years.length - 1] - years[0])) * (W - P.l - P.r);
    const yv = (v) => P.t + (1 - (v - lo) / ((hi - lo) || 1)) * (H - P.t - P.b);
    const colors = ["#7c3aed", "#db2777"];
    const asked = new Set(figs.map((r) => `${r.company}|${r.fiscal_year}`));
    let svg = `<defs><linearGradient id="ga" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stop-color="#a855f7" stop-opacity=".32"/><stop offset="1" stop-color="#a855f7" stop-opacity="0"/></linearGradient></defs>`;
    if (lo < 0) svg += `<line x1="${P.l}" x2="${W - P.r}" y1="${yv(0)}" y2="${yv(0)}" stroke="#ddd7f5" stroke-dasharray="3 3"/>`;
    series.forEach((s, k) => {
      const pts = s.points.map((p) => [x(p.fiscal_year), yv(p.value)]);
      const line = pts.map((p, i) => (i ? "L" : "M") + p[0].toFixed(1) + " " + p[1].toFixed(1)).join("");
      if (series.length === 1) svg += `<path d="${line} L${pts[pts.length - 1][0]} ${H - P.b} L${pts[0][0]} ${H - P.b}Z" fill="url(#ga)"/>`;
      svg += `<path d="${line}" fill="none" stroke="${colors[k]}" stroke-width="2.6" stroke-linejoin="round"/>`;
      s.points.forEach((p) => {
        const on = asked.has(`${s.company}|${p.fiscal_year}`);
        svg += `<circle cx="${x(p.fiscal_year)}" cy="${yv(p.value)}" r="${on ? 4.5 : 2.5}" fill="${on ? colors[k] : "#fff"}" stroke="${colors[k]}" stroke-width="2"><title>FY${p.fiscal_year}: ${esc(p.display)}</title></circle>`;
      });
      const last = s.points[s.points.length - 1];
      svg += `<text x="${x(last.fiscal_year) + 7}" y="${yv(last.value) + 4}" font-size="11" font-weight="700" fill="${colors[k]}">${esc(last.display.replace(/ (billion|million)/, (m) => (m.includes("b") ? "B" : "M")).replace(" per share", ""))}</text>`;
    });
    [years[0], years[Math.floor(years.length / 2)], years[years.length - 1]].forEach((y) => {
      svg += `<text x="${x(y)}" y="${H - 4}" font-size="10" fill="#9a94c4" text-anchor="middle">${y}</text>`;
    });
    const label = series[0].label;
    const names = series.map((s) => (figs.find((r) => r.company === s.company) || {}).company_display || s.company);
    box.innerHTML = `<h4>${esc(label)}, fiscal ${years[0]}–${years[years.length - 1]}</h4><p>From the SEC-checked database. Larger dots are the years in the answer.</p>
      ${series.length > 1 ? `<div class="legend">${names.map((n, k) => `<span><i style="background:${colors[k]}"></i>${esc(n)}</span>`).join("")}</div>` : ""}
      <svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(label)} by year">${svg}</svg>`;
    box.hidden = false;
  }

  // ---------------------------------------------------------------- document viewer
  const vTitle = $("#v-title"), vSub = $("#v-sub"), vTabs = $("#v-tabs"), vThumbs = $("#v-thumbs"), vPage = $("#v-page"), vActions = $("#v-actions");
  const vFigs = $("#v-figs"), viewer = $("#viewer"), body = $("#body");
  let current = null;
  function showViewer(on) { viewer.hidden = !on; body.classList.toggle("solo", !on); }
  $("#v-close").addEventListener("click", () => showViewer(false));

  function openViewer(turn, tag, figKey) {
    const data = turn._data;
    if (!data) return;
    document.querySelectorAll(".cite.on").forEach((c) => c.classList.remove("on"));
    const figs = figuresOf(data);
    const cited = passagesOf(data).filter((s) => s.cited);
    const others = passagesOf(data).filter((s) => !s.cited);
    const tabs = [];
    // one tab per company, so each company's figure opens on its own 10-K page
    const figCos = [...new Set(figs.map((r) => r.company))];
    figCos.forEach((c) => {
      const r = figs.find((f) => f.company === c);
      tabs.push({ id: `D:${c}`, label: figCos.length > 1 ? `${r.tag || "D1"} · ${name(r)}` : (r.tag || "D1") });
    });
    cited.concat(others).forEach((s) => tabs.push({ id: s.tag, label: s.tag, dim: !s.cited }));
    if (!tabs.length) { showViewer(false); return; }        // nothing to show (index answer, refusal): keep the page wide
    showViewer(true);
    let pick = tag;
    if (figKey) pick = `D:${figKey.split("|")[0]}`;
    else if (tag && /^D\d/.test(tag) && !tabs.some((t) => t.id === tag)) pick = tabs.find((t) => t.id.startsWith("D:")) ? tabs.find((t) => t.id.startsWith("D:")).id : tag;
    if (!pick || !tabs.some((t) => t.id === pick)) pick = tabs[0].id;
    current = { turn, data, figs, pick, figKey };
    vTabs.innerHTML = tabs.map((t) => `<button type="button" class="${t.id === pick ? "on" : ""}" data-id="${esc(t.id)}" ${t.dim ? 'title="Retrieved, not cited"' : ""} style="${t.dim ? "opacity:.6" : ""}">${esc(t.label)}</button>`).join("");
    vTabs.querySelectorAll("button").forEach((b) => b.addEventListener("click", () => openViewer(turn, b.dataset.id)));
    const isFig = pick.startsWith("D:");
    turn.querySelectorAll(`.cite[data-tag="${isFig ? (figs[0] || {}).tag : pick}"]`).forEach((c) => c.classList.add("on"));
    if (isFig) showFigure(figs.filter((r) => r.company === pick.slice(2)), figKey);
    else showPassage(data.sources.find((s) => s.tag === pick));
    if (window.matchMedia("(max-width: 1180px)").matches && tag) $("#viewer").scrollIntoView({ behavior: "smooth" });
  }

  function emptyViewer(msg) {
    vFigs.hidden = true;
    vTitle.textContent = "Document viewer"; vSub.textContent = "The cited 10-K page appears here";
    vTabs.innerHTML = ""; vThumbs.innerHTML = ""; vActions.innerHTML = "";
    vPage.classList.add("empty");
    vPage.innerHTML = `<div class="v-empty"><p>${esc(msg || "No page to show for this answer.")}</p></div>`;
  }

  const keyOf = (r) => `${r.company}|${r.fiscal_year}|${r.metric}`;
  function showFigure(figs, figKey) {
    // the figure to open: the one asked for, else the newest year that has a page
    const fig = (figKey && figs.find((r) => keyOf(r) === figKey))
      || [...figs].sort((a, b) => b.fiscal_year - a.fiscal_year).find((r) => r.file_name && r.pdf_page)
      || [...figs].sort((a, b) => b.fiscal_year - a.fiscal_year)[0];      // no PDF page: the newest year, not the first row
    // one chip per figure, so every company's page in a comparison can be checked
    const chips = [...figs].sort((a, b) => name(a).localeCompare(name(b)) || b.fiscal_year - a.fiscal_year);
    if (chips.length > 1) {
      vFigs.innerHTML = chips.map((r) => `<button type="button" class="${r === fig ? "on" : ""}" data-key="${esc(keyOf(r))}">${esc(name(r))}<small>FY${r.fiscal_year} · ${esc(r.display.replace(" per share", ""))}</small></button>`).join("");
      vFigs.hidden = false;
      vFigs.querySelectorAll("button").forEach((b) => b.addEventListener("click", () => showFigure(figs, b.dataset.key)));
    } else vFigs.hidden = true;
    vTitle.textContent = `${name(fig)} 10-K, fiscal ${fig.fiscal_year}`;
    vSub.textContent = `${fig.label}: ${fig.display}${fig.pdf_page ? ` · page ${fig.pdf_page}` : ""}`;
    const actions = [];
    if (fig.sec_link) actions.push(`<a class="primary" href="${esc(fig.sec_link)}" target="_blank" rel="noopener">See it on SEC.gov</a>`);
    if (fig.file_name) actions.push(`<a href="/pdf?file=${encodeURIComponent(fig.file_name)}#page=${fig.pdf_page || 1}" target="_blank" rel="noopener">Open full 10-K</a>`);
    actions.push(`<button type="button" data-cite="${esc(`${name(fig)}, Form 10-K for fiscal ${fig.fiscal_year}${fig.pdf_page ? `, page ${fig.pdf_page}` : ""}: ${fig.label} ${fig.display}`)}">Copy citation</button>`);
    setActions(actions);
    if (fig.file_name && fig.pdf_page) showPage(fig.file_name, +fig.pdf_page, fig.highlight || [], () => figureList(figs));
    else figureList(figs);
  }

  function figureList(figs) {
    vThumbs.innerHTML = "";
    vPage.classList.add("empty");
    vPage.innerHTML = `<div class="fig-list">${figs.map((r) => {
      const [lab, good] = STATUS[r.status] || [r.status, false];
      return `<div class="k"><small>${esc(name(r))}, FY${r.fiscal_year} ${esc(lc(r.label))}</small><div class="v">${esc(r.display)}</div><span class="d${good ? "" : " plain"}">${good ? "✓ " : ""}${esc(lab)}</span></div>`;
    }).join("")}<p class="note" style="color:#7c76a6;font-size:12px;margin:0">There is no PDF page to show for these figures here (figures computed from SEC data have none); “See it on SEC.gov” opens the statement with the number highlighted.</p></div>`;
  }

  function showPassage(s) {
    vFigs.hidden = true;
    const page = (s.pages || [])[0];
    vTitle.textContent = `${s.company} 10-K, fiscal ${s.fiscal_year ?? ""}`;
    vSub.textContent = `${page ? `Page ${(s.pages || []).join(", ")} · ` : ""}${s.section || ""}`;
    const actions = [];
    if (s.file_name) actions.push(`<a class="primary" href="/pdf?file=${encodeURIComponent(s.file_name)}#page=${page || 1}" target="_blank" rel="noopener">Open full 10-K</a>`);
    actions.push(`<button type="button" data-cite="${esc(`${s.company}, Form 10-K for fiscal ${s.fiscal_year}${page ? `, page ${(s.pages || []).join(", ")}` : ""}`)}">Copy citation</button>`);
    setActions(actions);
    const hl = passageHighlights(s, current && current.data);
    const fallback = () => { vThumbs.innerHTML = ""; vPage.classList.remove("empty"); vPage.innerHTML = `<div class="passage"><h5>Passage from the 10-K</h5>${esc(s.text)}</div>`; };
    if (s.file_name && page) showPage(s.file_name, page, hl, fallback);
    else fallback();
  }

  let zoom = 1.3;                                    // page width as a multiple of the viewer width
  // What to mark on a passage's page: figures the answer cites from this passage (they appear on the page as
  // printed, e.g. 693.5), then the opening words of a few lines of the passage. PDF tables break text into
  // columns, so a single opening phrase is often not found; several short candidates usually are.
  function passageHighlights(s, data) {
    // Mark what the answer actually used from this passage: numbers and named items
    // (bold terms, bullet heads) that appear in the passage text. Items from sentences
    // citing this passage come first. Opening words of the passage are only a fallback.
    const text = String(s.text || "");
    const low = text.toLowerCase();
    const answer = String((data && data.answer) || "");
    const parts = answer.split(/(?<=[.!?])\s+|\n+/);
    const cited = parts.filter((p) => p.includes(`[${s.tag}]`));
    const out = [];
    const add = (t) => {
      t = t.replace(/^[\s"'(]+|[\s"'),.:;]+$/g, "");
      if (t.length < 3 || /^(19|20)\d\d$/.test(t) || out.includes(t)) return;
      if (/\d/.test(t) ? text.includes(t) : low.includes(t.toLowerCase())) out.push(t);
    };
    const numbers = (p) => (p.match(/\d[\d,]*\.?\d*/g) || []).forEach(add);
    const names = (p) => {
      const found = (p.match(/\*\*([^*]+)\*\*/g) || []).map((m) => m.slice(2, -2));
      const head = p.match(/^\s*(?:[-*•]|\d+\.)\s+\**([^*\n]{2,60}?)\**\s+[-–—:]\s/);
      if (head) found.push(head[1]);
      found.filter((f) => !/\d/.test(f)).forEach((f) => f.split(/\s*[\/,&]\s*|\s+and\s+/).forEach(add));
    };
    cited.forEach(numbers); cited.forEach(names);
    parts.forEach(numbers); parts.forEach(names);
    // Also send what the answer said from this passage; the server marks the sentences on the PDF page
    // that share the most words with it, besides the exact terms. Uncited passages get no context.
    const paras = answer.split(/\n\s*\n/).filter((p) => p.includes(`[${s.tag}]`));
    const ctx = paras.map((p) => p.replace(/\[S\d+\]|\*\*|^\s*(?:[-*•]|\d+\.)\s+/g, " ")).join(" ").replace(/\s+/g, " ").trim();
    return { terms: out.slice(0, 8), ctx: ctx.slice(0, 2500) };
  }

  function showPage(file, page, hl, onFail) {
    // hl: a list of exact terms, or { terms, ctx } from passageHighlights
    const terms = Array.isArray(hl) ? hl : hl.terms || [];
    const ctx = Array.isArray(hl) ? "" : hl.ctx || "";
    const q = (p, w, withHl) => `/page?file=${encodeURIComponent(file)}&page=${p}&width=${w}&r=${window.RENDER_V || 0}` +
      (withHl ? terms.map((h) => `&hl=${encodeURIComponent(h)}`).join("") + (ctx ? `&ctx=${encodeURIComponent(ctx)}` : "") : "");
    vPage.classList.remove("empty");
    vPage.innerHTML = `<div class="loading">Opening page ${page}…</div>`;
    fetch(q(page, 1400, true)).then(async (r) => {
      if (!r.ok) throw new Error(r.status);
      const [y, x] = (r.headers.get("X-Highlight") || "").split(",").map(parseFloat);
      const url = URL.createObjectURL(await r.blob());
      vPage.innerHTML = `<div class="zoom"><button type="button" data-z="-1" aria-label="Zoom out">−</button><span>${Math.round(zoom * 100)}%</span><button type="button" data-z="1" aria-label="Zoom in">+</button></div><img alt="Page ${page} of the 10-K" src="${url}">`;
      const img = vPage.querySelector("img");
      const place = () => {
        img.style.width = `${zoom * 100}%`;
        vPage.querySelector(".zoom span").textContent = `${Math.round(zoom * 100)}%`;
        const target = Number.isFinite(y) ? y : 0.1;
        vPage.scrollTop = Math.max(0, img.offsetHeight * target - vPage.clientHeight / 2);
        vPage.scrollLeft = Number.isFinite(x) ? Math.max(0, img.offsetWidth * x - vPage.clientWidth * 0.62) : 0;
      };
      img.onload = place;
      vPage.querySelectorAll(".zoom button").forEach((b) => b.addEventListener("click", () => {
        zoom = Math.min(3, Math.max(1, zoom + 0.3 * +b.dataset.z)); place();
      }));
    }).catch(onFail);
    const around = [page - 1, page, page + 1].filter((p) => p >= 1);
    vThumbs.innerHTML = around.map((p) => `<button type="button" class="${p === page ? "on" : ""}" data-p="${p}"><img src="${q(p, 120, p === page)}" alt="" loading="lazy" onerror="this.parentNode.remove()">${p}</button>`).join("");
    vThumbs.querySelectorAll("button").forEach((b) => b.addEventListener("click", () => showPage(file, +b.dataset.p, hl, onFail)));
  }

  function setActions(list) {
    vActions.innerHTML = list.join("");
    vActions.querySelectorAll("[data-cite]").forEach((b) => b.addEventListener("click", async () => {
      try { await navigator.clipboard.writeText(b.dataset.cite); b.textContent = "Copied"; } catch (e) { b.textContent = "Copy failed"; }
      setTimeout(() => (b.textContent = "Copy citation"), 1500);
    }));
  }

  // ---------------------------------------------------------------- saved answers
  function toggleSave(star, data) {
    let saved = store.get("saved", []);
    if (saved.some((s) => s.q === data.question)) {
      saved = saved.filter((s) => s.q !== data.question); star.classList.remove("on"); star.textContent = "☆";
    } else {
      saved.unshift({ q: data.question, a: String(data.answer || "").replace(/\[[SD]\d+\]|\*\*/g, "").slice(0, 160), t: Date.now() });
      star.classList.add("on"); star.textContent = "★";
    }
    store.set("saved", saved.slice(0, 50));
  }

  // ---------------------------------------------------------------- drawers: Compare, Filings, Saved, Trust
  const drawer = $("#drawer"), dTitle = $("#drawer-title"), dBody = $("#drawer-body");
  function setRail(id) { document.querySelectorAll(".ri").forEach((b) => b.classList.toggle("on", b.dataset.panel === id)); }
  function closeDrawer() { drawer.hidden = true; setRail("ask"); }
  $("#drawer-close").addEventListener("click", closeDrawer);
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !drawer.hidden) closeDrawer();
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); input.focus(); input.select(); }
  });

  const PANELS = {
    compare() {
      const opts = (sel) => coverage.map((c) => `<option${c.name === sel ? " selected" : ""}>${esc(c.name)}</option>`).join("");
      const yrs = Array.from({ length: 10 }, (_, i) => 2025 - i).map((y) => `<option>${y}</option>`).join("");
      return {
        title: "Compare two companies",
        html: `<p class="note">Builds a comparison question; the answer uses SEC-checked figures for both.</p>
          <label for="c1">First company</label><select id="c1">${opts("Intel")}</select>
          <label for="c2">Second company</label><select id="c2">${opts("AMD")}</select>
          <label for="cm">Figure</label><select id="cm">${Object.values(METRICS).map((m) => `<option>${esc(m)}</option>`).join("")}</select>
          <label for="cy">Fiscal year</label><select id="cy">${yrs}</select>
          <button type="button" class="go" id="c-go">Compare</button>`,
        wire() { $("#c-go").addEventListener("click", () => ask(`Compare ${$("#c1").value} and ${$("#c2").value}'s ${lc($("#cm").value)} in ${$("#cy").value}.`)); },
      };
    },
    filings() {
      return {
        title: `Filings: ${coverage.length} companies`,
        html: `<label for="f-find">Find a company</label><input id="f-find" type="search" placeholder="Type a name"><ul class="co-list" id="f-list"></ul>`,
        wire() {
          const draw = () => {
            const f = $("#f-find").value.trim().toLowerCase();
            $("#f-list").innerHTML = coverage.filter((c) => !f || c.name.toLowerCase().includes(f)).map((c) =>
              `<li><button type="button" data-n="${esc(c.name)}" data-a="${c.first_year}" data-b="${c.last_year}">${esc(c.name)}<small>${c.filings} reports · ${c.first_year}–${c.last_year}</small></button></li>`).join("");
          };
          draw();
          $("#f-find").addEventListener("input", draw);
          $("#f-list").addEventListener("click", (e) => {
            const b = e.target.closest("button[data-n]");
            if (b) {
              const li = b.parentNode, open = li.querySelector(".years");
              if (open) { open.remove(); return; }
              const ys = []; for (let y = +b.dataset.b; y >= +b.dataset.a; y--) ys.push(y);
              li.insertAdjacentHTML("beforeend", `<div class="years">${ys.map((y) => `<button type="button" data-y="${y}" data-c="${esc(b.dataset.n)}">FY${y}</button>`).join("")}</div>`);
              return;
            }
            const y = e.target.closest("button[data-y]");
            if (y) { input.value = `${y.dataset.c} fiscal ${y.dataset.y}: `; closeDrawer(); input.focus(); }
          });
        },
      };
    },
    saved() {
      const saved = store.get("saved", []);
      return {
        title: "Saved answers",
        html: saved.length ? `<ul class="saved-list">${saved.map((s, i) => `<li><b>${esc(s.q)}</b><span>${esc(s.a)}…</span><button type="button" data-ask="${i}">Ask again</button><button type="button" data-del="${i}">Remove</button></li>`).join("")}</ul>`
          : `<p class="note">Answers you star (☆) are kept here, in this browser.</p>`,
        wire() {
          dBody.querySelectorAll("[data-ask]").forEach((b) => b.addEventListener("click", () => ask(saved[+b.dataset.ask].q)));
          dBody.querySelectorAll("[data-del]").forEach((b) => b.addEventListener("click", () => { saved.splice(+b.dataset.del, 1); store.set("saved", saved); openPanel("saved"); }));
        },
      };
    },
    trust() {
      return {
        title: "How far to trust it",
        html: `<div class="trust-grid">
            <div><b>88.3%</b><span>correct on a held-out test set: questions written before the run, never used for tuning, and verified by hand (91.7% after later fixes, in-sample)</span></div>
            <div><b>97.9%</b><span>faithfulness of those answers to their sources, measured with RAGAS (245 statements checked)</span></div>
            <div><b>97.9%</b><span>of 4,339 PDF figures equal the SEC's XBRL data</span></div>
            <div><b>99.3%</b><span>of 150 new number questions routed to the right figures</span></div></div>
          <h4>Where the numbers come from</h4>
          <div class="trust-grid">
            <div><b>1,004,264</b><span>facts read from the tables in the 500 PDF filings</span></div>
            <div><b>1,303,114</b><span>facts from the SEC's XBRL data for the same 50 companies</span></div>
            <div><b>5,389</b><span>final values served as [D1] (company, year, metric), 98.9% backed by SEC XBRL</span></div>
            <div><b>20/20</b><span>calculation questions (ratios, turnover, CAGR) written before the calculation code; 2/20 before it</span></div></div>
          <p>Each answer is written only from the passages retrieved for it, and every figure comes from a database checked against the SEC. If the filings do not say something, the answer says so instead of guessing.</p>
          <p class="note">Not investment advice. Answers can be wrong: open the cited page before relying on one.</p>
          <p><a href="https://github.com/Hifza-AI/TechCorp-Financial-Enterprise-RAG" target="_blank" rel="noopener">Evaluation details and source code on GitHub</a></p>`,
        wire() {},
      };
    },
  };
  function openPanel(id) {
    if (id === "ask") { closeDrawer(); input.focus(); return; }
    const p = PANELS[id]();
    dTitle.textContent = p.title; dBody.innerHTML = p.html; drawer.hidden = false; setRail(id); p.wire();
  }
  document.querySelectorAll(".ri").forEach((b) => b.addEventListener("click", () => (b.classList.contains("on") && b.dataset.panel !== "ask" ? closeDrawer() : openPanel(b.dataset.panel))));

  // ---------------------------------------------------------------- wiring
  form.addEventListener("submit", (e) => { e.preventDefault(); const v = input.value; input.value = ""; ask(v); });
  document.querySelectorAll("#tries button").forEach((b) => b.addEventListener("click", () => ask(b.dataset.q)));
  fetch("/coverage").then((r) => (r.ok ? r.json() : null)).then((d) => { if (d && d.companies) coverage = d.companies; }).catch(() => {});
})();
