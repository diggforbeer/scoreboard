# Screens

What the board can show, one section per screen: what's on it, when it
appears, and what controls it. The first half is the LED panel (128×32, two
chained 64×32 panels); the second is the admin web page. For the order the
panel moves through them on a game day, see the game-flow page on the wiki
and "What it shows" in the [README](README.md#what-it-shows).

**About the pictures.** Every panel image below is generated, not drawn by
hand: `scripts/render-screens.py` pushes each scene of `scoreboard
--demo` through the real renderer and saves it as round LED dots to
`docs/screens/`. The teams are made up (your favourite plays the home side)
and logos are plain circles in team colours, because the real crests are hockey
artwork and aren't committed. Animated screens are stills: a shootout shows
its settled look, a holiday its fly-by two seconds in, a scrolling table its
top. A test fails when an image goes stale, so after a layout change run:

```bash
python scripts/render-screens.py
```

Screen names in `code` are the `Scene.kind` values in `app.py`.
`_favourite_scene`, `_select_base_scene` and `select_scene()` there decide
which one shows; `ScoreboardApp.draw_scene()` hands it to a `Renderer.draw_*`
method.

- [How a screen gets chosen](#how-a-screen-gets-chosen)
- [Game screens](#game-screens): `game`, `goal`, `score_news`, `goal_detail`, `penalty`, `three_stars`, the streaker, `intermission`, shootout, `scores`
- [Before a game](#before-a-game): `preview`, `countdown`, `matchup`, `matchup_meetings`
- [Between games](#between-games): `standings`, `conference_leaders`, `division`, `wildcard`, `leaders`, `clock`, `christmas_tree`, `thanksgiving`, `dates`, `stocks`, `tiles`
- [Setup and status screens](#setup-and-status-screens): `address`, `ap_setup`, `wifi_join`, `connecting`, `no_data`, `no_games`
- [Alert pop-ins](#alert-pop-ins): the band over a game, the card over everything else
- [Holiday decorations](#holiday-decorations)
- [Variants](#variants-that-apply-to-most-screens)
- [The admin page](#the-admin-page)

## How a screen gets chosen

Highest priority first:

1. `wifi_join`: while a Wi-Fi join from the setup page is running, and for 15s after.
2. `ap_setup`: while the board has no network and is broadcasting its own setup network.
3. Night-mode blanking, if `dim_brightness = 0`: nothing is drawn at all.
4. Goal override: `goal`, then `goal_detail`; then `penalty`; then `three_stars` after a final, or `intermission` in the favourite's intermission.
5. Followed teams' live games (the favourite, plus the other ranked teams).
6. The favourite's own screen: live, then the held final, then a game today, then the next game from the schedule.
7. With nothing live or upcoming, the **idle rotation**: a list of screens, each for its own number of seconds, set by `[[rotation]]` entries in `scoreboard.toml` or the admin page's Idle rotation card. A screen with nothing to show right now is skipped, never shown blank.
8. With no favourite set, or nothing left in the rotation: every game today, one at a time (or as the `scores` grid if `scores_grid` is on).
9. Otherwise `clock` (`show_clock_when_idle`) or `no_games`.

Before the first successful fetch the board shows `connecting`; if the last
good fetch is over 15 minutes old it shows `no_data`.

## Game screens

### `game`: live, final and pregame

![Live game](docs/screens/game_live.png)

The default view. Away team on the left, home on the right, each with its
logo at the panel edge; a score under each logo's side of the centre column,
and a status band underneath. The score is white; the status colour tells
the state: green while live, amber in intermission, dim once final.

The band shows, in order of precedence: **power play** (`PP 1:23`, in amber)
or **empty net** (`EN`) from the hockey's situation data; otherwise **shots on
goal** (`SOG 16-23`), which is always available. The period and clock sit
below it (`2ND 08:17`, `INT2`, `OT`, `FINAL`, `FINAL/OT`, `FINAL/SO`).

| | |
|---|---|
| ![Power play](docs/screens/game_power_play.png) | ![Empty net](docs/screens/game_empty_net.png) |
| Power play: `PP` and the time left, in amber, on the side of the team with the advantage. | Empty net: the trailing side has pulled its goalie. |
| ![Intermission](docs/screens/game_intermission.png) | ![Overtime](docs/screens/game_overtime.png) |
| Intermission (`INT2`). | Overtime. |
| ![Pregame](docs/screens/game_pregame.png) | ![Final](docs/screens/game_final.png) |
| Puck about to drop: the start time in place of the period. | The held final: stays up `final_hold_minutes` after the game *ended*. |

- **Controls:** `show_logos`, `logo_variant`, `final_hold_minutes`.
- **Power-play data** is fetched only for followed teams' live games and the
  game on screen, never during intermission. Shots on goal come free with the
  score feed, so they're shown for every game.
- **No favourite marker** is drawn; #33 removed it deliberately.

### `goal`: the favourite scores

![Goal](docs/screens/goal.png)

An arena goal light, for `goal_flash_seconds` (6s by default). A white
flash, then one big caged lamp in the middle strobes while beams sweep the
whole panel; the lamp slides left and shrinks, GOAL drops in one letter at a
time in the team's colour, a lamp pulses at each edge (alternating), and the
team's city name fades in small along the bottom. A white shimmer then sweeps
across the letters until the screen ends. It takes the whole panel: no
logos and no score (that is `goal_detail`'s job), so it looks the same with
or without logos. It is a function of the seconds since the goal, so it runs
the fast animation loop while it is up; the live view waits until the letters
have landed (3s) before taking its snapshot, and the picture above is that
settled look. On a single 64px panel the edge lamps are dropped. If the name
doesn't fit it falls back to the abbreviation. The horn plays the moment the
goal is detected, whatever is on screen.

### `goal` for a followed team

![Goal, followed team](docs/screens/goal_followed.png)

A followed team's goal (a lower-ranked team, #260) is a quick update, so it keeps
the plain screen: "GOAL" and the scoring team's city name in its colours
between the two logos, the score below in white. The text layout (no logos)
is the same screen across the whole panel.

- **Only** the favourite's own goals count in its own game; a followed team
  scoring on the favourite gets no screen. Two followed teams playing each
  other both count. Any live followed game's goal interrupts another's turn.
- It never interrupts a countdown, preview, idle screen or an unfollowed
  game in the all-games rotation.
- A game already 3-1 at startup does not celebrate.

### `score_news`: a score in another sport

![Score elsewhere](docs/screens/score_news.png)

While one sport has the screen, a team on your list scoring in another gets
this card for 6 seconds, with the secondary "a team you follow scored" sound.
Your top teams get the same card: the horn and goal light only happen when
their own game has the screen.

- The opponent's scores show nothing.
- It follows the broadcast delay, the button mute and the ding switch.
- It waits for a goal screen or a touchdown celebration to finish, and is
  dropped if it has waited more than 30 seconds.

### `goal_detail`: who scored

![Goal detail](docs/screens/goal_detail.png)

Follows the goal flash for `goal_detail_seconds`: jersey number and name
(`#9 F. Forsberg`), a `PP`/`SH` badge when it wasn't even strength, the
season goal total and points, and up to two assists (or `UNASSISTED`). The
text sits between the logos; a long name can run into a cropped logo on a
single 64px panel, which is accepted rather than truncated (#122).

It shows once the hockey names the scorer, usually seconds after the goal. For
the favourite's goal it waits for the goal light to finish its
`goal_flash_seconds`, then gets its own full `goal_detail_seconds` (#338). A
followed team's quick goal flash is replaced as soon as the scorer is ready.

### `penalty`: who took it, and for what (#340)

![Penalty](docs/screens/penalty.png)
![Fight](docs/screens/penalty_fight.png)

When a penalty is called in the favourite's live game, on **either** team (an
opponent's penalty is good news), the board shows `PENALTY` and the team, the
player (`#29 MACKINNON`, in the team's colour), and the call with its length
(`SLASHING  2:00`). It takes the whole panel, no logos. A hazard-tape border
and an amber strobe open it, a whistle shakes in with rings rippling out,
then the text fades in; the picture above is the settled frame. Minors are
amber, majors red, misconducts dim red. It runs 6.5s (2.5s of entrance).

- A fight's four entries collapse into one `FIGHT` screen: `FIGHTING 5:00`,
  no single name. A bench minor reads `BENCH MINOR`; a double minor is one
  `4:00` screen.
- The first fetch for a game is a baseline, so a restart mid-game doesn't
  replay old penalties. Goal screens win over it, and it never shows over
  idle screens, a shootout or a final. It follows the broadcast delay.
- Read from `summary.penalties` in the same `landing` payload as the scorer
  (no extra request), on `live_poll_seconds`, only for the favourite's live game.
- Not verified on a live game (does `landing` lag the whistle?) or on hardware (#4).

### `three_stars`: the hockey's three stars

![Three stars](docs/screens/three_stars.png)

Once, when a game the favourite played goes final: `3 STARS` over one line
per star (rank, name in that player's team colour, one per-game stat: `2G`,
`1A` or `3P`), for `three_stars_seconds`, then the held final takes over.
The stars can come from either team. A game already final at startup doesn't
show it, and a goalie's line has no stat. A name that doesn't fit shortens to
the surname, then truncates.

### The streaker: a victory lap, and a mopey one

![The happy streaker](docs/screens/streaker_happy.png)
![The mopey streaker](docs/screens/streaker_mopey.png)

Right after a game the favourite played goes final, if the result makes a streak: a little
person in the favourite's jersey (its primary colour, with a stripe in its secondary) and
nothing below the hem runs across the bottom of the panel. A win that makes it **5 or more in
a row** sends the happy one, who sprints arms-up in about three and a half seconds. A
regulation loss that makes **3 or more in a row** sends the mopey one, who trudges across head
down, in about ten, with a tear. It is an overlay, not a screen: it runs over whatever is up
once the goal light, the scorer and the three stars have finished (never over those), and gives
up if it finds no such screen within five minutes of the final.

- **What counts:** the streak the NHL's standings showed going into the game, plus the result,
  counted the way the standings count it. A shootout win is a win; an overtime or shootout loss
  ends a winning streak *and* a loss streak and earns neither lap. About three laps of each a
  season for a typical team.
- **Only the favourite's game, watched live.** A game already final when the board starts, a
  preseason or playoff game, or one played before the standings had loaded gets no lap.
- **No setting.** Nothing to switch off: it is meant to be silly. The same 3-game floor as the
  streak tag on the countdown and preview screens (above).

### `intermission`: the game's stats

![Intermission stats, page 1](docs/screens/intermission_stats.png)
![Intermission stats, page 2](docs/screens/intermission_stats_page2.png)
![Intermission shot map, page 3](docs/screens/intermission_shot_map.png)

In the favourite's own intermission (never a followed team's, never a shootout) the board shows
how the game is going instead of a scoreboard with nothing moving. Away is on the left, home on
the right, the two logos at the edges as on the game scene, and between them a table in the tiny
face: the stat's name in the middle, each side's number beside its logo. Whoever leads a row shows
it in their team colour and the other side dims; a tie keeps both lit (for penalty minutes and
giveaways fewer is the leader). Five rows a page, the pages taking turns every 6 seconds for as
long as the intermission lasts, two dots at the bottom saying which page.

- **Page 1:** shots, faceoff %, power plays (goals/chances), hits, penalty minutes.
- **Page 2:** blocked shots, giveaways, takeaways, then the shots of the last two periods.
- **Data:** `right-rail`'s `teamGameStats` and `shotsByPeriod`, fetched when the intermission
  starts and again every 60 s, only for the game showing the screen, on the fetch worker. Until
  the first answer arrives (or if it never does) the plain game scene stays up.
- **Page 3, the shot map:** the whole rink drawn small across the middle, each team's shots on goal
  glowing at the net it is attacking (away at the left end, home at the right, whichever way they
  really shot that period), brighter where they pile up and towards white at the hottest spot. A
  goal is a white dot on top; the abbreviation and shot count sit at the panel's edges. It comes
  from `play-by-play` and shows once it arrives (the stats pages do not wait for it).
- **Narrow panels:** with no logos (64px, or a missing crest) the two abbreviations head the table
  and four rows fit a page. A panel narrower than 128px has no shot map page (the rink does not fit).

![Intermission stats, text layout](docs/screens/intermission_stats_text.png)

### Shootout

| | |
|---|---|
| ![Shootout live](docs/screens/shootout_live.png) | ![Must score](docs/screens/shootout_must_score.png) |
| Live: away row over home row, one column per shot. | `MUST SCORE`: that team's next shot is ringed and slowly breathes. |
| ![Sudden death](docs/screens/shootout_sudden_death.png) | ![Shootout final](docs/screens/shootout_final.png) |
| `SUDDEN DEATH`: past three rounds the latest attempts scroll in. | Once the game is over it reverts to the plain game scene, `FINAL/SO`. |

A live game in a shootout (`periodType == "SO"`) replaces `game` with this
grid. Green disc is a goal, red X anything else, a dim ring a shot still to
come; no shooter names. The newest attempt pops in for 1.5s (a goal grows
from a dot and flashes a white ring, a miss draws its X in two strokes, the
scoring team's tally blinks). The label is `SHOOTOUT` when the feed doesn't
look complete or in order. The same game once it ends is a plain `game`
scene labelled `FINAL/SO` (above, and here for a game the favourite didn't play, as the all-games
rotation shows it):

![Another team's shootout final](docs/screens/game_final_shootout.png)

The shootout screen is live-only. The headline score stays tied through a
shootout, so the favourite's win registers as a goal: the horn plays, but no
`goal` or `goal_detail` is drawn over the grid. Three stars still shows.
Polled every `shootout_poll_seconds` (default 5) for followed teams' games
and the game on screen. Not verified against a live sudden-death payload.

### `scores`: several games on one frame

![Scores grid](docs/screens/scores.png)

One 32px column per game (four at 128px, two at 64px): away and home
abbreviation in team colour with its score, the status in the state's colour
(live, intermission, final), and the period in tiny text under it. A short
last page is centred. No PP or SOG indicator. It reads only the score feed,
so it fetches nothing extra.

- **Controls:** opt-in two ways. Add `{screen = "scores", seconds = N}` to
  `[[rotation]]` (pages share the seconds evenly; skipped with no games
  today), or turn on `scoreboard.scores_grid` to replace the one-game-at-a-time
  fallback. A single game still gets the full `game` scene.

## Before a game

### `preview`: the next game, hours away

![Preview](docs/screens/preview.png)

Both logos, a day label (`TONIGHT`, `TOMORROW`, `FRI OCT 16`) above a rule, and
the start time below. Shown when the favourite's next game is further off than
`countdown_hours`. The next game comes from the season schedule, fetched once
an hour. Part of the idle rotation (entry `countdown_preview`).

### `countdown`: puck drop is close

![Countdown](docs/screens/countdown.png)

Start time, a rule, and the countdown (`IN 1H 29M`, then `IN 12:34` under an hour, ticking
down to `IN 00:59`). Same slot as `preview`:
`countdown_preview` switches between them on `countdown_hours`, so it's not a
choice.

### The favourite's streak on `preview` and `countdown`

![Preview with a win streak](docs/screens/preview_streak.png)
![Countdown with a losing streak](docs/screens/countdown_streak.png)

When the favourite has won (`W4`, green) or lost in regulation (`L3`, red) three or more games
in a row, the tag sits in a gap in the rule between the two lines. The NHL's own standings
supply it (`streakCode`/`streakCount`, the same hourly fetch the standings screens use), so it
is the favourite's streak as of the last game the NHL has counted. Nothing is shown below three
games (about 1 game in 7 on a win streak, 1 in 15 on a loss streak, across the last five
seasons), for an overtime-loss streak, for a followed team's game that isn't the favourite's, or
before the standings have loaded; the screen is then exactly as above. A tag that won't fit
the rule (a single 64px panel with a three-digit streak) is dropped.

### `matchup`: the season series

![Matchup](docs/screens/matchup.png)

The favourite's head-to-head wins this season against the upcoming
opponent, drawn away-home like the game scene. `0-0` is a real answer and
shows. Fetched per upcoming game on an hourly cache, never live-polled.

- **Controls:** opt-in: `{screen = "matchup", seconds = N}` in `[[rotation]]`.
  Skipped with no upcoming game, before the first fetch lands, or if the API
  had no usable tally.

### `matchup_meetings`: the games behind the tally

![Matchup meetings](docs/screens/matchup_meetings.png)

One row per finished meeting, from the favourite's side, oldest first:
`OCT 14 W 4-1`, with `OT`/`SO` after an overtime or shootout result. On a
single 64px panel the date, then the suffix, are dropped. It shares the
matchup entry's slot: the second half of its time goes to the meetings, and
the tally keeps the whole slot until a meeting has finished.

## Between games

These make up the idle rotation, and the table screens are the favourite's
unless noted.

### `standings`: the playoff picture

![Standings](docs/screens/standings.png)

The favourite's conference: the favourite plus up to two teams either side,
by conference rank, clamped at either end so a team in 1st or last still
gets a full window. One screen, no paging. The favourite is highlighted.
Suppressed until the favourite has played a game, because the API keeps
serving last season's final table all summer. Hourly refresh.

- **Controls:** in the default rotation if `show_standings` is on; with an
  explicit `[[rotation]]`, it is there only if listed.
- A rule marks the real playoff cut once some team in the table has played
  41 games; before that the order is noise and the line misleads.
- The window is a straight conference-rank cut, not the hockey's actual playoff
  line, which the rule above does draw correctly.

### `conference_leaders`: the whole conference

![Conference](docs/screens/conference_leaders.png)

Every team of one conference by rank, with `WEST` or `EAST` where the logo
would be, the favourite highlighted. The table scrolls: it rests two seconds
at the top, scrolls evenly, rests at the bottom. A longer dwell scrolls
slower, never faster than five pixels a second, so the entry's seconds are a
*minimum*: the slot stretches (about 17s for 16 teams) when that is too short
to read. Rows partly off the panel are clipped, as on hardware.

- **Controls:** opt-in: `top_west` and `top_east` in `[[rotation]]`. Not
  gated on games played.

### `division`: the favourite's division

![Division](docs/screens/division.png)

The same table for the favourite's own division, ranked within it, with its
name (`ATL`, `METRO`, `CENT`, `PAC`) in the label block. Scrolls like the
conference screen. Opt-in (`division`); hidden until the favourite has played.

### `wildcard`: the wild-card race

![Wild card](docs/screens/wildcard.png)

Teams outside the top three of a division, by wild-card position, with
`WILD` in the label block and a red rule after 2nd. Opt-in (`wildcard`);
hidden until the favourite has played.

### `leaders`: the favourite's top players

![Leaders](docs/screens/leaders.png)

The favourite's logo, a title (`NSH LEADERS`) and up to four rows: top goal scorer, top
point getter, and the two goalies with the most games played (record and
save %). Ties, including everyone at zero early in the season, are broken at
random once per hourly fetch so the pick holds rather than flickering.
Skipped only while the API returns no players at all (pre-season).

- **Controls:** opt-in: `leaders` in `[[rotation]]`.

### `clock`: the idle clock

![Clock](docs/screens/clock.png)

Time and date. Shown between the favourite's games if `show_clock_between_games`
is on (or as a `clock` rotation entry), or when there is nothing else to show
and `show_clock_when_idle` is on. Holidays decorate it (below).

### `christmas_tree`: December countdown

![Christmas tree](docs/screens/christmas_tree.png)

A twinkling tree in the favourite's colours beside a countdown to the 25th
(`MERRY CHRISTMAS` on the day), or just the tree when the countdown doesn't
fit on a single 64px panel. Dec 1-25.

- **Controls:** opt-in: `holiday` in `[[rotation]]`, and Christmas must be
  ticked under `[holiday]`. Skipped otherwise.

### `thanksgiving`: November countdown

![Thanksgiving](docs/screens/thanksgiving.png)

A turkey (the fly-by's, drawn twice the size, shifting its legs at 2 fps) beside a countdown
to US Thanksgiving, the 4th Thursday of November (`HAPPY THANKSGIVING` on the day), the top line in
the favourite's colour; a single 64px panel shows just the turkey. Nov 1 through
Thanksgiving Day.

- **Controls:** the same `holiday` rotation entry as the Christmas tree: it shows whichever of
  the two is in season. Thanksgiving must be ticked under `[holiday]`. Skipped otherwise.
  Canadian Thanksgiving has no screen.

### `dates`: important dates

![Important date: a birthday coming up](docs/screens/dates.png)

A countdown to a date the owner entered on the admin page ("Important dates" card): a pixel
icon on the left, the owner's label over a big `12 DAYS` (or `TOMORROW`) on the right, and, for a
date that counts years, a small `TURNS 8` (birthdays) or `8 YEARS` line under it. A single 64px
panel has no room beside the icon, so it shows the text alone. Several dates inside their window
share the slot's seconds evenly, nearest first.

On the day itself the big line becomes a greeting (`BIRTHDAY!`, `ANNIVERSARY!`, `CELEBRATE!`,
`TODAY!`) that cycles colours, with the icon bobbing and confetti twinkling at the edges. It runs
at the normal 2fps loop, not the fast one.

![Important date: the day itself](docs/screens/dates_today.png)

| Icon | Meant for | Day-of greeting | Years line |
| --- | --- | --- | --- |
| cake | birthdays | `BIRTHDAY!` | `TURNS 8` |
| balloon | parties | `CELEBRATE!` | `TURNS 8` |
| heart | anniversaries | `ANNIVERSARY!` | `8 YEARS` |
| gift | gifts, holidays | `TODAY!` | `8 YEARS` |
| star | anything else | `TODAY!` | `8 YEARS` |

![Balloon](docs/screens/dates_balloon.png)
![Heart](docs/screens/dates_heart.png)
![Gift](docs/screens/dates_gift.png)
![Star](docs/screens/dates_star.png)

Each date (up to 10) has a date, a label, an icon, "every year" or one time, whether to count
years, and how many days before to start showing it (1-365, default 30). The label is capitals,
digits and `. , ' ! & - ?`, up to 14 characters (anything lower case is capitalised). A date outside
its window is not shown, and a one-time date that has passed is dropped. A Feb 29 date falls on
Feb 28 in a year with no 29th.

- **Controls:** opt-in: `dates` in `[[rotation]]` (the admin page's idle rotation list), plus the
  dates themselves in `[[dates]]`. Skipped while nothing is inside its window. It belongs to no
  sport, like the clock, so it shows in either sport's turn.

### `stocks`: the stock ticker

![Stock ticker, as the screen paints](docs/screens/stocks_start.png)
![Stock ticker, scrolling](docs/screens/stocks_middle.png)
![Stock ticker, the last stock with the first coming round behind it](docs/screens/stocks_wrap.png)

Up to five stocks side by side in one strip: each is its symbol (yellow) and the day's change
(green up, red down, grey when flat) over a big white price, with a thin divider between stocks. A
symbol the feed has no quote for shows `NO DATA` in grey in its place.

**It paints fully first, then scrolls without stopping.** The screen starts with the first stocks already
filling the panel and rests there for two seconds, then scrolls **right to left** at the chosen speed for
the rest of its slot. The strip is a loop: as the last stock leaves on the left the first is already
coming round on the right, so it never ends and never goes blank. The slot is the rotation row's seconds
(it does not stretch or stop early). A strip that fits the panel (one stock, or two short ones) never
moves and holds still. It runs the fast loop whenever it is moving.

Quotes come from Yahoo Finance's public chart endpoint (no account or key; US prices can be 15
minutes behind), one request per symbol every few minutes, on their own thread. The change is
against the previous close. A symbol that fails keeps its last quote; the screen is skipped until
the first quotes have arrived. Yahoo's endpoint is unofficial, so if it ever changes only
`YahooClient` in `stocks.py` needs replacing.

- **Controls:** opt-in: `stocks` in `[[rotation]]`, plus `[stocks]` (the admin page's "Stock ticker"
  card, Idle screen config tab): `symbols` (up to 5; capitals, digits and `. - = ^`, in Yahoo's spelling: `AAPL`,
  `BRK-B`, `^GSPC` for an index, `BTC-USD`, `EURUSD=X`), `refresh_seconds` (60-3600, default 300)
  and `speed` (8-60 pixels per second, default 20). Like the clock and the dates it belongs to no
  sport, so it shows in either sport's turn; football's idle screens are 128px only, so a
  single-panel football board does not show it.

### `tiles`: readouts from Home Assistant

![Tile with a progress bar: a print at 62%](docs/screens/tiles_progress.png)
![Tile with a value: minutes left on the washer](docs/screens/tiles_value.png)

A small readout of something going on, kept up to date from outside: an icon on the left, the label
(in the tile's colour) over the value in white, and, when the sender gave a `progress`, a bar along
the bottom (outlined, filled left to right in the tile's colour). On a single 64px panel there is no
room beside the icon, so the text is centred alone.

An alert says something *happened*; a tile says what is *going on* (a print at 62%, the washer's
minutes left). Home Assistant (or anything that can publish an MQTT message) sends `tile/set` with a
tile's `id`, `label`, `value`, `progress` (0-100), `icon`, `color` and `ttl_seconds`, and keeps
re-sending it; a tile whose source goes quiet disappears after its ttl (default 120 s), and
`tile/clear` removes one (or all) at once. Up to eight tiles are kept, and the slot's seconds are
shared evenly between the live ones, in the order they first arrived. The screen is skipped, never
shown blank, while none is live. A message the board refuses is answered on `tile/error` with the
reason. See `docs/home-assistant.md`.

- **Controls:** opt-in: `tiles` in `[[rotation]]` (the admin page's Idle rotation card). It belongs to
  no sport, so it shows in either sport's turn; football's idle screens are 128px only.

## Setup and status screens

### `address`: where the admin page is

![Admin address](docs/screens/address.png)

`ADMIN PAGE`, the board's IP (and `PORT 8080` when it isn't 80) on the left half, a QR code
to the full URL on the right; a single 64px panel shows the QR alone. Shown
by itself for 60s the first time the board gets a network connection, after
the setup and join screens below, and any time as the opt-in `address`
rotation entry. Skipped with no network or the admin page off.

### `ap_setup`: first-boot Wi-Fi

![AP setup](docs/screens/ap_setup.png)

`WIFI SETUP` with the setup network's name and password on the left, a QR
code that joins it on the right. Shown whenever the board has no network and
is broadcasting its own setup network, where a phone can pick the real
Wi-Fi from a captive-portal page. It also shows when that page's display
check is in play, which is how someone with the wrong `hardware_mapping`
finds out. Takes priority over everything except `wifi_join`.

### `wifi_join`: the result of joining

| | | |
|---|---|---|
| ![Joining](docs/screens/wifi_join_attempting.png) | ![Connected](docs/screens/wifi_join_connected.png) | ![Failed](docs/screens/wifi_join_failed.png) |
| `JOINING...` and the network's name. | `CONNECTED!` | `COULD NOT CONNECT`, then setup mode returns so the phone can retry. |

The panel is where the result shows, because joining tears down the very
network the phone's request arrived over. Top priority of every screen, for
15s after the outcome.

### `connecting`, `no_data`, `no_games`

| | | |
|---|---|---|
| ![Connecting](docs/screens/connecting.png) | ![No data](docs/screens/no_data.png) | ![No games](docs/screens/no_games.png) |
| `Hockey CONNECTING`: before the first successful score fetch. | `NO DATA` / `CHECK NETWORK`: the last good poll is over 15 minutes old. | `NO GAMES`: nothing to show and the idle clock is off. |

## Alert pop-ins

An *alert* is a few words and an icon that something else (Home Assistant, a printer, a doorbell)
asks the board to show. It is not a screen of its own: it slides over whatever is up, holds a few
seconds and slides away, like the red-zone marker, so it is noticed without taking the game from you.
How it looks depends on what is on the panel when it arrives:

- **Over a live game: a band along the bottom.** The score, the logos and the field stay readable;
  only the status line is covered for a moment. Icon on the left, the words beside it (a title in the
  alert's colour when both fit).
- **Over anything else: the whole panel as a card.** The clock, the idle screens, a countdown or a
  held final have nothing to protect, so the alert takes the board, with the icon doubled beside the
  title and words.

| | |
|---|---|
| ![Band over a live game](docs/screens/alert_band_success.png) | ![A failure band with a title](docs/screens/alert_band_error.png) |
| The band over a live game: `success`, a check mark in green. | A title and text together: `error`, a cross in red. |
| ![Card over the clock](docs/screens/alert_card_clock.png) | ![Card over the idle board](docs/screens/alert_card_doorbell.png) |
| The card over the idle clock, with a title. | The card with no title: `doorbell`. |

The kind of alert (a **profile**) decides its icon, colour, how long it holds and what it sounds
like: `default`, `info`, `success`, `warning`, `error` and `doorbell` ship with the board, and
`[[alerts.profiles]]` rows in `scoreboard.toml` add your own or replace one (`name`, `icon` out of
`check warning error info printer bell door washer heart star`, `color` as `#rrggbb`, `seconds`
2-15, `sound`, `night_mode`). `[alerts] enabled = false` switches the whole feature off.

- A goal, a penalty, the three stars and the Wi-Fi setup screens are never covered; an alert that
  arrives during one waits for it to end, and one that waits longer than its time-to-live (two
  minutes by default) is dropped rather than shown late.
- Alerts show one at a time, in order (at most five wait); a new one with the same `id` replaces
  its earlier self, so a progress message can update in place.
- In the night-mode window an alert is held back unless its profile sets `night_mode = true`; a
  board that is dimmed to nothing shows none.
- The text is capitals, digits and a little punctuation, up to 22 characters (16 for a title);
  anything else is rejected with a reason rather than drawn wrong.

## Holiday decorations

An overlay on top of whichever screen is up, not a screen of its own: no
scene knows holidays exist. Off by default; tick the holidays you want
under `[holiday]` or on the admin page's Holiday Cheer tab. Each runs in a
date window in the board's timezone.

- A **fly-by** sprite crosses the panel now and then (`flyby_frequency`:
  `rare` about 1 an hour, `occasional` about 3, `frequent` about 6), even
  during a game, but never over `goal`, `goal_detail`, `penalty`, `three_stars`,
  `ap_setup` or `wifi_join`.
- **Static decorations** (pumpkins, presents and so on) go only on `clock` and
  `no_games`: the logos fill both edges of every game, countdown and preview.
- Overlaps go to the higher priority (Canadian Thanksgiving over Halloween
  for its long weekend), then to calendar order.

| Holiday | Window | On a game | On the clock |
|---|---|---|---|
| Halloween | October | ![Halloween game](docs/screens/game_halloween.png) a ghost | ![Halloween clock](docs/screens/clock_halloween.png) pumpkins |
| Thanksgiving | Nov 1 through the 4th Thursday (US); Canadian, Fri to 2nd Monday of October, is off by default | ![Thanksgiving game](docs/screens/game_thanksgiving.png) a turkey | ![Thanksgiving clock](docs/screens/clock_thanksgiving.png) leaves |
| Christmas | Dec 1-26 (on Christmas Eve from 5pm, Santa flies over in his sleigh about every 5 minutes instead of walking) | ![Christmas game](docs/screens/game_christmas.png) Santa, dropping presents | ![Christmas clock](docs/screens/clock_christmas.png) presents and snow |
| New Year's | Dec 31-Jan 1 | ![New Year's game](docs/screens/game_new_year.png) fireworks | ![New Year's clock](docs/screens/clock_new_year.png) champagne, confetti |
| Groundhog Day | Feb 2 | ![Groundhog game](docs/screens/game_groundhog.png) a groundhog, who may see his shadow | ![Groundhog clock](docs/screens/clock_groundhog.png) a sun (six more weeks) or a cloud |
| Valentine's | Feb 7-14 | ![Valentine's game](docs/screens/game_valentines.png) a beating heart | ![Valentine's clock](docs/screens/clock_valentines.png) hearts |
| St. Patrick's | Mar 14-17 | ![St. Patrick's game](docs/screens/game_st_patricks.png) a leprechaun collecting coins | ![St. Patrick's clock](docs/screens/clock_st_patricks.png) coins and shamrocks |
| Easter | the week up to Easter Sunday | ![Easter game](docs/screens/game_easter.png) a hopping bunny | ![Easter clock](docs/screens/clock_easter.png) eggs in team colours |
| Canada Day | Jul 1 (off by default) | | ![Canada Day clock](docs/screens/clock_canada_day.png) fireworks and flags |
| July 4th | Jul 4 | | ![July 4th clock](docs/screens/clock_july_4th.png) fireworks and flags |

Canada Day and July 4th are shown on the clock because July is the
off-season. The Christmas tree screen above is separate and opt-in.

## Variants that apply to most screens

**Logo layout and text layout.** With `show_logos` on and logo art
available, the game, goal (a followed team's), goal detail, three stars, preview, countdown,
matchup, standings and leaders screens put a 32px logo at each edge. Without
logos they fall back to team abbreviations, and use the whole width:

| | |
|---|---|
| ![Live, text layout](docs/screens/game_live_text.png) | ![Followed goal, text layout](docs/screens/goal_followed_text.png) |
| ![Goal detail, text layout](docs/screens/goal_detail_text.png) | ![Three stars, text layout](docs/screens/three_stars_text.png) |
| ![Final, text layout](docs/screens/game_final_text.png) | ![Standings, text layout](docs/screens/standings_text.png) |
| ![Leaders, text layout](docs/screens/leaders_text.png) | ![Matchup, text layout](docs/screens/matchup_text.png) |
| ![Matchup meetings, text layout](docs/screens/matchup_meetings_text.png) | |

**A single 64×32 panel** (`chain_length = 1`). The screens are computed from
the panel's width, not hardcoded to 128. The two logos would otherwise meet
with no room for the score, so each logo's centre-facing edge is cropped to
half its width (never the panel-flush edge) and a 32px middle column is
kept; screens that don't fit (the countdown line, the address text) drop to
what does.

**Night mode** isn't a screen. Inside its window it dims the panel to
`dim_brightness`, unless a tracked game is live or ended recently, and at
`dim_brightness = 0` skips drawing entirely rather than relying on
brightness 0 being dark.

**April 1st** relabels Predators screens as another team, labels only; it is
left out of this guide on purpose.

## The admin page

Served by `admin_server.py` on `status.port` (8080 by default), the React
page in `frontend/` talking over one WebSocket. It has no login: it's meant
for the local network, so don't port-forward it. Four tabs:

- **Home:** the board status (current scene, game, last poll, last error), a
  switch for demo mode (loops every screen above with made-up data), the
  **Live view**, and the config cards: Scoreboard, Panel, Idle rotation,
  Status page, Night mode, Wi-Fi, Software update and Reboot / Shut down.
- **Audio:** the sound settings and the primary and secondary sounds.
- **Holiday Cheer:** which holidays are on, and how often the fly-by runs.
- **Logs:** the board's journal, streamed while the tab is open.

![Admin home](docs/screenshots/admin-home.png)

The **Live view** card draws a snapshot of the panel as round LED dots, taken
whenever the screen changes, so you can see what the board is showing
without looking at it. Snapshots, not a stream, so the board isn't recording
every frame for a page left open. Most cards save themselves as you edit, with
an Undo; Panel and Status keep a Save button because a wrong value there can
leave the panel dark or the page itself off.

| | |
|---|---|
| ![Admin audio](docs/screenshots/admin-audio.png) | ![Admin logs](docs/screenshots/admin-logs.png) |
| The Audio tab. | The Logs tab. |

The setup page that shows on a phone while `ap_setup` is up is a separate
page, `setup_server.py`: a display check (is the panel lit?), a list of nearby
networks plus a field to type one in, and a password box. It works without
internet by design.
