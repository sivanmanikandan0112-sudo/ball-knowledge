#!/usr/bin/env python3
"""Ball Knowledge data pipeline.

Downloads nflverse datasets, checks their columns, computes every stat in
stats_def.py, decides what is released, and writes small JSON files into
site/data/:

  site/data/meta.json            build time, season, week, sources, categories
  site/data/cards/index.json     every released stat (launch set + daily), the release state
  site/data/cards/<id>.json      a released stat's card: question, options, snapshot at release
  site/data/stats/index.json     definitions of released stats only
  site/data/stats/<id>.json      latest leaderboard for each released stat

Releases
  The first build releases every stat marked "launch" plus the first queued
  stat. After that, each release day releases the next queued stat in
  stats_def.py order: every day in season (September to mid-February), and
  Monday/Wednesday/Friday in the offseason. Queued stats are never written to
  site/data until released, so nobody can peek ahead.

Nothing is written unless every dataset passes its schema check, so the live
site keeps its last good data when nflverse changes something.

Usage:
  python pipeline/build.py                 # today's build, current season
  python pipeline/build.py --date 2026-12-07
  python pipeline/build.py --refresh       # ignore the download cache
  python pipeline/build.py --relaunch      # start over: new launch date = today
"""

import argparse
import datetime as dt
import json
import os
import random
import shutil
import sys
import tempfile
import urllib.request
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import pyarrow.parquet as pq

from stats_def import CATEGORIES, CATEGORY_POSITION, SOURCES, STATS

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / "pipeline" / ".cache"
OUT = ROOT / "site" / "data"
HISTORY = ROOT / "pipeline" / "history"
TZ = ZoneInfo("America/Chicago")  # the site's day starts at midnight US Central
QUEUE_WARN = 7          # warn when fewer queued stats than this remain
OFFSEASON_DAYS = (0, 2, 4)  # Mon, Wed, Fri

NFLVERSE = "https://github.com/nflverse/nflverse-data/releases/download"

# Next Gen Stats uses a few abbreviations that differ from nflverse play-by-play.
TEAM_ALIASES = {"LAR": "LA", "JAC": "JAX", "WSH": "WAS", "OAK": "LV", "SD": "LAC", "STL": "LA"}
NGS_POS_GROUP = {"QB": "QB", "RB": "RB", "FB": "RB", "WR": "WR", "TE": "TE"}


def dataset_urls(season):
    return {
        "pbp": f"{NFLVERSE}/pbp/play_by_play_{season}.parquet",
        "ftn": f"{NFLVERSE}/ftn_charting/ftn_charting_{season}.parquet",
        "ngs_passing": f"{NFLVERSE}/nextgen_stats/ngs_passing.parquet",
        "ngs_receiving": f"{NFLVERSE}/nextgen_stats/ngs_receiving.parquet",
        "ngs_rushing": f"{NFLVERSE}/nextgen_stats/ngs_rushing.parquet",
        "players": f"{NFLVERSE}/players/players.parquet",
        "stats_player": f"{NFLVERSE}/stats_player/stats_player_reg_{season}.parquet",
    }


TACKLE_COLS = [
    "solo_tackle_1_player_id", "solo_tackle_2_player_id",
    "assist_tackle_1_player_id", "assist_tackle_2_player_id",
    "assist_tackle_3_player_id", "assist_tackle_4_player_id",
    "tackle_with_assist_1_player_id", "tackle_with_assist_2_player_id",
]
BALL_COLS = ["pass_defense_1_player_id", "pass_defense_2_player_id", "interception_player_id"]
TFL_COLS = ["tackle_for_loss_1_player_id", "tackle_for_loss_2_player_id"]

# Every column the pipeline reads. If nflverse renames or drops one, the build
# stops here with a clear message instead of publishing wrong numbers.
SCHEMA = {
    "pbp": [
        "game_id", "play_id", "season_type", "week", "posteam", "defteam", "play_type",
        "down", "ydstogo", "yardline_100", "wp", "half_seconds_remaining", "xpass", "pass",
        "no_huddle", "qb_dropback", "qb_scramble", "qb_spike", "pass_attempt", "sack",
        "complete_pass", "air_yards", "yards_gained", "first_down", "touchdown",
        "third_down_converted", "epa", "success", "id", "passer_player_id",
        "fixed_drive", "fixed_drive_result", "drive_first_downs", "drive_time_of_possession",
        "shotgun", "qtr", "score_differential", "game_seconds_remaining", "home_wp",
        "interception", "fumble_lost", "field_goal_attempt", "field_goal_result",
        "kick_distance", "qb_hit", "pass_location", "yards_after_catch",
        "total_home_score", "total_away_score",
        "receiver_player_id", "rusher_player_id", "penalty", "penalty_type", "penalty_team",
        "penalty_yards", "penalty_player_id", "home_team", "away_team", "home_score",
        "away_score",
    ] + TACKLE_COLS + BALL_COLS + TFL_COLS,
    "ftn": [
        "nflverse_game_id", "nflverse_play_id", "week", "is_motion", "is_play_action",
        "is_screen_pass", "is_rpo", "is_interception_worthy", "is_catchable_ball",
        "is_contested_ball", "is_created_reception", "is_drop", "n_blitzers",
        "n_pass_rushers", "n_defense_box", "is_qb_out_of_pocket", "is_throw_away",
        "is_qb_fault_sack",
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
        "expected_rush_yards", "rush_pct_over_expected",
    ],
    "players": ["gsis_id", "display_name", "position", "position_group", "latest_team"],
    "stats_player": [
        "player_id", "position_group", "recent_team", "games", "def_qb_hits", "def_sacks",
        "def_tackles_solo", "def_tackle_assists", "def_tackles_for_loss", "def_fumbles_forced",
    ],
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
            shutil.copyfileobj(r, tmp, 1 << 20)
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

def last_team(df, id_col, team_col="posteam"):
    """Most recent team a player appeared for in the play-by-play."""
    d = df.dropna(subset=[id_col]).sort_values(["week", "play_id"])
    return d.groupby(id_col)[team_col].last().to_dict()


def credits(df, cols):
    """Count plays per player across several credit columns (one credit per play per player)."""
    parts = [df[["game_id", "play_id", c]].rename(columns={c: "pid"}) for c in cols]
    s = pd.concat(parts).dropna(subset=["pid"]).drop_duplicates()
    return s.groupby("pid").size()


def team_frame(a, id_col):
    a = a.reset_index().rename(columns={id_col: "id"})
    a["team"] = a["id"]
    a["name"] = a["id"]
    a["pos"] = None
    a["pgroup"] = None
    return a


class Ctx:
    """Shared lookups for turning per-player aggregates into rows."""

    def __init__(self, players):
        p = players.dropna(subset=["gsis_id"]).set_index("gsis_id")
        self.names = p["display_name"].to_dict()
        self.positions = p["position"].to_dict()
        self.groups = p["position_group"].to_dict()
        self.latest = p["latest_team"].to_dict()

    def rows(self, agg, teams):
        agg = agg.reset_index()
        agg = agg.rename(columns={agg.columns[0]: "id"})
        agg["name"] = agg["id"].map(self.names)
        agg["pos"] = agg["id"].map(self.positions)
        agg["pgroup"] = agg["id"].map(self.groups)
        agg["team"] = agg["id"].map(teams).fillna(agg["id"].map(self.latest))
        return agg.dropna(subset=["name"])

    def ngs(self, ngs, season, value_col, sample_col):
        d = ngs[(ngs.season == season) & (ngs.season_type == "REG") & (ngs.week == 0)]
        d = d.dropna(subset=[value_col])
        d = d[d[sample_col] > 0]
        out = pd.DataFrame({
            "id": d.player_gsis_id,
            "name": d.player_display_name,
            "pos": d.player_position,
            "team": d.team_abbr.replace(TEAM_ALIASES),
            "value": d[value_col].astype(float),
            "sample": d[sample_col].astype(int),
        })
        out["pgroup"] = out["id"].map(self.groups).fillna(out["pos"].map(NGS_POS_GROUP))
        return out


# --------------------------------------------------------------------------
# Stats
# --------------------------------------------------------------------------

def compute_all(f, season):
    pbp = f["pbp"]
    pbp = pbp[pbp.season_type == "REG"].copy()
    if pbp.empty:
        raise PipelineError(f"No regular-season play-by-play for {season} yet.")
    week = int(pbp.week.max())
    cx = Ctx(f["players"])

    has_ftn = f.get("ftn") is not None  # FTN charting starts in 2022; older seasons have none
    ftn = f["ftn"] if has_ftn else pd.DataFrame({c: pd.Series(dtype="object") for c in SCHEMA["ftn"]})
    ftn = ftn.rename(columns={"nflverse_game_id": "game_id", "nflverse_play_id": "play_id"})
    ftn = ftn.drop(columns=["week"])
    pbp["play_id"] = pbp["play_id"].astype("int64")
    ftn["play_id"] = ftn["play_id"].astype("int64")
    ftn["game_id"] = ftn["game_id"].astype(pbp["game_id"].dtype)
    fp = pbp.merge(ftn, on=["game_id", "play_id"], how="inner")
    if has_ftn and len(fp) < 0.5 * len(pbp[pbp.play_type.isin(["pass", "run"])]):
        raise PipelineError(
            f"FTN charting only matched {len(fp)} plays; the join keys may have changed."
        )

    plays = pbp[pbp.play_type.isin(["pass", "run"])]
    dropbacks = pbp[(pbp.qb_dropback == 1) & (pbp.qb_spike != 1)]
    designed_runs = pbp[(pbp.play_type == "run") & (pbp.qb_scramble != 1)]
    rushes = designed_runs[designed_runs.rusher_player_id.notna()]
    targets = pbp[(pbp.pass_attempt == 1) & (pbp.sack != 1) & pbp.receiver_player_id.notna()]
    fplays = fp[fp.play_type.isin(["pass", "run"])]
    fdrop = fp[(fp.qb_dropback == 1) & (fp.qb_spike != 1)]
    fatt = fp[(fp.pass_attempt == 1) & (fp.sack != 1)]
    ftargets = fatt[fatt.receiver_player_id.notna()]
    fruns = fp[(fp.play_type == "run") & (fp.qb_scramble != 1)]

    passer_team = last_team(pbp, "passer_player_id")
    dropback_team = last_team(dropbacks, "id")
    rec_team = last_team(pbp, "receiver_player_id")
    rush_team = last_team(pbp, "rusher_player_id")

    sp = f["stats_player"].dropna(subset=["player_id"]).set_index("player_id")
    sp_team = sp["recent_team"].to_dict()
    games = sp["games"]
    tackles = sp["def_tackles_solo"].fillna(0) + sp["def_tackle_assists"].fillna(0)

    qb_min = max(50, 15 * week)        # dropbacks / attempts
    rec_min = max(15, 3 * week)        # catchable targets / targets
    contested_min = max(5, week)       # contested targets
    created_min = max(10, 2 * week)    # receptions
    rush_min = max(25, 6 * week)       # carries
    games_min = max(3, week // 2)      # defenders
    regular = {"DL": 10, "LB": 25, "DB": 20}  # season tackles that make a defender a regular

    out = {}

    def ngs(stat_id, frame, col, sample):
        out[stat_id] = cx.ngs(frame, season, col, sample)

    # --- Next Gen Stats (season rows, NGS's own qualifiers)
    ngs_p, ngs_r, ngs_ru = f["ngs_passing"], f["ngs_receiving"], f["ngs_rushing"]
    ngs("time_to_throw", ngs_p, "avg_time_to_throw", "attempts")
    ngs("aggressiveness", ngs_p, "aggressiveness", "attempts")
    ngs("air_yards_to_sticks", ngs_p, "avg_air_yards_to_sticks", "attempts")
    ngs("cpoe", ngs_p, "completion_percentage_above_expectation", "attempts")
    ngs("separation", ngs_r, "avg_separation", "targets")
    ngs("cushion", ngs_r, "avg_cushion", "targets")
    ngs("yac_oe", ngs_r, "avg_yac_above_expectation", "receptions")
    ngs("air_yards_share", ngs_r, "percent_share_of_intended_air_yards", "targets")
    ngs("ryoe", ngs_ru, "rush_yards_over_expected_per_att", "rush_attempts")
    ngs("stacked_box_rate", ngs_ru, "percent_attempts_gte_eight_defenders", "rush_attempts")
    ngs("time_to_los", ngs_ru, "avg_time_to_los", "rush_attempts")
    ngs("rush_efficiency", ngs_ru, "efficiency", "rush_attempts")

    # Team run-blocking head start: NGS weekly rows (tracked carries), summed per team.
    w = ngs_ru[(ngs_ru.season == season) & (ngs_ru.season_type == "REG") & (ngs_ru.week > 0)]
    w = w.assign(team=w.team_abbr.replace(TEAM_ALIASES)).groupby("team")
    a = pd.DataFrame({"value": w.expected_rush_yards.sum() / w.rush_attempts.sum(),
                      "sample": w.rush_attempts.sum()})
    out["ol_run_block"] = team_frame(a, "team")

    # --- Play-by-play, players
    g = dropbacks.dropna(subset=["id", "epa"]).groupby("id")
    a = pd.DataFrame({"value": g.epa.mean(), "sample": g.size()})
    out["epa_dropback"] = cx.rows(a[a["sample"] >= qb_min], dropback_team)

    g = rushes.dropna(subset=["epa"]).groupby("rusher_player_id")
    a = pd.DataFrame({"value": g.success.mean() * 100, "sample": g.size()})
    out["rush_success"] = cx.rows(a[a["sample"] >= rush_min], rush_team)

    team_tgts = targets.groupby("posteam").size()
    tg = targets.groupby("receiver_player_id")
    rec_tm = pd.Series(rec_team)

    a = pd.DataFrame({"sample": tg.size()})
    a["value"] = a["sample"] / rec_tm.reindex(a.index).map(team_tgts).values * 100
    out["rb_target_share"] = cx.rows(a[a["sample"] >= max(10, 2 * week)].dropna(), rec_team)

    moved = ((targets.first_down == 1) | (targets.touchdown == 1)).groupby(targets.receiver_player_id)
    a = pd.DataFrame({"value": moved.mean() * 100, "sample": tg.size()})
    out["te_chain_mover"] = cx.rows(a[a["sample"] >= rec_min], rec_team)

    a = pd.DataFrame({"value": tg.air_yards.apply(lambda s: (s >= 20).mean() * 100), "sample": tg.size()})
    out["wr_deep_target_rate"] = cx.rows(a[a["sample"] >= rec_min], rec_team)

    rz = targets[targets.yardline_100 <= 20]
    rz_team = rz.groupby("posteam").size()
    g = rz.groupby("receiver_player_id")
    a = pd.DataFrame({"sample": g.size()})
    a["value"] = a["sample"] / rec_tm.reindex(a.index).map(rz_team).values * 100
    out["te_rz_share"] = cx.rows(a[a["sample"] >= max(3, week // 2)].dropna(), rec_team)

    # --- FTN charting, players
    g = fatt.dropna(subset=["passer_player_id"]).groupby("passer_player_id")
    a = pd.DataFrame({"value": g.is_interception_worthy.mean() * 100, "sample": g.size(),
                      "count": g.is_interception_worthy.sum()})
    out["int_worthy_rate"] = cx.rows(a[a["sample"] >= qb_min], passer_team)
    a = pd.DataFrame({"value": g.is_throw_away.mean() * 100, "sample": g.size(),
                      "count": g.is_throw_away.sum()})
    out["qb_throwaway_rate"] = cx.rows(a[a["sample"] >= qb_min], passer_team)

    g = fdrop.dropna(subset=["id"]).groupby("id")
    a = pd.DataFrame({"value": g.is_qb_out_of_pocket.mean() * 100, "sample": g.size()})
    out["qb_out_of_pocket"] = cx.rows(a[a["sample"] >= qb_min], dropback_team)

    catchable = ftargets[ftargets.is_catchable_ball == True]  # noqa: E712
    g = catchable.groupby("receiver_player_id")
    a = pd.DataFrame({"value": g.is_drop.mean() * 100, "sample": g.size(), "count": g.is_drop.sum()})
    out["drop_rate"] = cx.rows(a[a["sample"] >= rec_min], rec_team)

    contested = ftargets[ftargets.is_contested_ball == True]  # noqa: E712
    g = contested.groupby("receiver_player_id")
    a = pd.DataFrame({"value": g.complete_pass.mean() * 100, "sample": g.size(),
                      "count": g.complete_pass.sum()})
    out["contested_catch_rate"] = cx.rows(a[a["sample"] >= contested_min], rec_team)

    catches = ftargets[ftargets.complete_pass == 1]
    g = catches.groupby("receiver_player_id")
    a = pd.DataFrame({"value": g.is_created_reception.sum().astype(float), "sample": g.size()})
    out["created_receptions"] = cx.rows(a[a["sample"] >= created_min], rec_team)

    # --- Offensive line (individual flags)
    flags = pbp[(pbp.penalty == 1) & pbp.penalty_type.isin(["Offensive Holding", "False Start"])]
    g = flags.dropna(subset=["penalty_player_id"]).groupby("penalty_player_id")
    a = pd.DataFrame({"value": g.size().astype(float), "sample": g.size(),
                      "count": g.penalty_type.apply(lambda s: (s == "Offensive Holding").sum())})
    out["ol_penalties"] = cx.rows(a, last_team(flags, "penalty_player_id", "penalty_team"))

    # --- Defenders (per game; games = games with a recorded stat in nflverse player stats)
    def per_game(counts, group, extra=None):
        ids = [i for i in sp.index if sp.at[i, "position_group"] == group
               and games.get(i, 0) >= games_min and tackles.get(i, 0) >= regular[group]]
        a = pd.DataFrame(index=pd.Index(ids, name="pid"))
        a["count"] = counts.reindex(a.index).fillna(0).astype(int)
        a["sample"] = games.reindex(a.index).astype(int)
        a["value"] = a["count"] / a["sample"]
        return cx.rows(a, sp_team)

    qb_hits = sp["def_qb_hits"].fillna(0)
    out["dl_qb_hits"] = per_game(qb_hits, "DL")
    run_tfl = credits(designed_runs, TFL_COLS)
    out["dl_run_stuffs"] = per_game(run_tfl, "DL")
    stop_plays = plays[plays.epa <= 0]
    out["lb_stops"] = per_game(credits(stop_plays, TACKLE_COLS), "LB")
    ball = credits(pbp[pbp.pass_attempt == 1], BALL_COLS)
    out["lb_pass_breakups"] = per_game(ball, "LB")
    out["db_ball_production"] = per_game(ball, "DB")
    out["db_stops"] = per_game(credits(designed_runs[designed_runs.epa <= 0], TACKLE_COLS), "DB")

    dl = sp[(sp.position_group == "DL") & (qb_hits >= 8)]
    a = pd.DataFrame({"value": dl.def_sacks.fillna(0) / dl.def_qb_hits * 100,
                      "sample": dl.def_qb_hits.astype(int)})
    out["dl_sack_conversion"] = cx.rows(a, sp_team)

    # --- Teams
    def team_rate(df, team_col, flag):
        g = df.dropna(subset=[team_col]).groupby(team_col)
        return team_frame(pd.DataFrame({"value": g[flag].mean() * 100, "sample": g.size()}), team_col)

    out["motion_rate"] = team_rate(fplays, "posteam", "is_motion")
    out["play_action_rate"] = team_rate(fdrop, "posteam", "is_play_action")
    out["screen_rate"] = team_rate(fdrop, "posteam", "is_screen_pass")
    out["rpo_rate"] = team_rate(fplays, "posteam", "is_rpo")
    out["blitz_rate"] = team_rate(fdrop.assign(blitz=fdrop.n_blitzers > 0), "defteam", "blitz")
    out["no_huddle_rate"] = team_rate(plays, "posteam", "no_huddle")
    out["ol_sack_rate"] = team_rate(dropbacks, "posteam", "sack")
    out["def_light_box"] = team_rate(fruns.assign(light=fruns.n_defense_box <= 6), "defteam", "light")
    explosive = ((plays.play_type == "run") & (plays.yards_gained >= 10)) | \
                ((plays.play_type == "pass") & (plays.yards_gained >= 20))
    out["off_explosive_rate"] = team_rate(plays.assign(expl=explosive), "posteam", "expl")
    third = plays[plays.down == 3].assign(conv=lambda d: d.third_down_converted == 1)
    out["def_third_down"] = team_rate(third, "defteam", "conv")

    g = plays.dropna(subset=["epa"]).groupby("defteam")
    out["def_epa"] = team_frame(pd.DataFrame({"value": g.epa.mean(), "sample": g.size()}), "defteam")

    rush_n = fdrop[fdrop.n_pass_rushers > 0].groupby("defteam")
    out["def_pass_rushers"] = team_frame(
        pd.DataFrame({"value": rush_n.n_pass_rushers.mean(), "sample": rush_n.size()}), "defteam")

    neutral = plays[
        plays.down.isin([1, 2]) & plays.wp.between(0.2, 0.8)
        & (plays.half_seconds_remaining > 120) & plays.xpass.notna()
    ]
    g = neutral.groupby("posteam")
    out["proe"] = team_frame(pd.DataFrame({"value": (g["pass"].mean() - g.xpass.mean()) * 100,
                                           "sample": g.size()}), "posteam")

    fourth = pbp[
        (pbp.down == 4) & (pbp.ydstogo <= 3) & pbp.wp.between(0.05, 0.95)
        & pbp.play_type.isin(["pass", "run", "punt", "field_goal"])
    ].assign(go=lambda d: d.play_type.isin(["pass", "run"]))
    a = team_rate(fourth, "posteam", "go")
    a["count"] = fourth.groupby("posteam").go.sum().reindex(a["id"]).values
    out["fourth_go_rate"] = a

    # Game-level team stats (only finished games: every game in the file has a final score row)
    gm = pbp.groupby("game_id").agg(home=("home_team", "first"), away=("away_team", "first"),
                                    hs=("home_score", "max"), as_=("away_score", "max"))
    side = pd.concat([
        pd.DataFrame({"team": gm.home, "pf": gm.hs, "pa": gm.as_}),
        pd.DataFrame({"team": gm.away, "pf": gm.as_, "pa": gm.hs}),
    ])
    side["w"] = (side.pf > side.pa) + 0.5 * (side.pf == side.pa)
    g = side.groupby("team")
    pf, pa, n = g.pf.sum(), g.pa.sum(), g.size()
    exp = pf ** 2.37 / (pf ** 2.37 + pa ** 2.37)
    out["pyth_luck"] = team_frame(pd.DataFrame({"value": g.w.sum() - exp * n, "sample": n}), "team")

    close = side[(side.pf - side.pa).abs() <= 8].groupby("team")
    a = team_frame(pd.DataFrame({"value": close.w.mean() * 100, "sample": close.size()}), "team")
    a["count"] = close.w.sum().reindex(a["id"]).values
    out["team_one_score"] = a

    pen = pbp[(pbp.penalty == 1) & pbp.penalty_team.notna()].groupby("penalty_team").penalty_yards.sum()
    out["penalty_yards_pg"] = team_frame(pd.DataFrame({"value": pen / n.reindex(pen.index),
                                                       "sample": n.reindex(pen.index)}), "penalty_team")

    compute_batch2(out, locals())
    return out, week


def compute_batch2(out, v):
    """Daily queue, batch 2. `v` is compute_all's locals (frames, filters, thresholds)."""
    pbp, plays, dropbacks, designed_runs, rushes, targets = (
        v["pbp"], v["plays"], v["dropbacks"], v["designed_runs"], v["rushes"], v["targets"])
    fdrop, ftargets, cx, sp, week, season = (
        v["fdrop"], v["ftargets"], v["cx"], v["sp"], v["week"], v["season"])
    dropback_team, rec_team, rush_team, passer_team, sp_team = (
        v["dropback_team"], v["rec_team"], v["rush_team"], v["passer_team"], v["sp_team"])
    qb_min, rec_min, rush_min, games_min, regular = (
        v["qb_min"], v["rec_min"], v["rush_min"], v["games_min"], v["regular"])
    games, tackles, side, n, team_rate = v["games"], v["tackles"], v["side"], v["n"], v["team_rate"]
    rec_tm = pd.Series(rec_team)

    def rate(df, key, flag, min_n, teams, count=True):
        g = df.dropna(subset=[key]).groupby(key)
        a = pd.DataFrame({"value": g[flag].mean() * 100, "sample": g.size()})
        if count:
            a["count"] = g[flag].sum()
        return cx.rows(a[a["sample"] >= min_n], teams)

    def mean_of(df, key, col, min_n, teams):
        g = df.dropna(subset=[key, col]).groupby(key)
        a = pd.DataFrame({"value": g[col].mean(), "sample": g.size()})
        return cx.rows(a[a["sample"] >= min_n], teams)

    def team_mean(df, team_col, col, scale=1):
        g = df.dropna(subset=[team_col, col]).groupby(team_col)
        return team_frame(pd.DataFrame({"value": g[col].mean() * scale, "sample": g.size()}), team_col)

    def regulars(group):
        return [i for i in sp.index if sp.at[i, "position_group"] == group
                and games.get(i, 0) >= games_min and tackles.get(i, 0) >= regular[group]]

    def per_game(counts, group, total=False):
        a = pd.DataFrame(index=pd.Index(regulars(group), name="pid"))
        a["count"] = counts.reindex(a.index).fillna(0).astype(float)
        a["sample"] = games.reindex(a.index).astype(int)
        a["value"] = a["count"] if total else a["count"] / a["sample"]
        if total:
            a = a.drop(columns="count")
        return cx.rows(a, sp_team)

    def team_share(col, group, min_count):
        vals = sp[col].fillna(0) if isinstance(col, str) else col
        team_tot = vals.groupby(sp["recent_team"]).sum()
        ids = [i for i in regulars(group) if vals.get(i, 0) >= min_count]
        a = pd.DataFrame(index=pd.Index(ids, name="pid"))
        a["sample"] = vals.reindex(a.index).round().astype(int)
        a["value"] = vals.reindex(a.index) / sp["recent_team"].reindex(a.index).map(team_tot) * 100
        return cx.rows(a, sp_team)

    def flags(types, teams_col="penalty_team"):
        fl = pbp[(pbp.penalty == 1) & pbp.penalty_type.isin(types)].dropna(subset=["penalty_player_id"])
        c = fl.groupby("penalty_player_id").size()
        a = pd.DataFrame({"value": c.astype(float), "sample": c})
        return cx.rows(a, last_team(fl, "penalty_player_id", teams_col))

    conv = lambda d: (d.first_down == 1) | (d.touchdown == 1)  # noqa: E731
    short = lambda d: d[d.down.isin([3, 4]) & (d.ydstogo <= 2)]  # noqa: E731

    # ---------------- QB
    deep = pbp[(pbp.pass_attempt == 1) & (pbp.sack != 1) & (pbp.air_yards >= 20)]
    out["qb_deep_accuracy"] = rate(deep, "passer_player_id", "complete_pass", max(10, 2 * week), passer_team)
    db = dropbacks.dropna(subset=["epa"])
    out["qb_third_long_epa"] = mean_of(db[(db.down == 3) & (db.ydstogo >= 7)], "id", "epa",
                                       max(15, 2 * week), dropback_team)
    fdb = fdrop.dropna(subset=["epa"])
    out["qb_blitz_epa"] = mean_of(fdb[fdb.n_blitzers > 0], "id", "epa", max(25, 4 * week), dropback_team)
    g = fdb.dropna(subset=["id"]).groupby(["id", fdb.is_play_action == True]).epa  # noqa: E712
    pa = g.mean().unstack().reindex(columns=[False, True])
    cnt = g.size().unstack().reindex(columns=[False, True]).fillna(0)
    ok = (cnt.get(True, 0) >= max(15, 3 * week)) & (cnt.sum(axis=1) >= qb_min)
    a = pd.DataFrame({"value": (pa[True] - pa[False])[ok], "sample": cnt[True][ok].astype(int)})
    out["qb_pa_boost"] = cx.rows(a.dropna(), dropback_team)
    out["qb_scramble_rate"] = rate(dropbacks, "id", "qb_scramble", qb_min, dropback_team)
    clutch = db[(db.qtr == 4) & (db.score_differential.abs() <= 8)]
    out["qb_clutch_epa"] = mean_of(clutch, "id", "epa", max(15, 2 * week), dropback_team)

    # ---------------- RB
    r = rushes.assign(expl=rushes.yards_gained >= 10, stuff=rushes.yards_gained <= 0)
    out["rb_explosive_rate"] = rate(r, "rusher_player_id", "expl", rush_min, rush_team)
    out["rb_stuff_rate"] = rate(r, "rusher_player_id", "stuff", rush_min, rush_team)
    sy = short(rushes).assign(conv=conv)
    out["rb_short_yardage"] = rate(sy, "rusher_player_id", "conv", max(4, week // 2), rush_team)
    gl_runs = designed_runs[designed_runs.yardline_100 <= 5]
    gl_team = gl_runs.groupby("posteam").size()
    c = gl_runs.dropna(subset=["rusher_player_id"]).groupby("rusher_player_id").size()
    a = pd.DataFrame({"sample": c})
    a["value"] = a["sample"] / pd.Series(rush_team).reindex(a.index).map(gl_team).values * 100
    out["rb_goal_line_share"] = cx.rows(a[a["sample"] >= max(3, week // 3)].dropna(), rush_team)
    ngs_ru = v["ngs_ru"]
    beat = cx.ngs(ngs_ru, season, "rush_pct_over_expected", "rush_attempts")
    beat["value"] = beat["value"] * 100
    out["rb_beat_model"] = beat
    comp = targets[targets.complete_pass == 1]
    out["rb_rec_yac"] = mean_of(comp, "receiver_player_id", "yards_after_catch", max(8, week + 5), rec_team)

    # ---------------- WR / TE
    third = targets[targets.down == 3]
    third_team = third.groupby("posteam").size()
    c = third.groupby("receiver_player_id").size()
    a = pd.DataFrame({"sample": c})
    a["value"] = a["sample"] / rec_tm.reindex(a.index).map(third_team).values * 100
    third_share = cx.rows(a[a["sample"] >= max(5, week)].dropna(), rec_team)
    out["wr_third_down_share"] = third_share
    out["te_third_down_share"] = third_share.copy()
    ngs_r = v["ngs_r"]
    out["wr_yac_oe"] = cx.ngs(ngs_r, season, "avg_yac_above_expectation", "receptions")
    out["te_separation"] = cx.ngs(ngs_r, season, "avg_separation", "targets")
    out["te_air_yards_share"] = cx.ngs(ngs_r, season, "percent_share_of_intended_air_yards", "targets")
    ft = ftargets.assign(catchable=ftargets.is_catchable_ball.fillna(False).astype(bool))
    out["wr_catchable_rate"] = rate(ft, "receiver_player_id", "catchable", rec_min, rec_team)
    epa_t = mean_of(targets, "receiver_player_id", "epa", rec_min, rec_team)
    out["wr_epa_target"] = epa_t
    out["te_epa_target"] = epa_t.copy()
    out["wr_middle_share"] = rate(targets.assign(mid=targets.pass_location == "middle"),
                                  "receiver_player_id", "mid", rec_min, rec_team)
    t = targets.dropna(subset=["air_yards"]).assign(
        ryds=lambda d: d.yards_gained.where(d.complete_pass == 1, 0))
    g = t.groupby("receiver_player_id")
    air = g.air_yards.sum()
    a = pd.DataFrame({"value": g.ryds.sum() / air.where(air >= 50), "sample": g.size()})
    out["wr_racr"] = cx.rows(a[a["sample"] >= rec_min].dropna(), rec_team)
    catchable = ft[ft.catchable]
    g = catchable.groupby("receiver_player_id")
    a = pd.DataFrame({"value": g.is_drop.mean() * 100, "sample": g.size(), "count": g.is_drop.sum()})
    out["te_drop_rate"] = cx.rows(a[a["sample"] >= max(10, 2 * week)], rec_team)

    # ---------------- Offensive line (team)
    out["ol_hit_rate"] = team_rate(dropbacks.assign(hit=(dropbacks.qb_hit == 1) | (dropbacks.sack == 1)),
                                   "posteam", "hit")
    dr = designed_runs.assign(stuff=designed_runs.yards_gained <= 0)
    out["ol_stuff_allowed"] = team_rate(dr, "posteam", "stuff")
    out["ol_power_success"] = team_rate(short(designed_runs).assign(conv=conv), "posteam", "conv")
    sacks = fdrop[fdrop.sack == 1].assign(qbf=lambda d: d.is_qb_fault_sack.fillna(False).astype(bool))
    a = team_rate(sacks, "posteam", "qbf")
    a["count"] = sacks.groupby("posteam").qbf.sum().reindex(a["id"]).values
    out["ol_qb_fault_share"] = a

    # ---------------- Defensive line
    out["dl_batted_passes"] = per_game(credits(pbp[pbp.pass_attempt == 1], ["pass_defense_1_player_id",
                                                                           "pass_defense_2_player_id"]),
                                       "DL", total=True)
    out["dl_sacks_pg"] = per_game(sp["def_sacks"].fillna(0), "DL")
    out["dl_hit_share"] = team_share("def_qb_hits", "DL", 3)
    out["dl_offside_flags"] = flags(["Defensive Offside", "Neutral Zone Infraction", "Encroachment"])
    out["dl_forced_fumbles"] = per_game(sp["def_fumbles_forced"].fillna(0), "DL", total=True)

    # ---------------- Linebackers
    out["lb_qb_hits_pg"] = per_game(sp["def_qb_hits"].fillna(0), "LB")
    out["lb_tfl_pg"] = per_game(sp["def_tackles_for_loss"].fillna(0), "LB")
    out["lb_tackle_share"] = team_share(tackles, "LB", 0)
    stops3 = plays[(plays.down == 3) & (plays.third_down_converted == 0)]
    out["lb_third_down_stops"] = per_game(credits(stops3, TACKLE_COLS), "LB")
    out["lb_coverage_tackles"] = per_game(credits(plays[plays.complete_pass == 1], TACKLE_COLS), "LB")

    # ---------------- Defensive backs
    out["db_flags"] = flags(["Defensive Pass Interference", "Defensive Holding", "Illegal Contact"])
    out["db_tackle_share"] = team_share(tackles, "DB", 0)
    out["db_tfl_pg"] = per_game(sp["def_tackles_for_loss"].fillna(0), "DB")
    out["db_blitz_hits_pg"] = per_game(sp["def_qb_hits"].fillna(0), "DB")
    deep_att = pbp[(pbp.pass_attempt == 1) & (pbp.air_yards >= 20)]
    out["db_deep_breakups"] = per_game(credits(deep_att, BALL_COLS), "DB", total=True)

    # ---------------- Drives (offense, defense, teams)
    d = pbp.dropna(subset=["fixed_drive", "posteam"])
    d = d.sort_values(["game_id", "play_id"])
    scr = d[d.down.notna()]
    drives = d.groupby(["game_id", "fixed_drive"]).agg(
        posteam=("posteam", "first"), defteam=("defteam", "first"),
        result=("fixed_drive_result", "first"), best=("yardline_100", "min"),
        fds=("drive_first_downs", "max"), top=("drive_time_of_possession", "first"),
        to=("interception", "max"), fl=("fumble_lost", "max"))
    drives["start"] = 100 - scr.groupby(["game_id", "fixed_drive"]).yardline_100.first()
    drives["take"] = (drives.to == 1) | (drives.fl == 1)
    drives = drives.reset_index()

    rz = drives[drives.best <= 20].assign(td=lambda x: x.result == "Touchdown")
    out["off_rz_td_rate"] = team_rate(rz, "posteam", "td")
    out["def_rz_td_allowed"] = team_rate(rz, "defteam", "td")
    live = drives[drives.result != "End of half"]
    out["off_three_and_out"] = team_rate(
        live.assign(tao=(live.fds == 0) & (live.result == "Punt")), "posteam", "tao")
    out["def_takeaway_rate"] = team_rate(drives, "defteam", "take")

    st = drives.dropna(subset=["start"])
    own = st.groupby("posteam").start.agg(["mean", "size"])
    opp = st.groupby("defteam").start.mean()
    out["team_field_position"] = team_frame(
        pd.DataFrame({"value": own["mean"] - opp.reindex(own.index), "sample": own["size"]}), "posteam")

    def secs(s):
        try:
            m, sec = str(s).split(":")
            return int(m) * 60 + int(sec)
        except ValueError:
            return None
    top = drives.assign(t=drives.top.map(secs)).dropna(subset=["t"])
    mine = top.groupby("posteam").t.sum()
    theirs = top.groupby("defteam").t.sum()
    out["team_possession_share"] = team_frame(pd.DataFrame(
        {"value": mine / (mine + theirs.reindex(mine.index)) * 100, "sample": n.reindex(mine.index)}),
        "posteam")

    # ---------------- Team offense / defense (plays)
    neutral1 = plays[(plays.down == 1) & plays.wp.between(0.2, 0.8) & (plays.half_seconds_remaining > 120)]
    out["off_first_down_pass"] = team_rate(neutral1, "posteam", "pass")
    out["off_shotgun_rate"] = team_rate(plays, "posteam", "shotgun")
    out["off_epa_play"] = team_mean(plays, "posteam", "epa")
    p = plays[(plays.qtr <= 3) & (plays.score_differential.abs() <= 7)].dropna(subset=["fixed_drive"])
    p = p.sort_values(["game_id", "play_id"])
    gap = p.groupby(["game_id", "fixed_drive"]).game_seconds_remaining.diff(-1)
    gap = gap[(gap > 0) & (gap <= 60)]
    gp = p.loc[gap.index].assign(gap=gap)
    out["off_pace"] = team_mean(gp, "posteam", "gap")

    out["def_sack_rate"] = team_rate(dropbacks, "defteam", "sack")
    explosive = ((plays.play_type == "run") & (plays.yards_gained >= 10)) | \
                ((plays.play_type == "pass") & (plays.yards_gained >= 20))
    out["def_explosive_allowed"] = team_rate(plays.assign(expl=explosive), "defteam", "expl")
    out["def_yac_allowed"] = team_mean(pbp[pbp.complete_pass == 1], "defteam", "yards_after_catch")
    out["def_stuff_rate"] = team_rate(dr, "defteam", "stuff")

    # ---------------- Teams overall
    sc = plays.assign(gave=(plays.interception == 1) | (plays.fumble_lost == 1))
    gave = sc.groupby("posteam").gave.sum()
    took = sc.groupby("defteam").gave.sum()
    out["team_turnover_margin"] = team_frame(pd.DataFrame(
        {"value": (took.reindex(n.index, fill_value=0) - gave.reindex(n.index, fill_value=0)) / n,
         "sample": n}), "team")

    q3 = pbp[pbp.qtr <= 3].sort_values(["game_id", "play_id"]).groupby("game_id").agg(
        home=("home_team", "first"), away=("away_team", "first"),
        hs=("total_home_score", "last"), as_=("total_away_score", "last"))
    gm = v["gm"]
    q3 = q3.join(gm[["hs", "as_"]].rename(columns={"hs": "fh", "as_": "fa"}))
    blown = pd.concat([
        pd.DataFrame({"team": q3.home, "b": (q3.hs > q3.as_) & (q3.fh <= q3.fa)}),
        pd.DataFrame({"team": q3.away, "b": (q3.as_ > q3.hs) & (q3.fa <= q3.fh)}),
    ]).groupby("team").b.sum()
    out["team_blown_leads"] = team_frame(pd.DataFrame(
        {"value": blown.reindex(n.index, fill_value=0).astype(float), "sample": n}), "team")

    wp = pbp.dropna(subset=["home_wp"])
    wps = pd.concat([pd.DataFrame({"team": wp.home_team, "wp": wp.home_wp}),
                     pd.DataFrame({"team": wp.away_team, "wp": 1 - wp.home_wp})]).groupby("team").wp.mean()
    out["team_avg_wp"] = team_frame(pd.DataFrame({"value": wps * 100, "sample": n.reindex(wps.index)}), "team")

    fg = pbp[(pbp.field_goal_attempt == 1) & (pbp.kick_distance >= 40)]
    fg = fg.assign(made=fg.field_goal_result == "made")
    a = team_rate(fg, "posteam", "made")
    a["count"] = fg.groupby("posteam").made.sum().reindex(a["id"]).values
    out["team_long_fg"] = a[a["sample"] >= 3]


def finalize(stat, df):
    """Filter to the stat's position, rank, add percentiles, tidy into JSON-ready records."""
    df = df.dropna(subset=["value"]).copy()
    want = CATEGORY_POSITION.get(stat["cat"]) if stat["entity"] == "player" else None
    if want:
        df = df[df["pgroup"] == want]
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
        if "count" in df.columns and pd.notna(getattr(r, "count")):
            row["count"] = round(float(getattr(r, "count")), 1)
        rows.append(row)
    avg = round(float(df["value"].mean()), 4) if n else None
    return rows, avg


# --------------------------------------------------------------------------
# Releases and cards
# --------------------------------------------------------------------------

def in_season(d):
    return d.month >= 9 or d.month == 1 or (d.month == 2 and d.day <= 15)


def is_release_day(d):
    return in_season(d) or d.weekday() in OFFSEASON_DAYS


def next_release_day(d):
    d = d + dt.timedelta(days=1)
    while not is_release_day(d):
        d += dt.timedelta(days=1)
    return d


def make_card(stat, snapshot, date_str, kind):
    """Guess-first question with 4 options, deterministic per stat."""
    rng = random.Random(f"ball-knowledge:{stat['id']}")
    direction = rng.choice(stat.get("directions", ["high", "low"]))
    rows = snapshot["rows"]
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
        "id": stat["id"], "kind": kind, "date": date_str, "cat": stat["cat"],
        "direction": direction,
        "question": stat["q_high"] if direction == "high" else stat["q_low"],
        "answer_id": answer["id"],
        "options": [{"id": o["id"], "name": o["name"], "team": o["team"], "pos": o["pos"]} for o in options],
        "snapshot": snapshot,
    }


def plan_releases(today, state, stats_out, relaunch):
    """Return (released list, list of newly released (stat, kind))."""
    by_id = {s["id"]: s for s in STATS}
    released = [] if relaunch or not state else list(state["released"])
    done = {r["id"] for r in released}
    new = []
    iso = today.isoformat()

    def release(stat, kind):
        if len(stats_out[stat["id"]]["rows"]) < 8:
            print(f"  WARNING: {stat['id']} has only {len(stats_out[stat['id']]['rows'])} "
                  f"qualifiers; releasing anyway", file=sys.stderr)
        released.append({"id": stat["id"], "name": stat["name"], "cat": stat["cat"],
                         "date": iso, "kind": kind})
        done.add(stat["id"])
        new.append((stat, kind))

    if not released:
        for s in STATS:
            if s.get("release", "launch") == "launch":
                release(s, "launch")
        print(f"  launch set: {len(new)} stats")

    last_daily = max((r["date"] for r in released if r["kind"] == "daily"), default="")
    queue = [s for s in STATS if s.get("release", "launch") == "queue" and s["id"] not in done]
    if is_release_day(today) and last_daily < iso:
        if queue:
            release(queue[0], "daily")
            print(f"  daily release for {iso}: {queue[0]['id']}")
            queue = queue[1:]
        else:
            print("::warning::Daily queue is empty: no new stat released today. "
                  "Add stats with release='queue' to pipeline/stats_def.py.")
    elif last_daily >= iso:
        print(f"  daily stat for {iso} already released")
    else:
        print(f"  {iso} is not a release day")
    if len(queue) < QUEUE_WARN:
        print(f"::warning::Only {len(queue)} queued stats left. Add more to pipeline/stats_def.py.")
    for r in released:
        if r["id"] not in by_id:
            raise PipelineError(f"Released stat '{r['id']}' is no longer defined in stats_def.py.")
    return released, new, len(queue)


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
    ap.add_argument("--date", help="Build date, YYYY-MM-DD (default: today, US Central)")
    ap.add_argument("--refresh", action="store_true", help="Re-download even if cached")
    ap.add_argument("--relaunch", action="store_true",
                    help="Forget all releases and start a new launch on this date")
    args = ap.parse_args()

    today = dt.date.fromisoformat(args.date) if args.date else dt.datetime.now(TZ).date()
    season = args.season or default_season(today)
    print(f"Ball Knowledge build: season {season}, date {today}")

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
        stats_out[s["id"]] = {
            **{k: v for k, v in s.items() if not k.startswith("q_") and k not in ("release", "directions")},
            "season": season, "through_week": week, "avg": avg, "rows": rows,
        }
    empty = [k for k, v in stats_out.items() if not v["rows"]]
    if len(empty) > len(STATS) // 3:
        raise PipelineError(f"Too many empty stats ({empty}); refusing to publish.")

    # Past seasons (pipeline/history, built by history.py) for the year-by-year views.
    past = {}
    for s in STATS:
        src = HISTORY / f"{s['id']}.json"
        if src.exists():
            h = json.loads(src.read_text())
            h["seasons"] = {y: v for y, v in h["seasons"].items() if int(y) < season}
            h["directions"] = s.get("directions", ["high", "low"])
            past[s["id"]] = h
        stats_out[s["id"]]["past_seasons"] = [int(y) for y in past.get(s["id"], {}).get("seasons", {})]
    newest = max((int(y) for h in past.values() for y in h["seasons"]), default=None)
    if newest is not None and newest < season - 1:
        print(f"::warning::History stops at {newest}. Run pipeline/history.py --from {newest + 1} "
              f"--to {season - 1} and commit pipeline/history/.")

    index_path = OUT / "cards" / "index.json"
    state = None if args.relaunch or not index_path.exists() else json.loads(index_path.read_text())
    released, new, queued_left = plan_releases(today, state, stats_out, args.relaunch)
    released_ids = [r["id"] for r in released]
    by_id = {s["id"]: s for s in STATS}

    # Write everything only after all checks passed.
    if args.relaunch:
        shutil.rmtree(OUT / "cards", ignore_errors=True)
    for stat, kind in new:
        write_json(OUT / "cards" / f"{stat['id']}.json",
                   make_card(stat, stats_out[stat["id"]], today.isoformat(), kind))
    released_sorted = sorted(released, key=lambda r: (r["date"], r["kind"] == "daily"), reverse=True)
    write_json(index_path, {
        "launch_date": min(r["date"] for r in released),
        "next_release": next_release_day(today).isoformat() if queued_left else None,
        "released": released_sorted,
    })
    stats_dir = OUT / "stats"
    for sid in released_ids:
        write_json(stats_dir / f"{sid}.json", stats_out[sid])
    for old in stats_dir.glob("*.json"):  # never leak unreleased stats
        if old.stem != "index" and old.stem not in released_ids:
            old.unlink()
    hist_dir = OUT / "history"
    for sid in released_ids:
        if sid in past and past[sid]["seasons"]:
            write_json(hist_dir / f"{sid}.json", past[sid])
    for old in hist_dir.glob("*.json"):  # same rule: nothing unreleased
        if old.stem not in released_ids or not stats_out[old.stem]["past_seasons"]:
            old.unlink()
    write_json(stats_dir / "index.json", {
        "stats": [dict({k: v for k, v in by_id[i].items()
                        if not k.startswith("q_") and k not in ("release", "directions")},
                       n=len(stats_out[i]["rows"]), past_seasons=stats_out[i]["past_seasons"])
                  for i in released_ids],
    })
    write_json(OUT / "meta.json", {
        "built_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "season": season, "through_week": week, "sources": SOURCES, "categories": CATEGORIES,
    })
    print(f"  {len(released_ids)} stats released, {queued_left} queued, data through week {week}")


if __name__ == "__main__":
    try:
        main()
    except PipelineError as e:
        print(f"\nPIPELINE FAILED: {e}\n", file=sys.stderr)
        sys.exit(2)
