#!/usr/bin/env python3
"""Build ``football/rivalry_data.py`` from Wikipedia's list of college football rivalry games.

ESPN carries no rivalry marker (checked on Clemson-South Carolina and Army-Navy: empty ``notes``,
no field in the summary), so the board keeps its own table of FBS pairs, keyed by ESPN team id
(abbreviations are not unique across divisions). Run by hand, review the diff, commit:

    python scripts/build-rivalries.py            # fetch, match, write
    python scripts/build-rivalries.py --check    # exit 1 if the committed file is stale

Source: https://en.wikipedia.org/wiki/List_of_NCAA_college_football_rivalry_games (CC BY-SA).
Only pairs where both schools are FBS and matched are written; the rest are printed so a person
can add an ``ALIASES`` row or drop them. Names are shortened for the panel by ``SHORT_NAMES``.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))
OUT = REPO_ROOT / "src" / "scoreboard" / "football" / "rivalry_data.py"
API = (
    "https://en.wikipedia.org/w/api.php?action=parse&prop=wikitext&format=json&formatversion=2"
    "&page=List_of_NCAA_college_football_rivalry_games"
)
DASH = "\u2013"
SECTION = "==NCAA Division I Football Bowl Subdivision=="

#: Wikipedia school name -> ESPN ``location`` where the two differ.
ALIASES = {
    "Miami (FL)": "Miami",
    "Miami (OH)": "Miami (OH)",
    "Louisiana\u2013Monroe": "UL Monroe",
    "UMass": "Massachusetts",
    "Pittsburgh": "Pittsburgh",
    "Hawaii": "Hawai'i",
    "San Jose State": "San José State",
    "FIU": "Florida International",
    "UCF": "UCF",
    "Louisiana": "Louisiana",
    "Sam Houston": "Sam Houston",
    "Ole Miss": "Ole Miss",
    "Appalachian State": "App State",
}

#: Wikipedia's game name -> what the panel says (<= 20 chars, capitals). Anything else is the
#: name in capitals with "Rivalry" / "Game" dropped, cut by the display when it is too long.
SHORT_NAMES = {
    "Army\u2013Navy Game": "ARMY-NAVY",
    "Clemson\u2013South Carolina rivalry": "PALMETTO BOWL",
}


#: Pairs Wikipedia lists as ``Team-Team`` with no name or trophy, given the name fans use. Keyed by
#: the two Wikipedia school names, in either order. Only names that are certain belong here; a pair
#: with none stays ``RIVALRY`` (about 100 do, and most are just long series).
PAIR_NAMES = {
    frozenset(("Kentucky", "Tennessee")): "BATTLE FOR THE BARREL",
    frozenset(("LSU", "Texas A&M")): "BATTLE LINE",
}


def fetch_wikitext(saved: Path | None = None) -> str:
    """The page's wikitext: ``saved`` is an API reply already on disk (Wikipedia rate-limits)."""
    if saved is not None:
        return json.loads(saved.read_text())["parse"]["wikitext"]
    request = urllib.request.Request(API, headers={"User-Agent": "led-scoreboard-build/1.0"})
    with urllib.request.urlopen(request, timeout=30) as resp:
        return json.load(resp)["parse"]["wikitext"]


def split_row(row: str) -> list[str]:
    """A template row's fields, splitting on ``|`` outside ``[[ ]]``."""
    fields, depth, cur, i = [], 0, "", 0
    while i < len(row):
        two = row[i : i + 2]
        if two == "[[":
            depth += 1
            cur += two
            i += 2
        elif two == "]]":
            depth -= 1
            cur += two
            i += 2
        elif row[i] == "|" and depth == 0:
            fields.append(cur)
            cur = ""
            i += 1
        else:
            cur += row[i]
            i += 1
    fields.append(cur)
    return fields


def label(field: str) -> str:
    """The display text of a wiki link (``[[A|B]]`` -> ``B``) or plain text."""
    m = re.match(r"\[\[(?:[^\]|]*\|)?([^\]]*)\]\]", field.strip())
    return (m.group(1) if m else field).strip()


def school(field: str) -> str:
    """``[[Clemson Tigers football|Clemson]]`` -> ``Clemson``."""
    return label(field)


def _bare(school_name: str) -> str:
    """``Miami (FL)`` -> ``miami``: a school without its disambiguator, for comparing."""
    return norm(re.sub(r"\(.*?\)", "", school_name))


def panel_name(game: str, trophy: str, a: str, b: str) -> str:
    """The panel's name for a rivalry: its own name, else its trophy's, else just ``RIVALRY``.

    A row with no article of its own is listed as ``Team-Team`` (an en dash): that is not a name."""
    if game in SHORT_NAMES:
        return SHORT_NAMES[game]
    pieces = {_bare(p) for p in game.split(DASH)}
    if len(pieces) == 2 and pieces == {_bare(a), _bare(b)}:
        game = trophy
    # A trophy cell can hold two links ("[[Makala Trophy]], [[Florida Cup]]"): the first is enough.
    game = re.sub(r"\[\[(?:[^\]|]*\|)?([^\]]*)\]\]", r"\1", game).split(",")[0]
    name = re.sub(r"(?i)\b(football )?rivalry\b|\bgame\b", "", game).strip(f" {DASH}-")
    name = re.sub(r"\s+", " ", name).upper()
    if name in ("", "THE", "BIG"):  # "The Game" and "The Big Game" are the names
        name = re.sub(r"\s+", " ", game).upper()
    return name.replace(DASH, "-") or "RIVALRY"


def parse(text: str) -> list[tuple[str, str, str, str]]:
    section = text.split(SECTION)[1].split("\n==")[0]
    rows = []
    for raw in re.findall(r"\{\{Trophy game\|(.*)\}\}", section):
        f = split_row(raw)
        if len(f) < 4:
            continue
        rows.append((label(f[0]), label(f[1]), school(f[2]), school(f[3])))
    return rows


def directory():
    from scoreboard.football.api import LEAGUE_COLLEGE, FootballClient

    table = FootballClient(league=LEAGUE_COLLEGE).college_teams()
    if table is None:
        raise SystemExit("ESPN's FBS team table could not be read")
    return table


def norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def build(saved: Path | None = None) -> tuple[str, list[str]]:
    table = directory()
    by_loc = {norm(t.location): t for t in table.teams}
    pairs: dict[tuple[int, int], tuple[str, str, str]] = {}
    unmatched: list[str] = []
    for game, trophy, a, b in parse(fetch_wikitext(saved)):
        ta = by_loc.get(norm(ALIASES.get(a, a)))
        tb = by_loc.get(norm(ALIASES.get(b, b)))
        if ta is None or tb is None:
            unmatched.append(f"{game}: {a} / {b}")
            continue
        key = tuple(sorted((ta.espn_id, tb.espn_id)))
        name = panel_name(game, trophy, a, b)
        if name == "RIVALRY":
            name = PAIR_NAMES.get(frozenset((a, b)), name)
        pairs[key] = (name, ta.abbrev, tb.abbrev)  # type: ignore[assignment]
    lines = [
        '"""College football rivalries (generated by ``scripts/build-rivalries.py``; do not edit).',
        "",
        "ESPN has no rivalry marker, so the board keeps this table: a pair of ESPN team ids -> the",
        "game's panel name. Source: Wikipedia's list of NCAA college football rivalry games",
        "(CC BY-SA).",
        '"""',
        "",
        "from __future__ import annotations",
        "",
        "#: ``(low id, high id): name``; the comment gives the two abbreviations.",
        "RIVALRIES: dict[tuple[int, int], str] = {",
    ]
    for (x, y), (name, aa, bb) in sorted(pairs.items(), key=lambda kv: kv[1][0]):
        lines.append(f'    ({x}, {y}): "{name}",  # {aa}-{bb}')
    lines.append("}")
    return "\n".join(lines) + "\n", unmatched


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--saved", type=Path, help="a saved Wikipedia API reply instead of fetching")
    args = ap.parse_args()
    text, unmatched = build(args.saved)
    if unmatched:
        print(f"{len(unmatched)} rows not matched (FCS/lower-division, or add an ALIASES row):")
        print("\n".join("  " + u for u in unmatched))
    if args.check:
        return 0 if OUT.read_text() == text else 1
    OUT.write_text(text)
    print(f"wrote {OUT.relative_to(REPO_ROOT)}: {text.count(chr(10)) - 12} pairs")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
