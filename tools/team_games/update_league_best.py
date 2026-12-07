"""Refresh the League Best Of snapshot from NHL regular-season reports."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import date
import json
from pathlib import Path
import subprocess
import time
from urllib.parse import urlencode


OUTPUT = Path(__file__).resolve().parents[2] / "static/team-games/league-best.json"
FIRST_SEASON = 1917
TRACKING_START = 2005
PAGE_SIZE = 100
STATS = ("gamesPlayed", "goals", "assists", "points", "penaltyMinutes", "shots")


def report(kind, name, year=None):
    expression = "gameTypeId=2"
    if year is not None:
        expression += f" and seasonId={year}{year + 1}"
    params = {
        "isAggregate": "true" if year is None else "false",
        "isGame": "false",
        "limit": PAGE_SIZE,
        "sort": json.dumps([{"property": "playerId", "direction": "ASC"}]),
        "cayenneExp": expression,
    }
    rows = []
    total = None
    while total is None or len(rows) < total:
        query = urlencode({**params, "start": len(rows)})
        url = f"https://api.nhle.com/stats/rest/en/{kind}/{name}?{query}"
        for attempt in range(3):
            try:
                page = json.loads(subprocess.check_output(
                    ["curl", "-fsS", "--max-time", "30", url], stderr=subprocess.PIPE))
                break
            except (subprocess.CalledProcessError, json.JSONDecodeError) as error:
                if attempt == 2:
                    raise RuntimeError(f"NHL {kind}/{name} fetch failed for {year or 'bios'} at {len(rows)}") from error
                time.sleep(attempt + 1)
        if total is None:
            total = page["total"]
        if total != page["total"] or len(page["data"]) != min(PAGE_SIZE, total - len(rows)):
            raise ValueError(f"Incomplete NHL {kind}/{name} report for {year or 'bios'}")
        rows.extend(page["data"])
    by_id = {row["playerId"]: row for row in rows}
    if not by_id or len(by_id) != total:
        raise ValueError(f"Missing or duplicate players in NHL {kind}/{name} for {year or 'bios'}")
    return by_id


def season_rows(year):
    skaters, goalies = report("skater", "summary", year), report("goalie", "summary", year)
    tracking = report("skater", "realtime", year) if year >= TRACKING_START else {}
    if tracking and tracking.keys() != skaters.keys():
        raise ValueError(f"Tracking and skater summaries disagree for {year}")
    rows = []
    for pid in sorted(skaters.keys() | goalies.keys()):
        skater, goalie, tracked = skaters.get(pid), goalies.get(pid, {}), tracking.get(pid, {})
        summary = skater or goalie
        values = [summary.get(stat) or 0 for stat in STATS]
        # Emergency-goalie appearances can already be in the skater GP total.
        values[0] = max(values[0], goalie.get("gamesPlayed", 0))
        if summary["seasonId"] != int(f"{year}{year + 1}") or values[0] <= 0:
            raise ValueError(f"Unexpected NHL summary for {pid} in {year}")
        team = summary["teamAbbrevs"].split(",")[-1]
        rows.append([pid, team, *values, tracked.get("hits") or 0, tracked.get("blockedShots") or 0,
                     goalie.get("wins") or 0, goalie.get("shutouts") or 0])
    return rows


def player_bios():
    players = {}
    for kind in ("goalie", "skater"):
        for pid, row in report(kind, "bios").items():
            players[pid] = [row[f"{kind}FullName"], row.get("positionCode") or ("G" if kind == "goalie" else "?"),
                            row.get("nationalityCode") or ""]
    return dict(sorted(players.items()))


def main():
    today = date.today()
    last_completed = today.year - (1 if today.month >= 7 else 2)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--through", type=int, default=last_completed,
                        help="Last completed season's start year")
    parser.add_argument("--out", type=Path, default=OUTPUT)
    args = parser.parse_args()
    if not TRACKING_START <= args.through <= last_completed:
        parser.error("Choose a completed season from 2005–06 onward")
    years = [year for year in range(FIRST_SEASON, args.through + 1) if year != 2004]
    with ThreadPoolExecutor(max_workers=8) as executor:
        bios = executor.submit(player_bios)
        seasons = {}
        for year, rows in zip(years, executor.map(season_rows, years)):
            seasons[year] = rows
            if year % 10 == 0 or year == args.through:
                print(f"Verified seasons through {year}–{str(year + 1)[-2:]}", flush=True)
        players = bios.result()
    missing = {row[0] for rows in seasons.values() for row in rows} - players.keys()
    if missing:
        raise ValueError(f"Missing NHL bios for {sorted(missing)}")
    snapshot = {"players": players, "seasons": seasons}
    temp = args.out.with_suffix(".tmp")
    temp.write_text(json.dumps(snapshot, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    temp.replace(args.out)


if __name__ == "__main__":
    main()
