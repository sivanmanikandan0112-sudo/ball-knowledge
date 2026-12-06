/* Ball Knowledge - single-page app, no dependencies. */
(function () {
  "use strict";

  const TEAMS = {
    ARI: "Arizona Cardinals", ATL: "Atlanta Falcons", BAL: "Baltimore Ravens", BUF: "Buffalo Bills",
    CAR: "Carolina Panthers", CHI: "Chicago Bears", CIN: "Cincinnati Bengals", CLE: "Cleveland Browns",
    DAL: "Dallas Cowboys", DEN: "Denver Broncos", DET: "Detroit Lions", GB: "Green Bay Packers",
    HOU: "Houston Texans", IND: "Indianapolis Colts", JAX: "Jacksonville Jaguars", KC: "Kansas City Chiefs",
    LA: "Los Angeles Rams", LAC: "Los Angeles Chargers", LV: "Las Vegas Raiders", MIA: "Miami Dolphins",
    MIN: "Minnesota Vikings", NE: "New England Patriots", NO: "New Orleans Saints", NYG: "New York Giants",
    NYJ: "New York Jets", PHI: "Philadelphia Eagles", PIT: "Pittsburgh Steelers", SEA: "Seattle Seahawks",
    SF: "San Francisco 49ers", TB: "Tampa Bay Buccaneers", TEN: "Tennessee Titans", WAS: "Washington Commanders",
  };
  const ENTITY_WORD = { qb: "QBs", rec: "pass-catchers", rb: "runners", team: "teams" };
  const DIRECTION = {
    good: "Higher is usually better",
    bad: "Lower is usually better",
    neutral: "Neither end is 'good'. It describes a style",
  };

  const main = document.getElementById("main");
  const tooltip = document.querySelector(".tooltip");
  const cache = new Map();

  // ---------------------------------------------------------------- utils
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  async function getJSON(path) {
    if (!cache.has(path)) {
      cache.set(path, fetch(path, { cache: "no-cache" }).then((r) => {
        if (!r.ok) throw new Error(`${path}: ${r.status}`);
        return r.json();
      }).catch((e) => { cache.delete(path); throw e; }));
    }
    return cache.get(path);
  }

  const store = {
    read() {
      try { return JSON.parse(localStorage.getItem("bk:v1")) || { answers: {} }; } catch (e) { return { answers: {} }; }
    },
    write(obj) {
      try { localStorage.setItem("bk:v1", JSON.stringify(obj)); } catch (e) { /* private mode: fine */ }
    },
  };

  function isSigned(stat) {
    return ["dec2", "pp1"].includes(stat.fmt) || (stat.rows || []).some((r) => r.value < 0);
  }

  function fmt(stat, v, opts) {
    if (v == null || Number.isNaN(v)) return "–";
    const signed = opts && opts.signed;
    const sign = signed && v > 0 ? "+" : "";
    const minus = (s) => s.replace("-", "−");
    switch (stat.fmt) {
      case "sec2": return `${v.toFixed(2)} s`;
      case "yd1": return minus(`${sign}${v.toFixed(1)} yd`);
      case "yd2": return minus(`${sign}${v.toFixed(2)} yd`);
      case "pct1": return `${v.toFixed(1)}%`;
      case "pp1": return minus(`${v > 0 ? "+" : ""}${v.toFixed(1)}%`);
      case "dec2": return minus(`${sign}${v.toFixed(2)}${stat.unit ? " " + stat.unit : ""}`);
      case "int": return String(Math.round(v));
      default: return String(v);
    }
  }
  const fv = (stat, v) => fmt(stat, v, { signed: isSigned(stat) });

  function ordinal(n) {
    const s = ["th", "st", "nd", "rd"], v = n % 100;
    return n + (s[(v - 20) % 10] || s[v] || s[0]);
  }
  function teamName(abbr) { return TEAMS[abbr] || abbr || ""; }
  function who(row, stat) {
    if (stat.entity === "team") return { name: teamName(row.team), sub: row.team };
    return { name: row.name, sub: [row.pos, row.team].filter(Boolean).join(" · ") };
  }
  function prettyDate(iso, long) {
    const d = new Date(iso + "T12:00:00");
    return d.toLocaleDateString("en-US", long
      ? { weekday: "long", month: "long", day: "numeric", year: "numeric" }
      : { weekday: "short", month: "short", day: "numeric" });
  }
  function sampleText(stat, row) {
    if (row.count != null) {
      if (stat.id === "drop_rate") return `${row.count} drops on ${row.sample} ${stat.sample_label}`;
      if (stat.id === "contested_catch_rate") return `${row.count} of ${row.sample} contested`;
      if (stat.id === "int_worthy_rate") return `${row.count} of ${row.sample} ${stat.sample_label}`;
      if (stat.id === "fourth_go_rate") return `${row.count} of ${row.sample} went for it`;
    }
    return `${row.sample} ${stat.sample_label}`;
  }
  function setTitle(t) { document.title = t ? `${t} · Ball Knowledge` : "Ball Knowledge"; }
  function focusMain() {
    const h = main.querySelector("h1");
    if (h) { h.setAttribute("tabindex", "-1"); h.focus({ preventScroll: true }); }
    window.scrollTo(0, 0);
  }

  // ---------------------------------------------------------------- tooltip
  function showTip(evt, html) {
    tooltip.innerHTML = html;
    tooltip.hidden = false;
    const pad = 12, r = tooltip.getBoundingClientRect();
    let x = evt.clientX + pad, y = evt.clientY - r.height - pad;
    if (x + r.width > window.innerWidth - 8) x = evt.clientX - r.width - pad;
    if (y < 8) y = evt.clientY + pad;
    tooltip.style.left = x + "px";
    tooltip.style.top = y + "px";
  }
  function hideTip() { tooltip.hidden = true; }

  // ---------------------------------------------------------------- chart: dot strip
  function niceTicks(min, max, count) {
    const span = max - min || 1;
    const step0 = span / count;
    const mag = Math.pow(10, Math.floor(Math.log10(step0)));
    const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= step0) || mag * 10;
    const ticks = [];
    for (let t = Math.ceil(min / step) * step; t <= max + 1e-9; t += step) ticks.push(+t.toFixed(10));
    return ticks;
  }

  function dotStrip(el, stat, highlight) {
    const rows = stat.rows;
    const W = Math.max(300, Math.round(el.clientWidth || 600));
    const r = W < 480 ? 4.5 : 5.5, gap = 1.5, padL = 12, padR = 12;
    const vals = rows.map((d) => d.value);
    let lo = Math.min(...vals), hi = Math.max(...vals);
    const ticks = niceTicks(lo, hi, W < 480 ? 4 : 6);
    lo = Math.min(lo, ticks[0]); hi = Math.max(hi, ticks[ticks.length - 1]);
    const x = (v) => padL + ((v - lo) / (hi - lo || 1)) * (W - padL - padR);

    // simple beeswarm: alternate above/below the centre line until no overlap
    const placed = [];
    const order = rows.map((d, i) => ({ d, i, cx: x(d.value) })).sort((a, b) => a.cx - b.cx);
    for (const p of order) {
      for (let k = 0; ; k++) {
        const level = k === 0 ? 0 : (k % 2 ? 1 : -1) * Math.ceil(k / 2);
        const cy = level * (2 * r + gap);
        if (!placed.some((q) => Math.abs(q.cx - p.cx) < 2 * r + gap && Math.abs(q.cy - cy) < 2 * r + gap)) {
          p.cy = cy; placed.push(p); break;
        }
      }
    }
    const top = Math.min(0, ...placed.map((p) => p.cy)) - r;
    const bottom = Math.max(0, ...placed.map((p) => p.cy)) + r;
    const labelSpace = 40, axisSpace = 30;
    const cyOff = labelSpace - top;
    const H = Math.round(cyOff + bottom + 12 + axisSpace);
    const axisY = cyOff + bottom + 12;
    const avgX = x(stat.avg);

    const hlIds = new Set(highlight.ids || []);
    let svg = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(
      `Dot chart of ${rows.length} qualifying ${ENTITY_WORD[stat.group]}. Values range from ${fv(stat, Math.min(...vals))} to ${fv(stat, Math.max(...vals))}; the average is ${fv(stat, stat.avg)}. Every value is listed in the table below.`
    )}">`;
    for (const t of ticks) {
      svg += `<line class="grid-line" x1="${x(t)}" x2="${x(t)}" y1="${labelSpace - 8}" y2="${axisY}"/>`;
      svg += `<text class="tick" x="${x(t)}" y="${axisY + 18}" text-anchor="middle">${esc(fv(stat, t))}</text>`;
    }
    svg += `<line class="axis-line" x1="${padL}" x2="${W - padR}" y1="${axisY}" y2="${axisY}"/>`;
    svg += `<line class="avg-line" x1="${avgX}" x2="${avgX}" y1="${labelSpace - 8}" y2="${axisY}"/>`;
    const avgAnchor = avgX > W - 90 ? "end" : avgX < 90 ? "start" : "middle";
    svg += `<text class="tick" x="${avgX}" y="${labelSpace - 14}" text-anchor="${avgAnchor}">avg ${esc(fv(stat, stat.avg))}</text>`;

    const ctx = placed.filter((p) => !hlIds.has(p.d.id));
    const hl = placed.filter((p) => hlIds.has(p.d.id));
    for (const p of ctx.concat(hl)) {
      const isPick = highlight.pick && p.d.id === highlight.pick;
      const cls = isPick ? "dot pick" : hlIds.has(p.d.id) ? "dot opt" : "dot ctx";
      const rr = hlIds.has(p.d.id) ? r + 1.5 : r;
      svg += `<circle class="${cls}" cx="${p.cx.toFixed(1)}" cy="${(p.cy + cyOff).toFixed(1)}" r="${rr}" data-i="${p.i}"/>`;
    }
    // Direct label: only the answer (or the leader when there's no question)
    const labelId = highlight.label;
    const lp = placed.find((p) => p.d.id === labelId);
    if (lp) {
      const w = who(lp.d, stat).name;
      const ly = 14;
      const anchor = lp.cx > W - 110 ? "end" : lp.cx < 110 ? "start" : "middle";
      svg += `<line class="leader" x1="${lp.cx}" x2="${lp.cx}" y1="${ly + 6}" y2="${lp.cy + cyOff - r - 2}"/>`;
      svg += `<text class="lbl" x="${lp.cx}" y="${ly}" text-anchor="${anchor}">${esc(w)} · ${esc(fv(stat, lp.d.value))}</text>`;
    }
    svg += `</svg>`;
    el.innerHTML = svg;

    const svgEl = el.querySelector("svg");
    const scale = () => svgEl.getBoundingClientRect().width / W;
    svgEl.addEventListener("pointermove", (e) => {
      const b = svgEl.getBoundingClientRect(), s = scale();
      const mx = (e.clientX - b.left) / s, my = (e.clientY - b.top) / s;
      let best = null, bd = 14 * 14;
      for (const p of placed) {
        const dx = p.cx - mx, dy = p.cy + cyOff - my, dd = dx * dx + dy * dy;
        if (dd < bd) { bd = dd; best = p; }
      }
      if (!best) return hideTip();
      const w = who(best.d, stat);
      showTip(e, `<strong>${esc(w.name)}</strong><br>${esc(w.sub)}<br>${esc(fv(stat, best.d.value))} · rank ${best.d.rank} of ${rows.length}`);
    });
    svgEl.addEventListener("pointerleave", hideTip);
  }

  function chartBlock(stat, highlight) {
    const keyItems = [`<span class="k"><i style="background:var(--data-muted)"></i>Every qualifier</span>`];
    if (highlight.ids && highlight.ids.length) keyItems.push(`<span class="k"><i style="background:var(--data)"></i>${esc(highlight.idsLabel || "Highlighted")}</span>`);
    if (highlight.pick) keyItems.push(`<span class="k"><i style="background:var(--data);box-shadow:0 0 0 2px var(--ink)"></i>Your pick</span>`);
    keyItems.push(`<span class="k"><i style="width:2px;height:12px;border-radius:0;background:var(--ink-2)"></i>Average</span>`);
    return `<div class="card">
      <h2 class="section-title">Where everyone stands</h2>
      <p class="muted small" style="margin-bottom:10px">Each dot is one of ${stat.rows.length} qualifying ${ENTITY_WORD[stat.group]}. Hover a dot for details.</p>
      <div class="chart-wrap" data-chart></div>
      <div class="chart-key">${keyItems.join("")}</div>
    </div>`;
  }

  function mountChart(stat, highlight) {
    const el = main.querySelector("[data-chart]");
    if (!el) return;
    const draw = () => dotStrip(el, stat, highlight);
    draw();
    let t;
    const ro = new ResizeObserver(() => { clearTimeout(t); t = setTimeout(draw, 120); });
    ro.observe(el);
    cleanup.push(() => ro.disconnect());
  }

  // ---------------------------------------------------------------- shared blocks
  function explainer(stat, sources) {
    const src = sources[stat.source];
    return `<div class="card">
      <p class="eyebrow"><span class="chip">${esc(GROUPS[stat.group] || stat.group)}</span><span>Season ${stat.season}, through week ${stat.through_week}</span></p>
      <h2 class="stat-name">${esc(stat.name)}</h2>
      <p class="lede">${esc(stat.what)}</p>
      <p class="direction">${esc(DIRECTION[stat.higher])}</p>
      <div class="explain" style="margin-top:16px">
        <section><h3>How it's measured</h3><p>${esc(stat.how)}</p></section>
        <section><h3>Why it matters</h3><p>${esc(stat.why)}</p></section>
        <section class="warn"><h3>Where it can fool you</h3><p>${esc(stat.caveat)}</p></section>
        <section><h3>Source</h3><p>${src ? `<a href="${esc(src.url)}">${esc(src.credit)}</a> (${esc(src.license)}).` : ""} Minimum sample: qualifiers only, counted in ${esc(stat.sample_label)}.</p></section>
      </div>
    </div>`;
  }

  function tiles(stat, extra) {
    const rows = stat.rows, top = rows[0], bot = rows[rows.length - 1];
    const t = (k, v, w) => `<div class="tile"><div class="k">${k}</div><div class="v">${esc(v)}</div>${w ? `<div class="who">${esc(w)}</div>` : ""}</div>`;
    return `<div class="tiles">
      ${t("Highest", fv(stat, top.value), who(top, stat).name)}
      ${t("Average", fv(stat, stat.avg), `${rows.length} qualifiers`)}
      ${t("Lowest", fv(stat, bot.value), who(bot, stat).name)}
      ${extra || ""}
    </div>`;
  }

  function leaderboard(stat, mark) {
    const positions = [...new Set(stat.rows.map((r) => r.pos).filter(Boolean))].sort();
    const teams = [...new Set(stat.rows.map((r) => r.team).filter(Boolean))].sort();
    const isTeam = stat.entity === "team";
    return `<div class="card">
      <h2 class="section-title" id="board-h">Full leaderboard</h2>
      <p class="muted small" style="margin-bottom:12px">Ranked highest to lowest. The bar shows the percentile: how many qualifiers this value is higher than.</p>
      <div class="filters">
        <label class="field">Search
          <input type="search" data-f="q" placeholder="${isTeam ? "Team" : "Player or team"}" autocomplete="off">
        </label>
        ${!isTeam && positions.length > 1 ? `<label class="field">Position
          <select data-f="pos"><option value="">All</option>${positions.map((p) => `<option>${esc(p)}</option>`).join("")}</select></label>` : ""}
        ${!isTeam ? `<label class="field">Team
          <select data-f="team"><option value="">All</option>${teams.map((p) => `<option value="${esc(p)}">${esc(teamName(p))}</option>`).join("")}</select></label>` : ""}
      </div>
      <p class="visually-hidden" aria-live="polite" data-count></p>
      <div class="table-scroll">
        <table class="board">
          <caption class="visually-hidden">${esc(stat.name)}: every qualifying ${isTeam ? "team" : "player"}, ranked</caption>
          <thead><tr>
            <th scope="col" class="rank">#</th>
            <th scope="col">${isTeam ? "Team" : "Player"}</th>
            <th scope="col" class="num">${esc(stat.name)}</th>
            <th scope="col">Percentile</th>
            <th scope="col" class="num col-sample">Sample</th>
          </tr></thead>
          <tbody data-body></tbody>
        </table>
      </div>
      <div class="row-actions" style="margin-top:12px"><button type="button" class="btn secondary" data-more hidden></button></div>
    </div>`;
  }

  function mountLeaderboard(stat, mark) {
    const body = main.querySelector("[data-body]");
    if (!body) return;
    const q = main.querySelector('[data-f="q"]'), pos = main.querySelector('[data-f="pos"]'), team = main.querySelector('[data-f="team"]');
    const more = main.querySelector("[data-more]"), count = main.querySelector("[data-count]");
    let showAll = false;
    const LIMIT = 25;
    function render() {
      const term = (q.value || "").trim().toLowerCase();
      let rows = stat.rows.filter((r) => {
        if (pos && pos.value && r.pos !== pos.value) return false;
        if (team && team.value && r.team !== team.value) return false;
        if (!term) return true;
        return (r.name + " " + r.team + " " + teamName(r.team)).toLowerCase().includes(term);
      });
      const filtered = term || (pos && pos.value) || (team && team.value);
      const total = rows.length;
      if (!showAll && !filtered && total > LIMIT) rows = rows.slice(0, LIMIT);
      body.innerHTML = rows.map((r) => {
        const w = who(r, stat);
        const tag = mark && mark[r.id] ? `<span class="tag-sm">${esc(mark[r.id])}</span>` : "";
        return `<tr class="${mark && mark[r.id] ? "hl" : ""}">
          <td class="rank">${r.rank}</td>
          <td class="who-cell"><strong>${esc(w.name)}${tag}</strong><span>${esc(w.sub)}</span></td>
          <td class="num"><strong>${esc(fv(stat, r.value))}</strong></td>
          <td><div class="pbar"><div class="track" aria-hidden="true"><div class="fill" style="width:${Math.max(2, r.pct)}%"></div></div><span class="pt"><span class="visually-hidden">Higher than </span>${r.pct}<span class="visually-hidden"> percent of qualifiers</span><span aria-hidden="true">%</span></span></div></td>
          <td class="num col-sample muted small">${esc(sampleText(stat, r))}</td>
        </tr>`;
      }).join("") || `<tr><td colspan="5" class="muted">No matches.</td></tr>`;
      count.textContent = filtered ? `${total} ${total === 1 ? "match" : "matches"}` : "";
      if (!filtered && total > LIMIT) {
        more.hidden = false;
        more.textContent = showAll ? `Show top ${LIMIT} only` : `Show all ${total}`;
      } else more.hidden = true;
    }
    [q, pos, team].forEach((el) => el && el.addEventListener("input", render));
    more.addEventListener("click", () => { showAll = !showAll; render(); });
    render();
  }

  // ---------------------------------------------------------------- views
  let GROUPS = {};
  let cleanup = [];

  async function viewDay(date) {
    const idx = await getJSON("data/days/index.json");
    const target = date || idx.latest;
    const meta = await getJSON("data/meta.json");
    let day;
    try { day = await getJSON(`data/days/${target}.json`); }
    catch (e) { return notFound("There's no stat for that day."); }
    const stat = day.snapshot;
    const dayNo = idx.days.slice().reverse().findIndex((d) => d.date === day.date) + 1;
    const isToday = day.date === idx.latest;
    setTitle(isToday ? "Today's stat" : prettyDate(day.date));

    const s = store.read();
    const saved = s.answers[day.date];

    main.innerHTML = `<div class="stack">
      <div class="card">
        <p class="eyebrow"><span class="chip">Day ${dayNo}</span><span>${esc(prettyDate(day.date, true))}</span><span>${esc(GROUPS[stat.group])}</span></p>
        <h1 class="question">${esc(day.question)}</h1>
        <fieldset class="options" data-options>
          <legend class="visually-hidden">Pick one answer</legend>
        </fieldset>
        <div data-result aria-live="polite"></div>
        <div class="row-actions" data-skip-wrap style="margin-top:8px"><button type="button" class="linkbtn" data-skip>Skip the guess and show me</button></div>
      </div>
      <div data-reveal></div>
    </div>`;

    const optsEl = main.querySelector("[data-options]");
    const rowById = Object.fromEntries(stat.rows.map((r) => [r.id, r]));

    function drawOptions(state) {
      optsEl.querySelectorAll("button").forEach((b) => b.remove());
      for (const o of day.options) {
        const r = rowById[o.id];
        const w = who(r || o, stat);
        const b = document.createElement("button");
        b.type = "button";
        b.className = "option";
        b.dataset.id = o.id;
        let tag = "";
        if (state) {
          b.disabled = true;
          if (o.id === day.answer_id) { b.classList.add("is-answer"); tag = "Answer"; }
          else if (o.id === state.pick) { b.classList.add("is-wrong"); tag = "Your pick"; }
          if (o.id === day.answer_id && o.id === state.pick) tag = "Your pick · correct";
        }
        b.innerHTML = `${tag ? `<span class="tag">${esc(tag)}</span>` : ""}<span class="opt-name">${esc(w.name)}</span><span class="opt-team">${esc(stat.entity === "team" ? "" : teamName(o.team))}</span>${state && r ? `<span class="opt-value">${esc(fv(stat, r.value))} <span class="muted">· rank ${r.rank} of ${stat.rows.length}</span></span>` : ""}`;
        if (!state) b.addEventListener("click", () => answer(o.id));
        optsEl.appendChild(b);
      }
    }

    function streak(answers) {
      let n = 0;
      const dates = idx.days.map((d) => d.date).sort().reverse();
      for (const d of dates) { if (answers[d]) n++; else if (d !== idx.latest) break; }
      return n;
    }

    function reveal(state, announce) {
      drawOptions(state);
      main.querySelector("[data-skip-wrap]").hidden = true;
      const ans = rowById[day.answer_id];
      const resEl = main.querySelector("[data-result]");
      const all = store.read().answers;
      const played = Object.values(all).filter((a) => a.pick);
      const right = played.filter((a) => a.correct).length;
      if (state.pick) {
        const good = state.correct;
        resEl.innerHTML = `<div class="result ${good ? "good" : "bad"}" tabindex="-1">
          <strong>${good ? "Correct. That's ball knowledge." : "Not quite."}</strong>
          <span>${esc(who(ans, stat).name)} ${day.direction === "high" ? "leads" : "is lowest in"} the league at ${esc(fv(stat, ans.value))}. Streak: ${streak(all)} day${streak(all) === 1 ? "" : "s"} · ${right} of ${played.length} correct overall.</span>
        </div>`;
      } else {
        resEl.innerHTML = `<div class="result neutral" tabindex="-1"><strong>The answer: ${esc(who(ans, stat).name)}</strong><span>${esc(fv(stat, ans.value))}, ${day.direction === "high" ? "highest" : "lowest"} of ${stat.rows.length} qualifiers.</span></div>`;
      }
      if (announce) resEl.firstElementChild.focus();

      const mark = {};
      day.options.forEach((o) => { mark[o.id] = "Option"; });
      mark[day.answer_id] = "Answer";
      if (state.pick && state.pick !== day.answer_id) mark[state.pick] = "Your pick";
      const pickRow = state.pick && rowById[state.pick];
      const extraTile = pickRow ? `<div class="tile"><div class="k">Your pick</div><div class="v">${esc(fv(stat, pickRow.value))}</div><div class="who">${esc(who(pickRow, stat).name)}, ${ordinal(pickRow.rank)} of ${stat.rows.length}</div></div>` : "";
      const ids = day.options.map((o) => o.id).join(",");
      const compareLink = stat.entity === "team" || day.options.length < 2 ? "" :
        `<a class="btn" href="#/compare?g=${stat.group}&ids=${encodeURIComponent(day.options.slice(0, 3).map((o) => o.id).join(","))}">Compare these players across every ${esc(GROUPS[stat.group].toLowerCase().replace(/s$/, ""))} stat</a>`;

      const rev = main.querySelector("[data-reveal]");
      rev.className = "stack reveal-in";
      rev.innerHTML = `
        ${explainer(stat, meta.sources)}
        <div class="card"><h2 class="section-title">The numbers</h2>${tiles(stat, extraTile)}</div>
        ${chartBlock(stat, { ids: ids.split(","), idsLabel: "Today's options", pick: state.pick })}
        ${leaderboard(stat)}
        <div class="row-actions">
          ${compareLink}
          <a class="btn secondary" href="#/stat/${esc(stat.id)}">See this stat with the latest data</a>
          <button type="button" class="btn secondary" data-share>Copy my result</button>
        </div>
        <p class="muted small">This card is a snapshot from ${esc(prettyDate(day.date))} (data through week ${stat.through_week}). Numbers on the stat page update daily.</p>`;
      mountChart(stat, { ids: ids.split(","), pick: state.pick, label: day.answer_id });
      mountLeaderboard(stat, mark);
      main.querySelector("[data-share]").addEventListener("click", async (e) => {
        const text = `Ball Knowledge · Day ${dayNo}: ${stat.name} ${state.pick ? (state.correct ? "✅" : "❌") : "(skipped)"} · ${location.href.split("#")[0]}`;
        try { await navigator.clipboard.writeText(text); e.target.textContent = "Copied"; }
        catch (err) { e.target.textContent = "Couldn't copy"; }
      });
    }

    function answer(id) {
      const st = store.read();
      st.answers[day.date] = { pick: id, correct: id === day.answer_id };
      store.write(st);
      reveal(st.answers[day.date], true);
    }

    main.querySelector("[data-skip]").addEventListener("click", () => {
      const st = store.read();
      st.answers[day.date] = { pick: null, correct: false, skipped: true };
      store.write(st);
      reveal(st.answers[day.date], true);
    });

    if (saved) reveal(saved, false); else drawOptions(null);
    focusMain();
  }

  async function viewStat(id) {
    const meta = await getJSON("data/meta.json");
    let stat;
    try { stat = await getJSON(`data/stats/${id}.json`); } catch (e) { return notFound("That stat doesn't exist."); }
    setTitle(stat.name);
    const top3 = stat.rows.slice(0, 3).map((r) => r.id);
    main.innerHTML = `<div class="stack">
      <h1 class="visually-hidden">${esc(stat.name)}</h1>
      ${explainer(stat, meta.sources)}
      <div class="card"><h2 class="section-title">The numbers</h2>${tiles(stat)}</div>
      ${chartBlock(stat, { ids: top3, idsLabel: "Top 3" })}
      ${leaderboard(stat)}
      ${stat.entity === "player" ? `<div class="row-actions"><a class="btn" href="#/compare?g=${stat.group}&ids=${encodeURIComponent(top3.join(","))}">Compare the top 3</a></div>` : ""}
    </div>`;
    mountChart(stat, { ids: top3, label: stat.rows[0] && stat.rows[0].id });
    mountLeaderboard(stat);
    focusMain();
  }

  async function viewStats() {
    const idx = await getJSON("data/stats/index.json");
    setTitle("All stats");
    const groups = Object.keys(idx.groups);
    main.innerHTML = `<div class="card">
      <h1 class="stat-name">Every stat, explained</h1>
      <p class="lede muted">${idx.stats.length} lesser-known stats. Each page says what it is, why it matters, where it misleads, and ranks everyone.</p>
      ${groups.map((g) => `<h2 class="group-h">${esc(idx.groups[g])}</h2>
        <ul class="list">${idx.stats.filter((s) => s.group === g).map((s) => `<li><a href="#/stat/${esc(s.id)}"><span class="t">${esc(s.name)}</span><span class="d">${esc(s.what)}</span></a></li>`).join("")}</ul>`).join("")}
    </div>`;
    focusMain();
  }

  async function viewArchive() {
    const idx = await getJSON("data/days/index.json");
    setTitle("Archive");
    const ans = store.read().answers;
    main.innerHTML = `<div class="card">
      <h1 class="stat-name">Past stats</h1>
      <p class="lede muted">Every daily card so far. Missed a day? You can still play it.</p>
      <ul class="list" style="margin-top:12px">${idx.days.map((d) => {
        const a = ans[d.date];
        const res = !a ? "" : a.pick ? `<span class="res ${a.correct ? "good" : "bad"}">${a.correct ? "Got it" : "Missed"}</span>` : `<span class="res">Skipped</span>`;
        return `<li><a href="#/day/${esc(d.date)}">${res}<span class="t">${esc(d.title)}</span><span class="d">${esc(prettyDate(d.date, true))} · ${esc(GROUPS[d.group] || "")}</span></a></li>`;
      }).join("")}</ul>
    </div>`;
    focusMain();
  }

  async function viewCompare(params) {
    const idx = await getJSON("data/stats/index.json");
    setTitle("Compare");
    const groupKeys = Object.keys(idx.groups);
    let group = groupKeys.includes(params.get("g")) ? params.get("g") : "qb";
    let ids = (params.get("ids") || "").split(",").filter(Boolean);

    main.innerHTML = `<div class="stack">
      <div class="card">
        <h1 class="stat-name">Compare side by side</h1>
        <p class="lede muted">Pick up to three. Each bar is a percentile among qualifiers: a bar past the middle line means more than half of them are lower.</p>
        <fieldset class="seg" style="margin-top:16px"><legend>Compare</legend>
          ${groupKeys.map((g) => `<label><input type="radio" name="grp" value="${g}" ${g === group ? "checked" : ""}><span>${esc(idx.groups[g])}</span></label>`).join("")}
        </fieldset>
        <div class="pickers" data-pickers></div>
      </div>
      <div class="card" data-cmp aria-live="polite"></div>
    </div>`;

    const pickersEl = main.querySelector("[data-pickers]");
    const out = main.querySelector("[data-cmp]");

    async function load() {
      const defs = idx.stats.filter((s) => s.group === group);
      const stats = await Promise.all(defs.map((d) => getJSON(`data/stats/${d.id}.json`)));
      const people = new Map();
      for (const st of stats) for (const r of st.rows) {
        const prev = people.get(r.id);
        if (!prev || r.sample > prev.sample) people.set(r.id, { id: r.id, name: r.name, team: r.team, pos: r.pos, sample: r.sample, n: (prev ? prev.n : 0) + 1 });
        else prev.n++;
      }
      const list = [...people.values()].filter((p) => p.n >= Math.min(2, defs.length));
      const isTeam = group === "team";
      list.sort((a, b) => (isTeam ? teamName(a.team).localeCompare(teamName(b.team)) : a.name.localeCompare(b.name)));
      ids = ids.filter((id) => people.has(id)).slice(0, 3);
      if (!ids.length) {
        ids = [...list].sort((a, b) => b.sample - a.sample).slice(0, 2).map((p) => p.id);
      }
      const label = (p) => isTeam ? teamName(p.team) : `${p.name} (${p.team || "–"}${p.pos ? ", " + p.pos : ""})`;
      pickersEl.innerHTML = [0, 1, 2].map((i) => `<label class="field"><span><span class="sw sw-${i + 1}" aria-hidden="true"></span> ${isTeam ? "Team" : "Player"} ${i + 1}</span>
        <select data-slot="${i}"><option value="">${i < 2 ? "Choose…" : "None"}</option>${list.map((p) => `<option value="${esc(p.id)}" ${ids[i] === p.id ? "selected" : ""}>${esc(label(p))}</option>`).join("")}</select></label>`).join("");
      pickersEl.querySelectorAll("select").forEach((sel) => sel.addEventListener("change", () => {
        ids = [...pickersEl.querySelectorAll("select")].map((s) => s.value);
        draw();
        const clean = ids.filter(Boolean);
        history.replaceState(null, "", `#/compare?g=${group}&ids=${encodeURIComponent(clean.join(","))}`);
      }));

      function draw() {
        const chosen = ids.map((id, i) => ({ id, slot: i + 1, p: people.get(id) })).filter((c) => c.id && c.p);
        if (!chosen.length) { out.innerHTML = `<p class="muted">Choose at least one ${isTeam ? "team" : "player"} above.</p>`; return; }
        const nm = (c) => isTeam ? teamName(c.p.team) : c.p.name;
        out.innerHTML = `<div class="legend" aria-hidden="true">${chosen.map((c) => `<span><i class="sw sw-${c.slot}"></i>${esc(nm(c))}</span>`).join("")}</div>
          ${stats.map((st) => {
            const byId = Object.fromEntries(st.rows.map((r) => [r.id, r]));
            return `<section class="cmp-stat" aria-labelledby="h-${st.id}">
              <div class="cmp-head"><h2 id="h-${st.id}"><a href="#/stat/${esc(st.id)}">${esc(st.name)}</a></h2><span class="hint">${esc(DIRECTION[st.higher])}</span></div>
              ${chosen.map((c) => {
                const r = byId[c.id];
                if (!r) return `<div class="cmp-row na"><span class="nm"><i class="sw sw-${c.slot}" aria-hidden="true"></i><b>${esc(nm(c))}</b></span><span class="cmp-track" aria-hidden="true"><span class="mid"></span></span><span class="val">Not enough ${esc(st.sample_label)}</span></div>`;
                return `<div class="cmp-row"><span class="nm"><i class="sw sw-${c.slot}" aria-hidden="true"></i><b>${esc(nm(c))}</b></span>
                  <span class="cmp-track" aria-hidden="true"><span class="fill f${c.slot}" style="width:${Math.max(2, r.pct)}%"></span><span class="mid"></span></span>
                  <span class="val"><strong>${esc(fv(st, r.value))}</strong> <small>· ${r.pct === 0 ? "lowest" : r.pct === 100 ? "highest" : ordinal(r.pct) + " pct"}<span class="visually-hidden">ile, rank ${r.rank} of ${st.rows.length}</span></small></span></div>`;
              }).join("")}
            </section>`;
          }).join("")}`;
      }
      draw();
    }

    main.querySelectorAll('input[name="grp"]').forEach((r) => r.addEventListener("change", () => {
      group = r.value; ids = [];
      history.replaceState(null, "", `#/compare?g=${group}`);
      load();
    }));
    await load();
    focusMain();
  }

  async function viewAbout() {
    const meta = await getJSON("data/meta.json");
    setTitle("About");
    const src = meta.sources;
    main.innerHTML = `<div class="card prose">
      <h1 class="stat-name">About Ball Knowledge</h1>
      <p class="lede">One lesser-known NFL stat every day. Guess first, then learn what the stat means, why it matters, where it can fool you, and how every qualifying player or team ranks.</p>
      <h2>How the daily stat is picked</h2>
      <p>Each morning a script downloads the latest public NFL data, recomputes ${"every stat"}, and picks a stat for the day. It rotates between quarterbacks, receivers, running backs and team tendencies, and won't repeat a stat for about three weeks. Everyone sees the same card on the same day.</p>
      <p>Each card is saved as a snapshot, so the archive shows the numbers as they were that day. The stat pages always show the latest numbers.</p>
      <h2>Qualifiers</h2>
      <p>Small samples produce silly leaders, so only players with enough plays are ranked. Next Gen Stats uses its own season qualifiers; for the other stats the minimum grows each week (for example, 15 dropbacks per week played for quarterbacks).</p>
      <h2>Data sources and licences</h2>
      <ul>${Object.values(src).map((s) => `<li><a href="${esc(s.url)}">${esc(s.name)}</a>, credited as ${esc(s.credit)}. Licence: ${esc(s.license)}.</li>`).join("")}</ul>
      <p>Because FTN charting data is CC-BY-SA 4.0, the stats derived from it on this site are shared under the same licence. Ball Knowledge is not affiliated with or endorsed by the NFL, its teams, nflverse or FTN.</p>
      <h2>Privacy</h2>
      <p>No accounts, cookies, analytics or ads. Your answers and streak are saved only in this browser (local storage) and never leave your device.</p>
      <p class="muted small">Data last refreshed ${esc(new Date(meta.built_at).toLocaleString("en-US", { dateStyle: "medium", timeStyle: "short" }))}, season ${meta.season} through week ${meta.through_week}.</p>
    </div>`;
    focusMain();
  }

  function notFound(msg) {
    setTitle("Not found");
    main.innerHTML = `<div class="card"><h1 class="stat-name">Not found</h1><p class="lede">${esc(msg)}</p><p style="margin-top:12px"><a href="#/">Go to today's stat</a></p></div>`;
    focusMain();
  }

  // ---------------------------------------------------------------- router
  async function route() {
    cleanup.forEach((f) => f()); cleanup = [];
    hideTip();
    const hash = location.hash.replace(/^#/, "") || "/";
    const [path, qs] = hash.split("?");
    const parts = path.split("/").filter(Boolean);
    const params = new URLSearchParams(qs || "");
    const section = parts[0] || "today";
    document.querySelectorAll("[data-nav]").forEach((a) => {
      const on = a.dataset.nav === (section === "day" ? "archive" : section === "stat" ? "stats" : section);
      if (on) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
    });
    try {
      if (!Object.keys(GROUPS).length) GROUPS = (await getJSON("data/stats/index.json")).groups;
      if (section === "today") await viewDay(null);
      else if (section === "day" && /^\d{4}-\d{2}-\d{2}$/.test(parts[1] || "")) await viewDay(parts[1]);
      else if (section === "stat" && /^[a-z0-9_]+$/.test(parts[1] || "")) await viewStat(parts[1]);
      else if (section === "stats") await viewStats();
      else if (section === "archive") await viewArchive();
      else if (section === "compare") await viewCompare(params);
      else if (section === "about") await viewAbout();
      else notFound("That page doesn't exist.");
    } catch (e) {
      console.error(e);
      main.innerHTML = `<p class="error" role="alert">Couldn't load the data. Check your connection and refresh.</p>`;
    }
  }

  document.querySelector(".theme-toggle").addEventListener("click", () => {
    const root = document.documentElement;
    const dark = root.dataset.theme ? root.dataset.theme === "dark" : matchMedia("(prefers-color-scheme: dark)").matches;
    root.dataset.theme = dark ? "light" : "dark";
    try { localStorage.setItem("bk:theme", root.dataset.theme); } catch (e) { /* ignore */ }
  });

  getJSON("data/meta.json").then((m) => {
    document.getElementById("built").textContent = `Data through week ${m.through_week} of the ${m.season} season.`;
  }).catch(() => {});

  // The skip link must not change the hash (the router owns it).
  document.querySelector(".skip").addEventListener("click", (e) => {
    e.preventDefault();
    const target = main.querySelector("h1") || main;
    target.setAttribute("tabindex", "-1");
    target.focus();
  });

  window.addEventListener("hashchange", route);
  route();
})();
