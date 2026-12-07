/* Ball Knowledge - play diagrams. Draws a compiled play lesson and steps through it.
   Coordinates are in yards: x from the left sideline (0 to 53.33), y downfield
   from the line of scrimmage (offense below 0, defense above). Time is in seconds
   from the snap (pre-snap motion uses negative times). No dependencies. */
(function () {
  "use strict";

  const NS = "http://www.w3.org/2000/svg";
  const FIELD_W = 53.33;
  const HASHES = [23.58, 29.75];
  const SPEED = 0.33;        // play-seconds per real second: about 3x slow motion
  const PAUSE_MS = 900;      // pause at each step while playing through
  const READ_SCALE = 10.5;   // px per yard below which markers start to crowd: narrower screens zoom in
  const ZOOM_PAD = 3;        // yards kept either side of the key players when zoomed in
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
  const inWindow = (o, t) => t >= (o.from == null ? -99 : o.from) && t <= (o.to == null ? 99 : o.to);

  const icon = {
    off: `<svg aria-hidden="true" width="18" height="18" viewBox="0 0 18 18"><circle class="pm-shape off" cx="9" cy="9" r="7"/></svg>`,
    def: `<svg aria-hidden="true" width="18" height="18" viewBox="0 0 18 18"><rect class="pm-shape def" x="2" y="2" width="14" height="14" rx="3"/></svg>`,
    route: `<svg aria-hidden="true" width="26" height="18" viewBox="0 0 26 18"><path class="pf-path route" d="M2 9H24"/></svg>`,
    carry: `<svg aria-hidden="true" width="26" height="18" viewBox="0 0 26 18"><path class="pf-path carry" d="M2 9H24"/></svg>`,
    block: `<svg aria-hidden="true" width="26" height="18" viewBox="0 0 26 18"><path class="pf-path block" d="M2 9H22M22 4V14"/></svg>`,
    drop: `<svg aria-hidden="true" width="26" height="18" viewBox="0 0 26 18"><path class="pf-path drop" d="M2 9H24"/></svg>`,
    rush: `<svg aria-hidden="true" width="26" height="18" viewBox="0 0 26 18"><path class="pf-path rush" d="M2 9H24"/></svg>`,
    fake: `<svg aria-hidden="true" width="26" height="18" viewBox="0 0 26 18"><path class="pf-path fake" d="M2 9H24"/></svg>`,
    zone: `<svg aria-hidden="true" width="26" height="18" viewBox="0 0 26 18"><ellipse class="pf-zone" cx="13" cy="9" rx="11" ry="6"/></svg>`,
    man: `<svg aria-hidden="true" width="26" height="18" viewBox="0 0 26 18"><path class="pf-man" d="M2 9H24"/></svg>`,
    los: `<svg aria-hidden="true" width="26" height="18" viewBox="0 0 26 18"><path class="pf-los" d="M2 9H24"/></svg>`,
    pass: `<svg aria-hidden="true" width="26" height="18" viewBox="0 0 26 18"><path class="pf-throw" d="M2 9H24"/></svg>`,
  };
  const KIND_NAME = { route: "Route", carry: "Ball carrier", block: "Block", rush: "Pass rush or blitz", drop: "Drop into coverage", motion: "Motion", fake: "Fake (no ball)" };

  /**
   * mount(root, play, { mode: "static" | "player", onPick(playerId) })
   * static: the pre-snap picture for the guess (paths limited to play.staticPaths).
   * player: the full step-through with controls, coverage and captions.
   */
  function mount(root, play, opts) {
    const id = `pf${++uid}`;
    const player = opts.mode === "player";
    const byId = Object.fromEntries(play.players.map((p) => [p.id, p]));
    const order = play.branchOrder;
    const state = { t: stepTime(play.steps[0], order[0]), step: 0, branch: order[0], cover: true, raf: 0, timer: 0, playing: false, hl: null };
    const last = play.steps.length - 1;
    const showKinds = player ? null : new Set(play.staticPaths || ["route", "motion"]);
    const hasCover = (play.zones || []).length || (play.man || []).length || (play.areas || []).length;
    const anyThrow = Object.values(play.branches).some((b) => b.throws.length);

    // A "carry" path belongs to whoever ends it holding the ball. Anyone else on a carry path is faking.
    function pathKind(p, b) {
      if (p.path.kind !== "carry") return p.path.kind;
      const tr = trackOf(p, b);
      const end = Math.min(p.path.until, tr[tr.length - 1][0]);
      const h = play.branches[b].holders.filter((q) => q[0] <= end).sort((a, c) => a[0] - c[0]).pop();
      return h && h[1] === p.id ? "carry" : "fake";
    }

    // Key: only what this lesson draws.
    const kinds = new Set();
    for (const p of play.players) {
      if (!p.path || (showKinds && !showKinds.has(p.path.kind))) continue;
      for (const b of player ? order : [order[0]]) kinds.add(pathKind(p, b));
    }
    let key = `<span>${icon.off}Offense</span><span>${icon.def}Defense</span><span>${icon.los}Line of scrimmage</span>`;
    for (const k of ["route", "carry", "fake", "block", "rush", "drop"]) if (kinds.has(k)) key += `<span>${icon[k]}${KIND_NAME[k]}</span>`;
    if (player && (play.zones || []).length) key += `<span>${icon.zone}Zone</span>`;
    if (player && (play.man || []).length) key += `<span>${icon.man}Man coverage</span>`;
    if (player && anyThrow) key += `<span>${icon.pass}Pass</span>`;

    // Wide screens open the key; phones fold it away under a button.
    const keyOpen = window.matchMedia("(min-width: 700px)").matches ? " open" : "";
    const keyBox = `<details class="pf-keybox"${keyOpen}><summary>Key: what the marks mean</summary><p class="pf-key legend" aria-hidden="true">${key}</p></details>`;
    const stage = `<div class="pf-stage">
        <div class="pf-wrap"><svg class="pf" role="img" aria-labelledby="${id}-t"></svg></div>
        <p class="pf-hint muted small" hidden><span data-hint-text></span> <button type="button" class="linkbtn" data-zoom></button></p>
      </div>`;
    root.classList.add(player ? "pf-player" : "pf-static");
    root.innerHTML = player ? `
      ${stage}
      <div class="pf-side">
        <div class="pf-controls">
          <button type="button" class="btn secondary" data-prev>Back</button>
          <button type="button" class="btn" data-play>Play</button>
          <button type="button" class="btn secondary" data-next>Next step</button>
        </div>
        <div class="pf-cap" aria-live="polite" aria-atomic="true"></div>
        ${order.length > 1 ? `<fieldset class="seg pf-branch">
          <legend>${esc(play.branchQuestion)}</legend>
          ${order.map((b, i) => `<label><input type="radio" name="${id}-b" value="${esc(b)}"${i === 0 ? " checked" : ""}><span>${esc(play.branches[b].label)}</span></label>`).join("")}
        </fieldset>` : ""}
        ${hasCover ? `<label class="pf-check"><input type="checkbox" data-cover checked> Show coverage</label>` : ""}
        ${keyBox}
      </div>
      <div class="pf-more">
        <details class="tbl pf-all"><summary>Read every step</summary><ol class="pf-steps"></ol></details>
        <details class="tbl"><summary>Who's who</summary>
          <div class="table-scroll"><table class="board"><caption class="visually-hidden">Players in this play</caption>
            <thead><tr><th scope="col">Mark</th><th scope="col">Side</th><th scope="col">Role</th></tr></thead>
            <tbody>${play.players.map((p) => `<tr><td><strong>${esc(p.label)}</strong></td><td>${p.side === "off" ? "Offense" : "Defense"}</td><td>${esc(p.role)}</td></tr>`).join("")}</tbody>
          </table></div>
        </details>
      </div>` : `${stage}${keyBox}`;

    const wrap = root.querySelector(".pf-wrap");
    const svg = root.querySelector("svg.pf");
    const hint = root.querySelector(".pf-hint");
    let g = {};
    let X, Y, scale, R;

    // The part of the field that matters: key players, everyone who holds or catches the ball,
    // and the players the guess asks about, across every version of the play.
    const focusRange = (() => {
      const ids = new Set(play.players.filter((p) => p.key).map((p) => p.id));
      for (const b of order) {
        for (const h of play.branches[b].holders) ids.add(h[1]);
        for (const th of play.branches[b].throws) ids.add(th.to);
      }
      for (const o of play.options || []) if (o.player) ids.add(o.player);
      let lo = FIELD_W, hi = 0;
      for (const pid of ids) {
        const p = byId[pid];
        if (!p) continue;
        for (const b of order) for (const k of trackOf(p, b)) { lo = Math.min(lo, k[1]); hi = Math.max(hi, k[1]); }
      }
      return hi > lo ? [lo, hi] : [0, FIELD_W];
    })();
    let wholeField = false;   // the reader can turn the zoom off
    let fitKey = "";

    // How much field to show, and how big. Never wider than the screen, never taller than it.
    function fit() {
      const avail = Math.max(240, Math.round(wrap.clientWidth));
      const [y0, y1] = play.view;
      const depth = y1 - y0;
      const maxH = Math.max(220, window.innerHeight - (player ? 110 : 170));
      const zoomable = avail / FIELD_W < READ_SCALE;
      let span = FIELD_W;
      if (zoomable && !wholeField) span = Math.min(FIELD_W, Math.max(avail / READ_SCALE, focusRange[1] - focusRange[0] + ZOOM_PAD * 2));
      let sc = avail / span;
      if (sc * depth > maxH) { sc = maxH / depth; span = Math.min(FIELD_W, avail / sc); }
      const mid = (focusRange[0] + focusRange[1]) / 2;
      const x0 = span >= FIELD_W - 0.01 ? 0 : Math.max(0, Math.min(FIELD_W - span, mid - span / 2));
      return { W: Math.round(span * sc), H: Math.round(depth * sc), sc, x0, y1, span, zoomable };
    }

    // ------------------------------------------------------------ drawing
    function build() {
      const f = fit();
      fitKey = `${f.W}x${f.H}@${f.x0.toFixed(2)}`;
      const { W, H, x0, y1 } = f;
      const y0 = play.view[0];
      scale = f.sc;
      X = (x) => (x - x0) * scale;
      Y = (y) => (y1 - y) * scale;
      // Markers keep their size down to the reading scale, then shrink a little rather than hide the play.
      R = scale >= READ_SCALE ? Math.max(10, Math.min(14, scale * 0.8)) : Math.max(8, scale * 0.95);
      const rs = R * 0.85;

      svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
      svg.setAttribute("width", W);
      svg.setAttribute("height", H);
      svg.textContent = "";
      node("title", { id: `${id}-t` }, svg).textContent = `${play.title}: play diagram`;

      const defs = node("defs", {}, svg);
      const pat = node("pattern", { id: `${id}-hatch`, width: 8, height: 8, patternUnits: "userSpaceOnUse", patternTransform: "rotate(45)" }, defs);
      node("line", { x1: 0, y1: 0, x2: 0, y2: 8, class: "pf-hatch" }, pat);
      for (const [name, cls] of [["arrow", "pf-arrow"], ["arrowd", "pf-arrow def"]]) {
        const mk = node("marker", { id: `${id}-${name}`, viewBox: "0 0 10 10", refX: 7, refY: 5, markerWidth: 6, markerHeight: 6, orient: "auto-start-reverse" }, defs);
        node("path", { d: "M0 0L10 5L0 10z", class: cls }, mk);
      }
      const tb = node("marker", { id: `${id}-tbar`, viewBox: "0 0 10 10", refX: 5, refY: 5, markerWidth: 7, markerHeight: 7, orient: "auto" }, defs);
      node("path", { d: "M5 0V10", class: "pf-tbar" }, tb);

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
      // Zoomed in, the label would sit on top of the linemen; the key names the line instead.
      if (x0 === 0 && f.span >= FIELD_W - 0.01) node("text", { x: 4, y: Y(0) - 4, class: "pf-depth" }, svg).textContent = "Line of scrimmage";

      // Coverage layer (player mode): zones, man pairings, highlighted areas.
      g.cover = node("g", {}, svg);
      g.zones = node("g", {}, g.cover);
      g.areas = [];
      g.man = [];
      if (player) {
        for (const z of play.zones || []) {
          node("ellipse", { cx: X(z.cx), cy: Y(z.cy), rx: z.rx * scale, ry: z.ry * scale, class: "pf-zone" }, g.zones);
          node("text", { x: X(z.cx), y: Y(z.cy + z.ry) + 13, class: "pf-zone-lbl" }, g.zones).textContent = z.label;
        }
        for (const a of play.areas || []) {
          const ag = node("g", {}, g.cover);
          node("rect", { x: X(a.x1), y: Y(a.y2), width: (a.x2 - a.x1) * scale, height: (a.y2 - a.y1) * scale, fill: `url(#${id}-hatch)`, class: "pf-hole" }, ag);
          node("text", { x: X((a.x1 + a.x2) / 2), y: Y((a.y1 + a.y2) / 2), class: "pf-hole-lbl" }, ag).textContent = a.label;
          g.areas.push([a, ag]);
        }
        for (const m of play.man || []) g.man.push([m, node("line", { class: "pf-man" }, g.cover)]);
      }

      // Paths: routes, carries, blocks, rushes, up to their 'until' time.
      const paths = node("g", {}, svg);
      for (const p of play.players) {
        if (!p.path || (showKinds && !showKinds.has(p.path.kind))) continue;
        const tr = trackOf(p, state.branch);
        const from = p.path.from == null ? -99 : p.path.from;
        const pts = [posAt(tr, from)].concat(tr.filter((k) => k[0] > from && k[0] < p.path.until).map((k) => [k[1], k[2]]));
        pts.push(posAt(tr, p.path.until));
        const kind = pathKind(p, state.branch);
        const marker = kind === "block" ? "tbar" : kind === "rush" || kind === "drop" ? "arrowd" : "arrow";
        node("path", {
          d: pts.map((q, i) => `${i ? "L" : "M"}${X(q[0]).toFixed(1)} ${Y(q[1]).toFixed(1)}`).join(""),
          class: `pf-path ${kind}${p.key ? "" : " dim"}`, "marker-end": `url(#${id}-${marker})`,
        }, paths);
      }

      // Annotations (gap letters and the like).
      g.labels = (play.labels || []).map((l) => {
        const t = node("text", { x: X(l.x), y: Y(l.y), class: "pf-note" }, svg);
        t.textContent = l.text;
        return [l, t];
      });

      g.eyes = node("line", { class: "pf-eyes" }, svg);
      g.eyesLbl = node("text", { class: "pf-eyes-lbl" }, svg);
      if (play.eyes) g.eyesLbl.textContent = play.eyes.label;
      g.throw = node("line", { class: "pf-throw" }, svg);

      // Players: defense first, so the ball carrier stays visible when he is tackled.
      g.players = {};
      const layer = node("g", {}, svg);
      const ordered = play.players.filter((p) => p.side === "def").concat(play.players.filter((p) => p.side !== "def"));
      for (const p of ordered) {
        const pg = node("g", { class: `pm ${p.side}${p.key ? " key" : ""}`, "data-id": p.id }, layer);
        const rr = p.small ? rs : R;
        node("circle", { r: rr + 5, class: "pm-ring" }, pg);
        if (p.side === "off") node("circle", { r: rr, class: "pm-shape off" }, pg);
        else node("rect", { x: -rr, y: -rr, width: rr * 2, height: rr * 2, rx: 3, class: "pm-shape def" }, pg);
        node("text", { class: "pm-lbl", "font-size": (p.label.length > 1 ? 0.82 : 1.0) * rr }, pg).textContent = p.label;
        g.players[p.id] = pg;
      }
      if (g.pickable) svg.querySelectorAll(".pm").forEach((pg) => pg.classList.toggle("pickable", g.pickable.includes(pg.dataset.id)));
      g.ball = node("ellipse", { class: "pf-ball", rx: 5, ry: 3.4 }, svg);

      // Zoomed in on a narrow screen: say so, and offer the whole field.
      const cropped = f.span < FIELD_W - 0.01;
      hint.hidden = !(f.zoomable && (cropped || wholeField));
      hint.querySelector("[data-hint-text]").textContent = cropped ? "Zoomed in on the key players." : "Showing the whole field.";
      hint.querySelector("[data-zoom]").textContent = cropped ? "Show the whole field" : "Zoom back in";
      draw();
    }

    function ballAt(t, b) {
      const br = play.branches[b];
      for (const th of br.throws) {
        if (t > th.release && t < th.arrive) {
          const from = br.holders.filter((h) => h[0] <= th.release).pop()[1];
          const [sx, sy] = posAt(trackOf(byId[from], b), th.release);
          const [ex, ey] = posAt(trackOf(byId[th.to], b), th.arrive);
          const k = (t - th.release) / (th.arrive - th.release);
          return { x: sx + (ex - sx) * k, y: sy + (ey - sy) * k, k, sx, sy, ex, ey, flying: true };
        }
      }
      if (br.snap && t > 0 && t < br.snap) {
        const [sx, sy] = posAt(trackOf(byId.C, b), 0);
        const [ex, ey] = posAt(trackOf(byId.QB, b), br.snap);
        const k = t / br.snap;
        return { x: sx + (ex - sx) * k, y: sy + (ey - sy) * k, holder: "C", flying: false, snapping: true };
      }
      const lastThrow = br.throws.filter((q) => q.release <= t).pop();
      if (lastThrow && lastThrow.incomplete && t >= lastThrow.arrive) return { dead: true };
      const h = br.holders.filter((q) => q[0] <= t).pop() || br.holders[0];
      const [x, y] = posAt(trackOf(byId[h[1]], b), t);
      return { x, y, holder: h[1], flying: false };
    }

    function draw() {
      const t = state.t, b = state.branch;
      for (const p of play.players) {
        const [x, y] = posAt(trackOf(p, b), t);
        const pg = g.players[p.id];
        pg.setAttribute("transform", `translate(${X(x).toFixed(1)} ${Y(y).toFixed(1)})`);
        pg.classList.toggle("hl", state.hl === p.id);
      }
      for (const [l, el] of g.labels) el.setAttribute("visibility", inWindow(l, t) ? "visible" : "hidden");

      // Ball: carried (drawn beside the holder) or in the air.
      const ball = ballAt(t, b);
      g.ball.setAttribute("visibility", ball.dead ? "hidden" : "visible");
      if (ball.dead) {
        // Incomplete: the ball is out of play.
      } else if (ball.flying) {
        const lift = 1 + 0.6 * Math.sin(Math.PI * ball.k);
        const ang = Math.atan2(-(ball.ey - ball.sy), ball.ex - ball.sx) * 180 / Math.PI;
        g.ball.setAttribute("transform", `translate(${X(ball.x).toFixed(1)} ${Y(ball.y).toFixed(1)}) rotate(${ang.toFixed(0)}) scale(${lift.toFixed(2)})`);
      } else if (ball.snapping) {
        g.ball.setAttribute("transform", `translate(${X(ball.x).toFixed(1)} ${Y(ball.y).toFixed(1)}) rotate(90) scale(0.8)`);
      } else {
        const off = (byId[ball.holder].small ? R * 0.85 : R) * 0.9;
        g.ball.setAttribute("transform", `translate(${(X(ball.x) + off).toFixed(1)} ${(Y(ball.y) - off).toFixed(1)}) scale(0.8)`);
      }

      if (!player) {
        [g.eyes, g.eyesLbl, g.throw].forEach((n) => n.setAttribute("visibility", "hidden"));
        return;
      }
      const cover = state.cover;
      g.zones.setAttribute("visibility", cover && t >= play.zonesFrom ? "visible" : "hidden");
      for (const [a, el] of g.areas) el.setAttribute("visibility", cover && inWindow(a, t) ? "visible" : "hidden");
      for (const [m, el] of g.man) {
        const on = cover && inWindow(m, t);
        el.setAttribute("visibility", on ? "visible" : "hidden");
        if (on) {
          const [dx, dy] = posAt(trackOf(byId[m.def], b), t);
          const [ox, oy] = posAt(trackOf(byId[m.off], b), t);
          el.setAttribute("x1", X(dx)); el.setAttribute("y1", Y(dy));
          el.setAttribute("x2", X(ox)); el.setAttribute("y2", Y(oy));
        }
      }

      const br = play.branches[b];
      const firstRelease = br.throws.length ? br.throws[0].release : 99;
      const eyes = play.eyes;
      const eyesOn = !!eyes && t >= eyes.from && t <= (eyes.to != null ? eyes.to : firstRelease);
      g.eyes.setAttribute("visibility", eyesOn ? "visible" : "hidden");
      g.eyesLbl.setAttribute("visibility", eyesOn ? "visible" : "hidden");
      if (eyesOn) {
        const [qx, qy] = posAt(trackOf(byId[eyes.player || "QB"], b), t);
        const [dx, dy] = posAt(trackOf(byId[eyes.target], b), t);
        g.eyes.setAttribute("x1", X(qx)); g.eyes.setAttribute("y1", Y(qy));
        g.eyes.setAttribute("x2", X(dx)); g.eyes.setAttribute("y2", Y(dy));
        g.eyesLbl.setAttribute("x", X(qx + (dx - qx) * 0.42));
        g.eyesLbl.setAttribute("y", Y(qy + (dy - qy) * 0.42) - 8);
      }

      // The most recent pass leaves a dashed trail.
      const th = br.throws.filter((q) => t >= q.release).pop();
      g.throw.setAttribute("visibility", th ? "visible" : "hidden");
      if (th) {
        const from = br.holders.filter((h) => h[0] <= th.release).pop()[1];
        const [sx, sy] = posAt(trackOf(byId[from], b), th.release);
        const end = ball.flying ? [ball.x, ball.y] : posAt(trackOf(byId[th.to], b), th.arrive);
        g.throw.setAttribute("x1", X(sx)); g.throw.setAttribute("y1", Y(sy));
        g.throw.setAttribute("x2", X(end[0])); g.throw.setAttribute("y2", Y(end[1]));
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
    // Bring the field and the buttons fully on screen before the play moves.
    function showStage() {
      const st = root.querySelector(".pf-stage").getBoundingClientRect();
      const ct = root.querySelector(".pf-controls").getBoundingClientRect();
      const top = Math.min(st.top, ct.top), bottom = Math.max(st.bottom, ct.bottom);
      if (top >= 0 && bottom <= window.innerHeight) return;
      window.scrollBy({ top: top - 12, behavior: reduced() ? "auto" : "smooth" });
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
        showStage();
        if (state.step === last) goStep(0, false);
        setPlaying(true);
        playOn();
      });
      nextBtn.addEventListener("click", () => { showStage(); setPlaying(false); goStep(state.step + 1, true, () => setPlaying(false)); });
      prevBtn.addEventListener("click", () => { showStage(); setPlaying(false); goStep(state.step - 1, false); setPlaying(false); });
      const cov = root.querySelector("[data-cover]");
      if (cov) cov.addEventListener("change", (e) => { state.cover = e.target.checked; draw(); });
      stepsEl.addEventListener("click", (e) => {
        const btn = e.target.closest("[data-step]");
        if (!btn) return;
        setPlaying(false);
        showStage();
        goStep(+btn.dataset.step, false);
        setPlaying(false);
      });
      root.querySelectorAll(`input[name="${id}-b"]`).forEach((inp) => inp.addEventListener("change", () => {
        state.branch = inp.value;
        setPlaying(false);
        showStage();
        renderStepList();
        build();
        // Replay from the step where the versions split.
        const split = play.splitStep != null ? play.splitStep : 2;
        goStep(split, false);
        if (reduced()) goStep(split + 1, false);
        else { setPlaying(true); playOn(); }
      }));
      renderStepList();
    }

    // Pointer shortcut for the guess: clicking a marker picks that player.
    if (opts.onPick) {
      svg.addEventListener("click", (e) => {
        const pg = e.target.closest(".pm.pickable");
        if (pg) opts.onPick(pg.dataset.id);
      });
    }

    build();
    if (player) { goStep(0, false); setPlaying(false); }

    hint.querySelector("[data-zoom]").addEventListener("click", () => { wholeField = !wholeField; build(); });

    // Redraw only when the fit actually changes (phones change height as the address bar slides).
    let rz = 0;
    const refit = () => {
      cancelAnimationFrame(rz);
      rz = requestAnimationFrame(() => { const f = fit(); if (`${f.W}x${f.H}@${f.x0.toFixed(2)}` !== fitKey) build(); });
    };
    const ro = new ResizeObserver(refit);
    ro.observe(wrap);
    window.addEventListener("resize", refit);

    return {
      highlight(pid) { state.hl = pid; draw(); },
      setPickable(ids) {
        g.pickable = ids;
        svg.querySelectorAll(".pm").forEach((pg) => pg.classList.toggle("pickable", !!ids && ids.includes(pg.dataset.id)));
      },
      destroy() { stopAnim(); ro.disconnect(); window.removeEventListener("resize", refit); cancelAnimationFrame(rz); },
    };
  }

  window.BKPlay = { mount };
})();
