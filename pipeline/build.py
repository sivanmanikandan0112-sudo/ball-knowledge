#!/usr/bin/env python3
"""Ball Knowledge data pipeline.

Downloads nflverse datasets, checks their columns, computes every stat in
stats_def.py and writes small JSON files into site/data/:

  site/data/meta.json            build time, season, week, sources
  site/data/stats/index.json     stat definitions (no rows)
  site/data/stats/<id>.json      one leaderboard per stat
  site/data/days/<date>.json     the daily question + a snapshot of that stat
  site/data/days/index.json      list of past days (for the archive)

Nothing is written unless every dataset passes its schema check, so the live
site keeps its last good data when nflverse changes something.

Usage:
  python pipeline/build.py                 # today's card, current season
  python pipeline/build.py --date 2026-12-07
  python pipeline/build.py --refresh       # ignore the download cache
"""

import argparse
import datetime as dt
import json
import os
import random
import sys
import tempfile
import urllib.request
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import pyarrow.parquet as pq

from stats_def import GROUPS, SOURCES, STATS

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / "pipeline" / ".cache"
OUT = ROOT / "site" / "data"
TZ = ZoneInfo("America/New_York")

NFLVERSE = "https://github.com/nflverse/nflverse-data/releases/download"

# Next Gen Stats uses a few abbreviations that differ from nflverse play-by-play.
TEAM_ALIASES = {"LAR": "LA", "JAC": "JAX", "WSH": "WAS", "OAK": "LV", "SD": "LAC", "STL": "LA"}


def dataset_urls(season):
    return {
        "pbp": f"{NFLVERSE}/pbp/play_by_play_{season}.parquet",
        "ftn": f"{NFLVERSE}/ftn_charting/ftn_charting_{season}.parquet",
        "ngs_passing": f"{NFLVERSE}/nextgen_stats/ngs_passing.parquet",
        "ngs_receiving": f"{NFLVERSE}/nextgen_stats/ngs_receiving.parquet",
        "ngs_rushing": f"{NFLVERSE}/nextgen_stats/ngs_rushing.parquet",
        "players": f"{NFLVERSE}/players/players.parquet",
    }


# Every column the pipeline reads. If nflverse renames or drops one, the build
# stops here with a clear message instead of publishing wrong numbers.
SCHEMA = {
    "pbp": [
        "game_id", "play_id", "season_type", "week", "posteam", "defteam", "play_type",
        "down", "ydstogo", "wp", "half_seconds_remaining", "xpass", "pass", "no_huddle",
        "qb_dropback", "qb_scramble", "qb_spike", "pass_attempt", "sack", "complete_pass",
        "epa", "success", "id", "passer_player_id", "receiver_player_id", "rusher_player_id",
    ],
    "ftn": [
        "nflverse_game_id", "nflverse_play_id", "week", "is_motion", "is_play_action",
        "is_screen_pass", "is_rpo", "is_interception_worthy", "is_catchable_ball",
        "is_contested_ball", "is_created_reception", "is_drop", "n_blitzers",
    ],
    "ngs_passing": [
        "season", "season_type", "week", "player_gsis_id", "player_display_name",
        "player_position", "team_abbr", "attempts", "avg_time_to_throw", "aggressiveness",
        "avg_air_yards_to_sticks", "completion_percentage_above_expectation",
    ],
    "ngs_receiving": [
        "season", "season_type", "week", "player_gsis_id", "player_display_name",
        "player_position", "team_abbr", "targets", "receptions", "avg_separation",
        "avg_cushion", "avg_yac_above_expectation", "percent_share_of_intended_air_yards",
    ],
    "ngs_rushing": [
        "season", "season_type", "week", "player_gsis_id", "player_display_name",
        "player_position", "team_abbr", "rush_attempts", "rush_yards_over_expected_per_att",
        "percent_attempts_gte_eight_defenders", "avg_time_to_los", "efficiency",
    ],
    "players": ["gsis_id", "display_name", "position", "latest_team"],
}


class PipelineError(Exception):
    pass


# --------------------------------------------------------------------------
# Download + schema
# --------------------------------------------------------------------------

def download(name, url, refresh):
    CACHE.mkdir(parents=True, exist_ok=True)
    dest = CACHE / f"{name}.parquet"
    fresh = dest.exists() and (dt.datetime.now().timestamp() - dest.stat().st_mtime) < 6 * 3600
    if fresh and not refresh:
        return dest
    print(f"  downloading {name} ...", flush=True)
    req = urllib.request.Request(url, headers={"User-Agent": "ball-knowledge-pipeline"})
    try:
        with urllib.request.urlopen(req, timeout=120) as r, tempfile.NamedTemporaryFile(
            dir=CACHE, delete=False
        ) as tmp:
            while True:
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                tmp.write(chunk)
    except Exception as e:  # network errors, 404 when a season file doesn't exist yet
        raise PipelineError(f"Could not download {name} from {url}: {e}")
    os.replace(tmp.name, dest)
    return dest


def check_schema(name, path):
    cols = set(pq.read_schema(path).names)
    missing = [c for c in SCHEMA[name] if c not in cols]
    if missing:
        raise PipelineError(
            f"SCHEMA CHANGE in '{name}': missing column(s) {missing}. "
            f"nflverse may have renamed them. Update SCHEMA and the stat code in "
            f"pipeline/build.py before publishing."
        )


def load_all(season, refresh):
    frames = {}
    for name, url in dataset_urls(season).items():
        path = download(name, url, refresh)
        check_schema(name, path)
        frames[name] = pd.read_parquet(path, columns=SCHEMA[name])
    return frames


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------

def player_lookup(players):
    p = players.dropna(subset=["gsis_id"]).set_index("gsis_id")
    return p["display_name"].to_dict(), p["position"].to_dict()


def last_team(df, id_col, team_col="posteam"):
    """Most recent team a player appeared for in the play-by-play."""
    d = df.dropna(subset=[id_col]).sort_values(["week", "play_id"])
    return d.groupby(id_col)[team_col].last().to_dict()


def player_rows(agg, names, positions, teams):
    agg = agg.reset_index().rename(columns={agg.index.name or "index": "id"})
    agg["name"] = agg["id"].map(names)
    agg["pos"] = agg["id"].map(positions)
    agg["team"] = agg["id"].map(teams)
    return agg.dropna(subset=["name"])


def ngs_rows(ngs, season, value_col, sample_col, scale=1.0):
    d = ngs[(ngs.season == season) & (ngs.season_type == "REG") & (ngs.week == 0)]
    d = d.dropna(subset=[value_col])
    d = d[d[sample_col] > 0]
    return pd.DataFrame({
        "id": d.player_gsis_id,
        "name": d.player_display_name,
        "pos": d.player_position,
        "team": d.team_abbr.replace(TEAM_ALIASES),
        "value": d[value_col].astype(float) * scale,
        "sample": d[sample_col].astype(int),
    })


def compute_all(f, season):
    pbp = f["pbp"]
    pbp = pbp[pbp.season_type == "REG"].copy()
    if pbp.empty:
        raise PipelineError(f"No regular-season play-by-play for {season} yet.")
    week = int(pbp.week.max())
    names, positions = player_lookup(f["players"])

    ftn = f["ftn"].rename(columns={"nflverse_game_id": "game_id", "nflverse_play_id": "play_id"})
    ftn = ftn.drop(columns=["week"])
    pbp["play_id"] = pbp["play_id"].astype("int64")
    ftn["play_id"] = ftn["play_id"].astype("int64")
    fp = pbp.merge(ftn, on=["game_id", "play_id"], how="inner")
    if len(fp) < 0.5 * len(pbp[pbp.play_type.isin(["pass", "run"])]):
        raise PipelineError(
            f"FTN charting only matched {len(fp)} plays; the join keys may have changed."
        )

    plays = pbp[pbp.play_type.isin(["pass", "run"])]
    dropbacks = pbp[(pbp.qb_dropback == 1) & (pbp.qb_spike != 1)]
    rushes = pbp[(pbp.play_type == "run") & (pbp.qb_scramble != 1) & pbp.rusher_player_id.notna()]
    fplays = fp[fp.play_type.isin(["pass", "run"])]
    fdrop = fp[(fp.qb_dropback == 1) & (fp.qb_spike != 1)]
    fatt = fp[(fp.pass_attempt == 1) & (fp.sack != 1)]
    ftargets = fatt[fatt.receiver_player_id.notna()]

    passer_team = last_team(pbp, "passer_player_id")
    dropback_team = last_team(dropbacks, "id")
    rec_team = last_team(pbp, "receiver_player_id")
    rush_team = last_team(pbp, "rusher_player_id")

    qb_min = max(50, 15 * week)        # dropbacks / attempts
    rec_min = max(15, 3 * week)        # catchable targets
    contested_min = max(5, week)       # contested targets
    created_min = max(10, 2 * week)    # receptions
    rush_min = max(25, 6 * week)       # carries

    out = {}

    # --- Next Gen Stats (season rows, NGS's own qualifiers)
    ngs_p, ngs_r, ngs_ru = f["ngs_passing"], f["ngs_receiving"], f["ngs_rushing"]
    out["time_to_throw"] = ngs_rows(ngs_p, season, "avg_time_to_throw", "attempts")
    out["aggressiveness"] = ngs_rows(ngs_p, season, "aggressiveness", "attempts")
    out["air_yards_to_sticks"] = ngs_rows(ngs_p, season, "avg_air_yards_to_sticks", "attempts")
    out["cpoe"] = ngs_rows(ngs_p, season, "completion_percentage_above_expectation", "attempts")
    out["separation"] = ngs_rows(ngs_r, season, "avg_separation", "targets")
    out["cushion"] = ngs_rows(ngs_r, season, "avg_cushion", "targets")
    out["yac_oe"] = ngs_rows(ngs_r, season, "avg_yac_above_expectation", "receptions")
    out["air_yards_share"] = ngs_rows(ngs_r, season, "percent_share_of_intended_air_yards", "targets")
    out["ryoe"] = ngs_rows(ngs_ru, season, "rush_yards_over_expected_per_att", "rush_attempts")
    out["stacked_box_rate"] = ngs_rows(ngs_ru, season, "percent_attempts_gte_eight_defenders", "rush_attempts")
    out["time_to_los"] = ngs_rows(ngs_ru, season, "avg_time_to_los", "rush_attempts")
    out["rush_efficiency"] = ngs_rows(ngs_ru, season, "efficiency", "rush_attempts")

    # --- Play-by-play
    g = dropbacks.dropna(subset=["id", "epa"]).groupby("id")
    a = pd.DataFrame({"value": g.epa.mean(), "sample": g.size()})
    a = a[a["sample"] >= qb_min]
    out["epa_dropback"] = player_rows(a, names, positions, dropback_team)

    g = rushes.dropna(subset=["epa"]).groupby("rusher_player_id")
    a = pd.DataFrame({"value": g.success.mean() * 100, "sample": g.size()})
    a = a[a["sample"] >= rush_min]
    out["rush_success"] = player_rows(a, names, positions, rush_team)

    # --- FTN charting, players
    g = fatt.dropna(subset=["passer_player_id"]).groupby("passer_player_id")
    a = pd.DataFrame({
        "value": g.is_interception_worthy.mean() * 100,
        "sample": g.size(),
        "count": g.is_interception_worthy.sum(),
    })
    a = a[a["sample"] >= qb_min]
    out["int_worthy_rate"] = player_rows(a, names, positions, passer_team)

    catchable = ftargets[ftargets.is_catchable_ball == True]  # noqa: E712
    g = catchable.groupby("receiver_player_id")
    a = pd.DataFrame({"value": g.is_drop.mean() * 100, "sample": g.size(), "count": g.is_drop.sum()})
    a = a[a["sample"] >= rec_min]
    out["drop_rate"] = player_rows(a, names, positions, rec_team)

    contested = ftargets[ftargets.is_contested_ball == True]  # noqa: E712
    g = contested.groupby("receiver_player_id")
    a = pd.DataFrame({"value": g.complete_pass.mean() * 100, "sample": g.size(), "count": g.complete_pass.sum()})
    a = a[a["sample"] >= contested_min]
    out["contested_catch_rate"] = player_rows(a, names, positions, rec_team)

    catches = ftargets[ftargets.complete_pass == 1]
    g = catches.groupby("receiver_player_id")
    a = pd.DataFrame({"value": g.is_created_reception.sum().astype(float), "sample": g.size()})
    a = a[a["sample"] >= created_min]
    out["created_receptions"] = player_rows(a, names, positions, rec_team)

    # --- Teams
    def team_rate(df, team_col, flag, sample_min=1):
        g = df.dropna(subset=[team_col]).groupby(team_col)
        a = pd.DataFrame({"value": g[flag].mean() * 100, "sample": g.size()})
        a = a[a["sample"] >= sample_min].reset_index().rename(columns={team_col: "id"})
        a["team"] = a["id"]
        a["name"] = a["id"]
        a["pos"] = None
        return a

    out["motion_rate"] = team_rate(fplays, "posteam", "is_motion")
    out["play_action_rate"] = team_rate(fdrop, "posteam", "is_play_action")
    out["screen_rate"] = team_rate(fdrop, "posteam", "is_screen_pass")
    out["rpo_rate"] = team_rate(fplays, "posteam", "is_rpo")
    fdrop_b = fdrop.assign(blitz=(fdrop.n_blitzers > 0))
    out["blitz_rate"] = team_rate(fdrop_b, "defteam", "blitz")
    out["no_huddle_rate"] = team_rate(plays, "posteam", "no_huddle")

    neutral = plays[
        plays.down.isin([1, 2]) & plays.wp.between(0.2, 0.8)
        & (plays.half_seconds_remaining > 120) & plays.xpass.notna()
    ]
    g = neutral.groupby("posteam")
    a = pd.DataFrame({"value": (g["pass"].mean() - g.xpass.mean()) * 100, "sample": g.size()})
    a = a.reset_index().rename(columns={"posteam": "id"})
    a["team"] = a["id"]; a["name"] = a["id"]; a["pos"] = None
    out["proe"] = a

    fourth = pbp[
        (pbp.down == 4) & (pbp.ydstogo <= 3) & pbp.wp.between(0.05, 0.95)
        & pbp.play_type.isin(["pass", "run", "punt", "field_goal"])
    ].assign(go=lambda d: d.play_type.isin(["pass", "run"]))
    a = team_rate(fourth, "posteam", "go")
    a["count"] = fourth.groupby("posteam").go.sum().reindex(a["id"]).values
    out["fourth_go_rate"] = a

    return out, week


def finalize(stat, df):
    """Rank, percentile and tidy one stat's rows into JSON-ready records."""
    df = df.dropna(subset=["value"]).copy()
    n = len(df)
    df = df.sort_values(["value", "sample"], ascending=[False, False]).reset_index(drop=True)
    df["rank"] = df["value"].rank(ascending=False, method="min").astype(int)
    if n > 1:
        df["pct"] = ((df["value"].rank(method="average") - 1) / (n - 1) * 100).round(0).astype(int)
    else:
        df["pct"] = 50
    rows = []
    for r in df.itertuples(index=False):
        row = {
            "id": r.id, "name": r.name, "team": r.team,
            "pos": r.pos if isinstance(r.pos, str) else None,
            "value": round(float(r.value), 4), "sample": int(r.sample),
            "rank": int(r.rank), "pct": int(r.pct),
        }
        if "count" in df.columns:
            row["count"] = int(getattr(r, "count"))
        rows.append(row)
    avg = round(float(df["value"].mean()), 4) if n else None
    return rows, avg


# --------------------------------------------------------------------------
# Daily question
# --------------------------------------------------------------------------

def pick_day(date_str, stats_out, history):
    """Choose today's stat and build a 4-option guess, deterministically per date."""
    rng = random.Random(f"ball-knowledge:{date_str}")
    usable = [s for s in STATS if len(stats_out[s["id"]]["rows"]) >= 8]
    if not usable:
        raise PipelineError("No stat has enough qualifiers to make a daily card.")
    recent = [h["stat_id"] for h in history[: max(1, min(20, len(usable) - 4))]]
    last_group = history[0]["group"] if history else None
    pool = [s for s in usable if s["id"] not in recent and s["group"] != last_group]
    pool = pool or [s for s in usable if s["id"] not in recent] or usable
    stat = rng.choice(sorted(pool, key=lambda s: s["id"]))
    direction = rng.choice(["high", "low"])

    rows = stats_out[stat["id"]]["rows"]
    ordered = rows if direction == "high" else list(reversed(rows))
    answer = ordered[0]
    # Distractors: regulars (bigger samples are more recognisable), never tied with the answer.
    others = [r for r in ordered[3:] if r["value"] != answer["value"]]
    others.sort(key=lambda r: -r["sample"])
    regulars = others[: max(6, len(others) * 2 // 3)]
    distractors = rng.sample(regulars, k=min(3, len(regulars)))
    options = [answer] + distractors
    rng.shuffle(options)

    return {
        "date": date_str,
        "stat_id": stat["id"],
        "group": stat["group"],
        "direction": direction,
        "question": stat["q_high"] if direction == "high" else stat["q_low"],
        "answer_id": answer["id"],
        "options": [{"id": o["id"], "name": o["name"], "team": o["team"], "pos": o["pos"]} for o in options],
        "snapshot": stats_out[stat["id"]],
    }


# --------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------

def write_json(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, separators=(",", ":"), ensure_ascii=False))
    os.replace(tmp, path)


def default_season(today):
    return today.year if today.month >= 9 else today.year - 1


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--season", type=int)
    ap.add_argument("--date", help="Card date, YYYY-MM-DD (default: today, US Eastern)")
    ap.add_argument("--refresh", action="store_true", help="Re-download even if cached")
    ap.add_argument("--force-day", action="store_true", help="Rebuild the card even if it exists")
    args = ap.parse_args()

    today = dt.date.fromisoformat(args.date) if args.date else dt.datetime.now(TZ).date()
    season = args.season or default_season(today)
    print(f"Ball Knowledge build: season {season}, card date {today}")

    try:
        frames = load_all(season, args.refresh)
        print("  schema OK for all datasets")
        computed, week = compute_all(frames, season)
    except PipelineError as e:
        # Early September: the new season's files may not exist or have no games yet.
        # Fall back to last season, but never hide a schema change.
        if args.season or "SCHEMA CHANGE" in str(e):
            raise
        print(f"  {e}\n  falling back to season {season - 1}")
        season -= 1
        frames = load_all(season, args.refresh)
        print("  schema OK for all datasets")
        computed, week = compute_all(frames, season)

    stats_out = {}
    for s in STATS:
        if s["id"] not in computed:
            raise PipelineError(f"Stat '{s['id']}' is defined but not computed.")
        rows, avg = finalize(s, computed[s["id"]])
        if len(rows) < 5:
            print(f"  WARNING: {s['id']} has only {len(rows)} qualifiers", file=sys.stderr)
        stats_out[s["id"]] = {
            **{k: v for k, v in s.items() if not k.startswith("q_")},
            "season": season, "through_week": week, "avg": avg, "rows": rows,
        }
    empty = [k for k, v in stats_out.items() if not v["rows"]]
    if len(empty) > len(STATS) // 3:
        raise PipelineError(f"Too many empty stats ({empty}); refusing to publish.")

    # Daily card
    days_dir = OUT / "days"
    index_path = days_dir / "index.json"
    history = json.loads(index_path.read_text())["days"] if index_path.exists() else []
    history = [h for h in history if h["date"] < today.isoformat()]
    history.sort(key=lambda h: h["date"], reverse=True)
    day_path = days_dir / f"{today.isoformat()}.json"
    if day_path.exists() and not args.force_day:
        day = json.loads(day_path.read_text())
        print(f"  card for {today} already exists ({day['stat_id']}); kept as is")
    else:
        day = pick_day(today.isoformat(), stats_out, history)
        print(f"  card for {today}: {day['stat_id']} ({day['direction']})")

    names = {s["id"]: s["name"] for s in STATS}
    days_index = [{"date": day["date"], "stat_id": day["stat_id"], "group": day["group"],
                   "title": names[day["stat_id"]]}] + history

    # Write everything only after all checks passed.
    write_json(day_path, day)
    write_json(index_path, {"latest": max(d["date"] for d in days_index), "days": days_index})
    for sid, obj in stats_out.items():
        write_json(OUT / "stats" / f"{sid}.json", obj)
    write_json(OUT / "stats" / "index.json", {
        "groups": GROUPS,
        "stats": [dict({k: v for k, v in s.items() if not k.startswith("q_")},
                       n=len(stats_out[s["id"]]["rows"])) for s in STATS],
    })
    write_json(OUT / "meta.json", {
        "built_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "season": season, "through_week": week, "sources": SOURCES,
    })
    print(f"  wrote {len(stats_out)} stats through week {week} to {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    try:
        main()
    except PipelineError as e:
        print(f"\nPIPELINE FAILED: {e}\n", file=sys.stderr)
        sys.exit(2)
