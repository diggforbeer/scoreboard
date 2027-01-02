# CLAUDE.md

Scoreboard for a 128×32 HUB75 LED matrix (two 64×32 P2.5 panels) on a
Raspberry Pi 4, shipped as a flashable image built by rpi-image-gen in CI.
Python app in `src/scoreboard/`; image definition in `image/`.

## Workflow

- **`main` is protected.** No direct pushes; every change is a branch and a
  pull request (`gh pr create`). CI must be green. A code-owner review is
  required, and GitHub never counts the author's own review, so PRs the
  owner authors need the admin bypass to merge.
- **GitHub Issues is the backlog.** Before starting anything new, check
  `gh issue list`; work that's already an issue should reference it. When
  you discover new work — a decision to make, a follow-up, something to
  verify on hardware — file an issue rather than leaving a TODO in code or
  a note in a commit message. Use the area labels: `display`, `hardware`,
  `image`, `audio`, `ci`, plus GitHub's `bug` / `enhancement` /
  `documentation`.
- **PRs close issues.** Put `Closes #N` in the PR body so merging closes
  the issue. One issue per PR where practical.
- **Decisions live in issues, not chat.** If a choice is waiting on the
  owner (e.g. #5, the favourite marker), the options and recommendation
  go in the issue so the next session can pick it up.
- `.github/pull_request_template.md` has the checklist: tests, lint,
  snapshot diff reviewed, docs updated.
- **`@claude` mentions trigger a cloud Claude Code run** (`.github/workflows/
  claude.yml`, `anthropics/claude-code-action`) — write `@claude` in an
  issue, a comment, or a PR review and it responds there, on GitHub's own
  runners, independent of any local session. Deliberately gated on the
  mention, not `issues: opened` alone: this repo's every-issue-gets-a-PR
  backlog flow means an agent that reacted to every filed issue unprompted
  would fight the workflow above, not help it. Bills against the Claude
  Code Pro/Max subscription, not metered API usage: needs the
  `CLAUDE_CODE_OAUTH_TOKEN` repo secret set (Settings → Secrets and
  variables → Actions), generated locally with `claude setup-token`.
- **It can run this repo's own tests and lint, and (best-effort) open its
  own PR.** The action's tag-mode default `--allowedTools` is a fixed,
  narrow list with no general Bash (confirmed by reading
  `anthropics/claude-code-action`'s own source, not assumed) — `claude.yml`
  extends it via `claude_args` to allow setting up the venv, `pytest`,
  `ruff check`/`format`, and `gh pr create`, and instructs it (via
  `--append-system-prompt`) to actually run the test/lint suite before
  claiming success and to call `gh pr create` itself for issue-triggered
  runs. That second part overrides a default that's hard-coded into the
  action's own base prompt (issue-triggered runs are told to only leave a
  compare/quick_pull link) — there's no dedicated toggle for it, so it's a
  best-effort prompt override, not guaranteed; verify it actually opened a
  PR rather than just a link before trusting it. Either way, review what
  it produces the same as any other PR — a real test run doesn't make the
  *change* correct, only that it doesn't fail the suite as written.
- **The cloud run's venv is built by a workflow step, not by Claude.**
  `claude.yml` runs `setup-python` + `pip install -e '.[dev,e2e]'` and puts
  `.venv/bin` on `PATH` before the action starts, so a run only needs plain
  `pytest` / `ruff` calls. Runs that had to build the venv themselves kept
  getting those commands denied (the action redacts which one), e.g. PR #305.
- **What a cloud run can actually execute, concretely.** The current
  full `--allowedTools` list lives in exactly one place --
  `claude.yml`'s own `claude_args` -- and is intentionally not
  duplicated here verbatim, since the two would drift the moment either
  changes; read that file for the exact string. In broad strokes, as of
  this writing it covers: venv setup and test/lint (`python3 -m venv`,
  `source`/`. path/to/activate`, `pip install`, `pytest`, `ruff check`,
  `ruff format`), `python3` and `scoreboard` generally plus
  `playwright install` (for rendering/screenshotting the admin page or
  demo-mode panel scenes, #153), `git fetch`/`git merge`/`gh pr view`
  (resolving a merge conflict against `main`), and
  `gh pr create`/`gh issue create`/`gh issue list`/`gh issue close`/
  `gh issue view`/`gh label list`. Deliberately **not** `Bash(gh:*)` or
  general Bash -- see `claude.yml`'s own comments for why, and extend
  the list there (one confirmed-blocked command at a time, with the
  real evidence for why) rather than assuming a tool exists because it
  would be convenient.
- **To actually reproduce CI locally or in a cloud run**, this is what
  each `ci.yml` job runs, in order -- the same commands work either
  place:
  ```bash
  python3 -m venv .venv && source .venv/bin/activate   # skip if .venv already exists
  pip install -e '.[dev]'
  COVERAGE_CORE=sysmon pytest -n auto --cov --cov-report=term-missing   # what CI runs: line coverage, ~1.4x the plain run; plain `pytest` (no --cov, no -n) is fine too, just less CI-faithful
  ruff check .
  ruff format --check .
  ```
  `ci.yml` also runs a `shell` job (`shellcheck` on `scripts/*.sh` and
  the two grow-rootfs/setup-ap scripts) and a `layer-lint` job
  (`python -m py_compile image/files/scripts/scoreboard-provision` plus
  parsing the image layer YAML) -- neither is in the cloud run's
  allowlist today (no `Bash(shellcheck:*)` or general Bash), so a cloud
  run can't reproduce those two locally; they're still checked by CI
  itself on the PR regardless.

## Football work (`football` branch)

Football screens are designed and tracked in two files at the repo root, which go
together: **`football_screen.md`** (screens, timing, open questions, the todo
list) and **`football_api.md`** (what ESPN's undocumented feed returns, checked
against real games). Read both before touching football code, tick the todo
list in the PR that does the work, and put new findings about the feed in
`football_api.md`. What the board shows with no game on (pregame, bye, the idle
rotation) is proposed in **`screens_not_during_games.md`**. Boards only get this branch's builds if the owner picks
`football` under Software update (see README, "Following a branch").

**Adding a football screen:** `football/director.py` decides what is on screen (stages per play,
scope, reversals; it draws nothing) and `display/football_plays.py` draws it. A screen is one
registered function (`@play_screen(PlayKind.X)` or `@event_screen(EventClass, stage)`); anything
unregistered falls back to a generic version. Add its demo steps to `football/demo.py`, render
with `scripts/render-screens.py --sport football`, and retire its mockup (see `football_screen.md`,
"Play scenes" and "Real renders").

**Adding a football idle screen** (#423-#429): register it in `football/idle_screens.py` with
`@idle_screen("fb_...")`, a `should_show(IdleContext)` that is false when its data is missing, and draw
it in the app's `fb_*` dispatch. `FootballMode._idle_kind` picks the screen (live game, countdown, final
hold, football's rows of the one `[[rotation]]` list, the clock); the idle screens are 128px only. The
rotation rows come to football through its settings view (`TeamView.idle_rotation`); its two timers,
page length, screen lengths and toggles are `[football]` settings with their own admin-page section,
`football_rotation` (the old `[[football.rotation]]` list was merged into `[[rotation]]`).
The holiday overlay is sport-aware (`display/holiday.use_sport`): in football mode a **game screen**
(`app.FOOTBALL_GAME_SCENES`) is decorated only on a Thanksgiving or Christmas game
(`football/idle_views.game_holiday`, the game's own date in the board's zone) and only if that theme
is ticked; the clock and the other football screens keep the season's holiday.

## College football (`college-football` branch)

College football (FBS) is its own sport in the ranked `[[teams]]` list (`sport = "college"`), run by
a second `FootballMode` over ESPN's college feed; the NFL and FBS share abbreviations and ESPN ids,
so every lookup goes through a per-league team directory (`football/teams.py` `use_directory`).
Work is tracked in epics #532-#538 and done on the integration branch `college-football` (never
`main`); boards can follow it under Software update. **An unattended session working that backlog
follows `docs/college-loop.md`**: the queue, the per-issue steps, auto-merge on green CI, and the
rules it never breaks. Mockups of every college screen: `python scripts/college-mockups.py`
(images in `docs/college/`). Live-game capture: `scripts/capture-college-live.py`.
Every college timeout gets the team-stats card (owner's call, 2026-11-22): the college feed has no "Official Timeout" (every stoppage is "Timeout <team>", TV ones included), so `Director(stats_at_timeouts=True)` (set by `FootballMode` for college only; the NFL is unchanged) puts the STATS stage on a `TIMEOUT` play, held until the next play, in a scores-only director too (`_is_score_stage`). College has its own rows (`stats.COLLEGE_PAGES`: no yards per play or sacks in its boxscore; `GameStats.layout`). Mockups 41-42 in `docs/college/`.
The stats card also comes at the end of the 1st and 3rd quarters (`PlayKind.END_PERIOD`, #549; both leagues since 2026-11-26, as is the halftime cycle below, after an NFL halftime showed only the score; `Director._is_break`: the 2nd's is the halftime's and nothing follows the 4th), and **halftime alternates the card with the stats' pages** (`FootballMode._halftime_cycle`: `HALFTIME_CARD_SECONDS` 15s, then each page `stats_seconds`, round again, a pure function of how long the half has run via `_half_since`; the plain card until the stats arrive, 128px only). A score screen still wins: the cycle only runs when the director has nothing on.
The halftime card never shows rank badges (owner's call, 2026-11-22, seen on a real board: a number before each team cluttered the score line), and neither does a **live** game's scoreboard or field band (same night, same reason); the pregame scoreboard, the upset alert and the other screens keep theirs.
The red zone marker (#562) is the NFL's drawing on the live field/scoreboard, driven by ESPN's `isRedZone`
**as sent** (never derived from the yard line: the flag was not seen true in the one live game captured);
no flag, no possessor or no situation draws nothing. On the field band a long down (`1ST&GOAL`) shrinks to
`1&G` / `2&7` only when four-letter college abbreviations and a wide score leave no room for it. After a
game, replay the final `summary` through the director (`tests/test_football_replay_clemson_duke.py`)
instead of capturing live: a capture only runs while an agent turn does.

## Commands

```bash
./scripts/setup-dev.sh               # first time: .venv, dev extras, scoreboard.local.toml, logos
source .venv/bin/activate
pytest                               # 199 tests, ~1s, fully offline
pytest -s tests/test_render.py       # prints every rendered frame as ASCII
pytest --update-snapshots            # after an INTENTIONAL layout change; then review the diff
ruff check . && ruff format .        # CI runs both; an unused `noqa` fails CI (RUF100)

scoreboard --demo                                            # loop every scene with made-up games; with `--sport football`, the football steps (silent)
scoreboard --dump                                            # today's scores as text; no display
scoreboard --backend RGBMatrixEmulator -c scoreboard.local.toml   # live board at http://localhost:8888
python scripts/preview.py --fixture                              # frames as ASCII, offline
python scripts/render-screens.py                                 # docs/screens/*.png for screens.md; rerun after a layout change
python scripts/render-screens.py --sport football                     # docs/football/*.png from football.demo steps; --check fails when stale
python scripts/fetch-logos.py                                    # team logos -> assets/logos/ (git-ignored)
python scripts/fetch-logos.py --sport football                        # football logos (12px, 16px) -> assets/logos/football/ (git-ignored)
./scripts/fetch-vendor.sh                                        # HUB75 driver source -> image/files/vendor/
```

`scoreboard.local.toml` is the git-ignored dev config. Same format as the
file the Pi reads from its boot partition (`image/files/boot/scoreboard.toml`).

## Testing conventions

- **Every rendered scene has a snapshot** in `tests/snapshots/*.txt` (ASCII,
  128 wide, full 32 rows so vertical position is fixed). Names: `text_*`
  for the abbreviation layout, `logo_*` for the logo layout, plus `clock`,
  `message_*`. A one-pixel change fails the test.
- **Snapshots alone are not enough.** Each scene also has structural
  assertions in `tests/test_render.py` (`assert_game_layout`,
  `assert_logo_layout`, `assert_indicator`, `assert_centered`): nothing
  off-panel, text centred, scores right-aligned, colours by state, favourite
  underline only where it belongs. Add both when adding a scene.
- **Tests are hermetic.** No network, no hockey artwork. Logo tests use
  synthetic circle PNGs in team colours (`synthetic_logos` fixture).
  `tests/fixtures/score.json` is a trimmed real API capture; `test_flow.py`
  builds games with its `game()` helper.
- **Time is injectable.** `ScoreboardApp(clock=..., monotonic=...)`; the
  `Clock` and `tick()` helpers in `tests/test_flow.py` walk a whole game day.
  Advancing time without `tick()`/`refresh()` trips the real 15-minute
  staleness guard and yields `no_data` — that is correct, not a bug.
- **The drawing canvas is a recorder.** `display/ascii.py` `AsciiCanvas`
  records `SetPixel` calls and out-of-bounds attempts. The emulator's
  `graphics` module is pure Python, so it draws through this canvas exactly
  as the real binding would.
- `tests/test_app.py` `FakeCanvas`/`FakeMatrix`/`FakeClient` are shared by
  `test_flow.py`. `FakeClient` records `situation_calls` and `schedule_calls`.
- **The one deliberate exception to "hermetic": `tests/e2e/`.** A real
  Chromium browser (Playwright) against a real `admin_server.py`
  subprocess serving a real `frontend/dist` build (#178 story 10's own
  follow-up) -- excluded from the default `pytest` run by a `e2e` marker
  (`pyproject.toml`'s `addopts = "-q -m 'not e2e'"`), run explicitly with
  `pytest -m e2e` after `pip install -e '.[dev,e2e]'` +
  `playwright install chromium` + building the frontend. Its own CI job
  (`ci.yml`'s `e2e`) does exactly that on every PR. Every story of the
  admin-page rebuild was verified this same way by hand, once, per story
  -- this codifies the smallest useful slice (page loads, one save
  round-trips) so a regression in the "static page + WebSocket on one
  port" mechanism itself is caught automatically instead of relying on
  that manual discipline continuing forever.

- **`screens.md` is the screen guide, and its pictures are generated.**
  `scripts/render-screens.py` draws every `demo_steps()` scene (each has a
  unique `name`) through the real renderer into `docs/screens/`, with
  synthetic circle logos (the crests aren't committed). `tests/
  test_screens_doc.py` fails if an image is stale or orphaned, if a
  `Scene.kind` is missing from the guide, or if a demo step's image isn't
  shown in it. A new scene: add a named demo step, regenerate, write its
  section.

## Rendering rules

- One code path: logos and text draw through `SetPixel`; never `SetImage`.
  Hardware, emulator and tests must render identically.
- Layout constants live in the renderer and are mirrored in
  `tests/test_render.py` (`SCORE_BASELINE=13`, `RULE_Y=19`, status
  baseline `H-2`, logos 32px at each edge). Change both together. There is
  no favourite-team marker on the game scene at all -- #5 tried amber score
  digits, #33 removed them outright; don't reintroduce one without a new
  decision to do so.
- The game/goal/preview scenes are computed from `self.width`, not
  hardcoded to 128 -- but at the default 128px (two chained 64x32 panels),
  two full 32px logos leave the 64px column between them untouched, while
  on a single 64x32 panel (`chain_length = 1`) they'd meet with zero room
  left for the score column (#38). `Renderer._logo_span` handles this by
  cropping each logo's centre-facing edge -- never its outer, panel-flush
  edge -- down to half its width and no further, rather than shrinking the
  artwork to a smaller square; `Renderer._LOGO_MIN_MIDDLE` is the reserved
  middle-column width that decision is tuned against (32px, so two-digit
  scores still clear each other at 64px). Alternatives considered and
  rejected in #38: shrinking to smaller logos (loses recognisable detail
  faster than cropping does) and alternating a single full-size team per
  frame (changes the scene's information density, not just its size).
- Fonts are vendored BDF (`fonts/`): `7x13B` scores/abbrevs, `6x10` preview
  day, `5x7` status, `4x6` power-play indicator. Glyphs can have a blank
  edge column, so alignment assertions allow 1px.
- Team colours (`display/teams.py`) are LED-tuned: navy/burgundy identities
  are lifted to a brighter secondary so they don't read as black.
- Logo variant is `dark` for a reason: several teams' `light` marks are
  near-black (TOR light leaf: 67/255 luminance vs 228 for dark).
- Some official crests don't downscale legibly at 32px no matter the
  variant -- fine linework (shield stripes, letterform strokes) turns to
  mush, same failure mode regardless of colour. `display/logos.py`'s
  `default_directories()` checks `assets/logos/overrides/{size}/{variant}/`
  *before* the fetched directory for exactly this (#12); WSH is the first
  one there. That override is NOT the hockey CDN's `WSH_dark.svg` cropped
  smaller -- that endpoint serves an ornate eagle+shield+sword mark, not
  the team's actual current primary logo (the bold two-wing "W" with a
  simple eagle head). The override PNG was built from a user-supplied
  reference photo: flood-fill background removal from the image border
  inward (protects internal whites -- the eagle head, the outline stroke
  -- that aren't connected to the border, unlike a naive "remove all
  near-white pixels" threshold would), then the same crop-to-bbox +
  LANCZOS-to-32px pipeline `fetch-logos.py` already uses for every other
  team. If another team's crest needs this treatment, check whether the
  CDN is even serving their true current primary mark before assuming the
  crest itself is just "too detailed" -- verify like this one was, don't
  assume the auto-fetched SVG is right by default.


## Engine and shell (Android prep)

`ScoreboardApp` is the engine (fetch, pick the scene, draw) plus a **shell** only the Pi has (GPIO
button, light sensor, audio, the admin and WiFi-setup pages, the mDNS alias, the join attempt).
`scoreboard/engine.py` `Engine` runs the same app with the shell off, on a pure-Python backend
(`display/software.py`: no `rgbmatrix`, no browser; text placed like the C++ driver via
`mirror.parse_bdf`), and hands back `Frame`s: `start()`, `step()` (one `tick()` plus `draw()`),
`latest_frame()`, `frame_interval()`. A host that owns its own loop (an Android service via Chaquopy,
a screenshot script) pumps it. `ScoreboardApp.run()` is the board's loop: `start()`, then each pass
`tick()` plus the shell steps, `draw()`, sleep. `Scene` lives in `scene.py` (re-exported by `app`)
so drawing code never imports `app`. **`tests/test_engine.py` fails if anything under `display/`,
`hockey/` or `football/` imports the shell modules or a hardware library**: keep the drawing and
data code shell-free, and add any new board-only module to its `SHELL` set.

## Ranked teams (epic #470)

One ranked `[[teams]]` list (hockey and football mixed, up to 12, rank 1 first) replaced the old
`sport`, `favourite_team` and `also_follow` settings (retired keys are ignored with one warning and
dropped on the next save; there is no migration). The admin page's "My teams" card edits it.

- **The favourite is the owner**: the highest-ranked team that is live, else inside its countdown
  window, else in a held final (`scoreboard/priority.py`, `Priority.owner`); the better rank wins
  across sports and the most recent final wins among finals. The other ranked teams of a sport are
  *followed* (quick banners, the ding). With nobody on, the sport's **lead** team (its highest-ranked)
  is the favourite for the idle screens.
- **Both feeds run** when a team of each sport is ranked (or none is); the app runs one sport's
  machinery at a time (`ScoreboardApp._choose_sport`, never twice within 15 s) and polls the other
  lightly. With nothing on there is **one idle rotation**: the `[[rotation]]` list holds screens of
  either sport (hockey's, `fb_preview`/`fb_standings`/`fb_week`/`fb_schedule`, and the clock), up to 20
  rows. Consecutive rows of a sport form a *segment* (the clock joins the run it sits in) and the board
  alternates between segments, the sport of the segment having the board, each for its lead team
  (`priority.idle_segments` / `segment_at`, pure functions of the clock; a segment's rows start at its
  top). Rows of a sport with nothing on are skipped: football's with an empty slate, hockey's only out of season or with its feed down (`ScoreboardApp._hockey_in_season`: games today, else a next game for the lead team; `score/now` is one day, so Christmas used to drop every hockey row). A turn lasts what its rows can draw now (`ScoreboardApp._idle_turns`), not their configured total: a row with nothing to show takes no time, and a turn with nothing to draw is dropped, its clock rows joining the next one (longer turns wrapped round to their first screen again; a fallback scoreboard is not in the list). Rows play in list order, the clock included, and two idle turns switch without the 15 s dwell. With no `[[rotation]]` each sport's default is
  used, in the order of the lead teams' ranks (one segment per sport, as before).
- **Night-game slots**: `TNF`, `SNF` and `MNF` can be ranked in the football list like teams
  (`football/teams.py` `NIGHT_SLOTS`, `in_night_slot`: kick-off on a Thursday / Sunday / Monday
  from 7pm Eastern, the league's own zone). A slot gives a moment for every game in it, so it shows that
  night's game when nothing ranked above it is on (live, countdown, held final, as for a team). It
  is not a team: no horn, no idle screens, no colours (`lead`, `teams_for` and `colour_team` skip
  it). The moment's team is a ranked team in the game, else the home side, so the screens have a
  side to favour. A slot alone still starts the football feed.
- **The peek (#645)**: while a lower-ranked game is live, a sport's **lead team's countdown** borrows the
  screen for 15 s every 3 minutes (`PEEK_SLOT_SECONDS` / `PEEK_PERIOD_SECONDS`, a pure function of the
  clock; owner's call, 2026-12-04), so you know your main team is up soon. Only each sport's lead team
  (hockey, football and college), only when it outranks the live game, never a night-game or bowl slot,
  never a final; several take turns, one slot each. `Priority.board` returns `(owner, peek)`: the **owner
  is unchanged**, and `ScoreboardApp._peek_scene` (in `select_scene`, below the upset and champion
  takeovers) draws the countdown over whichever sport is running. So there is **no sport switch**: nothing
  is reset, re-baselined or cached again, and a goal in the live game still sounds (its goal screen can
  be missed if it lands inside the 15 s). Hockey's is `_countdown_or_preview` (no streak tag: the
  favourite is the live team), football's and college's `fb_countdown` (128px panels only).
- **The screens read the favourite through `priority.TeamView`**: `ScoreboardApp._hockey_cfg()` and
  `_football_cfg()` wrap `[scoreboard]` / `[football]` and supply `favourite_team`, `followed_teams`
  and `horn_team`. Prose below that says "the favourite" or "followed teams" means those.
- **The horn is the lead team's of each sport** (the highest-ranked hockey team, the highest-ranked
  football team), in that sport's own screens; another followed team's goal gets the secondary sound.
- **A score in a sport not on screen** (owner's call, 2026-12-29) is one short `score_news` card and
  the ding, for lead and followed teams alike: no horn, no goal light, nothing for opponents
  (`scorenews.py`; `ScoreboardApp._watch_other_scores` for football and college,
  `_note_hockey_scores` for hockey, whose light poll now runs at the live cadence while a ranked
  team's game is live). It waits behind goal screens and football celebrations. MQTT events are not
  emitted for these yet. Not seen on a real board.
- **Colours** (the clock, the Christmas tree, the holiday overlay) follow the overall rank 1.
- **No team ranked**: every live game takes a turn (hockey before football), else hockey's
  no-favourite flow (every game, or the clock).
- The tests build favourites with `tests/teamcfg.py` (`fcfg`, `hcfg`, `set_favourite`, ...).

## App flow

`_select_base_scene` always tries the favourite first (`_favourite_scene`,
default favourite `NSH`): `select_scene()` picks live → final (held
`final_hold_minutes` from when the game *ended*, not from when we first
saw it final -- exact if we watched it finish, estimated from the start
time otherwise; see `Game.estimated_end`) → today's game if pregame else
next from the season schedule → countdown inside `countdown_hours`,
preview beyond. `_favourite_scene` returns `None` immediately with no
a favourite (the owner of the ranked `[[teams]]` list, below), or falls through to the idle rotation (below)
having nothing to show -- either way the board then cycles every game
today by index, `rotate_seconds` each (#150 removed the old two-value
`rotation` ("favourite"/"all") setting that used to gate this: a future
multi-favourite "red-zone" feature needs "which game(s) currently preempt
the rotation" to be a richer question than that toggle could express, so
it was deleted rather than built on top of).

**Followed teams (#260).** The other ranked hockey teams in `[[teams]]` are followed: extra teams
beside the favourite (`ScoreboardConfig.followed_teams` is favourite
first, then these; unknown abbreviations and the favourite itself are
dropped at load). By the owner's decisions in #260, `_followed_turns()`
takes the screen ahead of the idle rotation, **primary-first** (a revision
of #260's original "equal turns"): while the favourite is live and in
play, its game holds the screen alone and other followed teams appear
only when they score. During its intermission or held final, the other
live followed games take `rotate_seconds` turns and the favourite's own
screen drops in for `FAVOURITE_QUICK_TURN` (half) of that each cycle, so
its score stays in view without hogging time from games actually being
played. **Except** an intermission that has its stats screen: its turn is
every page long (`_intermission_turn_seconds`: `renderer.intermission_page_count` x
`INTERMISSION_PAGE_SECONDS`) and the pages count from the turn's start
(`_intermission_turn_start`), so the pages run in order and a followed game's
turn comes after them, not in the middle (seen NSH at DAL with MIN live: a half-rotation
turn showed whichever page the global clock was on). With the favourite not playing, live followed games take equal
turns (intermissions included -- skipping them was considered and not
chosen); if the favourite's game today hasn't started, its countdown/preview
joins as a `FAVOURITE_QUICK_TURN` so a live followed team can't hide it
for the whole pregame (#331). Timed by monotonic time, not `self.index`. An
a followed team's final is not held; the favourite's three stars
interrupt a followed game's turn like a goal does (below), so the turns
can't swallow them. Everything else stays
favourite-only: standings, leaders, matchup, three stars, the countdown/
preview, holiday team colours. With only followed teams and no favourite,
the turns still run, then today's-games rotation as before.

**Broadcast delay (#301).** `scoreboard.broadcast_delay_seconds` (default 0,
admin page Scoreboard > Timing) holds the whole board behind the API, which
runs 30-60s ahead of a TV broadcast. Every fetch result (`score/now`, situation,
shootout, goal scorer) is applied through `delay.py`'s `DelayQueue` instead of
directly, so the score, horn, goal screen, scorer and shootout animation all
shift together; no feature has delay logic of its own. The first result per key
applies at once (after a restart the board shows data immediately and the delay
catches up behind it, never jumping backwards); later ones wait, and never run
before an earlier one for the same key even if the delay is lowered. Side
fetches and `poll_interval()` target `_api_games()` (the undelayed list), not
the delayed `self.games`, so they start when the API says a game is live;
`with_situation` reads `_shown_situations`/`_shown_shootouts`, the delayed
copies. Three stars needs nothing extra: it starts from the delayed final.
Football follows it too: `FootballMode.snapshot` holds the feed's `games` back through its own
`DelayQueue` (the plays already wait in the director's), so the resting field's score, possession and
spot change with the play that caused them. Only `games` is delayed: `fetched_at` (staleness), the plays
and the worker's own poll cadence read the live feed. The scoreboard feed also runs ahead of ESPN's
play-by-play by up to a poll on its own (measured: 0-15s on one game), which a delay of 0 does not close (see `tests/test_football_games_delay.py`).
`football/skew.py` logs that gap per play: `[game] scoreboard names play <id> ...` when the live situation's `lastPlay.id` first shows, `plays feed has <id> ... Ns after the scoreboard named it` when `/summary` lists it, `never listed` if it never does; with the queue's `play shown: id=` line that is the chain `journalctl -u scoreboard | grep -E "skew|names play|plays feed has|play shown"`.
Unverified on hardware (#4) and against a real broadcast.

Power-play state (`situation`) is fetched from `gamecenter/{id}/landing`
**only** for followed teams' live games and the on-screen game, at
`live_poll_seconds`, never during intermission. Do not widen this without
asking; it was an explicit decision.

Goal detection (`_detect_goals`) fires **only** for a followed team's own
score increasing in a game they're playing (`_known_scores`, keyed by
game *and* team since two followed teams can meet) -- never their
opponent's, never an unfollowed game's. In the favourite's own game only
the favourite counts (`_celebrated_teams`), by the owner's call: a
followed team scoring *on* the favourite is an opponent there, so it gets
no goal screen and no scorer screen; two followed teams meeting each
other both count; same scoping precedent as the
power-play indicator above, deliberate, don't widen without asking. It
drives two independent things off one detection: `GoalHornPlayer.play()`
(fires immediately, regardless of what's on screen -- **the favourite's
goals only**; a followed team's goal plays the secondary sound) and a `Scene("goal", …)`
override in `select_scene()` for `goal_flash_seconds`. That override is the
red zone: it replaces any `"game"` scene of a followed game with the
scoring game's goal screen (so a goal in one live followed game interrupts
another's turn), and never interrupts a countdown, preview, idle screen,
or an unfollowed game in today's-games rotation. `goal_detail` (the
scorer, #122) follows the same rule and is polled for every live followed
game; a change to who's followed clears its per-game counts so a newly
followed team's existing goals re-baseline instead of firing. The goal
screen says who scored (#265): `last_goal` carries the scoring team,
`Scene.goal_team` hands it to `Renderer.draw_goal`, which draws "GOAL"
and the team's `TEAM_NAMES` city name (`display/teams.py`; the New York
pair as `NY RANGERS`/`NY ISLANDERS`) in `team_color`, the score below in
white -- falling back to the abbreviation where the name won't fit (a
single 64px panel's 32px middle column). The baseline
score for a game is recorded on first sighting *without* firing, so a game
already 3-1 at startup does not celebrate.

**The favourite's goal light (`display/goal_light.py`).** The favourite's own
goal gets an animated arena goal light, by the owner's call modelled on the
Predators' pennant: big strobing lamp and sweeping beams, GOAL dropping in
letter by letter (7x13B at 2x), a lamp at each edge pulsing in alternation, the
team name small and secondary, then a looping shimmer -- the whole panel, no
logos, no score (`goal_detail` has that). Only the favourite's: followed teams'
goals stay the quick static screen (`draw_goal` with `age=None`). It is a pure
function of `age`; the app derives it (`_goal_age`: `last_goal`'s monotonic
stamp, or the demo step's `animate_goal` start) rather than putting it in
`Scene`, so the scene key stays stable. `_goal_animating` holds the fast
loop for the whole screen; `_goal_building` (the first `BUILD_SECONDS`) makes
the live view wait for the letters to land before snapshotting. Everything is
clipped in `goal_light._Buffer`, so a frame never records off-panel pixels.
Tests: `goal_light_*` snapshots at five ages plus structural assertions in
`test_render.py`; the screen guide image is the settled look
(`GOAL_STILL_SECONDS` in `render-screens.py`). Not verified on hardware (#4):
the cost of the beams on a Pi 4 at 20fps.
**The scorer screen waits for the light (#338).** `_apply_goal_override`
checks `goal_detail` first, and landing usually names the scorer within
seconds, so the scorer used to replace the light almost at once (seen live:
"looked great but was 2 seconds", no error logged). `_goal_detail_override` now
holds the favourite's scorer screen until `_goal_light_end()` (the favourite's
`last_goal` stamp plus `goal_flash_seconds`) and counts its
`goal_detail_seconds` from there. Favourite only, by the owner's call: a
followed team's static flash is still replaced as soon as the scorer is ready.
`goal_flash_seconds` is held to 4-15s (`GOAL_FLASH_MIN/MAX_SECONDS`, config.py):
under 4 the light is cut before the team name lands, over 15 it only repeats
while the score and scorer wait. The boot TOML clamps with a warning; a live
admin save outside the range is rejected (`_FieldSpec.minimum/maximum`), and
the page's input carries the same bounds (`NUMBER_LIMITS`, App.tsx).

**The penalty screen (#340, `display/penalty.py`).** A new call in the
favourite's live game announces itself on a full-panel screen (hazard-tape
border, whistle and ripples, then `PENALTY  NSH` / `#9 FORSBERG` / `SLASHING
2:00`), a pure function of age like the goal light. Owner's call was "do this"
on the issue's recommended options, so: **both teams** in the favourite's own
game only (not followed teams' games), every penalty type, full animation every
time, silent, no config switch. Source is `summary.penalties` in the shared
`landing` payload (`HockeyClient.penalties()`, a fourth reader, no new request),
polled by `refresh_penalties()` at `live_poll_seconds`, skipped in
intermission/shootout, applied through the delay queue. First fetch per game is
a baseline that never fires; `Penalty.key` is period+time+team+player+call.
Fights (any entry at a timestamp with a `fighting` call) collapse into one
`FIGHT` penalty; identical entries (double minor) sum. `_penalty_override` sits
below goal/scorer in `_apply_goal_override`, above blowout/three stars; the
age comes from `_penalty_age`, not `Scene`. Unverified: whether `landing`
lags the whistle on a live game, and hardware cost (#4).

The `three_stars` scene (#156) is the hockey's three stars of the favourite's
game, from `gamecenter/{id}/landing`'s top-level `threeStars` (verified
present on a real final game; `HockeyClient.three_stars()`, a third reader
of the same URL `situation()`/`goal_scoring()` use -- one shared request,
#263). The
trigger is **not** a detector of its own: it's `refresh()`'s existing
first-time-final branch (the one that records `ended_at`), filtered to the
favourite's game and to one we actually watched go live -- a game already
final at startup is a first sighting, same "baseline without firing"
precedent as goal detection, so a restart mid-hold doesn't re-show it.
Fetching is decoupled from that transition (`refresh_three_stars()`, every
loop tick, throttled to `live_poll_seconds`) for the same reason
`refresh_goal_details()` is: `score/now` may flip to FINAL/OFF before
`landing` has named the stars (not verified either way -- the only real
payload checked was days old), so an empty result is retried until the
stars arrive, the game leaves `self.games`, or its `final_hold_minutes`
is over. Fire-once is a separate guarantee (`_three_stars_shown`, pruned
with the other per-game state, #64). It's the last layer of
`_apply_goal_override`'s chain, over the held-final `game` scene only,
for `three_stars_seconds`, then the normal final takes over. Stars are
whoever the hockey named -- either team, never filtered to the favourite.
`Star.goals`/`assists`/`points` are **per-game** totals, not
season-to-date like `GoalEvent`'s `goalsToDate`/`assistsToDate`; a
goalie's entry carries goalie stats instead (unmodelled), so it reads 0
and draws no stat. Layout: one static frame, "3 STARS" plus one tiny-font
line per star (rank, name in team colour, one stat token `2G`/`1A`/`3P`),
between the two logos like `goal_detail`; a name that doesn't fit drops
to the surname, then truncates. The one-star-per-frame alternative wasn't
needed at 128px -- only 12+ letter surnames truncate between logos.

**The intermission stats screen (`intermission`, `display/renderer.draw_intermission`).** In the
favourite's own intermission the game scene's frozen scoreboard is replaced by a two-page table of
the game's team stats (shots, faceoff %, power plays, hits, penalty minutes; blocks, giveaways,
takeaways, the last two periods' shots), away left and home right with the logos at the edges, the
leader of each row in their colour, pages turning every `INTERMISSION_PAGE_SECONDS` (counted from the start of the favourite's turn when other followed games share the screen, else a pure function
of the clock; `Scene.stats_page` is the tick and the renderer takes it modulo its own page count).
By the owner's decisions: **the favourite's game only** (not a followed team's, not a shootout) and
**one extra request, scoped**: `HockeyClient.game_stats` reads `right-rail` (`teamGameStats`,
`shotsByPeriod`; no new endpoint beyond what `season_series` already reads), fetched by
`refresh_intermission_stats` when the favourite's game enters an intermission and every 60 s after
(15 s retry on a failure), on the fetch worker, and forgotten when the intermission ends. The **shot map** (`display/shotmap.py`, the last page of the same screen, 128px only) is a second request on the
same schedule: `HockeyClient.shot_map` reads `play-by-play` (~100-200 KB; shots on goal and goals
with their rink coordinates, each team turned to attack the net at its own end: away left, home
right, from `homeTeamDefendingSide`; a shot on goal the feed gives `zoneCode` `D` (its shooter's own zone) with
coordinates in its own half is mirrored and turned back, `MIRROR_AFTER` = 25 ft past centre, seen NSH at DAL
2026-11-25), also only for the favourite's intermission, held a minute,
retried after 15 s. The screen shows as soon as either the stats or the shots have arrived. Do not
widen either to other games without asking. Until the first answer arrives the plain game scene stays
up. It is the last layer of `_apply_goal_override`, so a goal, penalty, blowout or three stars
still win over it. Not verified against a live intermission (does `right-rail` update during one?)
or on hardware (#4).

The shootout screen (#259) replaces the game scene while `periodType ==
"SO"` and the game is live (a finished one falls back to the plain game
scene, labelled `FINAL/SO`, so the held final reads as a final score --
the grid used to linger after the game, #259 follow-up):
`Game.shows_shootout` -> `Renderer.draw_shootout`, a horizontal grid, away
row over home row, one column per attempt (green disc goal, red X anything
else, dim ring still to come), no shooter names (owner's call). Data is
`summary.shootout` from `gamecenter/{id}/landing` (`HockeyClient.shootout()`),
absent until the shootout begins -- the screen then shows empty rings. Rows
are matched by `teamAbbrev`, never by order. Polled by `refresh_shootouts()`
every `shootout_poll_seconds` (default 5), which also lowers
`poll_interval()` while an SO game is live; same favourite/on-screen scoping
as the power-play indicator, and one last fetch after the game ends so the
deciding shot lands. Unknown `result` values are drawn as misses and logged.
Past 8 columns (sudden death) the latest attempts scroll in. Not verified
against a live sudden-death payload.

**The feed can take a result back for minutes** (seen NSH-FLA 2027-01-01: a scored goal became a
"save" with no shooter or player id for over two minutes, and an unsettled shot arrived the same way).
`Shootout.settled()` (applied in `_on_shootout`, after the raw line is logged) keeps the named result for
such an entry, leaves a new trailing one pending, and counts the tally from the attempts. An overturned
goal that keeps its shooter goes through as sent.

The headline score stays tied through a shootout and only moves when it is
decided, so `_detect_goals` sees the favourite's win as a "goal". The horn
still plays (and still respects the button mute), but
`_apply_goal_override` returns the plain `game` scene whenever
`Game.in_shootout` (`period_type == "SO"`, live or final) -- no `goal` or
`goal_detail` over the grid; three-stars still applies. That one predicate
is the only definition; goal detection itself is not widened.

The newest attempt pops in for `Renderer.SHOOTOUT_ANIM_SECONDS` (1.5s): a
goal grows from a dot to the disc (0-0.9s) then flashes a white ring (to
1.3s); a miss draws its X as two strokes (0-1.2s); the scoring team's tally
blinks for 1s. Ages come from the app, not the renderer:
`_note_shootout_attempts` stamps each attempt's `sequence` with the
injectable `monotonic()` the first time a fetch shows it, and
`draw_scene` passes `now - stamp` to `draw_shootout(canvas, game, now,
ages)`. The first successful fetch for a game is a baseline whose attempts
never animate (same rule as goal detection), so a restart mid-shootout
doesn't replay. Stamps are poll arrival, so the animation can start up to
`shootout_poll_seconds` late, but frames are driven by the clock, not by
polls; the loop uses `ANIMATION_FRAME_INTERVAL` only while a cell is
animating (`_shootout_animating`). Past the window the frame is the static
look.

`Shootout.state(away, home)` (pure, `hockey/models.py`) returns a
`ShootoutState`: `open`, `must_score` (team), `sudden_death`, `decided`
(winner) or `unknown`. Three rounds each; it ends early once one side's
goals exceed the other's plus its remaining shots; once both have shot
three it is `decided` if goals differ, else `sudden_death`, judged only
over rounds both teams have finished. A team `must_score` when the other
side would clinch if its next shot (the team with fewer shots, else the
first shooter) missed. Anything that doesn't look like a complete in-order
feed -- unknown teams, gaps in `sequence`, teams not alternating, event
goals disagreeing with `liveScore`, shooting on past a decision -- is
`unknown`, and the screen then shows plain `SHOOTOUT` with no outline. The
label is `MUST SCORE` (amber, with that team's next pending cell ringed in
a slow 3s breathe off the injected clock), `SUDDEN DEATH`, `SHOOTOUT`, and
(the grid itself is live-only now). The demo (`animate_shootout` steps)
covers a live shootout, a must-score moment, sudden death and the final,
each popping in its newest attempt. None of this is verified on hardware
(#4) or against a live sudden-death payload.

The `standings` scene (#40) is the favourite's conference playoff picture:
`conference_standings()`/`standings_window()` (`hockey/models.py`) rank the
favourite's conference by `conferenceSequence` and trim it to the
favourite plus up to two teams on either side, clamped at either end of
the conference so a team sitting 1st or last still gets a full-size
window. Layout is Option C from #40 (favourite ± a few spots, one screen,
no pagination) -- Option A (paginate the full 8) and Option B
(favourite-centric single line) were considered and explicitly not
chosen. Suppressed entirely until the favourite's own `games_played > 0`:
`standings/now` keeps serving the just-finished season's *final* table
all through the off-season rather than an empty result (verified with a
live call while filing #40), and `games_played` is the only signal on
hand for "is this actually the current season." Only ever shown as part
of the favourite's idle rotation (below), same precedent as the
power-play indicator and goal detection above -- never in place of a live
game or a held final. Standings are polled on an hourly TTL
(`STANDINGS_TTL_SECONDS`), the same idea as `SCHEDULE_TTL_SECONDS` for the
season schedule. `clinchIndicator` values are parsed onto `StandingsRow`
but not rendered or colour-coded -- they're confirmed from only one real,
end-of-season response and not documented anywhere; don't act on them
without verifying against a few more live examples first. Note that the
window itself is a straight `conferenceSequence` cut (favourite ± a few
spots by overall conference rank), not the hockey's actual playoff line
(top 3 per division + next 2 wild cards, conference-wide) -- `StandingsRow.
in_playoff_position` already computes the real rule from `division_sequence`/
`wildcard_sequence` (both parsed, both unused by the renderer today), so a
correction wouldn't need a new API call, just wiring it in; flagged, not
yet decided on.

`_favourite_scene`'s non-live branch (`_rotate_idle_scenes`, #150) cycles
a config-driven list of screens -- `countdown_preview` (auto-switches
between countdown/preview based on `countdown_hours`, same as before;
which one shows isn't a user choice, so it isn't split into two entries),
`standings`, `clock` -- each with its own dwell time, read from an
explicit `[[rotation]]` array of tables in `scoreboard.toml`
(`config.py`'s `RotationEntry`/`_parse_rotation`). No `[[rotation]]` in
the file (`Settings.rotation == []`) falls back to `_default_rotation`,
which derives the pre-#150 list from `rotate_seconds` +
`show_standings` + `show_clock_between_games` (`show_clock_between_games`
still defaults `false`, so an upgraded board's rotation is unchanged
until the owner opts in) -- those three settings are only read for that
derivation and are ignored the moment an explicit `[[rotation]]` exists.
**That was the intent from #150 itself, but `show_standings` didn't
actually honour it until a later fix**: `_standings_scene()` also checked
`cfg.show_standings` directly, so an explicit `[[rotation]]` entry for
`"standings"` could still be silently defeated by a stale `show_standings`
value left over from before a board migrated -- caught when the owner
noticed the admin page's "Show favourite's playoff standings" checkbox
felt redundant once the Rotation section could add/remove that row
directly. Fixed by removing that live check (the gate now lives solely in
`_default_rotation`, where it belongs) and dropping the field from the
admin page's Scoreboard section (`_SCOREBOARD_FIELDS`,
`saveScoreboard`/App.tsx) -- same "received in the asdict payload, not
sent back on save" precedent `savePanel` already set for `pitch_mm`. The
TOML field itself (`scoreboard.toml`'s `show_standings`) stays, for a
board that's never touched `[[rotation]]` at all.
An entry with nothing to show for the current pass (`standings` before
`games_played > 0`, or `countdown_preview` with no upcoming game at all)
is skipped rather than shown blank; the remaining entries keep cycling.
`_rotate_idle_scenes` returns `None` only when every configured entry is
currently unavailable, at which point `_favourite_scene` returns `None`
too and `_select_base_scene` falls through to cycling today's games by
index. Unknown `screen` values and non-positive `seconds` are dropped by
`_parse_rotation` at load time (logged, never fatal, never rendered --
this repo's usual config-typo convention) so `_rotate_idle_scenes` never
has to handle an invalid entry itself. Distinct from `show_clock_when_idle`,
which only covers the unrelated "no games left to preview at all" case
(`_select_base_scene`'s fallback when `_favourite_scene` returns `None`
entirely). Admin-UI support for editing `[[rotation]]` itself is #151, not
built yet -- today it's boot-partition-TOML-only.

`matchup` (#157) is a fourth `[[rotation]]` screen and the first
**opt-in** one (`top_west`/`top_east`, #200, and `leaders`, #201, below are
opt-in too): deliberately absent from `_default_rotation`, so a board
never shows it (or calls `right-rail` at all) unless the owner lists
`{screen = "matchup", seconds = N}` explicitly. It shows the favourite's
head-to-head wins this season against the upcoming game's opponent
(`SeasonSeriesRecord`, drawn away-home like the game scene), fetched per
upcoming game id on an hourly TTL (`SEASON_SERIES_TTL_SECONDS`) with the
same backoff-on-failure as standings -- never live-polled. Skipped for
the pass (not shown blank) with no upcoming game, before the first fetch
lands, or when the API had no usable tally; `0-0` is a real answer and
does render. This is the first scene showing opponent-specific data;
that precedent covers exactly this win tally and nothing broader
(opponent leaders, injuries, etc. each need their own decision). The
finished meetings behind the tally (#168) share that same slot rather than
being a second screen, by the owner's choice: `_split_matchup` turns the
second half of the matchup entry's dwell into `matchup_meetings` (one
tiny-face row per meeting from the favourite's side, oldest first --
`OCT 14 W 4-1`, `OT`/`SO` suffixed; the date, then the suffix, drop on a
64px panel), and the tally keeps the whole slot while no meeting has
finished. Same `right-rail` fetch, no extra request; results are oriented
in `_matchup_scene` (`SeriesMeeting.result_for`), so the renderer never
needs the favourite. Team/player stat leaders (#169) are still a separate
follow-up.

`top_west`/`top_east` (#200) are two more opt-in `[[rotation]]` screens
(also absent from `_default_rotation`): every team of one
conference by `conferenceSequence`, reusing `conference_standings()`/
`_refresh_standings()` from the existing `standings` scene (#40) with no
favourite-window trimming and, by the owner's choice, no `games_played`
gate -- unlike `standings`, it just shows whatever the latest table says.
Layout (`Renderer.draw_conference_leaders`) reuses `_draw_standings_rows`
with a `"WEST"`/`"EAST"` label drawn in the logo's slot instead of the
favourite's crest, so the conference is named without costing one of the
five rows that fit; the favourite is still highlighted if it appears in
the list. The table scrolls (#280, by the owner's call: just the chosen
conference, no parking on the favourite): `_split_slot` ->
`_scroll_conference` turns the offset into the slot's dwell into
`Scene.scroll_px` via `Renderer.standings_scroll_px`, a pure function --
rest `SCROLL_HOLD_SECONDS` (2s) at the top, scroll evenly, rest at the
bottom, so a longer dwell scrolls slower. Never faster than
`SCROLL_MAX_PX_PER_SECOND` (5): the entry's `seconds` is a *minimum*
here, and `_slot_seconds` stretches the slot (~17s for 16 teams) when
that is too short to scroll at a readable pace. `Scene.scrolling` holds the
fast animation loop (and defers live-view snapshots) only while moving.
Rows partly off the panel are still drawn and clipped by the driver, so
a scrolled frame records out-of-bounds pixels below the panel by design.
`division` (#296) is the same table for the favourite's own division
(`division_standings()`, ranked by `divisionSequence`, name in the label
block): opt-in, gated on the favourite's `games_played > 0` like
`standings`. The playoff line (#298: a rule at the real cut on `standings`,
`top_*` and `division`, and after 2nd on the `wildcard` screen) is held back
by the owner's call until `PLAYOFF_LINE_MIN_GAMES` (41, halfway through the
season) games are played by some team in the table (`playoff_line_ready`, applied by
`ScoreboardApp._line`): early on the order is noise and the line misled. The
screens themselves show from the first game.
`SCROLLING_KINDS` lists the scene kinds sharing the scroll.
**Independently built alongside `leaders` (#201) below, and
both features happened to reuse the exact same Scene kind and method name
(`"leaders"` / `_leaders_scene`)** -- merging the two PRs together is what
surfaced it: Python let the second definition silently shadow the first
with no error, and `git merge` didn't flag it as a conflict either, since
the two method bodies sat in different enough surrounding context to
auto-merge cleanly as sequential, not overlapping, hunks. Renamed this
one's Scene kind to `conference_leaders` and its method to
`_conference_leaders_scene`/`draw_conference_leaders` to resolve it --
worth remembering that a clean `git merge` (no `<<<<<<<` markers) is not
proof two independently-built features didn't collide on a name; grep for
duplicate `def`s after merging two features that touch the same area.

`leaders` (#201) is another `[[rotation]]` screen, also opt-in (absent from
`_default_rotation`): the favourite's top goal scorer, top point getter and
top two goalies by `gamesPlayed`, from `club-stats/{TEAM}/now`
(`HockeyClient.club_stats()`, hourly TTL `LEADERS_TTL_SECONDS`, same backoff as
standings, cache keyed by team and reset on a favourite switch). No
minimum-games floor, by the owner's decision: ties -- everyone at zero early
on -- are broken at random once per fetch (`team_leaders()`), so the pick
holds for the TTL rather than flickering per frame. Verified live that the
endpoint returns *empty* `skaters`/`goalies` pre-season instead of last
season's table, so the screen is skipped only on empty arrays. Layout: logo
left like `standings`, tiny-font title + up to four rows. Not yet seen
against a real in-season payload; the layout snapshots (`leaders_logo`,
`leaders_text`) still need generating with `pytest --update-snapshots`.

The `scores` grid (#269) shows several of today's games on one frame:
one 32px column per game (`Renderer.SCORES_COLUMN_WIDTH`, so four at
128px and two at 64px). Each column has the away and home abbreviation
(team colour) and score in `5x7`, the status in the state's colour, and
the period in tiny text under it. A short last page is centred. It draws
no PP/SOG indicator. It comes in two opt-in forms, by the owner's call:
a `"scores_grid"` `[[rotation]]` screen (named `scores` until the admin page made that ambiguous; a saved `scores` still loads, via `ROTATION_SCREEN_ALIASES`) (absent from `_default_rotation`;
`_page_scores` shares the slot's seconds evenly between the pages;
skipped with no games today), and `scoreboard.scores_grid` (default
off), which replaces `_select_base_scene`'s one-game-at-a-time fallback
with grid pages. There, `self.index` is the first game of the current
page and `advance()` steps a page at a time. A single game still gets
the full game scene. The grid fetches nothing new: it reads only
`score/now` (`self.games`). While the grid fallback is up,
`situation_targets()`/`shootout_targets()` drop the index-based
"on-screen" game, since nothing on screen would use it; followed teams'
live games (#260) are still polled. That narrows the power-play scoping
rather than widening it. #260 (follow more teams) is complementary:
`_followed_turns()` runs first and decides which games preempt the
rotation, so the grid only ever covers what's left, and decides how many
fit on a frame.

**A live favourite-team switch used to leave this (and the countdown/
preview screen) stuck on the previous team's opponent for up to an
hour**, found live via the admin page (#178): the upcoming game handed
to `_matchup_scene` comes from `next_favourite_game()`, whose own
`self._schedule` cache is a single season schedule for whichever team it
was last fetched for, invalidated purely by `SCHEDULE_TTL_SECONDS`
elapsing -- nothing in that check knows *which* team the cached games
belong to. `_apply_reloaded_settings` (`app.py`) now explicitly resets
`self._schedule`/`self._schedule_retry_after` whenever
the favourite changes (the owner of the ranked list changes, or the list is edited), forcing a fresh fetch on the very
next call rather than waiting out the stale TTL. Only ever mattered for
the season-schedule fallback -- `favourite_game_today()` reads
`self.games` (today's full slate, already fetched for every team, not
favourite-scoped) fresh on every call, so a newly-favourited team with a
game *today* was never affected by this.

The physical button (#50, `button.py`, `[button]`, off by default) is one
momentary switch between a GPIO pin and GND -- GPIO 26 by default, 16 the
documented alternative, both from the verified free-pin table in Hardware
facts; don't pick another pin without re-checking that table. A short
press mutes the goal horn for `mute_minutes` (`_on_goal()` still records
the goal and shows the goal scene, it just skips `horn.play()`); a hold of
`hold_seconds` calls `advance()`. That long press is a no-op whenever the
favourite's own scene is up, since that flow never reads `self.index` --
expected, not a bug; stepping `_rotate_idle_scenes`'s time-based slots is
out of scope. Thread safety is the non-obvious part: gpiozero fires
`when_pressed`/`when_released` from its pin-monitoring thread and
`when_held` from a separate hold-timer thread, so those callbacks only set
plain bools, and `run()`'s own thread consumes them once per iteration
(`handle_button()`) and does every actual mutation -- the same rule
`admin_server.py` follows for its own thread. A long press is told
apart from a short one by a per-press "hold already fired" bool that
`when_pressed` resets and `when_released` checks, so a hold never also
counts as a tap on release. Dependency follows the light sensor's pattern:
`gpiozero` is a dev extra (tests drive the real `gpiozero.Button` through
its `MockFactory`, conftest's `mock_pins`), the image gets
`python3-gpiozero` from apt, and a missing library or unclaimable pin makes
`Button.open()` return `None`, never raise. Not yet verified on hardware
(#164, part of #4): notably, which gpiozero pin backend Debian's package picks on the
Pi, and that it coexists with the HUB75 driver's own direct GPIO access.

**Sounds are roles, not teams (#612, owner's call, 2026-11-22 and 2026-12-02; the wah wah came back
2026-12-09).** Every sport has a *primary* sound for whoever its lead team is (the hockey horn
`_default`, the NFL's `_football_td` / `_football_fg`, college's `_college_td` / `_college_fg`), a
*secondary* sound, `_ding`, for a followed team's score (hockey's `_on_goal` for a non-lead followed
team; football's `Event.cue == "ding"`), and the **wah wah**, `_wah_wah`, for the lead team's
opponent scoring (`_detect_opponent_goal` in hockey, a followed team scoring on it too; football's
`cue == "opponent"`, a `Scope.SILENT` event with no screen and no reversal). The owner merged the
opponent into the ding on 2026-12-02 and asked for the wah wah back as its own sound a week later, so
don't fold them together again. Each has its own switch, `[audio] ding` and `[audio] wah_wah` (both
default **on**; the ding does nothing without a second ranked team; the Admin page's Play button
ignores both). Per-team files
(`{ABBR}.wav`, `football_{ABBR}_*`) are no longer looked up or offered, with no prompt or migration
when the lead team changes: the sound just applies. All of it follows the broadcast delay and the
button mute; the WAVs are generated by `scripts/make_ding.py` and `scripts/make_wah_wah.py` (tests
check they still match). Not verified on USB audio hardware (#4).

Boot volume (#189): `run()` starts a one-shot daemon thread
(`_apply_boot_volume`) calling `GoalHornPlayer.apply_volume()`, so a
`volume` set only in the boot TOML reaches the ALSA mixer without an admin
page visit. Off the render thread because `amixer` blocks; failures are
logged, never raised. Live reloads still apply via `admin_server.py`.

Shots on goal (#70) render in the same indicator band as the PP/EN
indicator, as a fallback when neither is active -- `_draw_situation`
(`renderer.py`) tries PP/EN first, then always falls through to
`TeamSide.sog`. Deliberately **not** a separate fetch: `TeamSide.sog`
already comes from `score/now` (verified with a real live call before
building anything -- an earlier draft of this fetched it from
`gamecenter/{id}/landing` instead, alongside situation, before that
check turned up that the score feed already had it for free), so SOG
has none of situation's scoping/caching (`situation_targets`,
`live_poll_seconds`) -- it's available for every game the app already
knows about, live or final, whether or not it's the favourite's.
`TeamSide.sog`
defaults to `0`, never `None`, so the indicator band's old "nothing to
show, draw a plain rule" case no longer exists -- `_draw_situation`
always draws something now, and the plain-rule fallback was removed
from both `_draw_game_with_logos` and `_draw_game_text`.

Night mode (#92, `[night_mode]`) dims to `dim_brightness` inside a
`start_time`-`end_time` window (local to `scoreboard.timezone`, may wrap
midnight) unless a relevant game is live or ended less than
`cooldown_minutes` ago (`self.ended_at`, same as `final_hold_minutes`).
While it's actively dimming it **wins over the ambient sensor**
(`refresh_brightness()` checks it first), deliberately: a lux sensor in a
dark TV room would dim a live game, and a lit room would keep a scheduled
window bright forever -- that's the whole argument of #92. Outside the
window the sensor behaves exactly as before; with no sensor,
`panel.brightness` is re-applied each poll, which is what restores the
panel once the window ends. `suppress_scope` is `tracked` (followed
teams' games: the favourite plus the followed teams, #260) or `all` (any live game) -- same favourite-vs-all scoping
precedent as the power-play indicator, goal detection and standings.
`tracked` with no team followed at all silently behaves as `all`; that's a
valid combination (no team ranked, with night mode on),
not a misconfiguration, so no warning. `dim_brightness = 0` is zero-power
blanking: `draw()` clears and swaps the canvas and skips scene selection
and rendering entirely, rather than trusting brightness 0 alone to be dark
on every backend. Transitions are instant; eased steps were considered and
cut, and a dim-by-default "passive mode" is #94, not this.

Holiday decorations (#236 tracking, #237 framework + Halloween,
`[holiday]`, off by default) are an **overlay, not a scene**:
`draw_scene()` draws the scene, then `HolidayOverlay.draw()`
(`display/holiday.py`) decorates the same canvas before the swap, so no
scene knows holidays exist. Each holiday is a date window in `HOLIDAYS`
(local to `scoreboard.timezone`); `themes` is just the checkbox list, never
dates. Never drawn on `goal`/`goal_detail`/`three_stars`/`ap_setup`/
`wifi_join` (`NO_OVERLAY_SCENES`) or under night-mode blanking. A fly-by
(the ghost) only *starts* on an allowed scene, after a random gap
set by `flyby_frequency` (`FLYBY_FREQUENCIES`: rare ~1/h, occasional ~3/h,
frequent ~6/h, each gap uniform over half to 1.5x the average). Presets, not
minutes, by the owner's call: a fly-by is a "did you see that?" Easter egg,
not the main event, so the default (occasional) is rarer than the old 5-20
min gap, which `frequent` roughly matches. The old `flyby_min/max_minutes`
keys aren't migrated: they're `RETIRED_KEYS` (#277), ignored, logged
once per process, and dropped the next time `[holiday]` is saved. Static decorations
(pumpkins) only go on `clock`/`no_games` -- the 32px logos fill both edges of every
game/countdown/preview scene. `run()` sleeps `ANIMATION_FRAME_INTERVAL`
(50ms) only while the last frame drew something moving, `FRAME_INTERVAL`
otherwise. Demo steps carry an optional `holiday`, forced on with an
immediate fly-by and redrawn every frame for the step. The admin page's
own Holiday Cheer tab (#238) edits `[holiday]`: its checkbox list comes from
`HOLIDAYS` (sent as `available`, each with a human `window` string), so a
new holiday needs no frontend change; `_coerce_holiday` rejects unknown
themes and a min-over-max gap rather than repairing them like the TOML
loader does, and the section is sent last on connect, after the snapshot.
Each `Holiday` carries its own `Flyby` (frames, palette, speed,
`align` "middle" to float or "bottom" to walk) and `corners` draw
function, so adding one is a registry entry, not overlay code.
Thanksgiving (#239) is two entries sharing the turkey/leaves art: US
(`thanksgiving`, Nov 1 through the 4th Thursday -- widened from the last week) and
Canadian (`thanksgiving_ca`, Fri through the 2nd Monday of October,
`default_on=False` so it isn't ticked unasked -- `DEFAULT_THEMES`).
Overlaps go to the higher `Holiday.priority` (registry order is just
calendar/checkbox order): `thanksgiving_ca` has priority 1 and takes its
long weekend over from `halloween`, by the owner's call; kept to a long
weekend so it displaces as little of Halloween as possible. Christmas
(#240, Dec 1-26): Santa walks the bottom edge and drops presents behind
him (`Flyby.drops`/`drop_spacing`/`drop_column`, a pure function of
distance travelled; `linger_seconds` keeps the pass -- and the fast loop
-- alive a moment after he's gone so the trail is seen); `corners` draws
present stacks plus snow. Snow falls only in a `SNOW_BAND` at each edge:
the real panel can't report which pixels the clock text lit, so flakes
can't weave around it, and they're slow enough (1.5-3 px/s) for the
normal 2fps loop -- a month of snow never holds the fast loop on.
On Christmas Eve from `SLEIGH_START_HOUR` (5pm local) to midnight the fly-by is `SLEIGH` (`Sleigh`:
three reindeer, Rudolph leading, across the top, outlined in unlit LEDs so it reads over the clock)
in place of the walking Santa, every `SLEIGH_GAP_SECONDS` (4-6 min) whatever `flyby_frequency` says
(owner's call, 2026-12-24); not in demo mode or the rendered images.
New Year's (#241, Dec 31-Jan 1, the one window that wraps the year) is
the first mover that isn't a sprite crossing: `Fireworks` (staggered
`Rocket`s that rise, then burst into an outer ring plus a lighter inner
one) implements the same `draw(canvas, elapsed, w, h) -> bool` contract as
`Flyby`, so `HolidayOverlay` schedules either without knowing which.
Sparks stop drawing below `MIN_SPARK_FADE` rather than fading to near-
black -- a linear fade left dark holes over logos in a rendered preview.
Corners are champagne flutes plus confetti that twinkles at 2fps (no fast
loop), in the same edge bands as the snow. Valentine's (#242, Feb 7-14):
a beating heart floats across (two frames, full and squeezed), and two
beat out of step beside the clock at 2fps. The flying heart is outlined
(`_outlined`, pale pink) -- a plain red heart vanished crossing a red team
logo in a rendered preview; any red/white-on-anything sprite added later
should get the same check -- St. Patrick's (#249, Mar 14-17) needed it
too: the leprechaun is outlined in pale gold, after green-on-green
(DAL/MIN logos, the green live-status text) all but vanished in a
preview. He *collects* a row of gold coins already on the ground
(`Flyby.collects` -- Santa's drops run in reverse, with a `sparkle` drawn
over him at each pickup): dropping things behind a walker at ground level
read as something else entirely, and small dropped shamrocks never read at
that size anyway (solid: hearts; outlined: acorns). Easter (#250, the
week up to Easter Sunday via `easter_sunday()`, the anonymous Gregorian
algorithm) hops: `Flyby.hop_pixels`/`hop_period` lift a bottom-aligned
walker in an |sin| arc. Its white bunny vanished over silver/pale-teal
logos, so its outline is black -- an unlit LED, which cuts it out of a
bright logo and is invisible on the dark panel; red/green sprites need the
opposite, a light ring. In the rare years Easter week reaches back to
Mar 17, St. Patrick's wins by registry order. Its eggs are team-coloured (owner's
idea): the favourite's first, then three other teams picked afresh each day
(`egg_teams()`, seeded by the date) -- so `corners` functions also take the
favourite, threaded through `HolidayOverlay.draw(favourite=...)` from
`draw_scene()`'s possibly-relabelled favourite. Canada Day and July 4th
(#251, Jul 1 / Jul 4; `canada_day` off by default like `thanksgiving_ca`)
are the New Year's show recoloured (`_recoloured()`: same rockets, flag
colours) plus a flag either side of the clock -- July is the off-season,
so the clock is where they're actually seen. Holiday *screens* (#243) are
a separate, opt-in `[[rotation]]` entry, `"holiday"` (absent from
`_default_rotation`, like matchup/leaders), resolved by
`_holiday_screen_scene()` to the active holiday's own scene -- two have
one, and their windows never overlap (a test walks Nov 1-Dec 31), so the one
row serves both: `thanksgiving`, Nov 1 through US Thanksgiving Day (the 4th
Thursday, the day the overlay theme ends), and `christmas_tree`, Dec 1-25.
Each is gated on the same `[holiday]` switches as its overlay (Holiday Cheer on
and its own theme ticked), skipped (never blank) otherwise. Canadian
Thanksgiving has no screen. `Renderer.draw_christmas_tree` draws a twinkling
tree in the favourite's colours (2fps, no fast loop) beside a countdown to the
25th ("MERRY CHRISTMAS" on the day), and just the tree, centred, when the
countdown doesn't fit (a single 64px panel). `Renderer.draw_thanksgiving` is
the same layout with the fly-by turkey drawn at 2x (28x26, its legs swapping at
2 fps) and a countdown ("7 DAYS" / "TO THANKSGIVING", "HAPPY" / "THANKSGIVING"
on the day; the longest line is 90px against 92px of room, so a longer string
would silently drop the countdown and show the bare turkey). Groundhog Day (#247, Feb 2) adds a third
mover kind, `Popup` (rises out of a mound, looks left/right, then either
startles at a dark silhouette and ducks, or stays and sinks), and is the
one holiday that needs the date: shadow-or-not is `random.Random(year)`,
so `HolidayOverlay.draw(day=...)` threads the board's local date through
to every mover's `draw` and every `corners` function (ignored by the
rest); the clock shows a sun (shadow, six more weeks) or a cloud.

**The streak tag and the streaker (#333).** `StandingsRow` carries `streakCode` (`W`, `L` = a
*regulation* loss, `OT` = an overtime or shootout loss) and `streakCount`, verified against a live
response; no new request, they come with the hourly standings the idle screens already fetch. The
**tag** (`Scene.streak`, drawn by `Renderer._rule_with_streak`) sits in a gap in the rule on the
favourite's own preview/countdown, `W4` green / `L3` red, from `STREAK_MIN_GAMES` (3) up, never for an
`OT` streak, never on a followed team's turn. Fixed constants, no setting: 3 comes from every team's
2021-22 to 2025-26 schedules (on screen before ~1 in 7 games for a win streak, 1 in 15 for a loss
streak). The **streaker** (`display/streaker.py`, the owner's call) is a victory lap right after a
watched favourite game goes final: a happy sprinting one for a win that makes **5** in a row
(`STREAKER_WIN_GAMES`), a mopey trudging one for a regulation loss that makes **3**
(`STREAKER_LOSS_GAMES`), a jersey in `team_color(favourite)` and bare legs, no off switch. It is an
overlay drawn after the holiday one (`_streaker_frame`), not a holiday: its own trigger. The new streak
is computed, not fetched: `refresh_streak_baseline` records the favourite's standings streak going in
(from a table younger than `STANDINGS_TTL_SECONDS` while the game is pregame or live, regular season
only), and `_queue_streaker`, from `_apply_games`' first-time-final branch (so it follows the broadcast
delay and the "baseline without firing" rule of the three stars), adds the result with `streak_after`,
the NHL's own rule: an OT loss ends both a win and a loss streak and earns no lap. A due lap starts on
the first scene not in `NO_OVERLAY_SCENES` (so after the goal light, scorer and three stars) and is
abandoned after `STREAKER_WAIT_SECONDS`. The sprite is outlined in unlit LEDs for the same reason as
the Easter bunny: a jersey in the team's colour vanishes over that team's own logo. Unverified on
hardware (#4): how the 9x13 sprite reads on a real P2.5 panel.

`april_fools.py` (#248) is a small, date-gated Easter egg for NSH boards,
deliberately low-key (kept out of README.md, the demo, and the rendered
snapshots) -- read the module docstring before touching the standings,
scene drawing or `display/teams.py`'s `GUEST_COLORS`. It relabels every screen,
live games included, but only labels: scores, goal detection, the horn and
every fetch still key off the real team -- its tests pin that.

`blowout.py` (#326) is a second small Easter egg for NSH boards, same family
as `april_fools.py`: read its docstring before touching it. It is deliberately
**never documented anywhere user-facing** -- not README.md, not `screens.md`
or its images, not the demo, not the snapshots -- and that includes any future
pass to "complete" the screen guide or make it cover every scene kind (its
`Scene` kind is left out of `Scene`'s docstring for that reason).
`tests/test_blowout.py` pins this; if one of its fence tests fails, the fix is
never to document it.

The **Christmas tree eggs** (#509: the "Very full, lots of sap." quote, a squirrel, the tree on
fire; `display/holiday.py`, `ScoreboardApp._tree_egg()`, drawn by `Renderer.draw_christmas_tree(..., egg)`) are the
same family and the same rule: **never documented user-facing** (README.md, `screens.md`, demo
mode, rendered images), by the owner's call; `test_holiday.py`'s fence tests pin it. They are paced like
the turkey run below, by the owner's call (2026-12-03): one timer drawn from the Holiday Cheer
**`flyby_frequency`** gap range, the same gap as the fly-bys and the turkey (occasional: about 20 minutes; rare:
about an hour; the owner found the first 3x-stretched pacing too rare, 2026-12-16), started on the first draw of the tree once due;
`pick_tree_egg` then picks one of the three by weight (`TREE_EGGS`: quote 6, squirrel 3, fire 1, so
the fire is one in ten), each playing for its own length. No setting of their own (the old fixed
wall-clock roll, 1 in 120 / 240 / 1440 windows, is gone). Only the squirrel and the fire hold the fast animation loop (`_egg_animating`). Tests
draw them with an explicit `egg=` and assert structure only (no snapshots, again like the blowout).
Hardware cost at 20fps on a Pi 4 is unverified (#4).
The **Thanksgiving turkey run** (#516) is the same family on the `thanksgiving` screen, but paced
differently: by the owner's call it follows the Holiday Cheer **`flyby_frequency`** like the fly-bys
(rare ~1/h, occasional ~20 min, frequent ~10 min), not a wall-clock roll. `ScoreboardApp._turkey_egg()`
keeps a timer drawn from the same gap range (`_turkey_gap`, half to 1.5x the average, from
`holiday_overlay.rng`); the run (8 s) starts the first time the screen is drawn once the timer is due,
so it is seen at that frequency even though the screen is only up part of the time. `turkey_pose`/
`turkey_patches`/`turkey_feathers`/`turkey_text_shake` are pure functions of the run's age, drawn by
`Renderer.draw_thanksgiving(..., egg)`. The turkey is startled, bolts right across the countdown
(shaking the lettering, blanking 4x5 patches of it, shedding feathers) and wanders back from the
right; each patch heals at its own time. The lettering is *overdrawn* (black patches), not recorded,
because the real binding's `DrawText` never reaches Python `SetPixel`. Skipped on a single 64px
panel. Same fences and no-snapshots rule as the tree eggs, which share this pacing (with a random pick).

The **Grinch** (owner's call, 2026-12-05) is the same family on the Christmas **clock** (and `no_games`),
the screens that carry the corner present stacks: he walks in from the right, stands by each stack and
takes its three presents into his sack (small one first, the sack fattening and showing gift corners), slinks
off left, and the corners stay bare for `GRINCH_BARE_SECONDS` before the presents come back. Pure functions of
the run's age in `display/holiday.py` (`grinch_position`, `grinch_stolen`, `grinch_seconds(width)`,
`draw_grinch`; `_draw_presents_and_snow(..., grinch_age=)` omits what he has taken); `HolidayOverlay.draw(...,
grinch_age=)` swaps the christmas `corners` for it. Paced like the tree eggs (`ScoreboardApp._grinch_egg`):
one timer from the `flyby_frequency` gap range, unstretched (about 20 minutes at
occasional; the old 3x factor was dropped 2026-12-16), started the first time the clock is drawn once due, then a run of about 15 s. Unlike the tree
eggs the run **only advances while the clock is drawn** (at most `GRINCH_MAX_STEP` per frame), so a rotation
that moves on mid-heist finds him carrying on when the clock returns; leaving the Christmas window forgets it.
**He also steals off the scoreboard** (owner's call, 2026-12-05: "logo and final score are okay"): what he takes is
whatever scene is up when the timer comes due (`_grinch_scene_kind`): the clock's presents; a hockey
**countdown / preview**'s team logo (a random side per run; the score and time stay readable); a **held final**'s
score (both digits). **Never a live game's score**, a goal screen or anything else, and only in the logo layout
(`Renderer.logo_rects` / `score_rects` give the pixel boxes; no artwork, nothing to take). He stands in front of
it, and when his hand closes (`THEFT_DELAY_SECONDS`) its box is overdrawn black over the finished scene
(`_draw_grinch_theft`, called after the holiday overlay, like the turkey's patches); it stays dark until the run
ends (`grinch_seconds(width, stops)`), then the plain scene is back. A run waits for a scene of its own kind
(`_grinch_kind`), so it never carries a logo theft onto the clock. Hockey scenes only: football's idle and final
screens are not robbed. Never in demo mode; same fences and no-snapshots rule (`grinch` is in `test_holiday.py`'s fence list).
`scoreboard --eggs grinch` plays it (`eggs.Phase.holiday` forces the christmas decorations on, since the tour
has no Holiday Cheer settings; the two scoreboard thefts need the board's team logos). Not verified on hardware (#4): the 20fps cost on a Pi 4.

On **Thanksgiving Day itself** (#626) the `thanksgiving` screen draws a steaming roast on a platter
(`display/holiday.py` `draw_thanksgiving_roast`, two steam frames at 2 fps and one stray feather drifting down beside the steam, in the turkey's own slot)
instead of the walking turkey, and the turkey run never starts: same family, same rule, never
documented user-facing (no `screens.md` picture, no demo step), pinned by the same fence tests.

**To see them: `scoreboard --eggs [quote|squirrel|fire|blowout|april_fools|turkey|roast|grinch|grinch_logo|grinch_score]`** (`eggs.py`,
`ScoreboardApp.run_eggs`): a hidden flag (`argparse.SUPPRESS`, absent from `--help`, README and
`screens.md`) that loops every egg on the real panel, or plays just the one named. Each is a `plan()`
of `Phase`s (a calm moment, the egg, a calm moment). The tree eggs hold the tree screen's date in
December (the turkey's in November) and override `_tree_egg()` with `_egg_show`, so the normal timer is untouched; the blowout is
a synthetic final; April Fools shows the live game and the standings plain, then relabelled NSH ->
MIL by forcing `april_fools_active` for those phases. The holiday fly-bys are documented features,
already in `--demo`, so they are not in the tour.

Demo mode (#47, `scoreboard --demo`) loops every scene with synthetic
data (`demo.py`'s `demo_steps()`, built through `Game.from_api()` etc.
like the tests) at `DEMO_SCENE_SECONDS` each, until Ctrl-C. `run_demo()`
deliberately bypasses the real state machine -- no `select_scene()`,
`refresh()`, situation/brightness sampling, config reload or hockey client
call -- and hands synthetic `Scene`s straight to `draw_scene()` (the
dispatch half of `draw()`, split out for this). Coercing real game data
into every state on demand isn't possible, and a bench board may have no
network. It never plays the goal horn: only `refresh()`'s
`_detect_goals()` reaches `_on_goal()`, and `draw_scene()`'s goal branch
only draws. Both layouts are shown by toggling `renderer.logos` per step
between the configured library and `None` (text fallback), restored on
exit; with `show_logos = false` every step is just text.

**Football sounds (#517, #612).** The lead football team's touchdown and made field goal play its
primary slot, `_football_td|fg` (`_college_td|fg` for college, else the shipped `_football_td|fg`):
`Director` calls `on_sound` for each `Event.sound` (primary) or `Event.cue` (secondary, set for a
touchdown or made field goal by anyone but the lead team: `ding` for a followed team elsewhere, `opponent`
for the lead team's opponent, which plays the wah wah; `EventDetector._cue`), `app._on_football_sound` applies the button mute, and
`GoalHornPlayer.play_football(kind, college)` / `play_ding()` / `play_wah_wah()` plays. The admin keys
are the fixed `HORN_SLOTS` (`default`, `fb_td`, `fb_fg`, `cfb_td`, `cfb_fg`, `ding`, `wah_wah`); `_horn_stem` is the only place a
key is validated, so upload/list/play/delete/download are shared and no team name reaches a path.
`ScoreboardApp._new_football` tells the hook which mode it is. The shipped pair is generated by
`scripts/make_football_sounds.py` (a test checks it matches) and, like `_ding`, only reaches an updated
board once #318 puts `assets/horns` in the app bundle. Not verified on USB audio hardware (#4).

## College rivalries (#561)

ESPN marks no rivalry (empty `notes` for Clemson-South Carolina and Army-Navy), so `football/rivalry_data.py`
is the board's own table: FBS pairs keyed by **ESPN team id** (the NFL shares ids and abbreviations), generated
from Wikipedia's rivalry list by `scripts/build-rivalries.py` (`--saved FILE` reads a saved API reply, Wikipedia
rate-limits; `--check` fails when the committed file is stale; names that miss are printed, FCS pairs are
dropped). A name is the game's own, else its trophy's, else a hand-written `PAIR_NAMES` entry (only certain ones), else `RIVALRY` (97 of 235 pairs, most just long series, left generic on purpose, #653). `football/
rivalries.py` is the pure lookup; `FbGame.rivalry` is set only for **regular-season college** games (the active
directory's league, so an NFL game never matches). It drives two things: the **`cfb_rivalries`** screen (the
bowl schedule's table, each row named in amber, the ranked list's games first in the list's rank order; in
the default college rotation but only in `in_rivalry_window`: US Thanksgiving through the Wednesday after,
and Army-Navy's weekend at Thanksgiving + 15..17 days, league time; `FootballMode._rivalry_seen` keeps finals
past ESPN's Tuesday week turn) and the **preview's top line**, where the rivalry name leads in amber and the
week takes a turn every `DETAIL_SECONDS` (not on a bye-week preview). Army-Navy is also named and listed on
the bowl schedule (`ARMY_NAVY_HEADLINE`; ESPN files it as type 2, week 16). Not built, by decision: a live tag and held-final line, a 64px fallback (idle football
screens are 128px only) and Army-Navy as a `BOWLS` slot game. Not seen on a real rivalry Saturday yet.

## College team picker data (#543)

`college_picker.py` serves the FBS table to the admin page's college picker (#544): the
`college_teams` section is sent **last** on connect (so `_skip_initial` is 16), as `{ready,
conferences: [{name, short, teams: [{id, abbrev, name, short_name, color}]}]}`. The table is ESPN's
(two requests, ~1.9 MB), fetched on the first connect by a worker thread (a connect never waits on
ESPN; the page gets the list by broadcast), kept in memory for a day, retried every 5 minutes after a
failure, and kept when a refresh fails. `AdminServer(college_source=...)` installs the source
(`fetch_table`, a throwaway college client); with none (tests, bare dev) the page sees `ready: false`.
The admin page's "My teams" card shows it as an expanding conference list with a search box (#544): a
search filters every conference and opens the matches, a pick adds `{sport = "college", team = <ESPN
abbreviation>}` to `[[teams]]`, and at the 12-team cap the buttons are disabled with the reason on the
page. Its e2e tests use `tests/e2e/college_launcher.py` (the real `main()` with the trimmed table as the
source). It does not use the live football feed's table. The list is **kept on disk**
(`college_picker.CACHE_FILE`, `/var/lib/scoreboard/college-teams.json`, `SCOREBOARD_COLLEGE_TEAMS_FILE` to
override; `AdminServer(college_cache=...)` turns it on, so tests and bare dev stay in memory): the payload
plus the wall-clock time it was fetched, written atomically after each successful fetch. A restarted
board serves it at once, even offline; one older than a day is refreshed in the background. A missing,
unreadable or wrongly shaped file is ignored (`valid_payload` checks every team), and an unwritable one is
only logged.

**College crests (#541, #605)** are fetched at image build time like the football ones, never committed
(`assets/logos/college/[0-9]*/` is git-ignored; `college/overrides/` is committed): `build-image.yml` has a
best-effort restore / fetch / save / warn group (`scripts/fetch-logos.py --sport college`, cache keyed on that
script and `football/college_teams.py`), and the layer's logo install already copies all of `assets/logos`.
A failed fetch warns and college screens fall back to abbreviations. `tests/test_college_logos_shipping.py`
pins the whole chain. Like the football crests they are in the image only, not the in-app update bundle, so
an already-flashed board gets them on a reflash.

## College settings on the admin page (#565)

The Display tab's "College football" card (shown when a college team is ranked) edits `college_poll` (default `cfp`, `config.COLLEGE_POLL_DEFAULT`: the committee's rankings, which are the AP's until the committee publishes around week 10, then its own; owner's call, 2026-11-22, after the AP left South Carolina unranked in a game ESPN called #21; a board that saved `ap` explicitly keeps it),
`college_scores` (the `cfb_scores` grid's filter), `upset_alert`, `upset_seconds` (4-15) and
`upset_min_gap` (1-25) and `cfp_field` (4-16, default 12: the playoff cut, #585). They are `[football]` keys, so they ride in the existing `football_rotation`
section (no new connect message): `_coerce_college` rejects a bad choice or an out-of-range number
whole, and the payload's `college` block carries the choices and ranges the page's inputs use. The
`cfp_field` draws a one-pixel red rule (`college_idle.CUT_LINE`, the hockey playoff line's colour) in the
spacer row under the last team in the field on the `cfb_cfp` screen only (`PollView.cut`; the AP has none),
scrolling with the table. The help text says the alert is silent and only for games with a team of the ranked list in them, either
way: a listed team being upset or a listed team pulling the upset (#588, #599; neither listed, nothing).

**The feed's own FBS table is kept on disk too** (`college_teams.table_file`, `/var/lib/scoreboard/college-table.json`, `SCOREBOARD_COLLEGE_TABLE_FILE` to override; conftest points it at a tmp path): a college client has no team directory until it has the table (two requests, ~1.9 MB), and until then it answers no data, so a restart mid-game left the board on the idle scroll (seen 2026-11-22, Georgia at South Carolina). `FootballClient(keep_table=True)` (the running board's college client, via `FootballMode`'s default factory) uses a kept table younger than a week with no request, refreshes an older one, and uses the stale one if ESPN is unreachable; a file of the wrong shape is ignored whole. Tests and one-off clients keep nothing.
**`run()` starts every football-style feed at boot** (`_fb_modes()`), not only the one on screen. It started only the NFL's, so a board whose first-listed team was hockey never started the college feed: the priority layer reads each feed's slate to learn that a ranked team's game is live, so the college feed could never ask for the board, and a restart mid-game (Georgia at South Carolina, 2026-11-21) left it on hockey's idle scroll. The log showed it: no college lines after the restart and no `Switching sport` line. `tests/test_app_college.py` pins it.

## College logos (#541)

College crests live under `assets/logos/college/<size>/dark/<ABBR>.png` (12px and 16px, git-ignored like the
NFL's; `SCOREBOARD_COLLEGE_LOGO_DIR`, `/usr/share/scoreboard/logos/college`), fetched by `python
scripts/fetch-logos.py --sport college` from ESPN by id (12, 16 and 24px: the 24px file is used only by the preview, only for a crest at least 1.5x wider than tall such as Oklahoma State's, `football_idle.draw_side_logo(wide_ok=True)`; a board without it keeps the 16px crest). Both of ESPN's variants are downloaded per team and the
brighter-reading one kept (`best_variant`, ties keep `500-dark`), then `lift_dim`. `overrides/<size>/dark/` beside
them wins, as for hockey and the NFL; nothing is hand-made yet and no crest is ever committed. A separate
`renderer.college_logos` set (`LogoSet("college")`) stands in for `football_logos` while a college scene is drawn
(`draw_scene`, restored in `finally`), because `CIN`, `BUF` and others are different teams in each league; a team
with no crest falls back to the text layout. Not shipped in the image or built by CI yet (workflow and image-layer
changes are the owner's: tracked as an issue).

## National champion (#641)

`football/bowls.py` `is_title_game` / `winner_of`; `FootballMode.champion_scene` (a takeover like the upset
alert, any sport on screen, 128px only, college only) shows `fb_champion` (`display/football_champion.py`)
for `final_hold_minutes` after a **watched** title game goes final (`_final_since`, so a board that joins
late shows nothing, as for every final). `[football] champion_screen` (default on) switches it and the
title preview's trophy (`PreviewView.title`). Sound (`FootballMode._note_champion` -> `app._on_champion`,
the lead team's college touchdown sound, once, button mute applies): **only when the lead team wins**
(owner's call, 2026-12-03); anyone else's title is silent. Shown for any winner, ranked or not (the open
question in #641). Unverified against a live title game: the feed is assumed to mark it `STATUS_FINAL`
with the headline's `National Championship`.

## College bowl slots (#640)

`CFP`, `NY6` and `BOWLS` sit in the ranked list as `sport = "college"` rows and follow games, not teams, as
`TNF`/`SNF`/`MNF` do (`football/teams.py` `COLLEGE_SLOTS`, `SLOTS`, `is_slot_entry`; `FbGame.in_slot` matches the
headline through `bowls.bowl_name`: `CFP` = a Playoff game, `NY6` = a Playoff game or one of the six major bowls,
`BOWLS` = any `season_type` 3 game). Everything else is the night slots' machinery: not a team (no horn, no
idle screens, no colours; `teams_for`, `lead` and `colour_team` skip it), the moment's team is a ranked team in
the game else the home side, and it outranks or fills in around teams by its place in the list. **Several live
games of one slot take turns** (`Priority._take_turns`, owner's call 2026-12-03): only the best tier is
shown (a game with a ranked-list team, then a Playoff game, then a major bowl, then the rest), each for
`SLOT_TURN_SECONDS` (15), a pure function of the clock; upcoming slot games count down soonest first. Known
limit: a play in a slot game that is not the one on screen is not shown (no followed-team banner for it).
The admin "My teams" add-a-team dropdown has a "College bowl season" group (`college_slots` in the teams
payload). Not seen on a real bowl day.

## Bowl schedule and bowl previews

`football/bowls.py` is the pure rule set: `bowl_name(headline)` -> `BowlName(short, cfp, major)` (a table keyed
on the unchanging part of a bowl's name, since sponsors change yearly; the Playoff as `CFP QF FIESTA`; any
other name in capitals, a trailing `BOWL` cut when long) and `game_day`. **A placeholder kickoff**
(`FbGame.time_valid` false, ESPN's `timeValid`: the unslotted Playoff games sit at `05:00Z`, the evening
before in the US) is never drawn as a time: the preview says `TBD` and the date comes from the feed's own
`detail` (`1/1 - TBD`). `FbGame.venue_city` and `broadcasts` feed the preview's second top line: a
postseason preview alternates the bowl's name with `CITY  NETWORK` every `DETAIL_SECONDS` (3), a pure
function of the clock.
`cfb_bowls` (`college_views.build_bowls`, `college_idle.draw_cfb_bowls`) is in the default college
rotation and skips itself with no postseason games. It lists every game of the favourite and the
followed teams (live first, results last) then the next `BOWL_FILL_ROWS` (8) bowls still to be played; a
played bowl of nobody's is not shown. Its data is today's slate, the week's games and
`IdleSnapshot.bowls_cached`, one `week=1&seasontype=3` fetch (hourly) made only while `cfb_bowls` is in
the rotation (cache item `football:bowls`). **Following a bowl "slot" the way `TNF`/`SNF`/`MNF` follow a night
is not built** (an issue holds the options).

## College demo and docs (#559)

`scoreboard --demo --sport football` ends with the college steps (`football/college_demo.py`, appended in
`football_demo_steps`): every college screen with made-up rankings. The real FBS table needs ESPN, so the demo
carries a small directory of its own (`DEMO_DIRECTORY`: real schools and LED-tuned colours, no artwork). A step
has `DemoStep.college = True`; the loops set `app._demo_college` per step and `draw_scene` then draws it in that
directory with `renderer.college_logos`. Images are `docs/football/cfb_*.png`, rendered with no crests (never
committed), shown in `football_screen.md`'s "College screens"; `docs/college/` still holds the real-capture
mockups. A new college screen adds a step here and a row in that section.

## Stock ticker

`[stocks]` (`symbols` up to `STOCKS_MAX` = 5, `refresh_seconds` 60-3600, `speed` 8-60 px/s) feeds the opt-in
`stocks` rotation screen: a strip that starts fully painted (the first stocks on the panel), rests `HOLD_SECONDS` (2s), then scrolls **right to left without stopping** for the rest of its slot, looping (the renderer draws the strip twice back to back, so the first stock comes round behind the last). It follows the
dates screen's shape (a shared screen, `config.SHARED_SCREENS`, so either sport's turn shows it; football's idle
screens are 128px only).

- **`stocks.py` is the whole rule set and is pure** except `YahooClient` and `StockFeed`: symbol rules
  (`clean_symbol`, `symbol_problem`: capitals, digits, `. - = ^`, 12 chars; the config loader's `parse_symbols`
  is forgiving, the admin save `_coerce_stocks` strict), `Quote`/`StockView` (the drawn text and direction),
  `block_width`/`strip_width`/`scrolls`/`scroll_px`/`is_moving` (the strip and its loop, from fixed font
  widths so football's mode, which has no renderer, computes the same slot), and the feed.
- **Source:** Yahoo's public chart endpoint (`query1.finance.yahoo.com/v8/finance/chart/<sym>?interval=1d&range=5d`),
  no key, unofficial. The change is read off the daily closes' last two (`chartPreviousClose` is the close before
  the whole 5-day window, so it is wrong for this); `regularMarketChangePercent` is the fallback. One request per
  symbol; a 404 or a payload with no price is "no quote". To change provider, replace `YahooClient` only.
- **`StockFeed`** (its own thread, started in `run()`, stopped in `shutdown()`; same shape as football's feed
  worker) reads `settings.stocks` each pass, so the admin page's edit applies without a restart. A failed symbol
  keeps its last quote, an unknown one is dropped (the screen shows `NO DATA` for it), and `fetched_at` only moves
  when a pass got something. `ScoreboardApp._stock_views()` returns nothing until `fetched_at` is set, so the slot is
  skipped rather than drawn blank.
- **The slot** is the rotation row's seconds, unstretched (it loops until the slot ends): `_split_slot` (hockey) /
  `FootballMode._idle_scene` (football, `STOCKS_PANEL_WIDTH` = 128) turn the slot's offset into `Scene.scroll_px`
  (`scroll_px`: 0 for the first `HOLD_SECONDS`, then `speed` px/s modulo `strip_width`; a strip that fits the panel
  stays at 0) with `scrolling` true from the end of the rest (`is_moving`), so the fast loop runs whenever it moves.
  `Renderer.draw_stocks` draws the blocks on the panel from both copies of the strip.
- **Admin:** a `stocks` config section sent **last** on connect (so `_skip_initial` is 17; `college_teams` stays the 16th), `{symbols,
  refresh_seconds, speed}` plus `available` bounds; saves go through the generic `[section]` writer. The "Idle screen config" tab
  (the Idle rotation, Important dates and Stock ticker cards, moved off Home) has the "Stock ticker" card (`StocksCard`), which holds a new row back until it has a symbol and offers "Add to rotation" when the
  rotation lacks a `stocks` row, as the dates card does.

## Alert pop-ins (epic #654, design in `docs/integrations-design.md`)

Anything that hands the board an `AlertMessage` (`ScoreboardApp.submit_alert`, thread-safe: it only
queues; `tick()` drains on the render thread) gets a short **overlay**, not a scene: drawn after the
scene like the holiday art and the streaker (`_draw_scene` -> `alert_overlay.draw`), by the owner's
call "like the red-zone indication: pops in fast, not annoying". The presentation is decided when an
alert *starts* and held: **`band`** (bottom 11 rows) over a live game, **`card`** (whole panel) over
anything else (`_alert_live_game`). Never over `NO_OVERLAY_SCENES` (a goal, penalty, three stars, the
Wi-Fi screens): a waiting alert waits, its ttl running; one already showing just isn't drawn.

- **`alerts.py` is the whole rule set and is pure** (also what the Android `Engine` uses): `parse_message`
  / `decode_payload` (strict about known fields, reject whole with a reason; unknown keys ignored;
  text is capitals + `TEXT_CHARS`, 22 chars, title 16), `AlertProfile` / `DEFAULT_PROFILES` /
  `parse_profiles` (forgiving, like the rest of the loader), `AlertManager` (one at a time, queue cap 5,
  same `id` replaces, ttl drops the unseen, night-mode window drops those whose profile has no
  `night_mode`), `RateLimiter` (for the bridge), the slide timeline (`shown_fraction`, `is_sliding`).
- **A message names a profile; icon, colour, hold and sound come from it.** A sender can override icon
  and colour but never the sound, so nothing remote can pick a file or fire the goal horn. An unknown
  profile falls back to `default`, logged. `[[alerts.profiles]]` rows replace a shipped one of the same
  name; `[alerts] enabled` is the switch.
- **Drawing** (`display/alert_overlay.py`, icons in `display/alert_icons.py`) is a pure function of age,
  clipped, and draws text only once the shape has settled (`DrawText` runs in C++ on the real panel and
  can't be clipped). Slides are `SLIDE_SECONDS` (0.25) each; `_alert_animating` holds the fast loop only
  for those, and the Live view waits for it (the alert's uid and presentation are in the snapshot key).
- A blank board (night mode at `dim_brightness = 0`) drops non-opt-in alerts instead of holding them to
  pop in stale at dawn. Demo steps carry `DemoStep.alert = (profile, title, text)`; `screens.md` has the
  section, images are `docs/screens/alert_*.png`.
- Verified on a real board (2026-12, #663 closed).

## MQTT bridge (#656, epic #654)

`mqtt_bridge.py` is the board's one link to a broker (usually Home Assistant's Mosquitto) and a **shell
module** (in `tests/test_engine.py`'s `SHELL` set). `[mqtt]` (`config.MqttConfig`: `enabled`, `host`, `port`,
`username`, `password`, `tls`, `discovery_prefix`, `base_topic`); **no `host` means the feature is off and no
thread runs**. `__main__` builds it (`app.make_mqtt_bridge()`, like the alias publisher; tests and `--demo`
never connect), `run()` starts it, `shutdown()` stops it, and a config reload calls `configure()`, which
restarts only when the connection's own settings changed.

- **Topics** under `scoreboard/<hostname>/` (`base_topic` overrides): `availability` (retained, last-will
  `offline`), `alert/set` and `alert/dismiss` in, `alert/error` out (`{reason, id?}` for a rejected message).
  The rest of the contract (events, state, discovery) is #658/#659.
- **The paho thread only queues.** `loop_start()` is paho's own network thread (it reconnects with
  1-60 s backoff by itself); the callbacks validate with `alerts.decode_payload` / `parse_message` and a
  `RateLimiter`, then call `app.submit_alert` / `app.dismiss_alert`, which put on the render thread's inbox
  (`_alert_inbox`, `_Dismiss` for a dismiss). Same rule as `button.py` and `admin_server.py`.
- **paho is an optional, lazy import**: missing means the status line says so and the board carries on. It
  is `python3-paho-mqtt` in the image layer (a board flashed before this needs a **reflash**: the updater
  can't install apt packages, #284) and `paho-mqtt>=2` in the dev extras. **Both 1.x (Debian's `python3-paho-mqtt` is 1.x) and 2.x work**: the factory skips `CallbackAPIVersion` when paho has none, and `_on_connect` reads a 1.x int return code or a 2.x `ReasonCode`.
  Verified on a real board with Debian's 1.x package (2026-12).
- **Status** is one `MQTT` line in Board status (`connected to host:port since ...`, `disconnected ... since
  ...`, `off`); it never includes the user name or password.
- Tests use a fake client (`tests/test_mqtt_bridge.py`, `tests/test_app_mqtt.py`): no broker in CI. Verified
  against a real broker and Home Assistant by the owner (2026-12): alerts in, events out.

## Home Assistant docs and the Bambu blueprint (#662, epic #654)

`docs/home-assistant.md` is the owner-facing how-to (broker, `[mqtt]`, topics, the alert fields, profiles,
the button rule, troubleshooting); `docs/home-assistant/bambu_print_alerts.yaml` is the blueprint. **There is
no Bambu code on the board**: the blueprint maps ha-bambulab's print status (`finish` / `failed` / `pause`,
inputs because they are the integration's words; confirmed against an A1 mini's Print status options, 2026-12-06) to the `success` /
`error` / `warning` profiles and publishes to `alert/set`. When the topic contract or the alert fields
change, change that page in the same PR. A direct in-process Bambu source is #664.

## Alert sounds and the button (#657, epic #654)

A profile's `sound` is `none`, `ding` (the shipped secondary sound) or a slug whose upload is `alert_<slug>`
(`GoalHornPlayer.play_alert`; with no upload it falls back to the ding). It starts when the alert **starts
showing** (`_alert_for_frame` -> `alerts.pop_started()`), so a queued alert is silent until its turn. It is
**not** behind `[audio] ding` (that is about other people's scores) and **not behind the goal horn's button
mute** (owner's call: the mute is for the game; an alert is something the owner asked for). Slots on the
Audio tab are the keys `alert_<slug>` (`admin_server._horn_stem` accepts exactly that shape, so nothing
path-like reaches a file name; uploaded ones are listed with the others).

`GoalHornPlayer` keeps the `Popen` handle of the one alert sound (`_popen` now returns it) so `stop()` can end
it; a new alert's sound cuts the old one. **A short press while an alert is showing dismisses that alert and
its sound once and does not start the horn mute** (`handle_button`); with no alert up it mutes as before. An
MQTT `alert/dismiss` (`app.dismiss_alert`) ends the sound too, only when an alert was actually showing. Not
verified on USB audio hardware (#4): that `terminate()` stops `aplay` promptly.

## Outbound events (#658, epic #654)

`events.py` is pure: the catalogue (`EVENTS`: `goal`, `opponent_goal`, `touchdown`, `field_goal`,
`penalty`, `game_start`, `intermission`, `final`, `streak`, `champion`, `alert_shown`, `alert_dismissed`),
`EventSettings` (`[integrations]`: `enabled`, `lead_only`, `disabled = [...]`; unknown names dropped with a
warning), `build_payload` (`{v, event, id, ts, ...}`, `None` fields dropped, no secret or network detail) and
`EventBus` (filters, numbers `<hostname>-<epoch>-<n>`, publishes `event/<name>` QoS 1, **never retained**; keeps the
last 20 in `recent` for the admin page, #660). `app.events` is the bus and `_publish_event` hands it to the
bridge, which returns False while disconnected: **an event while the broker is down is dropped, not queued**,
so nothing replays hours late.

**Emit where the horn fires, never where the feed is read**, so an event inherits the broadcast delay and the
baseline-without-firing rule of the thing it announces: `_on_goal`, `_detect_opponent_goal` (its own
`opponent_goal`, `against` = the favourite), `_on_football_sound` (before the button mute),
`_on_champion`, `_detect_penalties`, `_queue_streaker`, the watched first-time-final branch
(`_emit_final`, `result` win/loss/otl), and `_note_game_events` (`game_start` needs the game seen
pre-game first, `intermission` needs the previous poll not in one; a restart mid-either stays quiet).
`lead` is true for the lead (horn) team's event, `followed` for another followed team's; HA filters, or
`lead_only` does it on the board. **The horn-mute button does not silence events** (a muted horn is about the
room). The goal scorer is not in v1 (a later `goal_detail` event). Alert events have no `lead`. Verified
against a real broker and HA (2026-12): the board's events reach HA, e.g. to trigger an action.

## Home Assistant discovery and state (#659, epic #654)

`ha_discovery.py` is pure: `discovery_messages(Device)` builds the retained config for **one HA device per board**
(an `event` entity per catalogue event reading `event/<name>` (the payload itself carries `event_type`, so the config has no `value_template`: a fixed one made HA drop every other key, and `lead`/`team`/`score` never reached the entity's attributes), sensors `scene` / `brightness` / `lead_game` /
`alert`, binary sensor `night_mode`, a `mute` switch, a `dismiss_alert` button) and names the state topics.
`[mqtt] discovery` (default on) and `discovery_prefix` (default `homeassistant`; empty = none) control it.

`ScoreboardApp._sync_mqtt_state` (render thread, each tick) publishes discovery plus every state when the bridge
says it (re)connected (`take_announce`, once per connect: a restarted broker may have lost the retained ones),
then only **changed** states, retained, QoS 1 (`_mqtt_states`; `scene` is the kind last drawn, `lead_game` is
`none` / `pregame` / `live` / `final` for the **hockey** favourite's game today: football's is not built).
**The one command is `cmd/mute`** (`ON` / `OFF` = the button's horn mute, `_MuteCommand` on the inbox like a
dismiss, so paho's thread never mutates). There is deliberately **no brightness number**: setting it from
outside would fight the ambient sensor, night mode and the saved setting. Entity payloads follow HA's schema
(tests check the shape) and have been checked against a real HA (2026-12).

## Tiles (#661, epic #654)

`tiles.py` is pure (`parse_tile`, `TileStore`, `pick`): a tile is `{id, label, value, progress, icon, color,
ttl_seconds}` sent to MQTT `tile/set` (`tile/clear` removes one or all, `tile/error` answers a refusal), kept
by id (same id replaces in place and restarts its ttl; cap `TILES_MAX` 8, the oldest id makes room; ttl 5-3600,
default 120). The paho thread only validates and stores (own rate limit `TILE_RATE_LIMIT`); the render thread
reads `app.tiles.views()`. It shows only on the opt-in `tiles` rotation screen (`SHARED_SCREENS`, either
sport's turn; football's idle screens are 128px only), the slot shared evenly between live tiles and skipped
with none: `Renderer.draw_tile`, demo steps `tiles_progress` / `tiles_value`. Not an overlay and no sound.
Checked on a real board with HA (2026-12).

## Integrations tab (#660, epic #654)

The admin page's Integrations tab (`frontend/src/Integrations.tsx`, wired in `App.tsx`) edits `[mqtt]`,
`[alerts]` (the switch and `[[alerts.profiles]]`) and `[integrations]` (the event switches). The server sends
**one** `integrations` config message, **last on connect** (so `_skip_initial` is 18; `stocks` stays the 17th),
and each card autosaves its own table through a save section of its own: `mqtt`, `alerts`, `integrations`, all
answered by re-sending that one message.

- **The password never leaves the board.** The payload has `password_set` only; a save writes `password` only when
  it is a non-empty string (the page has no old value to send back) and `clear_password: true` removes it. An
  empty string is ignored on purpose, so a form that sends the field blank can't wipe it.
- **Profiles:** the page shows the effective list (shipped rows with the owner's laid over them) with
  `shipped`/`custom` flags. A save sends the whole list; the server drops any row identical to the shipped profile
  of that name, so only real overrides reach `[[alerts.profiles]]` (`Settings.save` writes the list as an array of
  tables, `color` as `#rrggbb`, an empty list removes the key). Removing a row you wrote restores the shipped one.
  Rejected whole on the first bad row, like `[[teams]]`.
- **Sounds:** a profile's Sound menu offers `none`, `ding` and every uploaded `alert_<slug>`; the per-profile
  upload reuses `upload_horn` with team `alert_<profile>` (a ref in `App.tsx` routes its reply to the tab's own
  message, not the Audio tab's). The Audio tab's sounds list shows these uploads too.
- **Live half:** `integrations_status` (asked every 5 s while the tab is up) returns the MQTT line and
  `app.events.recent` (`AdminServer(integrations=..., alert_submitter=...)`, module globals like the other
  providers; empty with no live app). **Send test alert** (`alert_test`) goes through `alerts.parse_message` and
  `submit_alert`, so a refused one comes back with its reason; the source is `admin page`.
- Tests: `tests/test_admin_integrations.py`; one e2e round trip (`test_integrations_tab_saves_...`). The alert and event paths it
  configures are verified against a real broker (2026-12).

## Custom alert icons

A profile's `icon` may be `custom` (`alerts.CUSTOM_ICON`): the picture the owner uploaded for that profile
on the Integrations tab (`upload_alert_icon` / `delete_alert_icon`, answered by `alert_icon_saved` and
the `integrations` config re-sent, whose `available.custom_icons` carries the stored rows for the
preview). `alert_icon_store.py` is the whole rule set: `rows_from_image` reduces a picture (Pillow,
lazy import, 1 MB cap) to the same 9x9 `#`/`.` shape the shipped icons are (alpha if it has any
transparency, else whatever differs from the corners' background; cropped to the shape, fitted,
thresholded), and stores it as `<profile>.txt` in `/var/lib/scoreboard/alert-icons`
(`SCOREBOARD_ALERT_ICON_DIR`; the file name is a validated profile slug). So the board never decodes a
picture while drawing: `AlertManager.resolve` turns the profile's `custom` into `custom:<profile>` and
`alert_icons.rows_for` looks it up (mtime-cached), falling back to `info` if the file is gone. A
**message** can't name `custom` (`parse_message` still checks the fixed `ICONS`). Colour only: the
profile's colour tints the shape. Tests: `tests/test_alert_icon_store.py`. Not verified on hardware
(#4): how an arbitrary photo-derived 9x9 reads on a real P2.5 panel.

## Important dates (#524)

`[[dates]]` (up to `DATES_MAX` = 10) is the owner's list of birthdays, anniversaries and other days;
the opt-in `dates` rotation screen (absent from every default, like `matchup`) counts down to each and
celebrates on the day. The admin page's "Important dates" card (Idle screen config tab) edits it; a one-click
"Add to rotation" appears only when a rotation exists without a `dates` row (with none, adding a lone
row would replace the built-in default).

- **`important_dates.py` is the whole rule set** and is pure: the config loader (forgiving: repairs the
  icon/window, drops a row with no date or drawable text), the admin save (strict: the whole list is
  rejected on the first bad row, like `[[teams]]`) and the renderer all use it. A row is `date` (a TOML
  date or `YYYY-MM-DD`; the year it began), `text`, `icon` (`cake balloon heart gift star`), `repeat`
  (every year, default true; false is a one-off that drops off after the day), `show_years` and
  `days_before` (1-365, default 30, **per entry**, by the owner's call). The label is `clean_text`ed
  (capitals, single spaces) and then must be `A-Z 0-9 space . , ' ! & - ?`, up to 14 characters, which
  is what the 6x10 font fits beside the icon; the page filters as it types.
- **When it falls:** a repeating date is this year's until it passes, then next year's, never before the
  year it began; Feb 29 falls on Feb 28 in a year without one. `upcoming()` keeps the dates inside their
  window, today's first then nearest. `show_years` only counts for a repeating date and only when the
  count is above zero: `TURNS 8` for the cake and balloon, `8 YEARS` for the others.
- **No sport:** `dates` is in `SHARED_SCREENS` with the clock (`config.screen_sport`), so it shows in
  either sport's turn. Hockey resolves it in `_rotation_screen_scene`; football mode gets the same
  views through `FootballMode(dates=...)` (`_rotation` counts it like a registered screen while one is
  near, `_idle_scene` builds it), so a football-only board shows it too. Idle football screens are
  128px only, so a single-panel football board does not.
- **One slot, several dates:** the slot's seconds are shared evenly, nearest first (`pick()`), as the
  scores grid's pages are. `Scene.date_views` carries the views; the scene is data only, so the live
  view does not re-snapshot the day-of sparkle.
- **The screen** (`Renderer.draw_date`, `display/date_icons.py`): icon at the left, label over a big
  countdown, and a tiny years line when it applies; on a single 64px panel there is no room beside the
  icon so the text is centred alone and cut to fit. On the day the big line is a greeting
  (`BIRTHDAY!`, `CELEBRATE!`, `ANNIVERSARY!`, `TODAY!`) cycling colours, the icon bobs a pixel and
  confetti twinkles at the edges, all a pure function of the half-second tick: the normal 2fps loop,
  never the fast one. Icons are `SetPixel` sprites like the holiday art.
- **Admin page:** every other section's connect message is counted by the tests, so `dates` is sent
  last (after `teams`) and `_skip_initial` is 15 (16 since `college_teams`, below). The card holds a new row back until it has text and
  the autosave hook's `clearInvalid()` (added for this) forgets position-keyed marks when a row is
  removed; the e2e tests mutation-check both.

Not verified on hardware (#4): how the pixel icons read on a real P2.5 panel.

## Hockey API notes

- `api-web.nhle.com/v1/score/now` 307-redirects to `/score/{date}`; follow it.
- `score/now`'s per-team objects include `sog` (shots on goal) directly --
  no extra fetch needed for that (#70). It has no *special-teams* data
  though: `gamecenter/{id}/landing` has a `situation` object **only
  while something is on** (PP / EN / PS); absent at even strength.
  4-on-4 arrives as a situation but is not an advantage.
- `club-schedule-season/{TEAM}/now` is ~180KB for the season; cached 1h.
- Team logo URLs are per-team in the score payload; the pattern is
  `assets.nhle.com/logos/nhl/svg/{ABBR}_{light|dark}.svg`.
- Game states seen: `FUT PRE LIVE CRIT FINAL OFF`.
- **Fetches run on one worker thread, not the render loop (#267).** They
  used to block it, so a slow API froze the panel (clock, animations,
  button, goal flash) for as long as the request took: seen on a real
  board, 2026-10-10, `score/now` read timeouts froze it ~44s per poll.
  `hockey/api.py`'s `TIMEOUT` is `(5, 5)` with one retry on a timeout (quick
  429/5xx answers keep three), so one stalled request now costs the worker
  ~10s and the panel nothing. `fetcher.py` is the whole mechanism:
  `ScoreboardApp.fetcher.submit(key, work, done)` runs `work()` (a bare
  client call, **nothing else**: it is on the worker thread) and `done(result,
  error)` runs later on the render thread, from `fetcher.drain()` at the top of
  each `run()` tick. All state changes (`self.situations`, goal detection,
  `ended_at`, shootout arrival stamps, the delay queue) therefore stay on the
  render thread, the same rule as `button.py` and `admin_server.py`; the
  per-feature schedules (`live_poll_seconds`, the TTLs, backoff) are still
  decided on the render thread at submit time. Rules that matter:
  - **One worker, FIFO**, so a stuck request delays the others by at most its
    own timeout. A thread pool would need a lock on every cache.
  - **A key is in flight at most once**: re-submitting a queued or running key
    is dropped (`submit` returns `False`; `pending(key)` asks), so a hung
    request cannot build a backlog and callers can submit every tick.
  - **Scene selection never waits.** The TTL caches (schedule, standings,
    season series, club stats) submit a refresh and answer from the cache, so a
    scene is skipped (as it already was before a first fetch) until data lands.
  - **A result for the wrong favourite is dropped** (`_on_schedule`,
    `_on_club_stats` compare with the live setting), so a switch mid-request
    can't repopulate a cache the switch just cleared. Keys include the team.
  - **The staleness guard is unchanged**: `last_success` is only set when a
    score result is *applied*, so a hung worker trips `no_data` after
    `STALE_AFTER_SECONDS` like a failing API does.
  - **The roster for a scorer screen is fetched by the same worker job as the
    scoring array** (`_fetch_goal_events`), still lazily (only for a goal not
    yet shown, and only if that team's roster is stale); `_team_roster` reads
    the cache only.
  - **Tests and `--demo` use `InlineFetcher`** (the default): `submit` runs
    `work` and `done` on the calling thread, so `test_flow.py`'s clock-driven
    game days stay synchronous. Only `__main__` installs `ThreadedFetcher`;
    `tests/test_fetcher.py` covers it, including a hung `scores()` while
    `run()` keeps drawing (mutation-checked against inline fetching).
  - **A slow request is logged, not felt.** The panel no longer freezes, so
    nothing else would show a slow API: any request over `SLOW_FETCH_SECONDS`
    (3, the football worker's bar) is logged at WARNING with its key
    (`situation 3`, `scores`), faster ones at DEBUG. Look in the journal first.
  - **The status box shows the worker** (`ScoreboardApp._fetch_status`, from
    `fetcher.stats()`, read-only so the admin server's thread can call it):
    `Hockey fetch worker` (`idle`, `busy: N in flight, oldest Ns`, or `inline`),
    `Hockey last fetch` (key, seconds, ok/failed) and `Hockey fetch totals` (done,
    failed, slow). A stuck worker reads "busy ... oldest 300s" while the panel
    carries on, which is the thing to look for before staleness trips. The
    football worker keeps similar numbers in its snapshot but the hockey status
    keys are not shown in football mode.
  - A request that never returns (a DNS hang past the client's timeouts) is not
    abandoned: the worker stays stuck and the staleness guard is the backstop.
    Not verified on hardware (#4): block `api-web.nhle.com` mid-game and check
    that the clock and animations keep running.
- **Failed requests read as one line (#317).** `neterror.short_reason(exc, url)` turns a `requests`
  failure into `DNS lookup failed for api-web.nhle.com` / `connecting to ... timed out` / `... was
  refused` / `... answered HTTP 503`, for both clients; the full exception text goes to the journal
  (`log.warning`, football's once per outage), never to the status card. Watch the exception order:
  urllib3's `NewConnectionError` is a `ConnectTimeoutError` subclass, so a refusal must be tested before
  a timeout. **A recovered score error is history, not a current problem**: `Hockey last error` and
  `... at` read `(none)` once a good score poll follows, and `Hockey recent problems` keeps the last
  `PROBLEM_HISTORY` (5) outages, one line each with first time and duration (a continuing outage is one
  line, kept across a sport switch); the status card renders the value with `pre-line`. A hung DNS
  lookup no longer freezes the panel (the fetch worker, #267, owns it); `tests/test_fetcher.py` covers it.
- **One `gamecenter/{id}/landing` request per game per poll (#263).**
  `situation()`, `goal_scoring()` and `three_stars()` all read that URL,
  and the run loop calls them back to back; `HockeyClient._landing` reuses a
  payload fetched in the last `LANDING_REUSE_SECONDS` (5s) for the same
  game, so they share one request instead of making two or three. A failed
  fetch caches nothing. Each feature still keeps its own polling schedule
  in `app.py`; only the HTTP request is shared.
- `gamecenter/{id}/right-rail` (#157, a different endpoint from
  `landing`) has `seasonSeriesWins: {awayTeamWins, homeTeamWins}` --
  oriented to *that game's own* away/home (verified: the same NSH-CGY
  series reads `0-3` from a game NSH hosted, `3-0` from one it played
  away), season-to-date across completed regular-season meetings only
  (every meeting's right-rail shows the same total, not a running count),
  OT/SO wins counted as wins, `0-0` all through the preseason. No team
  abbreviations on that object; pair it with the `Game` it was fetched
  for. `seasonSeries[]` lists every meeting: completed ones carry
  `awayTeam.score`/`homeTeam.score` and `gameOutcome.lastPeriodType`
  (`REG`/`OT`, plus `otPeriods`), future ones have no scores but still
  read `lastPeriodType: REG` -- verified against real 2025-26 responses,
  parsed by `series_meetings_from_api` (#168), which keys "played" off
  the state (`OFF`/`FINAL`) and real scores, never the outcome. A
  shootout's `lastPeriodType` (presumably `SO`) has not been seen live;
  whatever non-`REG` value arrives is shown as the suffix as-is. No stat
  leaders here: `teamGameStats` is per-game aggregates (shots, PP,
  penalties), not leaders.
- `clock.inIntermission` lags the period actually ending -- confirmed
  against a real live game (NSH @ CAR, 2026-09-24) sitting at
  `timeRemaining: "00:00"`, `running: false`, `inIntermission: false` for
  well over one `live_poll_seconds` cycle, on both `score/now` and
  `gamecenter/{id}/landing`, not just a one-frame flicker. `Game.
  in_intermission` (`hockey/models.py`) now infers intermission itself from
  `timeRemaining == "00:00" and not running` whenever the flag hasn't
  caught up, gated on the game actually being live (`LIVE`/`CRIT`) --
  a `FINAL`/`OFF` game's clock sits at `00:00`/not-running too, and is
  not an intermission, so the state check matters, not just the clock
  values. This one field feeds the status label text, the status colour
  (`_status_color`, checks `in_intermission` *before* `is_final`), the
  situation-poll skip, and `poll_interval()`'s slowdown -- fixed once at
  the parse site rather than patched separately at each read site.

## Hardware facts (verified, don't relearn)

- Adapter board (Seengreat / XICOOLEE / WatangTech) is the driver's
  `regular` mapping, pin for pin. OE on GPIO 18 = hardware PWM without the
  Adafruit solder mod. It back-powers the Pi: **one** supply, into the
  board's barrel jack; nothing into the Pi's USB-C.
- **A wrong `hardware_mapping` is a silent failure, not an error** --
  verified on real hardware (an Adafruit RGB Matrix Bonnet left on the
  shipped `"regular"` default): `scoreboard.service` starts, stays
  active, keeps polling the hockey API, logs nothing wrong -- it is just
  driving the wrong physical GPIO pins for that adapter, so the panel
  stays completely dark with zero diagnostic signal anywhere
  (`systemctl status`/`journalctl` both look completely healthy).
  Switching to `"adafruit-hat"` (no other change) fixed it immediately.
  `[panel]` settings including `hardware_mapping` don't hot-reload
  (baked into the constructed `RGBMatrix`) -- a restart is required
  after changing it, not just a config save. First thing to check on a
  dark panel with an otherwise-healthy service.
- `dtparam=audio=off` and `isolcpus=3` are required; the HUB75 driver and
  onboard audio share the PWM peripheral. Audio → USB. Not the 3.5mm jack,
  not I2S -- **the actual conflict is GPIO 18** (OE, hardware PWM per the
  bullet above), which is also the Pi's native I2S PCM clock pin. A
  previous version of this note said "GPIO 21 is LAT" -- that was wrong
  (see the pin table below) and has been corrected; the practical advice
  (don't enable I2S) was right regardless.
- **Full `regular`-mapping GPIO pin table, confirmed against the exact
  vendored commit** (`scripts/fetch-vendor.sh`'s pinned `MATRIX_REF`),
  not the library's docs/wiki, which can drift from what's actually
  pinned -- read the pinned commit's `lib/hardware-mapping.c` struct
  literally rather than trust prose:
  OE=18, CLK=17, Strobe/LAT=4, address A-E=22/23/24/25/15,
  chain-0 RGB (both sub-panel rows)=R1:11 G1:27 B1:7 R2:8 G2:9 B2:10.
  That's every pin this driver claims at `parallel=1` (this project's
  config) -- also confirmed by reading `lib/framebuffer.cc`'s
  `InitGPIO`, which only ORs chain-1/chain-2 pins into the claimed-pins
  bitmask when `parallel >= 2`/`>= 3` respectively, so those pins are
  never touched at `parallel=1` regardless of what the mapping struct
  lists for them. Genuinely free GPIOs on the 40-pin header at this
  project's config: 5, 6, 12, 13, 14, 16, 19, 20, 21, 26 (2/3 are taken
  by the BH1750 sensor's I2C bus, #44) -- 14/15 are the UART pair (15
  already claimed above), so prefer 26 or 16 for anything new (e.g.
  #50's button) over 14, same "pick an unremarkable pin" reasoning that
  put the sensor on 2/3.
- Pixel pitch (`pitch_mm`) is informational; the driver never sees it.
- Panel spec sheet (the actual purchased hardware): 64×32 / 2048 dots,
  160×80mm at P2.5, 1R1G1B, ≥140° viewing angle, 1/16 scan, HUB75 header,
  ≤12W at 5V/2.5A per panel (fed through the adapter board's VH4 header,
  not the Pi). 1/16 scan is the standard scan rate for a 32-row panel --
  matches `PanelConfig`'s `rows=32` default with no multiplexing/
  `row_address_type` override needed. Two panels chained (`chain_length=2`
  default) means a ~24W supply budget, not 12W -- size accordingly.
- The goal horn's default siren (`assets/horns/_default.wav`) is committed
  to the repo, unlike logos or the HUB75 driver source: it's synthesized
  (`scripts/generate-default-horn.py`, stdlib `wave`, no external assets),
  so there's no third-party content to keep out of the repo and no fetch
  step needed. A user's own sounds go in the fixed slots (uploaded or dropped in, #612),
  same reasoning as logos not being redistributed: they are never committed.
- **Sound uploads (#193, #612)**: the admin page's Audio tab uploads a WAV for one of the fixed
  sound slots (`HORN_SLOTS`: `default`, `fb_td`, `fb_fg`, `cfb_td`, `cfb_fg`, `ding`, `wah_wah`), over the
  existing WebSocket as base64 (`upload_horn`; `max_size` raised to fit the
  16 MB `HORN_MAX_BYTES` cap) rather than a new HTTP POST path -- the file
  name is never client-supplied, only a validated team key. Files land in
  `/var/lib/scoreboard/horns` (`audio.upload_directory()`, persistent
  across reflash/update, unlike `/usr/share`), which `default_directories()`
  searches before the image-baked directory. Not verified on hardware (#4);
  deleting an upload back to the shipped horn is not built.
  Each custom-horn row also has Download (#314): `download_horn {team}` ->
  `horn_download {team, filename, data}` (base64), the upload path in
  reverse, so `_horn_stem` validates and no HTTP route is added. Errors
  come back as `horn_action`. Each slot downloads under its own name
  (`_HORN_DOWNLOAD_NAMES`). Uploaded files only; offering the shipped sounds is not built.

- **Uploads are normalised (#322).** `audio_normalize.py` decodes an
  upload to 16-bit PCM, downmixes to mono, scales so RMS hits
  `TARGET_RMS_DBFS` (-6.3, measured on the shipped `_default.wav`: RMS 15820,
  peak 22936; the ding is a quieter sting, deliberately not the
  reference) with gain capped so the peak stays under `PEAK_CEILING_DBFS`
  (-1), then stores a `.wav` (a stale `.mp3` is removed). Constants live in
  that module. Pure `array`/`math`: `audioop` is gone in 3.13.
  **Decoder: `ffmpeg` when on PATH** (owner's call, in the image layer; `_which`
  seam), any format incl. M4A/OGG/FLAC, `-t` cut at `MAX_SECONDS`+1, fixed
  argv, temp files, 30s timeout. **Fallback for boards flashed without it
  (the updater can't install apt packages, #284):** `wave` for WAV and
  `mpg123 -n 3000 -w` for MP3; any other format is rejected with
  `sudo apt-get install -y ffmpeg`. Gain is deliberately an RMS match, not
  ffmpeg's `loudnorm`: that targets integrated LUFS, a different measure
  from the horn's RMS, and is unreliable on clips this short. `mpg123` stays
  for playback of old `.mp3` uploads and the fallback. Over `MAX_SECONDS`
  (60) is rejected, not trimmed; a near-silent file is stored unchanged (a
  non-WAV as its decoded WAV) with a note. `_save_horn` runs in
  `asyncio.to_thread` and replies `note`/`gain_db`, shown by the upload
  message. Existing uploads are left alone (re-upload to normalise; no
  migration). Tests fake `_run`/`_which` (an autouse fixture forces the
  no-ffmpeg path). Not verified on USB audio hardware or the real image (#4).
- **A missing horn player is explained, not just logged.** `mpg123` only
  joined the image in #208 and the in-app updater can't install apt
  packages (#284), so a board flashed earlier plays WAVs (`aplay`) but not
  MP3s. `GoalHornPlayer.play()` sets `last_error` on a `FileNotFoundError`
  (naming the apt package), warns once per player rather than per goal, and
  the admin page's Test horn buttons show that text.

## Image build facts (each cost a failed CI run)

- rpi-image-gen builds **Debian**, not Raspberry Pi OS. Imager's "OS
  customisation" dialog does nothing here; settings come from
  `scoreboard.toml` on the FAT boot partition, applied every boot by
  `scoreboard-provision.service`.
- Runs on `ubuntu-24.04-arm` (native arm64, free for public repos).
  `install_deps.sh` calls `apt install` without `apt-get update`; we update
  first.
- `device.user1pass` must satisfy upper/lower/digit/symbol/8+.
  `user1sudo` ∈ {none, passwd, nopasswd}. `sudo` must not appear in
  `user1groups`.
- HUB75 bindings build via upstream's CMake/scikit-build-core at the repo
  root (`pip install .`). **Not** `bindings/python` (gone) and **not**
  `make -C lib` (its `-march=native` would target the CI runner's CPU, not
  a Pi 4). Needs `python3-pil` for `Imaging.h`.
- The build toolchain (`build-essential`, `cmake`, `ninja-build`,
  `cython3`, `python3-dev`, `python3-pip`) is purged after compiling
  the bindings, in the same hook, which re-imports `rgbmatrix` right
  after the purge as its own test -- a purge that broke something fails
  the build there rather than shipping it. `python3-pil` is NOT purged:
  unlike the others it's a genuine runtime dependency
  (`display/logos.py` imports `PIL.Image` to decode team logos), not
  just a build-time one. Also keep `libpython3.13` explicit in the
  package list: the compiled extension links against it directly
  (CMake's `Development.Embed` component links the way an embedding
  host would, not the usual dlopen-and-resolve style most C extensions
  use), which is an ELF dependency `apt` cannot see -- purging
  `python3-dev` alone swept it via `--auto-remove` and broke the image
  (`ImportError: libpython3.13.so.1.0`) even though the required test
  suite was entirely green. This is *why* `scoreboard.img` is now a
  required check (below): the self-verifying import check in the hook
  caught it correctly, but nothing gated the merge on that check having
  run at all.
- Wi-Fi is **iwd**, not NetworkManager. DHCP `.network` files are already
  generated by the base layers; don't add more (first match wins).
- **The journal is on the SD card and capped.** The admin page's Logs tab is
  just `journalctl -u scoreboard.service`, and the image's `/var/log/journal`
  exists, so logs persist across reboots and power cuts (which is when they are
  needed; RAM-only logs would vanish then). systemd's default lets that grow to
  ~10% of the card with no age limit, so `image/files/journald/scoreboard.conf`
  caps it (`SystemMaxUse=64M`, `SystemMaxFileSize=8M`, `MaxRetentionSec=1week`),
  installed into `/etc/systemd/journald.conf.d/` by a layer hook. It is an
  image file, so the in-app updater never delivers it (#284): a board flashed
  earlier needs the one-off `sudo` copy of that file plus
  `systemctl restart systemd-journald`. Keep INFO for things that happened;
  repeating housekeeping goes at DEBUG (the idle sport alternation, the play
  queue's re-baseline, and every `Loaded configuration` read already are), since
  a two-sport board otherwise wrote a line every few seconds.
- Locate the image in `work/image-<name>/`; never `find | head` under
  `pipefail`.
- Read failed logs with `gh run view <id> --log-failed` (gh is authed).
  Unauthenticated, only annotations are readable; the workflow republishes
  the failure tail as one.
- Builds queue rather than cancel (`cancel-in-progress: false`) — a doc
  push once cancelled a finished 12-minute build mid-compress.
- Team logos are `actions/cache`d across runs (keyed on `fetch-logos.py`
  + `display/teams.py`), skipping the whole rasterise step on a hit.
  Confirmed genuinely working across two consecutive runs (real
  `Cache hit for:` + `Cache restored from key:` + the step showing
  `skipped`), ~9-11s saved.
- **`sys.apt_cachedir` (caching APT downloads for the target rootfs) was
  tried and does NOT work, despite being correctly wired -- don't
  re-attempt this without new information.** It's a genuine
  rpi-image-gen feature (`layer/base/sys-build-base.yaml`, confirmed via
  the tool's own source; override syntax confirmed against
  `examples/setoptions`: the full `IGconf_sys_apt_cachedir=<path>` form
  after `--`, not dotted notation). Wired up correctly by every check
  available from outside the tool: `sys-build-base` active in our layer
  chain (confirmed in our own build log), the bind-mount setup-hook
  genuinely executes (`mount --bind '<cache>' "$1/var/cache/apt/archives"`
  visible in the log), a real permission bug in the cache-*save* step
  found and fixed along the way (`tar: apt-cache/partial: Cannot open:
  Permission denied` -- needs `sudo chmod -R a+rX` before
  `actions/cache`'s post-job save, since apt writes `partial/` as root
  inside its own namespace; `actions/cache` treats a failed save as a
  warning, not a job failure, so this shipped silently once already).
  None of that mattered: after two consecutive runs, GitHub's cache
  genuinely restored (`Cache hit for:` + `Cache restored from key:`,
  no tar error) into a directory that rpi-image-gen itself then reported
  as `Apt cache: 0 pkgs` -- confirmed via the caches API too (306 bytes
  saved total, nowhere near real `.deb` content). The bind-mount
  executes; something later in bdebstrap's own multi-phase pipeline
  (separate essential/bootstrap vs customize chroot sessions, possibly)
  never actually writes packages through it. Diagnosing further means
  reading bdebstrap's own internals, not this repo's config -- out of
  scope for what this project needs. Removed from the workflow rather
  than shipped as inert complexity that looks like it's helping.
- `scoreboard.img` is a **required status check** on `main`, and
  `build-image.yml` runs on `pull_request` (unconditionally at the
  trigger level) with the actual path-relevance check done *inside* the
  workflow, as a job-level `if:` gated by a `changes` job. Do not move
  that filtering back to `on: push: paths:` for `pull_request` — a
  required check whose *workflow* never triggers for a PR blocks that
  PR's merge forever (GitHub shows "Pending", not "skipped"/"passed");
  only a job skipped via `if:` reports as passing. This is not
  theoretical: #21 merged with every required check green and broke the
  real build (see the `libpython3.13` entry above) because back then
  `Build image` only ran *after* merge, so nothing had actually gated it.
  A PR run also skips compression and the artifact upload (`if:
  github.event_name != 'pull_request'` on those two steps) -- it only
  needs to prove the build succeeds, not produce a distributable image,
  and compression alone was ~85s of an otherwise sub-minute job.
- `release.yml` tags and releases **every merge to `main`** automatically
  (CalVer: `vYYYY.MM.DD`, `.1`/`.2`… same-day suffix). `pyproject.toml`'s
  `version` is deliberately NOT kept in sync -- doing so would need a
  commit to the protected `main` branch (a PR, or a bypass-capable bot
  identity), which tags avoid entirely since `refs/tags/*` isn't covered
  by the branch ruleset. Pushing that tag with `GITHUB_TOKEN` does **not**
  trigger `build-image.yml`'s own `tags: ["v*"]` push trigger -- GitHub
  doesn't cascade workflow runs from events the built-in token caused, to
  prevent recursion -- so `release.yml` explicitly invokes
  `build-image.yml` via `workflow_dispatch` (the documented exception:
  always fires, any token) once the tag and release exist. Don't try to
  make the tag-push trigger do this instead; it structurally cannot.
  Verified this precisely against GitHub's own docs before relying on it,
  not assumed. Tension worth knowing: #9 wanted the *first* persisted
  release gated on #4 (real hardware verified) -- this workflow has no
  such gate, so merging it is itself what fires the first automatic
  release, whenever that happens to be. That `workflow_dispatch` call
  needs `actions: write` in `release.yml`'s own `permissions:` block --
  `contents: write` alone is not enough and fails with "403: Resource
  not accessible by integration". Separately, `build-image.yml` needs
  its *own* `contents: write` for the "Attach image to release" step
  (`softprops/action-gh-release`) to update the release and upload
  assets -- a completely different permissions gap on a different
  workflow's token, not the same bug twice. Neither was theoretical:
  the first release this workflow ever created (`v2026.09.22`) hit both
  of them back to back -- tag and release created fine, the dispatch
  call failed on the first gap, a manual `gh workflow run` retry then
  hit the second. Both fixed; if a *third* release-pipeline permission
  gap ever turns up, check every workflow's token separately rather
  than assume they share one `permissions:` block -- they don't, each
  workflow's `GITHUB_TOKEN` is scoped by its own file.
- `build-image.yml` has no `push: branches: [main]` trigger, deliberately
  removed once `release.yml` existed: that trigger produced an untagged,
  14-day-expiring build on every relevant merge, immediately superseded
  by the tag-triggered build `release.yml` fires moments later for the
  same commit. Pure waste once every merge gets auto-released. Do not
  add it back "to keep main green" -- `pull_request` already gates
  merges on a real build (see above); nothing still needs a build to
  fire on the merge itself. `tags: ["v*"]` stays, unfiltered by path
  now (it used to share `push:`'s `paths:` list with the removed
  branch trigger) -- a human pushing a real release tag by hand should
  get a build regardless of what changed.

## WiFi AP + captive-portal setup mode (#131)

Infrastructure phase only, sub-issue of #116 -- gets a phone able to reach
the board at all when it has no working network yet, plus (#132) the
nearby-network scan `scoreboard-setup-ap` caches for the setup page to
render as a picker. The setup page itself lives in `setup_server.py` (see
the "WiFi setup page" section below); wiring a submission into the
credential-submission/rollback flow is #133, not done anywhere yet.

- **Trigger condition** (`image/files/scripts/scoreboard-setup-ap`,
  `cmd_check`/`is_online`): "has a default route", checked with
  `ip route show default`, not "no `[wifi]` configured" -- scoreboard-
  provision's `apply_wifi()` already treats a bare config as "relying on
  ethernet" and does nothing, so re-checking that here would needlessly
  pop an AP on every ethernet-only boot. A default route is used instead
  of matching specific interface names (eth0 vs enp0s0 vs a USB dongle
  vary by hardware) -- it is also exactly what the app itself needs to
  reach `api-web.nhle.com`, so "no default route" and "board can't do its
  job" are the same condition. `scoreboard-setup-ap.service` orders
  itself `After=scoreboard-provision.service`, which already blocks up to
  its own `WIFI_CONNECT_TIMEOUT` resolving any configured Wi-Fi (connect,
  or roll back) before returning -- so by the time this script runs, that
  outcome is already settled and it needs no wait/retry loop of its own.
- **AP mode is iwd's own** (`net.connman.iwd.AccessPoint`, via `iwctl ap`),
  not hostapd -- this image already depends on iwd (`CLAUDE.md`: "Wi-Fi is
  iwd, not NetworkManager"), so this adds no second WiFi daemon. iwd's AP
  support only handles the 802.11 side; it does not assign the interface
  an IP or hand out leases, so the script still sets a static IP itself
  (`10.42.0.1/24` by default) before calling `iwctl ap`.
- **`iwctl ap <dev> start-open`** (an open, unencrypted network) is tried
  first, falling back to a fixed-passphrase WPA2-PSK network if that
  fails. **Not verified against real hardware or a known iwd version**
  (#4) -- start-open needs a newer iwd than could be confirmed against
  whatever this image's Debian release actually ships without a real
  board to check. Treat the open-network path as the intended default,
  not a confirmed one, until it's checked on hardware.
- **dnsmasq is a genuinely new dependency** (`image/layer/scoreboard.
  yaml`), added for DHCP leases + wildcard DNS (`address=/#/<ap-addr>`, so
  every hostname a phone's OS probes resolves to the board -- that's what
  actually triggers the OS's captive-portal prompt). Flagged here as a
  real tradeoff per #131, not snuck in quietly -- the project has
  otherwise stuck to stdlib/essential packages. Its own `dnsmasq.service`
  is masked at image-build time (a plain `ln -sf /dev/null` symlink, the
  same thing `systemctl mask` itself creates -- not `systemctl mask`
  directly, since there's no running init inside the mmdebstrap chroot for
  it to talk to): only the scoped instance `scoreboard-setup-ap`
  starts directly, `--conf-file`'d and `bind-interfaces`'d to the AP
  interface only, ever runs.
- **No self-monitoring teardown loop.** A WiFi radio cannot be an AP and a
  station at the same time, so there is nothing meaningful for this
  script to poll for on its own interface once the AP is up. `stop` (also
  run from `ExecStopPost`, so it fires however the service is asked to
  end) is meant to be driven by #133's submission flow once *it* confirms
  a real network joined -- not by this script guessing.
- **`stop` only acts if `start` took over the radio** (`ACTIVE_FILE`,
  `/run/scoreboard-setup-ap-active`). The unit's `ExecStopPost` runs
  `stop` even when `start` exited at once because the board was already
  online, and the old unconditional `ip addr flush dev wlan0` deleted the
  DHCP address networkd had just got: wlan0 associated, router showed a
  lease, board had no IP and DNS failed ("Temporary failure in name
  resolution") until Ethernet nudged it. Found live via `ip -br addr`.
- Tested the same way as `scoreboard-grow-rootfs`/`scoreboard-
  provision`: the real script, run as a subprocess, with `ip`/`iwctl`/
  `dnsmasq`/`logger` faked on the PATH (`tests/test_setup_ap.py`). What
  that does *not* prove: that `start-open` exists, that a real phone shows
  a captive-portal prompt for the result, or that iwd AP mode and dnsmasq
  actually cooperate on a real radio -- all #4.
- CI's `shell` job (`.github/workflows/ci.yml`) does not yet shellcheck
  this script -- adding it needs a change to a workflow file, which is
  outside this change's own write access; tracked as a follow-up rather
  than silently skipped.
- **Nearby-network scan** (#132, `scan_networks`/`parse_networks`): runs
  `iwctl station <dev> scan` + `get-networks` itself, still in station
  mode, immediately before the `Mode ap` switch above, and caches the
  result as a JSON array of unique SSIDs to
  `/run/scoreboard-setup-ap-networks.json`
  (`SCOREBOARD_AP_SCAN_FILE`). Has to happen here and only here: this
  chip can't scan while its own AP is active (see the next section for
  why), so once `Mode ap` is set there is no later point at which a scan
  would even be possible. `parse_networks` is an awk script that anchors
  on the one thing iwctl's plain-text table reliably ends each data row
  with -- a security token (`open`/`psk`/`8021x`/`wep`) followed by
  asterisks -- rather than fixed column positions, which shift with
  whatever the longest nearby SSID happens to be. Same "not verified
  against real hardware" caveat as the rest of this script (#4): a format
  mismatch degrades to an empty cached list, never a script failure --
  covered by `tests/test_setup_ap.py`'s scan tests with a synthetic table,
  not a real `iwctl` binary.

## WiFi setup page + captive-portal probe handling (#132)

The other half of #132 -- "what does a phone see once it's on the AP" --
now that #131 (AP reachability) and #141 (the panel's own join QR code)
are merged. Scope is strictly the page and captive-portal probe handling;
actually joining the chosen network is #133, not built yet.

- **No live scan, by design.** Verified live and corroborated against
  real-hardware reports on this board's exact brcmfmac chip family (see
  #132's own issue comments): the chip cannot scan for nearby networks
  while its own AP is active (`iwctl station wlan0 get-networks`/`scan`
  both fail with "No station on device" once `Mode` is switched to `ap`)
  -- default brcmfmac is single-interface, and the documented `apsta=1`
  concurrent AP+STA workaround is reported to crash this exact chip's
  firmware under concurrent use, so it is not being pursued. The setup
  page instead renders whatever the previous section's cached scan
  contains -- a snapshot from moments before the AP came up, not a live
  list.
- **Text entry is never hidden behind the picker.** That cached scan can
  miss a network that's out of range at that exact instant,
  hidden/non-broadcasting, or one that only appears afterward, with no way
  to rescan short of restarting the whole setup-ap cycle. `setup_server.
  py`'s page always renders a plain SSID text field alongside the picker,
  not as a fallback to remove later; on submit, a non-empty manual entry
  (`ssid_other`) wins over whatever radio button (`ssid_choice`) happens
  to still be selected.
- **A new stdlib module, not a new systemd service.** `setup_server.py`
  is `http.server`-based, no dependencies -- the pattern the original
  `status_server.py` used too, before it was replaced by `admin_server.py`
  (#178 story 10; unlike that page, `setup_server.py` genuinely must work
  offline, so it stays stdlib-only on principle, not just by inheritance)
  -- and is started/stopped by `ScoreboardApp` itself
  (`_sync_setup_server()`, called once per `run()` loop tick), gated on
  nothing but whether `scoreboard-setup-ap`'s own state file exists --
  the same signal `_ap_setup_scene` already keys off of for the panel's QR
  scene. `scoreboard.service` already runs as root and already polls
  that file every frame, so this needed no new unit, no new packaging, and
  no new privilege: binding `wifi_setup.port`'s default of 80 needs root,
  which the service already has.
- **Port 80, not `status.port`'s 8080.** Captive-portal probes (Apple's
  `/hotspot-detect.html`, Android's `/generate_204`, Windows NCSI's
  `/connecttest.txt`/`/ncsi.txt`) ask for plain HTTP on the well-known
  port by a fixed hostname; dnsmasq's wildcard DNS (`address=/#/<ap-addr>`,
  #131) only gets those requests as far as this board's IP -- the port
  still has to be the one the probe actually asks for, or the request
  never reaches this server at all.
- **Every non-setup-page GET gets a 302 to `/`, not just the three named
  probes.** Wildcard DNS means literally any hostname a phone's OS decides
  to probe resolves here, so enumerating only the three documented probes
  and 404ing everything else would still fail to pop the prompt for
  anything not on that list -- the redirect is a deliberate catch-all,
  with the three named probes only special-cased for a debug log line. A
  relative `Location: /` is enough: it resolves against whatever host the
  client thinks it just asked, which is fine, since wildcard DNS already
  points that host back at this board.
- **This module never touches iwd/iwctl.** On submit it writes
  `{"ssid": ..., "password": ...}` to
  `/run/scoreboard-setup-submission.json` (`ap_submission_state_path`,
  atomic tmp+replace, same convention as `Settings.save()`) and nothing
  else -- that file is the hand-off point for #133's still-unbuilt join
  flow, not consumed by anything yet. `password` is `None` for an open
  network, matching the `open`/`password` distinction the AP's own state
  file (#131) already makes.
- Per #132's own issue text, captive-portal auto-popup is "the single most
  fragile part of the whole idea" -- inconsistent across iOS/Android/
  desktop, and sometimes doesn't fire at all, no matter how this is
  implemented. #141's panel QR code is the reliable fallback: it gets a
  phone onto the AP without depending on captive-portal detection firing
  at all, and this page is reachable by typing its fixed address manually
  regardless of whether the "Sign in to network" prompt ever appears.

## Wiring the setup page's submission into a real join (#133)

Closes the loop #131/#132 leave open: turning a submitted SSID/password
into an actual network join, safely, with the AP setup flow's own
first-time-user constraints -- not #51's original boot-time-only
assumptions.

- **`apply_wifi()` moved from `scoreboard-provision` into
  `scoreboard/wifi.py`**, an importable module, so both the boot-time
  caller and this live join flow call the exact same tested join/rollback
  path instead of two implementations of "try new credentials, roll back
  on failure." `scoreboard-provision` itself now just parses `[wifi]` out
  of the TOML and hands it off -- the 26 existing subprocess-level tests in
  `tests/test_scoreboard_provision.py` needed zero changes after this
  move, since they exercise behaviour through the script's own CLI
  boundary, not where the code physically lives.
- **`apply_wifi()` now returns `bool`** (`True` for an already-current
  profile or a genuine new success, `False` only when a real attempt was
  made and the network never came up) -- the boot-time caller still
  ignores it, but the live join flow needs to know which panel message and
  which of "drop the AP" / "bring it back" to do next.
- **The panel is the feedback channel, not the HTTP response** (decided
  directly in #133's own issue discussion, not assumed): attempting the
  join means switching the radio out of `Mode ap`, which tears down the AP
  the phone's setup-page request arrived over -- killing that connection
  before any response describing success/failure could reach it.
  `wifi_join.py`'s `WifiJoinAttempt` writes a state file
  (`/run/scoreboard-wifi-join-state.json`) with `attempting`/
  `connected`/`failed`, read by `_wifi_join_scene()` the same way #141's
  `_ap_setup_scene()` already reads its own -- and given **top** priority
  in `select_scene()`, even over `ap_setup`: a failed attempt restarts
  `scoreboard-setup-ap`, which recreates its own state file underneath
  the still-counting-down "Failed..." message, and that message has to win
  until its own display window (`OUTCOME_DISPLAY_SECONDS`, 15s) elapses.
- **The join runs on a background thread**, off `ScoreboardApp.run()`'s own
  loop -- `WifiJoinAttempt.poll()` is called every frame and must never
  block; a real attempt can take up to `connect_timeout_seconds` (90s by
  default), and freezing score polling/rendering for that long would
  defeat the point of a scoreboard that's still trying to show something
  during setup.
- **A failed join restarts AP mode** (also decided directly, not a
  judgment call left to whoever built this) so the person can reconnect
  and retry from the same phone -- treated as the *expected* retry path,
  not a rare edge case, which matters given the real-hardware finding
  below.
- **The AP is only ever stopped/started via `systemctl {stop,start}
  scoreboard-setup-ap.service`** (#173), never by running the
  setup-ap script directly. `start` ends in `exec dnsmasq`, so dnsmasq is
  the unit's Main PID; the original direct-script call tore the radio down
  under it without systemd ever stopping the unit, orphaning dnsmasq behind
  a unit that stayed "active" forever while `wlan0` was genuinely down
  (diagnosed live on a Pi 3B+). `systemctl stop` kills the tracked process
  and runs the unit's own `ExecStopPost` teardown. A non-zero `systemctl`
  exit is logged as a warning, not ignored. The script itself also retries
  each `iwctl ap ... start*` once before giving up on that mode -- a
  defensive guard against this chip's known transient mode-switching
  failures, not proven to eliminate them (#4).
- **`[wifi] connect_timeout_seconds`** (default 90, matching
  `scoreboard.wifi`'s own `WIFI_CONNECT_TIMEOUT` default) is a real
  `WifiConfig` dataclass field now, exposed properly instead of left as the
  `SCOREBOARD_WIFI_TIMEOUT` env var (still there, still the underlying
  default, but that one's for tests/low-level overrides, not something a
  real user would find). `ssid`/`password`/`country` stay deliberately
  unmodelled in `WifiConfig` -- `scoreboard-provision` reads those straight
  out of raw TOML (predates this dataclass) and nothing else needs typed
  access to them; `Settings.from_dict` filters the raw `[wifi]` dict down
  to just `connect_timeout_seconds` before handing it to `_build()`, so
  those three don't trip its "unknown key" warning on every single load.
- **Real-hardware risk, not yet re-verified after this landed**: repeated
  rapid AP start/stop/mode-switch cycling (manual testing during #132's own
  investigation) put this board's radio into a bad state once --
  `iwctl ap <dev> start` failing with `START_AP failed: -22` and
  `Could not register frame watch type ...: -114` in `iwd`'s own log,
  recovered only by backing off / a clean boot. Given the decision above
  that failure-then-retry is the expected path, not an edge case, this
  needs real-hardware testing of *that specific path* (submit bad
  credentials, confirm the AP comes back, retry, repeat a few times) before
  trusting it, not just the happy path -- #4, same as everything else here
  that needs a Pi.

## Admin page frontend (React, deployed to the device -- #178)

The old status/config page (`status_server.py`, HTML-forms-with-full-page-
POST) has been replaced with a real React frontend + WebSocket live
updates, and as of Story 10 it's the page that actually ships and starts
on boot -- `status_server.py` is deleted. Tracked issue #178 has the full
design, phasing, and decisions (Vite, TypeScript, incremental rollout,
WebSocket kept scoped to update-check/apply progress and save-without-
reload, plus a read-only status snapshot -- not live game/score data,
and not a channel for pushing scene changes to the panel itself). Built
as vertical slices, one story at a time. **The server module was renamed
`ws_server.py` -> `admin_server.py` in Story 10**, once it started serving
the built static page too, not just a WebSocket -- every story below
before Story 10 refers to it by its old name, describing what was true
when it was written; that history is left as-is rather than rewritten.

- **Story 1 (done): prove the pipeline end to end.** `frontend/` (a Vite +
  React + TypeScript SPA, `frontend/README.md` has the exact run commands)
  connects over a real WebSocket to `src/scoreboard/ws_server.py` (a
  new, minimal `websockets`-based server) and displays one real piece of
  app state -- the installed version, the same value
  `updater.installed_version()` already provides the admin page's status
  grid. Deliberately narrow: local-dev only, not started by
  `ScoreboardApp`, not wired into the image build or any systemd unit, one
  message on connect and nothing further. `websockets` lives in
  `pyproject.toml`'s `dev` extras, not `[project]` dependencies, until a
  later story actually deploys this -- confirmed live that
  `python3-websockets` (15.0.1-1) is a real apt package on this image's
  Debian release for when that day comes, so it'll follow the same
  apt-not-pip pattern as everything else on the device.
- **status_server.py's own "no client-side JS" framing was corrected
  first (#177)**: it was never actually required to work offline the way
  `setup_server.py`'s captive-portal page genuinely is (that page *is* the
  mechanism for getting the board online at all; the admin page's whole
  purpose only makes sense once the board already has real connectivity).
  That correction is what cleared the way for this -- `setup_server.py`
  itself is explicitly out of scope for any of this and stays exactly as
  it is.
- **Story 2 (done): the first real section, Audio.** Chosen deliberately
  as the smallest section (`enabled`/`device`/`horn_dir`, 3 fields) to
  prove the read/edit/save round trip before a bigger one. `ws_server.py`
  now sends the current `[audio]` values on connect (via `Settings.load`,
  same as `status_server.py`) and handles a `save` message the same way
  `status_server.py`'s `/save` POST does -- write into a throwaway
  `Settings` instance, reload fresh from disk afterward, never mutate
  anything in memory (this process has no live `ScoreboardApp` to mutate
  anyway). Validation is hardcoded to Audio's own 3 fields, not
  generalised over `status_server.py`'s `_Field`/`_coerce_section` shape
  -- one section isn't enough evidence yet for what the right shared
  abstraction is; that's a later story's job once a second section shows
  the actual pattern, not before. Verified with a real headless-browser
  interaction (not just unit tests): unchecked the box, typed a device
  string, clicked Save, watched "Saved." appear with zero page reload --
  the actual thing this whole rebuild is for.
- **Story 3 (done): the idle rotation list (`[[rotation]]`, #150/#151).**
  Unlike Audio (fixed scalar fields), this is an ordered, variable-length
  list -- `config.py`'s own `Settings.save()` already special-cases
  `"rotation"` to replace the whole list rather than patch keys (see its
  docstring), so `ws_server.py` just validates the incoming list the same
  way `config.py`'s `_parse_rotation` does (unknown screen, non-positive
  seconds) and passes it through -- except a live save rejects the whole
  list on the first bad row instead of silently dropping it, since a
  person editing this page should see exactly what's wrong, unlike a
  hand-edited boot TOML where a typo must not stop the board booting.
  Also enforces the same row cap `status_server.py`'s HTML version
  recommended (`ROTATION_MAX_ROWS = 20`), server-side, not just via the
  frontend disabling its own button. **The numeric "order" field and the
  full-page-round-trip add/remove buttons in the HTML version existed
  specifically to work around having no client-side JS (#151) -- gone
  here.** Row order is just the list's own order now; the frontend does
  real add/remove/reorder (↑/↓ swap-with-neighbour) in local state, one
  Save sends the whole list. Verified with a real headless-browser
  interaction: added three rows, edited two, removed one, reordered the
  remaining two, saved, and confirmed the file on disk matched exactly
  (right screens, right seconds, right order) -- not just that the UI
  looked right.
- **Story 4 (done): Reboot and Software update.** The first two things
  that are actions on the real system rather than config file edits, and
  the first real use of *push* rather than request/response --
  `updater.check()`/`apply()` run out of process (the real
  `scoreboard-update-{now,apply}.service` units `status_server.py`
  already triggers via `systemctl start --no-block`, not reimplemented
  here) and write `updater.STATE_FILE` on their own schedule, with no way
  for this process to know when except by watching for it -- exactly the
  "click Check, refresh manually to see if anything changed" gap this
  whole rebuild started from. `_watch_update_state` polls that file's
  mtime and broadcasts a fresh `config`/`update` message to *every*
  connected client the moment it changes -- the first thing here that
  isn't scoped to the one connection that asked. Reboot has no such
  watch: the board going down *is* the confirmation, and nothing is left
  running to report back once it does. Verified two ways: a real headless-
  browser click-through with the real `systemctl` shadowed by a fake
  binary on `PATH` (logging its args instead of running -- confirmed the
  exact right unit names got called, and confirmed the real one was never
  touched), and, separately, writing straight to the state file with zero
  clicks at all to prove the actual point -- the page updated itself
  (installed/latest/checked-at, the Install button appearing) with no
  user action whatsoever, which is the literal thing this rebuild was
  for.
- **Story 5 (done): Scoreboard, 16 fields -- the biggest section, and
  the moment to actually generalise.** Every earlier entry here said
  hardcoding each section was deliberate because one or two sections
  wasn't enough evidence for the right shared shape; Scoreboard is that
  third data point, and it's the same bool/str/float/select shape Audio
  already had, just five times the field count. `_FieldSpec` +
  `_AUDIO_FIELDS`/`_SCOREBOARD_FIELDS` replace the old one-off
  `_coerce_audio` with a generic `_coerce_scalar_fields`, used by both
  sections now (`[[rotation]]` stays its own thing -- a variable-length
  list was never the same shape). Also exposes `goal_detail_seconds`
  and `three_stars_seconds` (#122, #156), which were never actually
  added to `status_server.py`'s own HTML form -- a real, small gap in
  the page this is replacing, fixed in passing rather than carried
  forward. Verified with a real headless-browser interaction: edited
  the team list, unchecked `show_logos`, changed `logo_variant`,
  edited a timing field, saved, and confirmed both the re-rendered form
  (read back from the live DOM, not just component state) and the file
  on disk matched exactly.
- **Story 6 (done): Status page, `enabled`/`port`.** The smallest
  section after Audio, and the first `"int"` field -- `_FieldSpec`
  gained that kind (`port` must be a whole number, not `8080.5`;
  everything before this had been bool/str/float). Otherwise nothing
  new: straight application of the `_coerce_scalar_fields` pattern
  Scoreboard's story already proved out. Placed after Audio, matching
  `status_server.py`'s own section order. Verified with a real
  headless-browser interaction: changed the port, saved, confirmed
  "Saved." with the new value both in the live DOM and on disk.
- **Story 7 (done): Panel -- 17 fields, the biggest section yet** (every
  `PanelConfig` field except `pitch_mm`, which `status_server.py`'s own
  form has never exposed either -- informational only, the driver never
  reads it, per the Rendering rules note above). First real use of a new
  `_FieldSpec.restart_required` flag: 12 of the 17 fields are baked into
  the constructed `RGBMatrix` and only take effect after
  `scoreboard.service` restarts (see the "wrong hardware_mapping is a
  silent failure" hardware note); only the five brightness-related fields
  (`brightness`, `auto_brightness`, `min_brightness`, `max_brightness`,
  `brightness_poll_seconds`) hot-apply. The flag is informational for the
  frontend to badge -- it doesn't change validation, same idea as
  `status_server.py`'s own per-field `restart_required`. Also the second
  real use of the `"select"` kind (`hardware_mapping`, `rgb_sequence`),
  after `logo_variant` in Scoreboard. The frontend groups the 17 fields
  into three subheadings (Geometry, Driver/PWM, Brightness), badging the
  two restart-required groups -- the natural tie-in to the Reboot card
  two sections down, which is literally what those fields need after a
  save. Verified with a real headless-browser interaction: edited one
  field of each kind (int, select ×2, bool, str, float), saved, confirmed
  the live DOM reflected every change, and confirmed
  `scoreboard.local.toml` on disk matched exactly -- including that
  `pitch_mm`, never sent, was untouched.
- **Story 8 (done): Night mode (#92) -- 6 fields, none
  `restart_required`** (night mode is polled live, nothing here is baked
  into a constructed object the way Panel's fields are). The first
  section whose payload can't be a blind `dataclasses.asdict()` of the
  settings dataclass: `NightModeConfig` carries derived `start`/`end`
  fields (`datetime.time`, `field(init=False)`, parsed once from
  `start_time`/`end_time` in `__post_init__` so the app never re-parses
  the strings itself) that aren't JSON-serialisable and were never a
  value a person sets directly -- `_night_mode_payload` builds the dict
  by hand instead, naming only the 6 editable fields, rather than
  extending `_coerce_scalar_fields`'s asdict-based send helpers to cope
  with a non-serialisable field. Otherwise a plain `_coerce_scalar_fields`
  section: `start_time`/`end_time` are validated only as strings, not
  against the `HH:MM` format -- same as everywhere else in this project,
  `_parse_hhmm` (config.py) already warns and falls back to a default on
  a bad value rather than rejecting it, so there's nothing here for the
  live editor to additionally enforce. Verified with a real
  headless-browser interaction: toggled `enabled`, edited both times,
  changed `dim_brightness`, switched `suppress_scope` to `all`, edited
  `cooldown_minutes`, saved, confirmed the live DOM and
  `scoreboard.local.toml` on disk matched exactly.
- **Story 9 (done): Wi-Fi -- the smallest section yet, one field**
  (`connect_timeout_seconds`). `ssid`/`password`/`country` live in the
  same `[wifi]` TOML table but are deliberately not modelled by
  `WifiConfig` at all (`config.py`'s own `_wifi_config` filters them out
  before `_build()` sees them) -- actually joining a network is
  `setup_server.py`'s job, the offline-first captive-portal page, out of
  scope for this whole rebuild (see the note right after Story 1). A
  save here only ever patches `connect_timeout_seconds`, matching
  `Settings.save()`'s own per-key patching -- verified with a real
  headless-browser interaction against a dev config with no `[wifi]`
  table at all yet (the boot-partition template ships without one):
  changed the timeout, saved, confirmed the new table was created on
  disk with exactly that one key, and confirmed with `ssid`/`password`
  already present in the file (a real-world case, since scoreboard-
  provision writes those from a completed setup flow) that a save
  doesn't disturb them.
- **Story 10 (done): deploy to the real device, retire `status_server.py`.**
  The owner's own call, made live in conversation after trying Story 9's
  build locally ("we can delete the old site, and make this the one that
  starts on boot now"), with two follow-up decisions surfaced and
  confirmed before touching anything: port the status snapshot into the
  new page first (below), and continue on the same PR rather than filing
  a new issue. Three things landed together:
  1. **One port serves the built React page and the WebSocket.**
     `websockets`' own `process_request` hook (confirmed present in the
     pinned `websockets>=13`, tested directly against 17.1 before relying
     on it) intercepts every request; a genuine WebSocket upgrade
     (`Upgrade: websocket` -- what a real browser's `new WebSocket(...)`
     always sends, checked directly rather than assumed) is let through
     to the existing handler, anything else is served as a static file
     out of `ADMIN_DIR` (`/usr/share/scoreboard/admin` on the device,
     same directory-env-var pattern as fonts' `SCOREBOARD_FONT_DIR`),
     falling back to `index.html` for this single-page app's one route.
     No reverse proxy, no second port. `frontend/dist` is a CI build
     product now (`build-image.yml`'s new "Build admin frontend" step,
     `actions/setup-node` + `npm ci` + `npm run build`, right before the
     image build itself) that the image layer's own `customize-hooks`
     copies in exactly the way team logos already are -- Node never
     touches the device.
  2. **`AdminServer` wraps the server on a background thread**, exposing
     the same `start()`/`stop()`/`port` shape `StatusServer` had, so
     `app.py`'s integration is a small diff at the same three call sites
     `StatusServer` was built/started/stopped/rebuilt from (`__init__`,
     `run()`, `reload_config_if_changed()`), not a rewrite of
     `ScoreboardApp` itself. `StatusServer` ran a blocking `http.server`
     loop in a plain thread; `AdminServer` runs its own `asyncio` loop in
     the thread instead, signalling `stop()` via
     `asyncio.run_coroutine_threadsafe` rather than an OS-level shutdown
     call. `[status]`'s `enabled`/`port` fields are reused as-is -- same
     TOML section, same meaning, just a different implementation
     underneath; an existing board's boot-partition config needed no
     migration.
  3. **The status snapshot moved over too, not just the config editor.**
     `status_server.py` served two genuinely different things:
     `ScoreboardApp.status_snapshot()` (scene, current game, last poll,
     last error -- read-only "headless debugging" state, found during
     this story's own investigation, not something #178's earlier stories
     had touched) alongside the HTML-forms editor. Dropping the snapshot
     too would have been a real regression for anyone debugging a board
     with no HDMI output, so a new "Board status" section (rendered
     generically, key by key, same as `status_server.py`'s old
     `.stat-grid`) ships in the same story. `SNAPSHOT_PROVIDER` is the
     same "handed to it as a callable" relationship `StatusServer`'s own
     `snapshot` parameter had; broadcast on change (`_watch_snapshot`),
     same proven shape as `_watch_update_state`.

  **Wi-Fi `ssid`/`password`/`country` editing did *not* carry over** --
  explicitly dropped, a real decision surfaced and confirmed before
  deleting `status_server.py`, not an oversight: that page's Wi-Fi
  section had raw-TOML fields (unrelated to `WifiConfig`) that restarted
  `scoreboard-provision.service` on save, letting an already-online board
  switch networks directly from the admin page. The AP/captive-portal
  flow (#131-#133) is now the one way to (re)join a network -- it covers
  the far more common "board has no network yet" case with a real retry/
  rollback state machine that the old direct-edit path never had.
  Changing an already-online board's Wi-Fi now means walking it through
  that flow (e.g. by disconnecting it) rather than editing a field here.

  Verified two ways, since this story has no #4-style real-hardware
  check available: a full local production-mode run (`npm run build`,
  then `admin_server.py` pointed at the built `dist/` with
  `SCOREBOARD_ADMIN_DIR`, no Vite involved at all) -- confirmed the
  built page loads, a save round-trips, and the WebSocket still works on
  the same port a static GET does; and the normal Vite-dev-server pass
  used for every earlier story. **Not verified on real hardware** (no Pi
  in this session) -- flagged the same way every other real-hardware-only
  gap in this project is (see `image/layer/scoreboard.yaml`'s own
  `python3-websockets` addition and CLAUDE.md's Image build facts).
- **Follow-up, same day: the manual verification above is now a real CI
  job.** `tests/e2e/test_admin_page_smoke.py` + `ci.yml`'s `e2e` job do
  the same "browser against a built page + a save round trip" check on
  every PR -- see Testing conventions' own note on it. Doesn't replace
  real-hardware verification (#4), just catches a regression in the
  static-page-plus-WebSocket-on-one-port mechanism itself before it ships.
- **Follow-up (#185): the in-app updater redeploys the frontend too.**
  `build-app-bundle.py` adds `frontend/dist` to the one release bundle as
  a top-level `admin/` (when built -- `build-image.yml` builds it before
  the bundle step), so the existing sha256 covers it and the page can't
  lag the backend. `updater.apply()` stages it beside `ADMIN_DIR`, swaps
  it in by rename with the app tree, and restores the old one on
  rollback. A bundle with no `admin/` leaves the page untouched. One
  version signal for both: they always ship together.
- **The updater is app-only, and says so (#284).** It never touches
  `/usr/local/sbin` scripts, systemd units or apt packages (option 1 in
  the issue, installing them, was not chosen; revisit if image-level
  fixes keep coming). `scripts/image_manifest.py` hashes each file under
  `image/files/scripts` and `image/files/systemd` and lists the layer's
  apt packages; `build-app-bundle.py` puts that in `manifest.json` as
  `image`, and the image build writes the same thing to
  `/usr/share/scoreboard/image-manifest.json` (`IMAGE_MANIFEST_FILE`),
  the board's record. `updater.check()` stores `image_changes` in the
  state file: `match`, `differs` (changed files plus *new* packages, with
  the `apt-get install -y` command; removed packages are ignored), or
  `unknown` when the board has no record (flashed before this; never
  treated as a match). The update card shows it only while an update is
  available, and it is informational: `apply()` is unchanged. A release
  with no `image` key (older) shows nothing. Note the record is never
  updated by the in-app update, since that doesn't install these files;
  only a reflash replaces it. The "unknown" notice repeats for each
  release rather than being shown once. Not verified on hardware (#4).
- **Tabs (#449): Home | Display | Audio | Holiday Cheer | Integrations | Setup | Cache | Logs** (Integrations: #660, below).
  Split by how often a person touches a setting, not by feature. Home: status,
  Live view, My teams, idle rotation. Display: screens/logos, game timing,
  football between-game settings, brightness, night mode. Setup (set once): Panel hardware,
  time zone, status page, Wi-Fi, update, reboot. The old Scoreboard card is now
  several cards sharing one `scoreboardSave` hook. Brightness is a slice of
  `[panel]` shown on Display with its own Save (`saveBrightness`): it sends only
  its five fields so a half-edited, restart-required Setup form never rides
  along; a server echo of `[panel]` does replace that unsaved Setup draft.
  The planned Sports tab (hockey | Football pills) and the decisions it waits on are
  in #449.
- **Cache tab.** Lists what the board has fetched and keeps (hockey's standings, schedule,
  season series, leaders, rosters; football's schedules, standings, week, rosters) with each
  item's age, a summary and its data (`cache_view.py`, cut to 8000 chars), and clears by scope:
  `all`, a sport or one item. `cache_get` / `cache_clear` over the websocket; the admin thread only
  leaves a note (`ScoreboardApp.request_cache_clear`): hockey's caches are cleared by the render
  loop, football's by its feed worker, which owns them (`FootballMode.request_clear`). The data
  refetches by itself, but football's idle data is not fetched while a followed team's game is
  live.
- **Autosave + Undo (#273).** Every section except Panel and Status saves
  itself (`frontend/src/autosave.ts`'s `useAutosave`, one per section;
  the Save buttons are gone). One `AutosaveToast` bar pinned to the
  bottom of the screen reports whichever section was edited last
  ("Scoreboard saved ✓ · Undo"): a line at the foot of each section sat a
  long scroll away from the field just changed, on a phone. Clicks (checkboxes, selects, rotation row buttons) save
  at once; typed fields and the volume slider wait for a pause
  (`TYPING_DELAY_MS`, 1s) or a blur, because every save goes live on the
  board and a half-typed value would briefly apply, or fail validation.
  A number box that's empty or doesn't parse ("", "8e") holds its whole
  section's save, blur included, until it's a number again (`numberEdit`;
  ported from the parallel #275, which caught it): clearing a box to
  retype it otherwise saved 0 to the live board after the pause.
  Panel keeps its Save (a wrong `hardware_mapping` is a silent dark panel;
  the "Keep changes? Reverting in 30s" flow is #276), and so does Status
  (unticking `enabled` turns the admin page itself off, out of Undo's
  reach). Undo re-saves the confirmed values from before the latest burst
  of edits, offered for `UNDO_WINDOW_MS` (10s). Two non-obvious rules in
  the hook: the server echoes a section's config after every save, so an
  echo is ignored while a newer local edit is unsent or in flight (or it
  would clobber what you're typing); and a save the socket never
  acknowledged counts as unsent again after a reconnect and is resent,
  instead of the reconnect's fresh config silently replacing it. The
  `e2e` tests cover autosave, a single save after typing (mutation-checked
  by setting the delay to 0), a cleared box never saving (mutation-checked
  too), and Undo; the hook has no unit tests of its
  own, since the frontend has no JS test runner.
- **Live view (#268).** A "Live view" card on the Home tab shows a
  snapshot of the panel as round LED dots on a `<canvas>`
  (`frontend/src/LiveView.tsx`), re-taken whenever the scene changes.
  **Snapshots, not a stream, by the owner's call** (a first version
  streamed every frame at up to 3fps): the Pi shouldn't record every frame
  for a page left open, and every reason for the view (a panel dark when it
  shouldn't be, a layout, what a save did) needs a still, not animation.
  `ScoreboardApp._begin_frame` compares a key for each frame -- the scene
  (with its power-play/shootout data), favourite, logos on/off, brightness
  -- with the last snapshot's, and wraps the canvas for that one frame only
  when it differs, or when the page asks (`Mirror.requested`: a new viewer,
  or Refresh). The clock's ticking time isn't in the key, so the clock
  screen doesn't re-snapshot each minute; Refresh covers it. A change in
  the middle of an animation (a fly-by, a shootout pop-in) waits until the
  animation ends, so a sprite isn't frozen half-drawn.
  How a frame is recorded: the real `rgbmatrix` binding can't read pixels
  back, and its `DrawText`/`DrawLine` run in C++ (they never reach a
  Python `SetPixel`). So `display/mirror.py`'s `MirrorGraphics` wraps the
  backend's `graphics` module (always), and `MirrorCanvas` wraps the
  panel's canvas for a snapshot frame only. Text is redrawn for the
  snapshot from the same vendored BDF files, placed the way the C++
  `Font::DrawGlyph` places glyphs (BBX x offset ignored; all four fonts
  have it 0). `tests/test_mirror.py` walks every demo scene, both layouts,
  and asserts a snapshot equals what the `AsciiCanvas` panel got, pixel
  and colour.
  Opt-in per connection like the Logs tab (`frame_subscribe`/
  `frame_unsubscribe`, `frame_refresh`; `admin_server._watch_frames` sends
  each new snapshot once). With nobody subscribed, `Mirror.watching` is off
  and nothing is compared or recorded. The page also unsubscribes when the
  browser tab is hidden or off the Home tab. By #268's recommendations,
  colours are as drawn (full brightness), with the panel's brightness noted
  under the picture, and the view sits behind a toggle. Not verified on
  hardware (#4): that the C++ glyph placement matches this reading of
  `bdf-font.cc`, and the cost on a Pi 4.
- Not yet decided or built: the JSON-API-vs-WebSocket-for-everything
  question (every save/action so far has gone straight over the existing
  WebSocket connection rather than a separate HTTP endpoint -- worth
  confirming that's still the right call once something needs a shape
  this doesn't fit as naturally), and real-hardware verification of
  Story 10 itself (#4).

## AP-setup display check (#172)

Closes the gap the Hardware facts entry above flags: a wrong
`hardware_mapping` is a silent, error-free failure, and until this landed
the only way to discover one was SSH + reading logs -- not a reasonable ask
of the setup flow's actual target user. Builds directly on #131/#132's AP
setup page, instead of #172's originally-scoped "picker" phase 1 -- a
picker alone doesn't help someone who doesn't know which name matches
their hardware, and the admin page's own Panel picker is only reachable
once WiFi has already joined and torn the AP down.

- **A "display check" card, not a picker.** `setup_server.py`'s page (the
  same one #132 built for WiFi) now opens with: the currently configured
  `hardware_mapping`, and a prompt to confirm the panel is actually showing
  this page's own SSID/password/QR scene right now. "It's not lighting up"
  cycles to the next of the 3 documented candidates
  (`config.PANEL_HARDWARE_MAPPING_CHOICES`/`next_hardware_mapping`) and
  restarts `scoreboard.service` -- no naming/identification knowledge
  required, just "does the panel show something now, yes or no."
- **The WiFi form is gated while a trial is unconfirmed.** A successful
  WiFi join tears this very AP down (#133) -- letting someone submit
  credentials mid-trial would strand an unconfirmed, possibly-still-dark
  display with no way back in once that happens. Enforced twice: hidden
  from the rendered page, and rejected (409) server-side in `do_POST` if
  posted anyway. "Yes, it's working" (`/panel/confirm`) ungates it --
  an honour-system click; nothing here can see the panel. Everyone else
  -- the common case, where the default already matches their adapter --
  sees the card but is never blocked by it. Someone who walks away
  mid-trial comes back to the same card, still gated, until they confirm.
- **`[panel]` never hot-reloads**, so "try the next option" writes the new
  value then fires `systemctl restart scoreboard.service` on a
  background thread -- restarting only the app, not the whole board, so the
  phone's own connection to the AP is never interrupted, only the setup
  page's process for a couple of seconds. The HTTP response (a
  meta-refresh page, no JS, same stdlib-only stance as the rest of this
  flow) is written before the restart can land.
- **A trial survives the restart it causes, on purpose.** Cycling
  mappings kills and restarts the very process serving the setup page, so
  in-memory state can't track it across that gap --
  `/run/scoreboard-hw-mapping-trial.json` does: its existence is the
  gate, its content the JSON list of mappings tried so far (an empty or
  unreadable one, as #180's first version wrote, still gates). The marker
  is written *before* the mapping is saved, and put back if the save
  fails: a mapping changed with no marker would mean no gate and no "is it
  working?" card. Cleared on "yes, it's working", and defensively by
  `_sync_setup_server()` whenever the AP setup flow itself ends, so a
  later AP session on the same boot never inherits a stale gate.
- **A full lap says "check the wiring".** Once every candidate has been
  tried with nothing confirmed, the card says so -- power supply, ribbon
  cable -- instead of letting someone cycle forever believing a setting is
  still the problem. They can still go round again.
- **Board names, not driver names.** `PANEL_HARDWARE_MAPPING_LABELS`
  ("Adafruit RGB Matrix Bonnet or HAT", not `adafruit-hat`) is what both
  pages show; the stored value is unchanged. Someone who knows their board
  can pick it directly from a dropdown on the card ("Use this board"),
  which posts the choice to the same `/panel/next` -- same marker, restart
  and confirm as stepping through, and anything outside the documented
  choices is refused. The admin page's Panel dropdown carries the same
  wording, hardcoded in `App.tsx` like its other selects.
- **`PANEL_HARDWARE_MAPPING_CHOICES` is shared**, not duplicated: the
  admin page's Panel picker (`admin_server.py`'s `_PANEL_FIELDS`) reads the
  same tuple, so the two pages can't drift.
- **Not yet built**: #172's phase 2 (fully automatic cycling with no
  "try the next option" click) -- deliberately not pursued; this lighter,
  explicit design closes the actual gap with far less machinery. Cycling
  through wrong mappings is presumed electrically harmless (it only
  changes which GPIO carries which logic-level signal), but that is an
  assumption, not something verified. Also not verified on real hardware
  (#4): whether the restarting page's 8s meta-refresh is long enough for
  the service to be back up, or lands on a dead port first.

## Disk-destructive code (grow-rootfs)

`image/files/scripts/scoreboard-grow-rootfs` edits a live partition
table on the user's SD card. Getting it wrong bricks the card, not just
the app -- treat any change to it with the care that implies, not the
same bar as everything else in this repo.

- It is a **deliberate copy of `raspi-config`'s `do_expand_rootfs`**
  (`RPi-Distro/raspi-config`), not an original design -- that script is
  what every stock Raspberry Pi OS image has used for years. If you think
  you've found a better way (e.g. an online BLKPG resize with no reboot),
  check upstream did not already reject it before assuming it's safe;
  don't improvise here.
- The technique: grow the partition table entry (`sfdisk`) with the start
  sector explicitly unchanged -- this only rewrites sector 0, never
  touches the filesystem's data, but the running kernel has already
  cached the old table and only re-reads a fresh one at boot, hence the
  two-phase design across a `systemctl reboot`.
- Non-negotiable safety checks, present for a reason, do not remove:
  refuses unless the root partition is the **last** partition on the disk
  (otherwise growing it would overwrite whatever comes after); the start
  sector is passed back to `sfdisk` explicitly, never recomputed.
- MBR only. GPT has a backup header at the end of the disk that would
  also need relocating; this script does not attempt that, and this
  image's layout (`image/mbr/simple_dual`) is MBR, so it doesn't need to.
- `tests/test_grow_rootfs.py`: the actual script, run for real against a
  faked toolchain (every external command it touches is a recording
  fake) -- catches shell logic bugs and confirms the safety checks
  actually refuse when they should. When touching this script,
  mutation-test the change the way the start-sector assertion was
  verified: deliberately break the thing the test is supposed to catch
  and confirm it fails before trusting it passes.
- **Was disabled #121-#129, re-enabled by #129.** A real Pi 4 first boot
  once never came up at all (no DHCP lease on wifi *or* ethernet, LED
  matrix never showed anything, `sudo fdisk`/Disk Management from another
  machine showed the root partition still at its original shipped size --
  the `sfdisk` grow never even landed), which #121 responded to by
  commenting out `image/layer/scoreboard.yaml`'s `enable-units` call
  for this service as a precaution. #120's own investigation later found
  the actual cause was an outdated SPI EEPROM bootloader on that specific
  board (misreporting RAM size) -- unrelated to this repo or to
  grow-rootfs, confirmed because a board with grow-rootfs already
  disabled still failed to boot the same way before the EEPROM was
  reflashed. So the hang was never actually observed independent of the
  EEPROM issue; #4's hardware-verification checklist having this box
  checked with zero corroborating detail (no `journalctl` excerpt,
  nothing) was never real evidence either way. #129 re-enabled the
  `enable-units` line on that basis.
- **Confirmed against a real resize-and-reboot cycle on hardware,
  2026-09-28 (#129)** -- and it did NOT work out of the box, catching two
  real bugs neither `tests/test_grow_rootfs.py`'s faked toolchain nor CI
  could have caught:
  1. `findmnt / -o source -n` reported `/dev/disk/by-slot/system` on this
     board's OS, not a `/dev/mmcblk0pN`-style path. The script's
     `PART_NUM=$(echo "$ROOT_PART" | grep -o '[0-9]*$')` silently produced
     an empty string against that alias, which never matched
     `LAST_PART_NUM`, tripping the "not the last partition" safety refusal
     -- even though the partition genuinely was last -- and permanently
     marking the done-marker on exit 0 with the table never touched.
     Fixed by canonicalising with `readlink -f` before extracting the
     partition number, whatever alias `findmnt` hands back.
  2. **`sfdisk` genuinely was not installed on the image at all.** Debian
     split `fdisk`/`sfdisk`/`cfdisk` out of `util-linux` into their own
     `fdisk` package a while back (confirmed live: `dpkg -S sfdisk` found
     nothing, `apt-cache policy fdisk` showed `Installed: (none)`); the
     apt package list's own comment wrongly assumed util-linux always
     carries it. Fixed by adding `fdisk` to `image/layer/scoreboard.
     yaml`'s packages. Without it, stage 1 would fail every single boot
     forever (`sfdisk: command not found`, exit 127, the *retryable*
     failure path -- never a hang, just a partition that never grows).
  With both fixed, verified live: `scoreboard-grow-rootfs.service`
  ran stage 1 (`sfdisk`, reboot), then stage 2 automatically on the next
  boot (`resize2fs`), root partition went from 2.5G to 29.5G on a 29.7G
  card, and `scoreboard.service` came back up fine afterward. If a
  real board ever hangs or fails to grow again with this enabled, that's
  new evidence of a *different* bug, not this one -- capture it
  (HDMI console, `journalctl`) before changing anything, per #129.

## Enclosure (OpenSCAD) changes

Every change to a `.scad` file in `enclosure/` follows this path, no
exceptions, so a printed case can always be matched to its source and
the repo always shows what the current model looks like:

1. Make the design change in **both** `scoreboard-case-v3.scad` and
   `scoreboard-case-v3-pi3b.scad` unless it is deliberately
   variant-specific (they differ only in `pi_model`; say so in the PR if
   a change is applied to one only). `legs/scoreboard-legs.scad` (the glue-on
   legs) is a third model file with no Pi variant; `scripts/enclosure.sh`
   versions, renders and exports it with the others, and its STL is a single
   leg (`legs/scoreboard-legs-leg.stl`; print four).
2. Run `scripts/enclosure.sh all` (add `major` for a redesign, e.g. a
   new case generation; the default minor bump is right for everything
   else). It bumps `case_version` in every model file together, then
   re-renders a PNG of each model beside it
   (`enclosure/scoreboard-case-v3.png`, `...-pi3b.png`) and exports the
   printable halves as STLs beside it too
   (`scoreboard-case-v3-left.stl`, `-right.stl`, the `-pi3b` pair, and
   `legs/scoreboard-legs-leg.stl`). STL names are AS MOUNTED, which is the
   model turned over: `-right.stl` is the model's `part="left"` half (the Pi's)
   and `-left.stl` is `part="right"`; the script does the swap.
   Needs `openscad`; the whole run takes about a minute.
   Never edit `case_version` by hand; the script refuses to run if the
   files have drifted apart.
3. `case_version` is printed as raised text on the inside of the back
   wall (`version_label()`), with the repo URL and board variant, so no
   extra step is needed for it to appear on the part.
4. The STL export in step 2 doubles as the compile check: it fails the
   script if either half doesn't export. For a closer look, run `openscad
   -D 'part="left"' -o /tmp/l.stl <file>` and confirm "Simple: yes".
5. Look at the regenerated PNG (not just that it exists): confirm the
   thing you changed is actually visible and right.
6. Commit the `.scad` changes, the version bump, the PNGs and the STLs together,
   and note the new version in the PR body. Update `enclosure/README.md`
   if the change alters what it describes.

**The STLs and PNGs are generated artifacts that must always match the
committed `.scad` files**: someone slices the STL straight from the repo,
so a stale one prints the wrong case. So:

- Never hand-edit or hand-export them; only `scripts/enclosure.sh`
  writes them. A PR that changes a `.scad` file without the regenerated
  STLs and PNGs is incomplete.
- Before committing, check `git status`: after any `.scad` change all
  four STLs (`*-left.stl`, `*-right.stl` for both variants) should show
  as modified, along with both PNGs. If an STL did not change, the
  change did not reach the geometry; confirm that is really the case
  (e.g. a variant-specific edit leaves the other variant's STL alone).
- If you rebase or merge and the `.scad` files, STLs or PNGs conflict,
  resolve the `.scad` conflict by hand, then re-run
  `scripts/enclosure.sh render` and `scripts/enclosure.sh stl` (not
  `all`, which would bump the version again) rather than picking one
  side's binary files. Do this too after merging another enclosure PR,
  even when git reports no conflict: the merged `.scad` may differ from
  both parents' STLs.
- If you find the committed STLs out of date with the `.scad` files
  (e.g. someone edited a `.scad` by hand), regenerate them in a PR of
  their own and say why.

## Config conventions

- Unknown keys in `scoreboard.toml` **warn and are ignored**, never fatal:
  a typo must not stop the board booting. A setting a release *retires*
  goes in `config.py`'s `RETIRED_KEYS` instead (#277): still ignored, but
  logged once per process rather than warned about on every read (the
  config is read several times per admin-page save, so an upgraded
  board's leftover keys flooded the log), and `Settings.save` removes
  them from the file the next time their section is saved. Invalid `[[rotation]]` entries
  (#150) follow the same convention: dropped with a warning, never fatal,
  never rendered on the panel.
- Defaults are the Predators, `regular` mapping, 128×32, Central time
  (America/Chicago). Anything can be overridden in the toml.
- With no team ranked, the board falls through to cycling
  every game today by index -- there is no longer a separate `rotation`
  setting to degrade (removed by #150).

## Style

- ruff, line length 100, rules `E F W I N UP B SIM RUF`. CamelCase methods
  that mirror the C++ binding (`SetPixel`, `Clear`, `SwapOnVSync`) carry
  `# noqa: N802`. Only add `noqa` for enabled rules.
- Commit messages explain *why*; the first line under ~65 chars. Include
  what a failed CI run taught if that's what drove the change.
- Match the surrounding comment density; comments say why, not what.

## mDNS name and port 80 (#292)

`avahi-daemon` advertises the board as `<name>.local`. The default name is
`scoreboard-xxxx` (last 4 hex of the MAC), chosen once by
`scoreboard-provision`'s `ensure_hostname()` and remembered in
`/var/lib/scoreboard/hostname-chosen`, so boot order with a second board
can never rename it (avahi's own clash rename isn't remembered).

- **Owner name:** `[status] hostname` (admin page, Status page card) replaces
  it. `hostname.py` validates one RFC 1123 label (`.local` and case are
  stripped); a live save is *rejected* if invalid, the boot-time provision
  script *ignores* an invalid one. `apply_hostname()` (admin save) and
  `scoreboard-provision` (boot) both write `/etc/hostname`, `/etc/hosts` and
  the state file, then restart avahi, so the MAC name is never re-derived over
  the owner's choice. `apply_hostname()` re-validates the label itself (a
  newline in it would add lines to `/etc/hosts`) and sets the live name with
  `socket.sethostname`, not by running `hostname <name>` (code scanning alert
  32, `py/command-line-injection`); the only command it runs is a constant
  `systemctl restart avahi-daemon.service`. Tests must pass `set_hostname=`,
  or the real call renames the machine when run as root. `scoreboard-provision`
  keeps its own copy of the `hostname` call, behind its own validation.
- **`scoreboard.local` alias:** `[status] local_alias` (default on).
  `AliasPublisher` runs `avahi-publish-address scoreboard.local <ip>` (package
  `avahi-utils`); without `-R` it probes and exits if another board has the
  name, so only the first board gets it and a bookmark of that name can move
  after a power cut -- the stored name is the stable one. Not retried until the
  IP changes. Skipped if the board is itself called `scoreboard`. Only the real
  entry point (`__main__`) sets `app.alias_publisher`; tests and `--demo`
  never publish.
- **Port decision: admin page on 80** (`status.port` default, was 8080),
  with `status.alias_port` (8080, 0 = off) a second listener on the same
  server so old bookmarks keep working. The WiFi setup page needs 80 during
  AP mode, so **the admin page yields**: `_sync_setup_server()` calls
  `_set_admin_yield()`, which rebuilds the admin server on `alias_port` alone
  before the setup server binds (or turns it off if `alias_port = 0`) and
  rebuilds it on `port` after the setup server has stopped. Only done for a
  server the app built itself, and only when the two ports are equal. An
  admin listener that can't bind (port 80 without root, as in tests and dev)
  logs an error and leaves the app running; `setup-dev.sh` rewrites the dev
  config to 8080. The avahi `_http._tcp` file's port follows `[status] port`.
- **Showing it:** the `address` scene (panel) leads with `<name>.local` and
  keeps the IP as the fallback line (the name drops `.local`, then truncates,
  when it doesn't fit its half; without a name the old IP-only layout is
  unchanged). The admin page's Board status has an `address` line and the
  Status page card shows the name and a link.

Unverified on hardware (#4): avahi on the image, `avahi-publish-address`
clash behaviour with a second board, and the AP-mode port handover.
