#!/usr/bin/env python3
"""Ball Knowledge play lessons: compile, check and release.

Lessons are written by hand in pipeline/plays/lessons/<id>.json and released one
per release day (same schedule as the stats) in the order of
pipeline/plays/order.json. Reviewed lessons go first; if none is left, the next
unreviewed one goes out with a "Not yet reviewed" label. Unreleased lessons are
never written to site/data, so nobody can peek ahead.

A lesson can list every player, or start from a formation in
pipeline/plays/formations.json and only override the players that matter.

Usage:
  python pipeline/plays.py check      # validate every lesson and the order (exit 2 on problems)
  python pipeline/plays.py release    # daily: release today's lesson, rewrite released files
  python pipeline/plays.py preview    # compile every lesson to site/data/plays-preview/ for review
                                      # (gitignored; open #/review on the local site)
"""

import argparse
import datetime as dt
import json
import math
import re
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build  # noqa: E402
from build import PipelineError, is_release_day, write_json  # noqa: E402
from stats_def import STATS  # noqa: E402

SRC = build.ROOT / "pipeline" / "plays"
LESSONS = SRC / "lessons"
OUT = build.OUT / "plays"
PREVIEW = build.OUT / "plays-preview"
GLOSSARY = build.OUT / "glossary.json"
FIELD_W = 53.33
MAX_SPEED = 11.5          # yards per second; the fastest NFL players top out near 11
BALL_SPEED = (8, 34)      # yards per second for passes and pitches
NOTE = ("Drawn by Ball Knowledge, not taken from a real game. Positions and timing are "
        "simplified to make the idea clear.")
UNREVIEWED = " This lesson hasn't been reviewed by a coach yet."
LIST_FIELDS = ("id", "title", "offense", "defense", "side", "kind", "concepts", "reviewed")


def load(path):
    try:
        return json.loads(path.read_text())
    except json.JSONDecodeError as e:
        raise PipelineError(f"{path.name}: not valid JSON ({e})")


def config():
    return load(SRC / "config.json")


# --------------------------------------------------------------------------- compile
def default_track(p, protection):
    x, y = p["at"]
    g = p.get("group")
    if g == "ol":
        if protection == "pass":
            if p["id"] in ("LT", "RT"):
                s = -1 if p["id"] == "LT" else 1
                return [[0, x, y], [0.7, x + 1.1 * s, -2.2], [2.2, x + 1.1 * s, -3.4]]
            return [[0, x, y], [0.5, x, -1.7]]
        return [[0, x, y], [0.5, x, y + 0.6]]
    if g == "de":
        if protection == "pass":
            s = -1 if x < 26.67 else 1
            return [[0, x, y], [0.9, x + 0.6 * s, -1.6], [2.2, x + 0.7 * s, -3.8]]
        return [[0, x, y], [0.5, x, 0.3]]
    if g == "dt":
        if protection == "pass":
            return [[0, x, y], [0.6, x, -0.3]]
        return [[0, x, y], [0.5, x, 0.4]]
    return [[0, x, y]]


# Every field a lesson file may use. Anything else is a typo or a field the
# compiler would silently drop, so the checker reports it.
LESSON_FIELDS = {
    "id", "title", "offense", "defense", "side", "kind", "concepts", "reviewed", "terms",
    "question", "setup", "options", "answer", "view", "splitStep", "staticPaths", "focusX",
    "formation", "protection", "remove", "add", "players", "zones", "zonesFrom", "man", "areas",
    "hole", "labels", "eyes", "branchQuestion", "branchOrder", "branches", "steps", "lesson",
}


def compile_lesson(src, formations):
    unknown = set(src) - LESSON_FIELDS
    if unknown:
        raise PipelineError(f"{src.get('id')}: unknown fields {sorted(unknown)}")
    L = dict(src)
    if "formation" in L:
        f = L["formation"]
        off = formations["offense"]
        dfn = formations["defense"]
        base = ([dict(p, side="off") for p in off["line"] + off[f["offense"]]] +
                [dict(p, side="def") for p in dfn[f.get("front", "front4")] + dfn[f["defense"]]])
        base = [p for p in base if p["id"] not in L.get("remove", [])]
        base += [dict(p) for p in L.get("add", [])]
        over = L.get("players", {})
        if not isinstance(over, dict):
            raise PipelineError(f"{L['id']}: with a formation, 'players' must map ids to overrides")
        unknown = set(over) - {p["id"] for p in base}
        if unknown:
            raise PipelineError(f"{L['id']}: overrides for players not in the formation: {sorted(unknown)}")
        players = []
        for p in base:
            p = {**p, **over.get(p["id"], {})}
            if "track" not in p:
                if "at" not in p:
                    raise PipelineError(f"{L['id']}: player {p['id']} has no 'at' or 'track'")
                p["track"] = default_track(p, L.get("protection", "pass"))
            players.append(p)
    else:
        players = [dict(p) for p in L["players"]]

    out_players = []
    for p in players:
        q = {k: p[k] for k in ("id", "label", "side", "role", "track") if k in p}
        for k in ("key", "then"):
            if p.get(k):
                q[k] = p[k]
        if p.get("small") or p.get("group") in ("ol", "de", "dt"):
            q["small"] = True
        if "route" in p:
            q["path"] = {"until": p["route"], "kind": "route"}
        if "path" in p:
            q["path"] = p["path"]
        out_players.append(q)

    # The snap: the ball reaches a shotgun quarterback in about 0.3 seconds.
    qb = next(p for p in out_players if p["id"] == "QB")
    snap = 0.3 if qb["track"][0][2] < -3 else 0.05
    branches = {}
    for b, v in L["branches"].items():
        throws = v.get("throws") or ([v["throw"]] if v.get("throw") else [])
        holders = [[-99, "C"], [snap, "QB"]] + [list(h) for h in v.get("holders", [])]
        holders += [[t["arrive"], t["to"]] for t in throws if not t.get("incomplete")]
        holders.sort(key=lambda h: h[0])
        branches[b] = {"label": v["label"], "throws": throws, "holders": holders, "snap": snap}

    areas = list(L.get("areas", []))
    if L.get("hole"):
        areas.append(L["hole"])

    reviewed = bool(L.get("reviewed"))
    lesson = dict(L["lesson"])
    lesson["note"] = (lesson.get("note") or NOTE) + ("" if reviewed else UNREVIEWED)
    keep = ("id", "title", "offense", "defense", "side", "kind", "concepts", "terms", "question", "setup",
            "options", "answer", "view", "splitStep", "staticPaths", "focusX", "zonesFrom", "eyes",
            "zones", "man", "labels", "branchQuestion", "branchOrder", "steps")
    out = {k: L[k] for k in keep if k in L}
    out.update(players=out_players, branches=branches, areas=areas, lesson=lesson, reviewed=reviewed)
    out.setdefault("view", [-9.5, 24])
    out.setdefault("zonesFrom", 0.45)
    out.setdefault("zones", [])
    out.setdefault("terms", [])
    return out


# --------------------------------------------------------------------------- check
def pos_at(tr, t):
    if t <= tr[0][0]:
        return tr[0][1], tr[0][2]
    for a, b in zip(tr, tr[1:]):
        if t <= b[0]:
            k = (t - a[0]) / ((b[0] - a[0]) or 1)
            return a[1] + (b[1] - a[1]) * k, a[2] + (b[2] - a[2]) * k
    return tr[-1][1], tr[-1][2]


def track_of(p, b):
    return p["track"] + (p.get("then", {}).get(b) or [])


OL = {"LT", "LG", "C", "RG", "RT"}


def step_time(s, b):
    return s["t"] if isinstance(s["t"], (int, float)) else s["t"].get(b)


def football_checks(c, b, byid, bad):
    """Rules of football and plain physics that a drawing can get wrong.

    Offense moves toward +y. Each check here caught a real mistake once."""
    br = c["branches"][b]
    holders = br["holders"]
    times = [t for t in (step_time(s, b) for s in c["steps"]) if t is not None]
    if not times:
        return
    end = max(times)
    at = lambda pid, t: pos_at(track_of(byid[pid], b), t)
    dist = lambda p, q: math.hypot(p[0] - q[0], p[1] - q[1])

    def holder_at(t):
        h = [x for x in holders if x[0] <= t + 1e-9]
        return h[-1][1] if h else None

    # The ball carrier: a defender returns a turnover toward the offense's goal,
    # and nobody runs straight through an opponent and carries on.
    for i, (t, hid) in enumerate(holders):
        if hid == "C" or hid not in byid:
            continue
        until = holders[i + 1][0] if i + 1 < len(holders) else end
        if byid[hid]["side"] == "def" and at(hid, until)[1] > at(hid, t)[1] + 0.5:
            bad(f"[{b}] {hid} has the ball after a turnover but runs toward his own goal line")
        tt = t
        while tt <= until - 0.3:
            here = at(hid, tt)
            hit = next((q["id"] for q in c["players"] if q["side"] != byid[hid]["side"]
                        and dist(here, at(q["id"], tt)) < 0.6), None)
            if hit and dist(here, at(hid, until)) > 2.5:
                bad(f"[{b}] ball carrier {hid} runs straight through {hit} at t={tt:.1f}")
                break
            tt += 0.1

    # Passes: thrown from behind the line, one forward pass, no linemen downfield.
    forward = 0
    for th in br["throws"]:
        thrower = holder_at(th["release"])
        if thrower not in byid or th["to"] not in byid:
            continue
        s, e = at(thrower, th["release"]), at(th["to"], th["arrive"])
        if e[1] <= s[1]:
            continue
        forward += 1
        if s[1] > 0.3:
            bad(f"[{b}] forward pass thrown from {s[1]:.1f} yards past the line")
        if e[1] > 1:
            for o in OL & set(byid):
                if at(o, th["release"])[1] > 1.0:
                    bad(f"[{b}] lineman {o} is {at(o, th['release'])[1]:.1f} yards downfield when the pass is "
                        f"thrown (ineligible man downfield)")
    if forward > 1:
        bad(f"[{b}] {forward} forward passes on one play")

    # At the snap: at most one man in motion, and he can't be heading for the line.
    movers = [p["id"] for p in c["players"] if p["side"] == "off"
              and dist(at(p["id"], -0.15), at(p["id"], 0)) > 0.05]
    if len(movers) > 1:
        bad(f"[{b}] {len(movers)} offensive players moving at the snap: {movers}")
    for pid in movers:
        if at(pid, 0)[1] - at(pid, -0.15)[1] > 0.075:
            bad(f"[{b}] {pid} is moving toward the line at the snap (illegal motion)")

    # Left and right in a role mean the left and right of the picture.
    for p in c["players"]:
        role = (p.get("role") or "").lower()
        x = at(p["id"], 0)[0]
        if (role.startswith("left") and x > 27.5) or (role.startswith("right") and x < 25.8):
            bad(f"{p['id']}: role says '{role.split()[0]}' but he starts at x={x:.1f}")

    # Teammates drawn on top of each other for a while (the quarterback under
    # center, or behind him on a sneak, is fine).
    ids = [p["id"] for p in c["players"]]
    run, tt = {}, min(-2.0, min(k[0] for p in c["players"] for k in p["track"]))
    while tt <= end:
        pts = {i: at(i, tt) for i in ids}
        for x in range(len(ids)):
            for y in range(x + 1, len(ids)):
                a, z = ids[x], ids[y]
                if byid[a]["side"] != byid[z]["side"] or {a, z} == {"C", "QB"}:
                    continue
                if dist(pts[a], pts[z]) < 0.45:
                    run[a, z] = run.get((a, z), 0) + 1
                    if run[a, z] == 4:
                        bad(f"[{b}] {a} and {z} are drawn on top of each other around t={tt:.1f}")
                else:
                    run[a, z] = 0
        tt += 0.1

    # "A gain of about N" in the result should match where the ball ends up.
    txt = next((s["text"] if isinstance(s["text"], str) else s["text"].get(b)
                for s in c["steps"] if step_time(s, b) == end), "") or ""
    m = re.search(r"\b(gain|loss) of (about )?(\d+)", txt)
    hid = holder_at(end)
    if m and hid in byid and byid[hid]["side"] == "off":
        said = int(m.group(3)) * (1 if m.group(1) == "gain" else -1)
        drawn = at(hid, end)[1]
        if abs(drawn - said) > 3:
            bad(f"[{b}] the result says '{m.group(0)}' but {hid} ends {drawn:+.0f} yards from the line")


def check_lesson(c, glossary, problems):
    lid = c["id"]

    def bad(msg):
        problems.append(f"{lid}: {msg}")

    for k in ("title", "offense", "defense", "side", "kind", "concepts", "question", "options", "answer",
              "steps", "branches", "branchOrder", "lesson"):
        if k not in c:
            bad(f"missing '{k}'")
    if problems and problems[-1].startswith(f"{lid}: missing"):
        return
    if c["side"] not in ("offense", "defense"):
        bad("side must be 'offense' or 'defense'")
    if c["kind"] not in ("core", "adjust", "situation", "formation", "quiz"):
        bad("kind must be core, adjust, situation, formation or quiz")
    ids = [p["id"] for p in c["players"]]
    if len(ids) != len(set(ids)):
        bad("duplicate player ids")
    byid = {p["id"]: p for p in c["players"]}
    off = [p for p in c["players"] if p["side"] == "off"]
    dfn = [p for p in c["players"] if p["side"] == "def"]
    if len(off) != 11 or len(dfn) != 11:
        bad(f"needs 11 a side, has {len(off)} offense and {len(dfn)} defense")
    y0, y1 = c["view"]
    branches = c["branchOrder"]
    if set(branches) != set(c["branches"]):
        bad("branchOrder and branches don't match")
    if "splitStep" in c and not (isinstance(c["splitStep"], int) and 0 <= c["splitStep"] < len(c["steps"])):
        bad("splitStep must be the index of one of the steps")

    for b in branches:
        at0 = {p["id"]: pos_at(track_of(p, b), 0) for p in c["players"]}
        on_line = [i for i in at0 if byid[i]["side"] == "off" and at0[i][1] >= -1.2]
        if len(on_line) != 7:
            bad(f"[{b}] {len(on_line)} offensive players on the line at the snap (needs 7): {on_line}")
        if any(at0[i][1] >= -0.4 for i in at0 if byid[i]["side"] == "off"):
            bad(f"[{b}] an offensive player is past the line at the snap")
        if any(at0[i][1] <= 0.3 for i in at0 if byid[i]["side"] == "def"):
            bad(f"[{b}] a defender is offside at the snap")
        for p in c["players"]:
            tr = track_of(p, b)
            for a, z in zip(tr, tr[1:]):
                if z[0] <= a[0]:
                    bad(f"[{b}] {p['id']}: track times must increase ({a[0]} then {z[0]})")
                    break
                d = math.hypot(z[1] - a[1], z[2] - a[2])
                if d / (z[0] - a[0]) > MAX_SPEED:
                    bad(f"[{b}] {p['id']}: {d / (z[0] - a[0]):.1f} yd/s between t={a[0]} and t={z[0]} is too fast")
            for k in tr:
                if not (-1 <= k[1] <= FIELD_W + 1) or not (y0 <= k[2] <= y1):
                    bad(f"[{b}] {p['id']}: point {k[1:]} is off the drawing")
                    break
            path = p.get("path")
            if path and path["kind"] not in ("route", "carry", "block", "rush", "drop", "motion"):
                bad(f"{p['id']}: unknown path kind {path['kind']}")
        br = c["branches"][b]
        holders = br["holders"]
        for h in holders:
            if h[1] not in byid:
                bad(f"[{b}] ball holder {h[1]} isn't a player")
        for t in br["throws"]:
            if t["to"] not in byid:
                bad(f"[{b}] throw to unknown player {t['to']}")
                continue
            if not t["release"] < t["arrive"]:
                bad(f"[{b}] throw must arrive after release")
                continue
            holder = [h for h in holders if h[0] <= t["release"]][-1][1]
            sx, sy = pos_at(track_of(byid[holder], b), t["release"])
            ex, ey = pos_at(track_of(byid[t["to"]], b), t["arrive"])
            v = math.hypot(ex - sx, ey - sy) / (t["arrive"] - t["release"])
            if not BALL_SPEED[0] <= v <= BALL_SPEED[1]:
                bad(f"[{b}] pass to {t['to']} travels at {v:.0f} yd/s (expected {BALL_SPEED[0]}-{BALL_SPEED[1]})")
        for h0, h1 in zip(holders, holders[1:]):
            if h0[1] == "C" or h0[1] == h1[1] or any(abs(t["arrive"] - h1[0]) < 1e-9 for t in br["throws"]):
                continue
            ax, ay = pos_at(track_of(byid[h0[1]], b), h1[0])
            bx, by = pos_at(track_of(byid[h1[1]], b), h1[0])
            if math.hypot(ax - bx, ay - by) > 2.5:
                bad(f"[{b}] handoff {h0[1]}->{h1[1]} at t={h1[0]}: players are {math.hypot(ax - bx, ay - by):.1f} yd apart")
        football_checks(c, b, byid, bad)
        last = -99
        for s in c["steps"]:
            t = s["t"] if isinstance(s["t"], (int, float)) else s["t"].get(b)
            if t is None:
                bad(f"step '{s['title']}' has no time for branch {b}")
                continue
            if t < last:
                bad(f"[{b}] step '{s['title']}' goes back in time")
            last = t
            txt = s["text"] if isinstance(s["text"], str) else s["text"].get(b)
            if not txt:
                bad(f"step '{s['title']}' has no text for branch {b}")
    if len(c["steps"]) < 3:
        bad("needs at least 3 steps")
    opts = c["options"]
    if not 2 <= len(opts) <= 4:
        bad("needs 2 to 4 options")
    if c["answer"] not in [o["id"] for o in opts]:
        bad("answer isn't one of the options")
    for o in opts:
        if not o.get("why"):
            bad(f"option {o['id']} needs a 'why'")
        if o.get("player") and o["player"] not in byid:
            bad(f"option {o['id']} points at unknown player {o['player']}")
    if c.get("eyes") and c["eyes"]["target"] not in byid:
        bad("eyes target isn't a player")
    for m in c.get("man", []):
        if m["def"] not in byid or m["off"] not in byid:
            bad(f"man pairing {m} names an unknown player")
    stat_ids = {s["id"] for s in STATS}
    for r in c["lesson"].get("related", []):
        if r["id"] not in stat_ids:
            bad(f"related stat {r['id']} doesn't exist")
    for term in c.get("terms", []):
        if term not in glossary:
            bad(f"glossary has no term '{term}'")


def load_all():
    formations = load(SRC / "formations.json")
    glossary = {t["id"] for t in load(GLOSSARY)["terms"]}
    order = load(SRC / "order.json")["order"]
    sources = {p.stem: load(p) for p in sorted(LESSONS.glob("*.json"))}
    problems = []
    compiled = {}
    for lid, src in sources.items():
        if src.get("id") != lid:
            problems.append(f"{lid}.json: 'id' must match the file name")
            continue
        try:
            compiled[lid] = compile_lesson(src, formations)
        except (KeyError, TypeError) as e:
            problems.append(f"{lid}: can't compile ({type(e).__name__}: {e})")
            continue
        except PipelineError as e:
            problems.append(str(e))
            continue
        check_lesson(compiled[lid], glossary, problems)
    if len(order) != len(set(order)):
        problems.append("order.json lists a lesson twice")
    for lid in order:
        if lid not in sources:
            problems.append(f"order.json lists {lid}, which has no lesson file")
    for lid in sources:
        if lid not in order:
            problems.append(f"{lid} isn't in order.json")
    for a, b in zip(order, order[1:]):
        if a in compiled and b in compiled:
            shared = set(compiled[a]["concepts"]) & set(compiled[b]["concepts"])
            if shared:
                problems.append(f"order.json: {a} and {b} are back to back and share {sorted(shared)}")
    return order, compiled, problems


# --------------------------------------------------------------------------- release
def listing(c, date):
    return {**{k: c[k] for k in LIST_FIELDS}, "date": date}


def release(today):
    cfg = config()
    start = dt.date.fromisoformat(cfg["start"])
    order, compiled, problems = load_all()
    if problems:
        # The separate 'check' job goes red for these. Here, keep the site going:
        # don't release anything new, but keep serving what's out.
        print("::error::Play lessons have problems; no new lesson released today:\n  " + "\n  ".join(problems))
        compiled = {k: v for k, v in compiled.items() if not any(p.startswith(k + ":") for p in problems)}

    index_path = OUT / "index.json"
    state = load(index_path) if index_path.exists() else {"plays": []}
    released = [p for p in state["plays"] if p["id"] in compiled]
    done = {p["id"] for p in released}
    iso = today.isoformat()
    already = any(p["date"] == iso for p in released)
    if not problems and today >= start and is_release_day(today) and not already:
        queue = [i for i in order if i not in done and i in compiled]
        pick = next((i for i in queue if compiled[i]["reviewed"]), queue[0] if queue else None)
        if pick:
            released.append(listing(compiled[pick], iso))
            print(f"  released play lesson {pick}" + ("" if compiled[pick]["reviewed"] else " (not yet reviewed)"))
        else:
            print("::error::The play lesson queue is empty; nothing released today.")

    released = [{**listing(compiled[p["id"]], p["date"])} for p in released]
    left = [i for i in order if i not in {p["id"] for p in released} and i in compiled]
    if 0 < len(left) < 14 or (not left and today >= start):
        print(f"::warning::Only {len(left)} play lessons left in the queue. Write more in pipeline/plays/lessons/.")
    nxt = None
    if left:
        d = max(today + dt.timedelta(days=1), start)
        while not is_release_day(d):
            d += dt.timedelta(days=1)
        nxt = d.isoformat()

    ids = {p["id"] for p in released}
    for p in released:
        write_json(OUT / f"{p['id']}.json", compiled[p["id"]])
    for old in OUT.glob("*.json"):  # never leak unreleased lessons
        if old.stem != "index" and old.stem not in ids:
            old.unlink()
    write_json(index_path, {"start": cfg["start"], "next_release": nxt, "plays": released})
    print(f"  {len(released)} play lessons released, {len(left)} queued")


def preview():
    order, compiled, problems = load_all()
    shutil.rmtree(PREVIEW, ignore_errors=True)
    for lid, c in compiled.items():
        write_json(PREVIEW / f"{lid}.json", c)
    write_json(PREVIEW / "index.json", {"plays": [listing(compiled[i], None) for i in order if i in compiled],
                                        "problems": problems})
    print(f"  {len(compiled)} lessons written to {PREVIEW.relative_to(build.ROOT)}; open #/review on the local site")
    if problems:
        print("  problems:\n  " + "\n  ".join(problems))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["check", "release", "preview"])
    ap.add_argument("--date", help="Release date, YYYY-MM-DD (default: today, US Central)")
    args = ap.parse_args()
    if args.command == "check":
        order, compiled, problems = load_all()
        if problems:
            raise PipelineError("play lessons have problems:\n  " + "\n  ".join(problems))
        print(f"  {len(compiled)} lessons OK")
    elif args.command == "release":
        today = dt.date.fromisoformat(args.date) if args.date else dt.datetime.now(build.TZ).date()
        release(today)
    else:
        preview()


if __name__ == "__main__":
    try:
        main()
    except PipelineError as e:
        print(f"\nPLAYS FAILED: {e}\n", file=sys.stderr)
        sys.exit(2)
