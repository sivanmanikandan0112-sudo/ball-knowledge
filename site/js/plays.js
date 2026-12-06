/* Ball Knowledge - play diagrams. Draws a play from JSON and steps through it.
   Coordinates are in yards: x from the left sideline (0 to 53.33), y downfield
   from the line of scrimmage (offense below 0, defense above). No dependencies. */
(function () {
  "use strict";

  const NS = "http://www.w3.org/2000/svg";
  const FIELD_W = 53.33;
  const HASHES = [23.58, 29.75];
  const SPEED = 0.33;        // play-seconds per real second: about 3x slow motion
  const PAUSE_MS = 900;      // pause at each step while playing through
  const MIN_W = 560;         // narrower screens scroll the field sideways instead of shrinking it
  let uid = 0;

  const reduced = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  function node(tag, attrs, parent) {
    const n = document.createElementNS(NS, tag);
    for (const k in attrs) n.setAttribute(k, attrs[k]);
    if (parent) parent.appendChild(n);
    return n;
  }
  function trackOf(p, branch) {
    const extra = p.then && p.then[branch];
    return extra ? p.track.concat(extra) : p.track;
  }
  function posAt(tr, t) {
    if (t <= tr[0][0]) return [tr[0][1], tr[0][2]];
    for (let i = 1; i < tr.length; i++) {
      if (t <= tr[i][0]) {
        const a = tr[i - 1], b = tr[i], k = (t - a[0]) / (b[0] - a[0] || 1);
        return [a[1] + (b[1] - a[1]) * k, a[2] + (b[2] - a[2]) * k];
      }
    }
    const z = tr[tr.length - 1];
    return [z[1], z[2]];
  }
  const stepTime = (s, b) => (typeof s.t === "number" ? s.t : s.t[b]);
  const stepText = (s, b) => (typeof s.text === "string" ? s.text : s.text[b]);

  // Small inline icons for the key, so the legend matches the marks exactly.
  const KEY = `<span><svg aria-hidden="true" width="18" height="18" viewBox="0 0 18 18"><circle class="pm-shape off" cx="9" cy="9" r="7"/></svg>Offense</span>
    <span><svg aria-hidden="true" width="18" height="18" viewBox="0 0 18 18"><rect class="pm-shape def" x="2" y="2" width="14" height="14" rx="3"/></svg>Defense</span>
    <span><svg aria-hidden="true" width="26" height="18" viewBox="0 0 26 18"><path class="pf-route" d="M2 9H24"/></svg>Route</span>`;
  const KEY_PLAYER = `<span><svg aria-hidden="true" width="26" height="18" viewBox="0 0 26 18"><ellipse class="pf-zone" cx="13" cy="9" rx="11" ry="6"/></svg>Zone</span>
    <span><svg aria-hidden="true" width="26" height="18" viewBox="0 0 26 18"><path class="pf-throw" d="M2 9H24"/></svg>Pass</span>`;

  /**
   * mount(root, play, { mode: "static" | "player" })
   * static: the pre-snap picture with routes, no controls (for the guess).
   * player: the full step-through with controls, zones and captions.
   */
  function mount(root, play, opts) {
    const id = `pf${++uid}`;
    const player = opts.mode === "player";
    const byId = Object.fromEntries(play.players.map((p) => [p.id, p]));
    const state = { t: 0, step: 0, branch: play.branchOrder[0], zones: true, raf: 0, timer: 0, playing: false };
    const last = play.steps.length - 1;

    root.innerHTML = `
      <div class="pf-wrap"><svg class="pf" role="img" aria-labelledby="${id}-t"></svg></div>
      <p class="pf-hint muted small" hidden>The play is on the right side. Scroll the field sideways to see the rest.</p>
      <p class="pf-key legend" aria-hidden="true">${KEY}${player ? KEY_PLAYER : ""}</p>
      ${player ? `
      <fieldset class="seg pf-branch">
        <legend>${esc(play.branchQuestion)}</legend>
        ${play.branchOrder.map((b, i) => `<label><input type="radio" name="${id}-b" value="${esc(b)}"${i === 0 ? " checked" : ""}><span>${esc(play.branches[b].label)}</span></label>`).join("")}
      </fieldset>
      <div class="pf-cap" aria-live="polite" aria-atomic="true"></div>
      <div class="pf-controls row-actions">
        <button type="button" class="btn secondary" data-prev>Back</button>
        <button type="button" class="btn" data-play>Play</button>
        <button type="button" class="btn secondary" data-next>Next step</button>
        <label class="pf-check"><input type="checkbox" data-zones checked> Show zones</label>
      </div>
      <details class="tbl pf-all"><summary>Read every step</summary><ol class="pf-steps"></ol></details>
      <details class="tbl"><summary>Who's who</summary>
        <div class="table-scroll"><table class="board"><caption class="visually-hidden">Players in this play</caption>
          <thead><tr><th scope="col">Mark</th><th scope="col">Side</th><th scope="col">Role</th></tr></thead>
          <tbody>${play.players.map((p) => `<tr><td><strong>${esc(p.label)}</strong></td><td>${p.side === "off" ? "Offense" : "Defense"}</td><td>${esc(p.role)}</td></tr>`).join("")}</tbody>
        </table></div>
      </details>` : ""}`;

    const wrap = root.querySelector(".pf-wrap");
    const svg = root.querySelector("svg.pf");
    let g = {};   // live element handles for the current drawing
    let X, Y, scale;

    // ------------------------------------------------------------ drawing
    function build() {
      const avail = Math.round(wrap.clientWidth);
      const W = Math.max(MIN_W, avail);
      const [y0, y1] = play.view;
      scale = W / FIELD_W;
      const H = Math.round((y1 - y0) * scale);
      X = (x) => x * scale;
      Y = (y) => (y1 - y) * scale;
      const r = Math.max(10, Math.min(14, scale * 0.8));
      const rs = r * 0.85;

      svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
      svg.setAttribute("width", W);
      svg.setAttribute("height", H);
      svg.textContent = "";
      node("title", { id: `${id}-t` }, svg).textContent = `${play.title}: play diagram`;

      const defs = node("defs", {}, svg);
      const pat = node("pattern", { id: `${id}-hatch`, width: 8, height: 8, patternUnits: "userSpaceOnUse", patternTransform: "rotate(45)" }, defs);
      node("line", { x1: 0, y1: 0, x2: 0, y2: 8, class: "pf-hatch" }, pat);
      const mk = node("marker", { id: `${id}-arrow`, viewBox: "0 0 10 10", refX: 7, refY: 5, markerWidth: 6, markerHeight: 6, orient: "auto-start-reverse" }, defs);
      node("path", { d: "M0 0L10 5L0 10z", class: "pf-arrow" }, mk);

      // Field: 5-yard lines, hash marks every yard, line of scrimmage.
      node("rect", { x: 0, y: 0, width: W, height: H, class: "pf-field" }, svg);
      for (let y = Math.ceil(y0); y <= y1; y++) {
        if (y % 5 === 0) {
          node("line", { x1: 0, x2: W, y1: Y(y), y2: Y(y), class: y === 0 ? "pf-los" : "pf-yl" }, svg);
          if (y > 0) node("text", { x: 4, y: Y(y) - 4, class: "pf-depth" }, svg).textContent = `${y} yd`;
        } else {
          for (const hx of HASHES) node("line", { x1: X(hx) - 3, x2: X(hx) + 3, y1: Y(y), y2: Y(y), class: "pf-hash" }, svg);
        }
      }
      node("text", { x: 4, y: Y(0) - 4, class: "pf-depth" }, svg).textContent = "Line of scrimmage";

      // Zones and the hole (player mode only, shown once the defense drops).
      g.zones = node("g", { class: "pf-zones" }, svg);
      if (player) {
        for (const z of play.zones) {
          node("ellipse", { cx: X(z.cx), cy: Y(z.cy), rx: z.rx * scale, ry: z.ry * scale, class: "pf-zone" }, g.zones);
          const tx = node("text", { x: X(z.cx), y: Y(z.cy + z.ry) + 13, class: "pf-zone-lbl" }, g.zones);
          tx.textContent = z.label;
        }
        const h = play.hole;
        g.hole = node("g", { class: "pf-hole-g" }, svg);
        node("rect", { x: X(h.x1), y: Y(h.y2), width: (h.x2 - h.x1) * scale, height: (h.y2 - h.y1) * scale, fill: `url(#${id}-hatch)`, class: "pf-hole" }, g.hole);
        const hl = node("text", { x: X((h.x1 + h.x2) / 2), y: Y((h.y1 + h.y2) / 2), class: "pf-hole-lbl" }, g.hole);
        hl.textContent = h.label;
      }

      // Routes: each receiver's path up to the catch point.
      const routes = node("g", {}, svg);
      for (const p of play.players) {
        if (!p.route) continue;
        const tr = trackOf(p, state.branch);
        const pts = tr.filter((k) => k[0] < p.route).map((k) => [k[1], k[2]]);
        pts.push(posAt(tr, p.route));
        node("path", {
          d: pts.map((q, i) => `${i ? "L" : "M"}${X(q[0]).toFixed(1)} ${Y(q[1]).toFixed(1)}`).join(""),
          class: `pf-route${p.key ? "" : " dim"}`, "marker-end": `url(#${id}-arrow)`,
        }, routes);
      }

      // Overlays drawn under the players: the quarterback's eyes and the pass.
      g.eyes = node("line", { class: "pf-eyes" }, svg);
      g.eyesLbl = node("text", { class: "pf-eyes-lbl" }, svg);
      g.eyesLbl.textContent = play.eyes.label;
      g.throw = node("line", { class: "pf-throw" }, svg);

      // Players.
      g.players = {};
      const layer = node("g", {}, svg);
      // Defense first, so the ball carrier stays visible when he is tackled.
      const order = play.players.filter((p) => p.side === "def").concat(play.players.filter((p) => p.side !== "def"));
      for (const p of order) {
        const pg = node("g", { class: `pm ${p.side}${p.key ? " key" : ""}` }, layer);
        const rr = p.small ? rs : r;
        if (p.side === "off") node("circle", { r: rr, class: "pm-shape off" }, pg);
        else node("rect", { x: -rr, y: -rr, width: rr * 2, height: rr * 2, rx: 3, class: "pm-shape def" }, pg);
        const t = node("text", { class: "pm-lbl", "font-size": (p.label.length > 1 ? 0.82 : 1.0) * rr }, pg);
        t.textContent = p.label;
        g.players[p.id] = pg;
      }
      g.ball = node("ellipse", { class: "pf-ball", rx: 5, ry: 3.4 }, svg);

      // Scrolling field: start at the right side, where the play happens.
      const scrolls = W > avail;
      root.querySelector(".pf-hint").hidden = !scrolls;
      if (scrolls) {
        wrap.setAttribute("tabindex", "0");
        wrap.setAttribute("role", "region");
        wrap.setAttribute("aria-label", "Play diagram, scrolls sideways");
        wrap.scrollLeft = W - avail;
      } else {
        ["tabindex", "role", "aria-label"].forEach((a) => wrap.removeAttribute(a));
      }
      draw();
    }

    function draw() {
      const t = state.t, b = state.branch;
      for (const p of play.players) {
        const [x, y] = posAt(trackOf(p, b), t);
        g.players[p.id].setAttribute("transform", `translate(${X(x).toFixed(1)} ${Y(y).toFixed(1)})`);
      }
      if (!player) {
        [g.eyes, g.eyesLbl, g.throw, g.ball].forEach((n) => n.setAttribute("visibility", "hidden"));
        return;
      }
      const showZones = state.zones && t >= play.zonesFrom;
      g.zones.setAttribute("visibility", showZones ? "visible" : "hidden");
      g.hole.setAttribute("visibility", state.zones && t >= play.hole.from ? "visible" : "hidden");

      const th = play.branches[b].throw;
      const qbTrack = trackOf(byId.QB, b);
      const eyesOn = t >= play.eyes.from && t <= th.release;
      g.eyes.setAttribute("visibility", eyesOn ? "visible" : "hidden");
      g.eyesLbl.setAttribute("visibility", eyesOn ? "visible" : "hidden");
      if (eyesOn) {
        const [qx, qy] = posAt(qbTrack, t);
        const [dx, dy] = posAt(trackOf(byId[play.eyes.target], b), t);
        g.eyes.setAttribute("x1", X(qx)); g.eyes.setAttribute("y1", Y(qy));
        g.eyes.setAttribute("x2", X(dx)); g.eyes.setAttribute("y2", Y(dy));
        g.eyesLbl.setAttribute("x", X(qx + (dx - qx) * 0.42));
        g.eyesLbl.setAttribute("y", Y(qy + (dy - qy) * 0.42) - 8);
      }

      const thrown = t >= th.release;
      g.throw.setAttribute("visibility", thrown ? "visible" : "hidden");
      if (!thrown) g.ball.setAttribute("visibility", "hidden");
      if (thrown) {
        const [sx, sy] = posAt(qbTrack, th.release);
        const [ex, ey] = posAt(trackOf(byId[th.to], b), th.arrive);
        const k = Math.min(1, (t - th.release) / (th.arrive - th.release));
        const bx = sx + (ex - sx) * k, by = sy + (ey - sy) * k;
        g.ball.setAttribute("visibility", k > 0.04 && k < 1 ? "visible" : "hidden");
        g.throw.setAttribute("x1", X(sx)); g.throw.setAttribute("y1", Y(sy));
        g.throw.setAttribute("x2", X(bx)); g.throw.setAttribute("y2", Y(by));
        // Seen from above, a pass looks bigger at the top of its arc.
        const lift = 1 + 0.6 * Math.sin(Math.PI * k);
        const ang = Math.atan2(-(ey - sy), ex - sx) * 180 / Math.PI;
        g.ball.setAttribute("transform", `translate(${X(bx).toFixed(1)} ${Y(by).toFixed(1)}) rotate(${ang.toFixed(0)}) scale(${lift.toFixed(2)})`);
      }
    }

    // ------------------------------------------------------------ player controls
    let cap, stepsEl, playBtn, prevBtn, nextBtn;

    function stopAnim() {
      cancelAnimationFrame(state.raf); state.raf = 0;
      clearTimeout(state.timer); state.timer = 0;
    }
    function animateTo(target, done) {
      stopAnim();
      const from = state.t;
      if (reduced() || target <= from) { state.t = target; draw(); if (done) done(); return; }
      const dur = ((target - from) / SPEED) * 1000;
      const start = performance.now();
      const tick = (now) => {
        const k = Math.min(1, (now - start) / dur);
        state.t = from + (target - from) * k;
        draw();
        if (k < 1) state.raf = requestAnimationFrame(tick);
        else { state.raf = 0; if (done) done(); }
      };
      state.raf = requestAnimationFrame(tick);
    }

    function renderCaption() {
      const s = play.steps[state.step];
      cap.innerHTML = `<p class="pf-n">Step ${state.step + 1} of ${last + 1}</p><h3>${esc(s.title)}</h3><p>${esc(stepText(s, state.branch))}</p>`;
      stepsEl.querySelectorAll("li").forEach((li, i) => {
        if (i === state.step) li.setAttribute("aria-current", "step"); else li.removeAttribute("aria-current");
      });
      prevBtn.disabled = state.step === 0;
      nextBtn.disabled = state.step === last;
      svg.setAttribute("aria-label", `${play.title}, step ${state.step + 1} of ${last + 1}: ${s.title}`);
    }
    function renderStepList() {
      stepsEl.innerHTML = play.steps.map((s, i) => `<li><button type="button" class="linkbtn" data-step="${i}">${esc(s.title)}</button><p>${esc(stepText(s, state.branch))}</p></li>`).join("");
    }

    function goStep(i, animate, done) {
      state.step = Math.max(0, Math.min(last, i));
      renderCaption();
      const target = stepTime(play.steps[state.step], state.branch);
      if (animate) animateTo(target, done);
      else { stopAnim(); state.t = target; draw(); if (done) done(); }
    }
    function setPlaying(on) {
      state.playing = on;
      playBtn.textContent = on ? "Pause" : (state.step === last ? "Play again" : "Play");
      if (!on) stopAnim();
    }
    function playOn() {
      if (!state.playing) return;
      if (state.step >= last) { setPlaying(false); return; }
      goStep(state.step + 1, true, () => {
        if (!state.playing) return;
        if (state.step >= last) { setPlaying(false); return; }
        state.timer = setTimeout(playOn, PAUSE_MS);
      });
    }

    if (player) {
      cap = root.querySelector(".pf-cap");
      stepsEl = root.querySelector(".pf-steps");
      playBtn = root.querySelector("[data-play]");
      prevBtn = root.querySelector("[data-prev]");
      nextBtn = root.querySelector("[data-next]");
      if (reduced()) playBtn.hidden = true;

      playBtn.addEventListener("click", () => {
        if (state.playing) { setPlaying(false); return; }
        if (state.step === last) goStep(0, false);
        setPlaying(true);
        playOn();
      });
      nextBtn.addEventListener("click", () => { setPlaying(false); goStep(state.step + 1, true, () => setPlaying(false)); });
      prevBtn.addEventListener("click", () => { setPlaying(false); goStep(state.step - 1, false); setPlaying(false); });
      root.querySelector("[data-zones]").addEventListener("change", (e) => { state.zones = e.target.checked; draw(); });
      stepsEl.addEventListener("click", (e) => {
        const b = e.target.closest("[data-step]");
        if (!b) return;
        setPlaying(false);
        goStep(+b.dataset.step, false);
        setPlaying(false);
      });
      root.querySelectorAll(`input[name="${id}-b"]`).forEach((inp) => inp.addEventListener("change", () => {
        state.branch = inp.value;
        setPlaying(false);
        renderStepList();
        build();
        // Replay from where the two versions split.
        goStep(2, false);
        if (reduced()) goStep(3, false);
        else { setPlaying(true); playOn(); }
      }));
      renderStepList();
    }

    build();
    if (player) { goStep(0, false); setPlaying(false); }

    let rz = 0;
    const ro = new ResizeObserver(() => {
      cancelAnimationFrame(rz);
      rz = requestAnimationFrame(() => { if (svg.getAttribute("width") !== String(Math.max(MIN_W, Math.round(wrap.clientWidth)))) build(); });
    });
    ro.observe(wrap);

    return {
      destroy() { stopAnim(); ro.disconnect(); cancelAnimationFrame(rz); },
    };
  }

  window.BKPlay = { mount };
})();
