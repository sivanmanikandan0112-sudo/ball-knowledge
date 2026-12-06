# Ball Knowledge

One lesser-known NFL stat every day. Guess first, then learn what the stat means, why it matters, where it can fool you, and how every qualifying player or team ranks. There is also a side-by-side compare page with percentile bars.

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
- `--date YYYY-MM-DD` builds the card for another date.
- `--force-day` rebuilds a card that already exists.
- `--season 2025` builds a specific season.

## How it works

```
nflverse GitHub releases ──► pipeline/build.py ──► site/data/*.json ──► static site (site/)
   (parquet)                 schema check            ~250 KB            vanilla JS, no build step
                             compute 26 stats
                             pick today's card
```

- **`pipeline/stats_def.py`**: every stat's plain-language copy (what, how, why, where it misleads) and its daily question wording.
- **`pipeline/build.py`**: downloads the data, checks that every column it reads still exists, computes the stats, and writes the JSON.
  - If nflverse renames or drops a column, it stops with `SCHEMA CHANGE …` and exit code 2. Nothing is written, so the site keeps its last good data.
- **Daily card**: chosen deterministically from the date. It rotates groups, doesn't repeat a stat for about three weeks, and draws distractors from players with large samples (recognisable names).
  - Each card is saved to `site/data/days/<date>.json` as a snapshot, so the archive shows the numbers as they were that day.
- **`.github/workflows/daily.yml`**: runs every day at 14:00 UTC. It builds the data, commits it (so the archive persists) and deploys to GitHub Pages.
  - Not active until the repo is pushed to GitHub and Pages is set to "GitHub Actions".

## Data and licences

| Source | Used for | Licence / credit |
|---|---|---|
| [nflverse](https://github.com/nflverse/nflverse-data) play-by-play, players | EPA per dropback, rush success, pass rate over expected, 4th-down go rate, no-huddle rate, names/positions | CC-BY 4.0, credit nflverse |
| [FTN charting](https://ftnfantasy.com/data) via nflverse | Interception-worthy throws, drops, contested and created catches, motion, play-action, RPO, screen, blitz rates | CC-BY-SA 4.0, credit "FTN Data via nflverse". **Stats derived from it are shared under CC-BY-SA 4.0.** |
| NFL Next Gen Stats via nflverse | Time to throw, tight-window throws, air yards vs sticks, CPOE, separation, cushion, YAC over expected, air-yard share, rush yards over expected, stacked boxes, time to the line, rushing efficiency | NFL-owned data with no explicit open licence. Credited, shown as aggregates only, no bulk download. |

Deliberately **not** used: Pro-Football-Reference-sourced datasets (`pfr_advstats`, `snap_counts`). Sports Reference's terms restrict competing databases and use of their content with AI tools.

The site has no accounts, cookies, analytics or ads. Answers and streaks live only in the visitor's browser (localStorage).

## Not yet decided

- Code licence (none chosen yet).
- Public GitHub repo + Pages (needed for free hosting). Nothing is published until the owner says so.
