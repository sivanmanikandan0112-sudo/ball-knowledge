# Ball Knowledge

A brand-new, lesser-known NFL stat every day. Guess first, then learn what the stat means, why it matters, where it can fool you, and how every qualifying player or team ranks. There is also a side-by-side compare page with percentile bars.

- **Launch set**: 40 stats in the Archive from day one, covering 11 categories: QBs, RBs, WRs, TEs, offensive line, defensive line, linebackers, defensive backs, team offense, team defense, teams overall.
- **Daily releases**: a stat that has never been on the site, every day in season (September to mid-February) and Monday/Wednesday/Friday in the offseason. Each comes from the queue in `pipeline/stats_def.py`.
- **Pages**: Today (newest daily stat), Archive (every released stat, filterable by category), Compare (players or teams from any season), About. Every stat page has a season picker, a league trend chart back to the first season the stat can be measured, a player/team-by-year lookup and the best seasons ever.

This is a standalone project. It is not part of League HQ and shares no code, repo or deploy with it.

## Run it locally

```bash
pip install -r pipeline/requirements.txt
python3 pipeline/build.py                 # download data, build JSON, make today's card
python3 -m http.server 8765 --directory site
```

Then open http://127.0.0.1:8765.

Useful flags:
- `--refresh` re-downloads (the cache lasts 6 hours).
- `--date YYYY-MM-DD` builds as if it were that date.
- `--relaunch` forgets all releases and starts a fresh launch on that date. Run this once on the real launch day.
- `--season 2025` builds a specific season.

## How it works

```
nflverse GitHub releases ──► pipeline/build.py ──► site/data/*.json ──► static site (site/)
   (parquet)                 schema check            ~250 KB            vanilla JS, no build step
                             compute 110 stats
                             pick today's card
```

- **`pipeline/stats_def.py`**: every stat's plain-language copy (what, how, why, where it misleads) and its daily question wording.
- **`pipeline/build.py`**: downloads the data, checks that every column it reads still exists, computes the stats, and writes the JSON.
  - If nflverse renames or drops a column, it stops with `SCHEMA CHANGE …` and exit code 2. Nothing is written, so the site keeps its last good data.
- **Releases**:
  - The first build releases every stat marked `"launch"` plus the first queued stat.
  - Each later release day releases the next `"release": "queue"` stat in file order.
  - Unreleased stats are never written to `site/data`, so nobody can peek ahead.
  - State lives in `site/data/cards/index.json`.
- **Cards**: `site/data/cards/<id>.json` holds the guess-first question (4 options, distractors drawn from regulars) and a snapshot of the numbers on release day. `site/data/stats/<id>.json` always has the latest numbers.
- **Queue**: 69 stats are queued after launch day, spread round-robin across all 11 categories. That covers a daily release every day through 13 February 2027. The offseason (3 a week) then needs about 80 more by September. The build prints a GitHub warning when fewer than 7 queued stats remain.
- **History**: `pipeline/history.py` computes every stat for every past season back to 1999 (Next Gen Stats from 2016, FTN from 2022). Its output is committed in `pipeline/history/`, because past seasons never change.
  - The daily build copies the history of released stats into `site/data/history/`.
  - A season is kept only when the stat's inputs were really recorded that year. `FIRST_SEASON` in `history.py` pins later start years where older data is patchy. For example, per-target stats start in 2009 because earlier play-by-play mostly logs the receiver only on completions.
  - Once a season ends, run `python3 pipeline/history.py --from <season> --to <season>` and commit `pipeline/history/`. The build prints a GitHub warning when this is overdue.
- **`.github/workflows/daily.yml`**: runs every day at 14:00 UTC. It builds the data, commits it (so the archive persists) and deploys to GitHub Pages.
  - Not active until the repo is pushed to GitHub and Pages is set to "GitHub Actions".

## Play lessons

Today has two subtabs, the daily stat (`#/`) and the daily play (`#/today/play`). Archive
has the same pair: stats (`#/archive`) and plays (`#/archive/plays`). Old `#/plays` links
redirect. One play lesson is released a day, on the same schedule as the stats (daily during
the season, Monday/Wednesday/Friday in the offseason). Each lesson pairs an offensive play
with a defense and teaches both sides. Days alternate between an offense day and a defense
day. The visitor answers a question about the key read, then steps through an animated
diagram and switches between versions of the play.

**Where things live**

| Path | What it is |
|---|---|
| `pipeline/plays/lessons/<id>.json` | One lesson: question, options, players and their tracks, steps, write-up. Hand-written. |
| `pipeline/plays/formations.json` | Shared starting spots (offense: `gun_2x2`, `gun_trips_right`, `i_form`, `singleback`; defense: `front4` plus `nickel_2high`, `nickel_1high`, `base_43`). A lesson names a formation and overrides only the players it needs. Linemen get default blocks or pass sets from `protection`. |
| `pipeline/plays/order.json` | The queue, in release order. |
| `pipeline/plays/config.json` | `start`: the first release date for the queue. |
| `pipeline/plays.py` | Compiler, checker, releaser and preview. |
| `site/data/plays/` | Released lessons only (written by the pipeline). Unreleased lessons are never published. |
| `site/data/glossary.json` | Plain-language definitions used by lessons (`terms`) and the `#/glossary` page. |
| `site/js/plays.js` | Draws and animates the diagram. |

Coordinates are yards from the left sideline (x, 0 to 53.33) and from the line of scrimmage
(y, offense below 0). Each player has a track of `[seconds, x, y]` keyframes plus optional
per-version continuations in `then`.

**Commands**

```bash
python3 pipeline/plays.py check     # every lesson; exits 2 on any problem
python3 pipeline/plays.py preview   # writes site/data/plays-preview/ (gitignored) for #/review
python3 pipeline/plays.py release   # publishes today's lesson if today is a release day
```

`check` covers: 11 players a side, 7 offensive players on the line, nobody past the line
before the snap, realistic speeds, ball speeds and handoff distances, steps and text for
every version, 2 to 4 answer options with an explanation for each, glossary terms and
related stats that exist, and no two lessons in a row on the same concept.

**Adding a lesson**: write the JSON, add its id to `order.json`, run `check`, then run
`preview` and open `#/review/<id>` on the local server. Lessons that have
`"reviewed": true` release before unreviewed ones; an unreviewed lesson that ships shows a
"Not yet reviewed" label. Have someone who knows the game check the football before
setting `reviewed`.

**In the daily workflow**: `release` runs after the stat build. It never blocks the stat.
A separate job runs `check` and goes red on any problem. `release` warns when fewer than
14 lessons are left in the queue, and errors when the queue is empty (no new lesson that
day).

Diagrams are drawn from scratch. No game film or broadcast footage is used.

## Data and licences

| Source | Used for | Licence / credit |
|---|---|---|
| [nflverse](https://github.com/nflverse/nflverse-data) play-by-play, player stats, players | EPA, success rates, pass rate over expected, 4th-down go rate, no-huddle rate, sack rate, penalties, all defender stats (QB hits, stops, passes defensed), wins over expected, names/positions | CC-BY 4.0, credit nflverse |
| [FTN charting](https://ftnfantasy.com/data) via nflverse | Interception-worthy throws, drops, contested and created catches, motion, play-action, RPO, screen, blitz rates | CC-BY-SA 4.0, credit "FTN Data via nflverse". **Stats derived from it are shared under CC-BY-SA 4.0.** |
| NFL Next Gen Stats via nflverse | Time to throw, tight-window throws, air yards vs sticks, CPOE, separation, cushion, YAC over expected, air-yard share, rush yards over expected, stacked boxes, time to the line, rushing efficiency | NFL-owned data with no explicit open licence. Credited, shown as aggregates only, no bulk download. |

Deliberately **not** used: Pro-Football-Reference-sourced datasets (`pfr_advstats`, `snap_counts`). Sports Reference's terms restrict competing databases and use of their content with AI tools. As a result there are no per-player snap counts, pressures or coverage stats: offensive line stats rate the unit by team (plus individual flags), and defenders are measured per game.

The site has no accounts, cookies, analytics or ads. Answers and streaks live only in the visitor's browser (localStorage).

## Licence

- **Code**: no licence. All rights reserved. The code is public so the site can be hosted on GitHub Pages, but it may not be reused without permission.
- **Data in `site/data/`**:
  - Stats whose `source` is `ftn` are derived from FTN charting data. They are shared under [CC-BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/). Credit: "FTN Data via nflverse".
  - Stats whose `source` is `nflverse` are derived from nflverse data (CC-BY 4.0). Credit: nflverse.
  - Stats whose `source` is `ngs` are NFL Next Gen Stats aggregates. The NFL owns that data. This site does not license it to anyone.

## Hosting

GitHub Pages, deployed by `.github/workflows/daily.yml` every day and on every push to `main`.
