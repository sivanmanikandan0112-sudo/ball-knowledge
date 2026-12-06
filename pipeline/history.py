#!/usr/bin/env python3
"""Ball Knowledge history: every stat, every past season it can be measured.

Past seasons never change, so this runs locally (not in the daily workflow) and
its output is committed to pipeline/history/<stat_id>.json. The daily build
copies the history of released stats into site/data/history/.

How far back a stat goes depends on its source:
  play-by-play and player stats  1999 onward (some columns start later, e.g. air yards 2006)
  Next Gen Stats                 2016 onward
  FTN charting                   2022 onward
A season is kept only if the stat has real data that year: at least 8 qualifiers,
values that vary, and not mostly empty inputs (see usable()). FIRST_SEASON below
pins stats whose inputs exist earlier but aren't trustworthy yet.

Usage:
  python pipeline/history.py                 # all past seasons, all stats
  python pipeline/history.py --from 2015 --to 2017
  python pipeline/history.py --stats qb_deep_accuracy,off_pace
"""

import argparse
import json
import sys
import urllib.request
import shutil
import tempfile
import os
from pathlib import Path

import pandas as pd

import build
from build import PipelineError, SCHEMA, check_schema, compute_all, dataset_urls, finalize
from stats_def import STATS

HIST = build.ROOT / "pipeline" / "history"
HCACHE = build.CACHE / "history"
EARLIEST = 1999
FTN_FIRST = 2022
SHARED = ("ngs_passing", "ngs_receiving", "ngs_rushing", "players")

# Franchise ids, so a team's line runs unbroken through relocations.
FRANCHISE = {"OAK": "LV", "SD": "LAC", "STL": "LA"}

# Stats whose inputs exist before they can be trusted. Filled in after reviewing
# the league-average trend for each stat (see --report).
FIRST_SEASON = {
    # Before 2009 the play-by-play mostly records the intended receiver only on
    # completions, which inflates every per-target stat (EPA per target ~1.0).
    **{k: 2009 for k in (
        "te_chain_mover", "wr_epa_target", "te_epa_target", "wr_racr", "rb_target_share",
        "wr_third_down_share", "te_third_down_share", "te_rz_share", "wr_deep_target_rate",
        "wr_middle_share")},
    # QB hits aren't recorded consistently before 2006 (sack "conversion" tops 100%).
    **{k: 2006 for k in ("ol_hit_rate", "dl_qb_hits", "lb_qb_hits_pg", "dl_hit_share",
                         "dl_sack_conversion", "db_blitz_hits_pg")},
    "dl_run_stuffs": 2008,            # tackle-for-loss credits are patchy before 2008
    "lb_tfl_pg": 2012, "db_tfl_pg": 2012,  # official TFL totals in player stats start in 2012
    "def_yac_allowed": 2006,          # yards after catch starts in 2006
    "no_huddle_rate": 2006,           # barely recorded before 2006
    "off_pace": 2000,                 # 1999 game clock data is unreliable
    # FTN's first charting season (2022) flagged these very differently.
    "ol_qb_fault_share": 2023, "contested_catch_rate": 2023,
}


def fetch(name, url):
    """Download once and keep: past seasons don't change."""
    HCACHE.mkdir(parents=True, exist_ok=True)
    dest = HCACHE / f"{name}.parquet"
    if dest.exists():
        return dest
    print(f"  downloading {name} ...", flush=True)
    req = urllib.request.Request(url, headers={"User-Agent": "ball-knowledge-pipeline"})
    try:
        with urllib.request.urlopen(req, timeout=180) as r, tempfile.NamedTemporaryFile(
            dir=HCACHE, delete=False
        ) as tmp:
            shutil.copyfileobj(r, tmp, 1 << 20)
    except Exception as e:
        raise PipelineError(f"Could not download {name} from {url}: {e}")
    os.replace(tmp.name, dest)
    return dest


def load_shared(current):
    frames = {}
    for name, url in dataset_urls(current).items():
        if name in SHARED:
            path = build.download(name, url, False)
            check_schema(name, path)
            frames[name] = pd.read_parquet(path, columns=SCHEMA[name])
    return frames


def load_season(season, shared):
    frames = dict(shared)
    frames["ftn"] = None
    for name, url in dataset_urls(season).items():
        if name in SHARED or (name == "ftn" and season < FTN_FIRST):
            continue
        path = fetch(f"{name}_{season}", url)
        check_schema(name, path)
        frames[name] = pd.read_parquet(path, columns=SCHEMA[name])
    return frames


def usable(stat, rows):
    if len(rows) < 8:
        return False
    vals = pd.Series([r["value"] for r in rows])
    if vals.nunique() < 3:
        return False
    # Inputs that weren't recorded show up as zeros everywhere.
    if (vals == 0).mean() > 0.95:
        return False
    return True


def season_rows(stat, rows):
    team = stat["entity"] == "team"
    out = []
    for r in rows:
        rid = FRANCHISE.get(r["id"], r["id"]) if team else r["id"]
        out.append([rid, r["name"], r["team"], r["pos"], r["value"], r["sample"], r["rank"], r["pct"],
                    r.get("count")])
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--from", dest="start", type=int, default=EARLIEST)
    ap.add_argument("--to", dest="end", type=int)
    ap.add_argument("--stats", help="Comma-separated stat ids (default: all)")
    ap.add_argument("--report", action="store_true", help="Print league average by season per stat")
    args = ap.parse_args()

    import datetime as dt
    current = build.default_season(dt.date.today())
    end = args.end or current - 1
    wanted = [s for s in STATS if not args.stats or s["id"] in args.stats.split(",")]
    shared = load_shared(current)
    HIST.mkdir(parents=True, exist_ok=True)

    hist = {}
    for s in wanted:
        p = HIST / f"{s['id']}.json"
        hist[s["id"]] = json.loads(p.read_text()) if p.exists() else {"id": s["id"], "seasons": {}}

    for season in range(args.start, end + 1):
        print(f"season {season}", flush=True)
        f = load_season(season, shared)
        out, week = compute_all(f, season)
        kept = 0
        for s in wanted:
            seasons = hist[s["id"]]["seasons"]
            seasons.pop(str(season), None)
            if season < FIRST_SEASON.get(s["id"], 0) or s["id"] not in out:
                continue
            rows, avg = finalize(s, out[s["id"]])
            if not usable(s, rows):
                continue
            seasons[str(season)] = {"week": week, "avg": avg, "rows": season_rows(s, rows)}
            kept += 1
        print(f"  {kept}/{len(wanted)} stats measurable", flush=True)

    cols = ["id", "name", "team", "pos", "value", "sample", "rank", "pct", "count"]
    for sid, h in hist.items():
        h["cols"] = cols
        h["seasons"] = dict(sorted(h["seasons"].items()))
        (HIST / f"{sid}.json").write_text(json.dumps(h, separators=(",", ":"), ensure_ascii=False))

    if args.report:
        for sid, h in hist.items():
            line = " ".join(f"{y[2:]}:{v['avg']:.3g}" for y, v in h["seasons"].items())
            print(f"{sid:24s} {line}")


if __name__ == "__main__":
    try:
        main()
    except PipelineError as e:
        print(f"\nHISTORY FAILED: {e}\n", file=sys.stderr)
        sys.exit(2)
