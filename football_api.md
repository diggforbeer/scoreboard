# ESPN football API: findings for the scoreboard app

Checked 2026-11-12 against a live football game (WSH @ NYG, event 401873052) and a
completed one (CIN vs ATL, event 401873038). Related: issue #341 (Football
mode screen-flow design) and **`football_screen.md`**, the screen design and
todo list that this file backs. Read and update the two together.

The API is free, keyless and **undocumented**, so it can change without
notice. Parse defensively and tolerate missing fields.

## Endpoints

| Purpose | URL |
|---|---|
| Scoreboard | `site.api.espn.com/apis/site/v2/sports/football/nfl/scoreboard` (also `?dates=YYYYMMDD`, `?week=N&seasontype=2`) |
| Game detail and drives | `.../football/summary?event=<id>` |
| Teams, colours, logos | `.../football/teams` (32 teams) |
| Roster | `.../football/teams/{id}/roster` |
| Play-by-play with participants | `sports.core.api.espn.com/v2/sports/football/leagues/nfl/events/<id>/competitions/<id>/plays?limit=300` |
| Live situation | core URL above ending in `/situation` |

- The scoreboard sends `cache-control: max-age=7`; polling every 10-15 s
  during a game is enough.
- `/standings` on the site API returns 404.
- College football: `.../college-football/scoreboard` has the same shape
  (`curatedRank` is populated), so one parser covers both leagues. See
  "College football" at the end of this file for what differs.

## Scoreboard fields

- **Game state:** `status.type.state` is `pre` / `in` / `post`; also `period`,
  `displayClock`, `shortDetail` (e.g. `7:45 - 1st`).
- **Teams:** each competitor has `homeAway`, `score`, `linescores`, `records`
  (overall, home, road), `team.color`, `alternateColor`, `abbreviation`, `logo`.
- **Context:** `venue`, `weather` (temperature, conditions), `broadcasts`,
  `odds` (spread, over/under), `leaders` (passing, rushing, receiving, with
  headshots and jersey numbers).
- **Live `situation` block:** `down`, `distance`, `yardLine`,
  `shortDownDistanceText` (`4th & 8`), `possessionText` (`WSH 20`),
  `possession` (team id), `isRedZone`, `homeTimeouts`, `awayTimeouts`,
  `lastPlay` (includes win probability).

## Field coordinates

`yardLine` runs 0-100 from the **home** team's goal line, not the offense's.
Washington (away) at "WSH 20" is `yardLine: 80`; "NYG 25" is 25. The away team
drives toward 0, so the field view must flip direction by `homeAway`. Each
play's `start`/`end` also carry `yardsToEndzone`, relative to the offense
(confirmed on a NYG rush: `yardLine` 28 -> 37 while `yardsToEndzone` fell
72 -> 63; for an away-team drive `yardLine` falls as `yardsToEndzone` falls). The
first-down marker is `yardLine +/- distance`, sign set by drive direction.

## Play data

`summary` -> `drives.current.plays[]` and `drives.previous[].plays[]`. Each
play has: `type.text`, `text`, `statYardage`, `scoringPlay`, `isTurnover`,
`isPenalty`, `period`, `clock`, `wallclock`, scores after the play, `start` and
`end` (`yardLine`, `down`, `distance`, `yardsToEndzone`, `team.id`), and
`yardsAfterCatch` on completions.

Play types seen:

- Rush / pass: `Rush`, `Pass Reception`, `Pass Incompletion`, `Sack`
- Scoring: `Passing Touchdown`, `Rushing Touchdown`, `Field Goal Good`,
  `Field Goal Missed`
- Turnovers: `Pass Interception Return`
- Special teams: `Kickoff`, `Punt`
- Stoppages: `Penalty`, `Timeout`, `Official Timeout`, `Two-minute warning`,
  `End Period`, `End of Half`, `End of Game`

Also `Coin Toss` (the first play, `text` is just `GAME`, no yardage).

More types turned up in a 13-game survey (see "Play text" and "The play feed" below):
`End of Regulation`, `Interception Return Touchdown`, `Muffed Punt Recovery (Opponent)`,
`Fumble Recovery (Own)`, `Fumble Recovery (Opponent)` and `Sack Opp Fumble Recovery`.
Still unseen: safety, blocked kick, free kick, turnover on downs. Unknown types fall back
to the plain play-text screen.

**Abbreviations differ between fields.** Washington is `WSH` in `team.abbreviation`
and `possessionText` ("WSH 20"), but `WAS` in some play text ("kicks 64 yards
from WAS 35"). Match teams by `team.id`, never by parsing abbreviations out of
text.

**Scoring plays:** a completed game's `summary` has a top-level `scoringPlays[]`
(type, text, scores after the play, team). It was absent from the live game's
summary while the score was 0-0, so treat it as optional.

Drive objects add `result` (`TD`, `FG`, `PUNT`, `INT`, `MISSED FG`,
`END OF HALF`, `END OF GAME`), `yards`, `offensivePlays`, elapsed time.

## Jersey numbers (closes the gap listed in #341)

- Site `summary` has no `participants`.
- The core `plays` endpoint does: each play lists `participants` with `type`
  (`passer`, `receiver`, ...) and an athlete `$ref`. The athlete record has
  `jersey` (e.g. Michael Penix Jr. = `9`).
- Cheaper: cache each team's roster as athlete id -> jersey and position
  (roster entries have a jersey for 74 of 79 players; the rest are likely
  inactive or practice squad), and take athlete ids from core `participants`.
- Participant `type` values seen across the live game's 37 plays: `passer`,
  `receiver`, `rusher`, `tackler`, `assistedBy`, `kicker`, `punter`, `returner`,
  `holder`, `snapper`, `penalized`, `other`. A rush has a `rusher`.
- The jersey count (74 of 79) is from one team's roster (ATL), not all 32.
- Plays also carry `teamParticipants` (`offense` / `defense` team ids).

## Caveats

- **Lag:** the latest play appeared within about a minute of its `wallclock`
  (re-checked: last play `01:43:28Z`, seen at `01:44:26Z`). `modified` is only
  minute-resolution; use `wallclock`.
  TV delay is separate, so `broadcast_delay_seconds` still applies.
- **`$ref` hosts:** core `$ref` URLs sometimes use the host `espn.pvt`; rewrite
  to `espn.com` before fetching.
- **Offseason:** no live data outside game windows, so tests need recorded
  fixtures.

## Coin toss

Checked 2026-11-12 on two games (CIN vs ATL final, WSH @ NYG live).

- A `Coin Toss` play (type id `70`) is the first play in the **core** `plays`
  list: `sequenceNumber` 100, period 1, clock `15:00`, text `GAME`. The site
  `summary` omits it; its `drives` start at the opening `Kickoff`.
- It names **no winner, call or choice**. No `participants`, no text.
- It does carry the result: `team` and `end.team` are the team that **receives**,
  `start.team` the team that **kicks**. The opening `Kickoff` play has the same
  `start.team` / `end.team`, so the receiver can be read from site data alone.
- `teamParticipants` labels the receiver `defense` and the kicker `offense` (the
  kickoff's own offence/defence), which reads backwards; use `start`/`end`.
- A game days away returns 0 plays, so there is no toss data before kickoff.
  In a live game the play's `modified` time was within a minute of the kickoff's
  `wallclock`: the feed seems to publish it at kickoff, not at the real toss.
- Unverified: whether overtime gets a second `Coin Toss` play (the check errored).

## Play text: what each play type carries (checked 2026-11-12, 4 finished games)

Counts are from about 690 plays across the 4 games.

- **Kickoff** (44): `E.McPherson kicks 59 yards from CIN 35 to ATL 6. K.Herbert to
  ATL 30 for 24 yards (J.Kiser; T.Davis).` Kick distance, landing spot, returner,
  return yards, tacklers. Touchback appears in the text (8 in the sample). A penalty
  can ride on the same play, so `start`/`end` and the printed return can disagree.
- **Punt** (25): `J.Bailey punts 53 yards to CIN 12, Center-L.McCullough, fair catch by
  D.Meyers.` Endings seen: `fair catch`, `out of bounds`, a return
  (`O.Zaccheaus to ATL 24 for -3 yards`) and touchback.
- **Pass Incompletion** (80): `(Shotgun) M.Penix pass incomplete short left to K.Pitts.`
  Direction and depth are always there; a target is sometimes named; `[C.Thomas]`
  marks a defender who broke it up. `statYardage` is 0 and the ball does not move.
- **Sack** (17): `(Shotgun) J.Burrow sacked at CIN 31 for -6 yards (L.London).` A
  0-yard sack exists. Sack plus fumble is its own type, `Sack Opp Fumble Recovery`.
- **Penalty** (48): type `Penalty` is used **even when a play was run**. Text is the
  underlying play, then `PENALTY on ATL-M.Bergeron, Offensive Holding, 10 yards,
  enforced at ...`, with `- No Play` when it nullifies the down. `declined` appears
  in 6 plays.
- **Field Goal Good / Missed**: `N.Folk 38 yard field goal is No Good, Wide Left,
  Center-..., Holder-...`. Distance and miss direction (`Wide Left` / `Wide Right`)
  are in the text; `statYardage` is the kick distance.
- **Timeout** (34): `Timeout #1 by CIN at 01:10.` Team, number and clock.
  **Official Timeout** (58): `Official Timeout at 11:12.`
- **Stoppages:** `Two-Minute Warning`, `END QUARTER 1`, `END QUARTER 2` (type
  `End of Half`), `END GAME`.
- **Answered by the 13-game survey (below):** a QB kneel is a `Rush`, a spike and an
  intentional grounding are a `Pass Incompletion`, an onside kick is a `Kickoff`.
- Plays were about 35-60s apart by `wallclock` in the live game, and the feed returns
  several at once when polled less often than that.

## Scoreboard client findings (#350, checked 2026-11-13)

Parsed by `football/api.py` and `football/models.py`; fixtures are trimmed real
payloads in `tests/fixtures/football/`.

- **Cache and polling floor:** the scoreboard answers `cache-control: max-age=9`
  (earlier seen as 7). Asking faster returns the same bytes, so
  `api.MIN_POLL_SECONDS = 10` is the lowest interval any caller should use. The
  intervals the app actually polls at are the worker story's decision.
- **No games is `{"events": []}`** (a date with no slate returned exactly that, with no
  `week`), so the client returns `[]` for it and `None` only for a failure.
- **Scores are strings** (`"7"`), as are team ids (`"19"`) and `situation.possession`
  (the id of the team with the ball). Parsed leniently; a junk value becomes 0 or `None`.
- **`situation` exists only while a game is live**; pre and final games do not carry it.
  `lastPlay` inside it is a summary with `start`/`end` `yardLine`, `statYardage`,
  `scoreValue` and the scoring `team`, but not participants or jersey numbers.
- **`winner`** is absent while a game is live, `True`/`False` once final.
- **`neutralSite: true`** on the international game (NE vs DET, shown as `VS`, not `@`).
- **`status.type.state`** is `pre` / `in` / `post`; `name` was `STATUS_SCHEDULED`,
  `STATUS_IN_PROGRESS`, `STATUS_FINAL`. **Not yet seen:** halftime, delayed, postponed,
  overtime (`Final/OT`) and suspended names. The client keeps any unknown state or name
  as sent and ranks it after the known ones.
- **Team ids** map to the 32 football teams (`football/teams.py`); an id that is not one of
  them (a Pro Bowl side) keeps ESPN's own abbreviation and is flagged `is_football = False`.

## The play feed (#353, 13 finished games from 2026-11-08, 2,441 plays)

Parsed by `football/models.py` (`Play`, `PlayKind`) and `football/playtext.py`; one real play
per case is in `tests/fixtures/football/play_cases.json`.

**Type counts:** Rush 664, Pass Reception 489, Pass Incompletion 285, Official Timeout 188,
Penalty 153, Kickoff 139, Timeout 101, Punt 99, Sack 69, Field Goal Good 54, Passing
Touchdown 39, Two-minute warning 27, End Period 26, Rushing Touchdown 21, Pass Interception
Return 20, End of Half 13, End of Game 13, Fumble Recovery (Opponent) 13, Fumble Recovery
(Own) 13, Field Goal Missed 7, Sack Opp Fumble Recovery 5, then one each of End of
Regulation, Muffed Punt Recovery (Opponent) and Interception Return Touchdown. None was
unknown to the parser. `sequenceNumber` is a string of digits and orders plays; ids are not
guaranteed to.

**The type is not the whole story.** Things the animation needs that are *not* types:

- A **kneel** is a `Rush` ("J.Burrow kneels to ATL 9 for -1 yards", 19 of them).
- A **spike** is a `Pass Incompletion` ("S.Sanders spiked the ball to stop the clock", 5).
- An **intentional grounding** is a `Pass Incompletion` with the penalty in the text (3).
- An **onside kick** is a `Kickoff` ("kicks onside 19 yards from PHI 35 to NYG 46", 2).
- A **two-point attempt** rides on the touchdown's text: `TWO-POINT CONVERSION ATTEMPT ...
  ATTEMPT FAILS` or `ATTEMPT SUCCEEDS` (7). So does the **extra point** (`extra point is GOOD`).
  Every wording seen (checked 2026-12-30, the text of 361 games' touchdowns):
  NFL `extra point is GOOD` / `No Good, Wide Left` / `Blocked (S.Kamara)`; college
  `#48 A.Chadha kick attempt good (H: ...)` / `kick attempt failed ( blocked by #5 J.Pettus)`, or
  in the short form `(S. Harrington KICK)` / `(C. Hilbert KICK) (C. Hilbert PAT MISSED)`. One text
  can name the kick more than once (a penalty re-kick, a correction): the last one stands.
- A **penalty rides on almost any play type**, not only `Penalty`: the text is the play,
  then `PENALTY on ATL-M.Bergeron, Offensive Holding, 10 yards, enforced at CIN 7 - No Play`.
  153 are typed `Penalty` (154 plays say `No Play`), but penalties turn up inside Pass
  Reception, Rush, Kickoff, Punt and touchdowns. A penalty can be accepted, `declined` (26
  plays) or `offsetting`, and there can be two on one play.

**Penalty text shapes:** `PENALTY on ATL-M.Bergeron, Offensive Holding, 10 yards, enforced
at CIN 7 - No Play`; the same lowercase (`Penalty on NO-E.McCoy, ..., declined.`); a penalty
on a whole team with no player (`PENALTY on ATL, Delay of Game, 5 yards, enforced at ATL 32 -
No Play`); and a kickoff penalty with no yardage (`PENALTY on NYJ-A.Beck, Kickoff Out of
Bounds, placed at KC 40`). The team in the penalty text is the text's own abbreviation, which
is **not always ESPN's**: seen `HST` (HOU), `ARZ` (ARI), `CLV` (CLE).

**Names** are `M.Penix`, but also `Mi.Wilson` (a two-letter initial when two players share
one) and `D.St. Brown`. Midfield is written as a bare `50` (`sacked at 50`, `to 50`).

**Reviews and reversals: the play is rewritten in place** (20 plays mention a challenge or
review, 9 were reversed). The play's `type` and flags show the **final ruling**; the text is
the original call, then `The Replay Official reviewed the pass completion ruling, and the play
was REVERSED.` (or `Indianapolis challenged the runner was down by contact ruling, and the play
was REVERSED.`), then the corrected play. An upheld review reads `... and the play was Upheld.
The ruling on the field stands.` and a team's challenge adds `(Timeout #1.)`. A reversed
touchdown therefore looks like a plain incompletion (`scoringPlay` false, score unchanged)
whose text says it was reversed. This is how finished games look; **what the feed shows during
a review is not known**. See the reversal design in `football_screen.md`.

**Kickoff touchbacks** read `kicks 65 yards from CLV 35 to end zone, Touchback to the NO 35.`
(21 of 139 kickoffs), and punts `... to end zone, Center-T.Ott, Touchback.`; a punt ends in
`fair catch by`, `out of bounds`, `downed by`, a return (`O.Zaccheaus to ATL 24 for -3 yards`)
or a muff (`MUFFS catch, RECOVERED by`). A lateral reads `Lateral to R.Stevenson pushed ob at
NE 38 for 6 yards`.

## Feed lag, one real observation (#355, 2026-11-13)

Watching a live game with `scoreboard --watch-football 401873052` (polling every 10s), a new
play (a Q4 incompletion) was first shown **30.2s after its `wallclock`**: the feed, plus up to
10s of polling, ran about half a minute behind the play. One play in one game, so a hint, not
a measurement: the Pi 4 measurement todo is still what answers the deferred animation-pace
question. The queue logs `lag=` for every play it shows, so a full game's worth can be read
from the journal (`journalctl -u scoreboard | grep "play shown"`).

## Turnovers and possession (#356, the same 13 games)

- `end.team` is the team that has the ball **after** the play, `start.team` the one that had it
  before. On every turnover the feed flags (`isTurnover`: 20 interceptions, 12 fumbles lost, 5
  sack-fumbles, 1 pick-six) `end.team` differs from `start.team`, so `end.team` is the team that
  gained the ball.
- **A turnover on downs is not flagged.** `isTurnover` is false and the type is an ordinary
  `Rush`, `Pass Incompletion` or `Sack`. But on a scrimmage play possession changed **only on
  fourth down** (rush 4, incompletion 7, sack 3, no counter-examples, out of 31 fourth-down
  scrimmage plays), so "fourth down and `end.team` differs" identifies it.
- A missed field goal also changes `end.team` (the other team takes over), and so do punts and
  kickoffs: those are told apart by their type, not by possession.
- `Fumble Recovery (Own)` can still change `end.team` (a fumble on a punt return that the
  returning team recovers), and is **not** flagged: only `Fumble Recovery (Opponent)` is a turnover.

## Reversals: unverified while in progress (#357)

Finished games show a reversed play **rewritten in place** (see "The play feed"). What nobody
has seen is the feed **during** a review, or how long after the original call the rewrite
arrives. `football/reversals.py` is built on the finished shape and logs every match at INFO
(`reversal detected: play=... kind=... rules=... review=yes|no reason=...`), which is how the
live behaviour gets learned.

**To capture one from a live game** (a review happens in perhaps one game in three):

1. Find the event id on `https://site.api.espn.com/apis/site/v2/sports/football/nfl/scoreboard`.
2. Poll it and keep every answer: `while true; do curl -s "https://site.api.espn.com/apis/site/v2/sports/football/nfl/summary?event=<id>" > "cap-$(date +%s).json"; sleep 10; done`
3. When the broadcast shows a review, compare the captures on either side of it for the play's
   `id`, `type.text`, `scoringPlay`, `isTurnover`, the score and `text` (for example `jq` on
   `.drives.current.plays[-3:]`). The questions to answer: does the original play stay as it was
   until the ruling and then change, does it vanish for a poll, and how many seconds pass?
4. Keep the captures as fixtures under `tests/fixtures/football/` and add a test; if the rules
   in `reversals.py` do not match what is there, fix them from the evidence.

`scoreboard --watch-football <id>` also runs the play queue against the live feed and logs.

## Team logos (#349, 2026-11-13)

- `.../football/teams` lists each team's logos under `logos[]`, each with a `rel`: `["full","default"]`
  (500px), `["full","dark"]` (500px, for dark backgrounds), the same two under `scoreboard`, a
  `grayscale`, and a family of 4096px `primary_logo_*` / `secondary_logo_*` variants
  (`..._on_black_color`, `..._white`, ...). The fetch script uses `dark` (and `default` as the
  "light" variant) and reads the links from the endpoint rather than assuming a URL pattern.
- All 32 fetch in about 4 seconds (the two 500px variants are 17-36 KB each).
- **The 4096px "on black" and "white" variants do not rescue a dark crest.** Carolina's panther is
  black: its `on_black` art measured the same (mean luma 30) and `primary_logo_white` is a grey
  ghost, so the script brightens it instead.
- Legibility at 12px (mean luma of the lit pixels, 0-255): CAR 31 with no bright pixel, then CHI
  62, TB 65, ARI 69, IND 75 ... NYG 180. Below 60 is lifted (at most 3x).

## Jersey numbers, participants and the polling decision (#354, measured 2026-11-13)

Built in `football/people.py`, `FootballClient.core_plays()` and `FootballClient.roster()`.

**Measured** (a finished game, 174 plays; one team roster):

| Request | On the wire (gzip) | Decoded | Time |
|---|---|---|---|
| Core plays, whole game (`?limit=300`) | 37 KB | 757 KB | 0.30s |
| Core plays, one 25-play page (`?limit=25&page=N`) | 5-6 KB | | 0.14s |
| Core plays, count only (`?limit=1`) | 0.5 KB | | 0.14s |
| Site `summary` (for comparison) | 51 KB | 550 KB | 0.11s |
| Team roster (`/teams/{id}/roster`, ~80 players) | 27 KB | 366 KB | 0.08s |

All of the 13 finished games' core plays (2,454), both teams' rosters (26) and the site summaries
fetched in 3.8 seconds in total.

**Chosen polling approach: fetch the core feed only when the site summary shows a play it has not
seen, the whole list in one request.** A play arrives about once a minute, so that is one 37 KB
request a minute (well under 1 KB/s) and 0.3s on the worker thread. The tail-page trick
(`page=ceil(n/25)`) would cut it to 5 KB but needs the play count first and handles a play that
straddles a page boundary; it is not worth the complication at this size. `people.CoreSync`
implements the rule. Rosters are fetched on first use and then **hourly** per team
(`people.RosterCache`, kept by `FootballMode`, so a sport switch starts empty); a failed fetch keeps the
old roster and is not retried for 60s.

**What the core feed adds over the site feed**
- **Participants on every play** (`participants[]`: `type`, `order`, and an `athlete.$ref`). The
  site summary rarely has them. The athlete id is read **out of the `$ref`**
  (`.../athletes/4430807?lang=en` -> 4430807), so no athlete is ever fetched.
- **The `Coin Toss` play**, in all 13 of 13 games, with the receiver as `end.team`. The site feed
  omits it. Teams in the core feed are `$ref`s (`.../teams/19`), not `{"id": ...}`.
- **Core play ids equal the site feed's ids** (173 of 173 matched), so the two join on `id`.
- A `$ref` host of `espn.pvt` was **not seen** in any of these responses; ids parse regardless, and
  `models.normalise_ref` rewrites it to `espn.com` if a link ever has to be followed.

**Roles seen** (6,327 participants): receiver 1,105, tackler 995, passer 994, assistedBy 834,
rusher 713, other 327, kicker 255, returner 205, penalized 191, passDefender 133, scorer 116,
punter 104, sackedBy 89, patScorer 63, holder 50, snapper 49, recoverer 35, fumbler 34.
A touchdown lists the same player as `rusher` or `receiver` **and** `scorer`; a field goal lists the
kicker as `kicker` **and** `scorer`; a sack lists the defender as `sackedBy` **and** `tackler`.

**Validated against the real data** (13 games, joined and resolved through the new code):
- 6,209 participants resolved to a roster player; **118 (1.9%) were not on the roster** (a kicker
  released since, a player traded or signed). They fall back to the name in the play text.
- **3,099 comparisons of the roster's surname against the name in the play text: 0 mismatches**, so
  the athlete ids map to the right people.
- **149 of 2,563 rostered players (5.8%) have no jersey number**; they are shown by last name.
- Roster shape: `athletes[]` is a list of groups (`offense`, `defense`, `specialTeam`,
  `injuredReserveOrOut`, `suspended`, `practiceSquad`), each with `items[]`; an athlete has `id`,
  `fullName`, `shortName` (`M. Bergeron`), `lastName`, `jersey` (a string) and `position.abbreviation`.


## Between games: the week, byes, schedule, standings and the off-season (checked 2026-11-13)

Findings for `screens_not_during_games.md`. Everything is on the same site API as the
scoreboard unless noted; trimmed copies of the responses are in `tests/fixtures/football/`
(`scoreboard_week8_byes_trimmed.json`, `scoreboard_offseason_empty.json`,
`schedule_NYG_trimmed.json`, `standings_trimmed.json`). An error from this API can arrive
gzipped whatever was asked for, so read the body through a client that decompresses.

**The scoreboard says what week it is, and who is on a bye.**
- `season: {type, year}` and `week: {number, teamsOnBye: [...]}` at the top. `teamsOnBye`
  holds **full team objects** (`abbreviation`, `displayName`, ...): week 8 listed `NO NYG SF
  HOU`, week 10 `CHI DEN PHI TB`. A team on the list has no game that week; that is the whole
  of the bye signal, so `fb_bye` needs no schedule.
- `leagues[0].calendar` is the **whole season's calendar**: `Preseason` (4 weeks, Aug 6 -
  Sep 6) and `Regular Season` (18 weeks, Sep 6 - Jan 13), each week with `startDate`,
  `endDate` and a label (`Week 12`, `Nov 25-Dec 1`). The board can say "week 12" and when the
  season starts without another request.
- Each event carries `week.number`, `season.type`, both teams' `records` (`overall`
  `5-3-1`, `Home`, `Road`) and `competitions[0].broadcasts[].names` (`Prime Video`).

**Parameters.**
- `dates=YYYYMMDD` is one day. A **range** (`dates=20261108-20261117`) is a **400**. `dates=YYYY`
  returns that calendar year's games: `dates=2027` gave the 44 games of January (the
  postseason's first rounds).
- `week=N&seasontype=2` returns the **whole week**: week 12 was 16 games from Nov 26 to Dec 1.
  `seasontype=1` is the preseason (week 1 was one game), `seasontype=3` the postseason: week 1
  returned 6 games dated 2027-01-16 with **`TBD @ TBD`** names until the bracket is set; week 5
  was empty (the Super Bowl's slot, not yet filled).
- **A day with no games** (`dates=20260301`, `20270301`) answers **200 with `events: []`** and
  *no* `season` or `week` keys at all (about 1-5 KB). That is the off-season, and what the
  board's `fb_no_games` is today. So "the off-season" and "a quiet Tuesday" look the same from
  the scoreboard alone; the `calendar` on a normal response, or the team schedule, is what
  tells them apart.

**The team schedule** (`/teams/{id}/schedule`, 306 KB for a full season: fetch rarely).
- `byeWeek: 8`, `season`, and `events` (17 games for NYG in 2026): per event `date`, `week`
  (`{number, text}`), `seasonType`, `name`, and `competitions[0]` with both teams, `homeAway`
  and, once played, `score: {value, displayValue}`. Status is `competitions[0].status.type`
  (`STATUS_FINAL`, `STATUS_SCHEDULED`). Only the **regular season** is in it: the bye shows as
  a missing week number.
- `?season=2025` returns that season (17 games, `requestedSeason: 2025`); **`?season=2027`
  returns no events**: the next season's schedule is not published (ESPN's own schedule comes
  out in May), so the board cannot name next season's opener before then. `?seasontype=` is
  ignored.
- `/teams/{id}` (23 KB) has `nextEvent`, `record.items[0].summary` (`5-3-1`) and
  `standingSummary` (`1st in NFC East`). **`nextEvent` can lag**: the day after a finished game
  it still named that game. Prefer the schedule or the scoreboard.

**Standings** are on a different base: **`https://site.api.espn.com/apis/v2/sports/football/
football/standings`** (`/apis/v2/`, not `/apis/site/v2/`; ~158 KB, so fetch hourly at most).
- By default `children` is the **two conferences**, each with `standings.entries`.
  **`?level=3`** gives each conference's **four divisions** as `children`, each with its own
  `standings.entries` (`AFC East`: BUF, NE, NYJ, MIA), which is what a division page needs.
- An entry has `team` (with `abbreviation`) and a `stats` list of `{name, displayValue}`:
  `overall` (`7-1`), `wins`, `losses`, `ties`, `winPercent` (`.875`), **`playoffSeed`** (1 for
  the top seed; present for the seeded teams), `streak` (`W4`), `pointsFor`, `pointsAgainst`,
  `pointDifferential`, `divisionRecord`, `Home`, `Road`, `vs. Conf.`. Entries come in
  standings order.

**What this means for the board.** One cheap, small request tells it the week and the byes
(the scoreboard it already polls); the schedule (300 KB) and the standings (160 KB) are
fetched once an hour or less and cached; next season's opener is unknowable until the schedule
is published. Not checked: a recap's leaders (the scoreboard has `leaders` per event but it was
not examined), the postseason's real bracket (it was all `TBD` today), and what the scoreboard
returns during the playoffs' gaps.

### Leaders and the playoffs (#420, checked 2026-11-13)

Trimmed copies: `scoreboard_leaders_trimmed.json`, `scoreboard_postseason_w2.json`,
`season_calendar.json` in `tests/fixtures/football/`.

**Leaders (for the `fb_final` recap).** Each scoreboard event's `competitions[0].leaders` is a list of
three categories, `passingYards`, `rushingYards` and `receivingYards` (`displayName` `Passing
Leader` ...), each with **one** entry in `leaders`:
`{displayValue, value, athlete: {fullName, shortName, jersey, position: {abbreviation}, team: {id}}, team: {id}}`.
- It is **the game's leader across both teams**, not one per team (`competitors[].leaders` is empty):
  the `team.id` says whose. So a recap can name the game's top passer and top rusher, each in its own
  team's colour, but cannot give "my team's rusher" when the other team's rusher led the game.
- `displayValue` is a ready string: `23/36, 293 YDS, 1 TD, 1 INT` (passing), `18 CAR, 78 YDS, 2 TD`
  (rushing), `9 REC, 127 YDS, 1 TD` (receiving). `shortName` is `J.J. McCarthy` (a full first-initial
  form, not `McCarthy`); `jersey` is a string.
- **Only a finished game's leaders are the game's.** A scheduled game carries the same three categories
  but as **season totals** (`2282 YDS, 18 TD, 11 INT`), so a screen must read them only when
  `status.type.name == "STATUS_FINAL"`. A game in progress was not captured (no live game was on).

**The season calendar has the playoffs and the off-season.** `leagues[0].calendar` lists four
season types: `Preseason` (value 1, 4 entries, Aug 6 - Sep 6), `Regular Season` (2, 18 weeks),
**`Postseason` (3, 4 rounds)** and **`Off Season` (4, no entries, Feb 16 - Aug 1)**. The postseason
rounds, with the labels a screen can use (`alternateLabel`):

| value | label | alternateLabel | window (2026-27) |
|---|---|---|---|
| 1 | Wild Card | Wild Card | Jan 13-19 |
| 2 | Divisional Round | Div Rd | Jan 20-26 |
| 3 | Conference Championship | Conf Champ | Jan 27-Feb 2 |
| 4 | Super Bowl | Super Bowl | Feb 3-15 |

(This corrects the earlier note that the off-season is only an empty response: the calendar names it.)

**The postseason scoreboard.** `scoreboard?seasontype=3&week=N` answers for rounds 1-4 with
`season: {type: 3}`, `week: {number: N}` and games named **`TBD @ TBD`** until the teams are known
(round 1: 6 games on 2027-01-16; round 2: 4 on 01-23; round 3: 2 on 01-31; the Super Bowl one game on
02-14, written **`TBD VS TBD`**: a neutral site reads `VS`, not `@`). Round 5 is an empty 200.
**Days between games are empty and carry no `season` or `week`** (Jan 19, Jan 25, Feb 7 all returned
`events: []`), even inside a round's window: the games are on one or two days. `seasontype=4` is not an
off-season view: it returned the current regular-season week.

**What this means.** A recap reads the three leaders of a final and colours each by `team.id`; round
names come from the calendar; a `TBD` game is skipped until its teams are real; an empty day in
January is a gap in a round, not the end of the season (the calendar says where in the year it is).

## Team stats (`summary` -> `boxscore.teams[].statistics`)

Checked live 2026-11-15 (JAX at TEN, second quarter). The site `summary` payload that already carries the
plays has `boxscore.teams[]`, one entry per side with `homeAway` and `statistics[]` of
`{name, label, displayValue}` (strings). Keys the team stats screen reads: `totalYards`,
`netPassingYards`, `rushingYards`, `yardsPerPlay`, `firstDowns`, `thirdDownEff` (`"4-5"`),
`turnovers`, `totalPenaltiesYards` (`"1-0"`, count then yards), `sacksYardsLost` (sacks the team
took, then yards),
`possessionTime` (padded: `" 6:51"`). `interceptions` is listed twice. Totals match the TV
figures for the game in progress; how far they lag a play is not measured.

**Timeouts in the plays feed** (4 games, 2026-11-15): from an `Official Timeout` play's `wallclock` to the
next play is 2m15s-3m (the next play is a rush, pass or kickoff); from a team `Timeout` about 55s-1m15s.
About a third of official timeouts are listed **twice** with the same `wallclock` and clock, as two plays.

## College football (spike, 2026-11-20, week 12)

Checked against `site.api.espn.com/apis/site/v2/sports/football/college-football`
and a finished game (MIZ @ UGA, event 401856883). **No game was live during the
spike**, so live fields (`situation`, halftime, in-OT status text) are *not*
verified; check them on the first live Saturday before building on them.

| Purpose | URL |
|---|---|
| Scoreboard | `.../scoreboard?groups=80&limit=300` (`dates=YYYYMMDD`, `week=N&seasontype=2`; `seasontype=3` is bowls/CFP) |
| Game detail, scoring plays | `.../summary?event=<id>` |
| Polls | `.../rankings` (all polls in one response) |
| Conference tables | `site.api.espn.com/apis/v2/sports/football/college-football/standings?group=80` (the `v2` path, as for NFL; `/apis/site/v2/.../standings` is 404) |
| Teams, colours, logos | `.../teams?limit=1000` (763 teams, all divisions) |

- **Scoreboard needs `groups=80`.** Without it the default returns a curated 24
  events; with `groups=80&limit=300` it returned all 70 FBS games of the week
  (every game `2` competitors). `groups=80` does *not* filter `/teams`
  (still returns everything).
- **Cache:** scoreboard `cache-control: max-age=4`, so a 10-15 s poll is fine.
- **Rank is on the scoreboard**: `competitors[].curatedRank.current`, **99 means
  unranked** (not null). Which poll it follows is not stated and was not checked (UGA is #1 in both the AP and CFP lists, so it cannot tell them apart); find out before the upset alert depends on it.
  The summary header has `competitors[].rank`.
- **Rankings** (`/rankings`): `rankings[]` holds `cfp` (Playoff Committee, only once
  published; present in week 12), `ap`, `usa` (AFCA Coaches), plus FCS/D2/D3 polls
  to ignore. Each has 25 `ranks[]` with `current`, `previous`, `trend`,
  `recordSummary`, `conference`, `points`, `firstPlaceVotes`, `team`.
  `previous` and `trend` give the movement arrows for free. `date` and
  `lastUpdated` say how fresh a poll is.
- **Conference** is on each game: `competitions[0].groups` (`name`, `shortName`,
  `isConference`), with `conferenceCompetition` true for a conference game.
  Records carry `vs. Conf.`.
- **Standings** (`apis/v2`, `group=80`): `children[]` is one per conference, each
  with `standings.entries[]`; stats are a flat list with **repeated names** (the
  same `wins` and `gamesBehind` appear once per split: overall, Home, Away, vs. Conf.),
  so read by position/`type`, never by name alone. **Sun Belt is nested**
  (`children` of divisions, no `standings` on the conference), so a naive loop
  misses it. `playoffSeed` is present. The Pac-12 exists again with 8 teams.
  Counting only the conferences with their own `standings` gives 124; the Sun Belt's 14 make 138.
- **Team identity: key by ESPN id.** Within FBS every abbreviation is unique (checked, 138
  teams), but `/teams` lists every division and there `OSU` is both Ohio State (194) and Ohio
  State Newark (3161), and `RSVT` is shared by two non-FBS teams. A lookup that starts from the
  full list, or a future realignment, can collide, so the table is keyed by id (#540).
- **The FBS set is 138 teams** (Big Ten 18, ACC 17, Big 12 16, SEC 16, American 14, Sun Belt 14,
  MAC 13, CUSA 10, Mountain West 10, Pac-12 8, FBS Independents 2: Notre Dame and UConn). Build
  it from the standings tree, taking each team's conference from the **top-level** child, since
  the Sun Belt's nodes are `Sun Belt - East`/`- West`. Standings entries have names and
  abbreviations but **no colours**: those come from `/teams` (`color`, `alternateColor`, hex
  without `#`; every FBS team had both).
- **Scoring plays** come from `summary.scoringPlays` (11 in the sample): `type.text`
  is `Rushing Touchdown`, `Passing Touchdown`, `Field Goal Good` (more kinds, such as
  return TDs, safeties and missed kicks, are not yet seen); also `text`
  (scorer and kick), `awayScore`/`homeScore`, `period.number`, `clock`, `team`,
  `scoringType`. That is the college equivalent of hockey's goal list, and gives
  TD/FG detection without the core plays endpoint.
- **Box score** in `summary.boxscore.teams[].statistics` has the stat names the
  halftime summary needs (`firstDowns`, `totalYards`, `netPassingYards`,
  `rushingYards`, `turnovers`, ...). `winprobability` has 159 points.
- **Game state:** same as NFL (`pre`/`in`/`post`, `status.type.name`
  `STATUS_FINAL`). Overtime finals read `Final/OT`. Competitors carry `winner`
  once final and `linescores` per quarter.
- **Postseason:** `seasontype=3` lists 48 bowl games already, many `TBD VS TBD`
  with the bowl name in `notes[].headline`. Handle placeholder teams.
- **Odds** ride along on the scoreboard (DraftKings spread, over/under, with betting
  links). The board has no use for them; ignore the whole block.
- **Size:** the full scoreboard was 454 KB and `/teams` 1.8 MB, so fetch teams
  once and cache it; poll only the scoreboard.

Not yet verified (needs a live Saturday): `situation` and possession fields, the
halftime state (`STATUS_HALFTIME`?), end-of-quarter text, overtime periods
beyond 4, whether `summary.scoringPlays` updates promptly during a game, and
whether `curatedRank` changes mid-week when a new poll lands.

### Seen while building the live capture (2026-11-20)

- **Payload sizes (decoded):** the FBS scoreboard with `groups=80&limit=300` is **1.29 MB** (454 KB
  without `groups`); one game's `summary` is ~490 KB; `/rankings` ~680 KB. The board polls the
  scoreboard every 10-15 s while a followed game is live, so this is the number to watch on a Pi 4
  (parse time, memory, the fetch worker's slow-request log). Fetch time from a datacentre was
  0.1-0.5 s. Not yet measured on the board itself (#558).
- **Scoring play types seen so far** (`summary.scoringPlays[].type.text`): `Rushing Touchdown`,
  `Passing Touchdown`, `Field Goal Good`, `Interception Return Touchdown`. Return TDs on a fumble
  or kick, safeties and two-point plays are still unseen; `scripts/capture-college-live.py`
  records every type it meets.


### First live game: Clemson at Duke (2026-11-20, captured from 9:08 to 9:21 PM ET)

Event 401858303, final 20-10 Clemson. The capture process died at halftime (it does not survive
between agent turns), so only the end of the first half was recorded live; the final is from the
`summary` fetched afterwards. Trimmed real events are in `tests/fixtures/football/live/`.

* **The half ends in three steps, not one.** `0:05 - 2nd Quarter` (`STATUS_IN_PROGRESS`), then
  `End of 2nd Quarter` (still `STATUS_IN_PROGRESS`, clock `0:00`) for about 20 seconds, then
  `STATUS_HALFTIME` / `Halftime`. `FbGame.is_halftime` now treats the middle step as halftime too
  (period 2 and a detail starting `End of 2nd`).
* **`situation` is sparse, and shifts shape.** Seen: `possession` null at halftime and between
  plays, the id string (`"150"`) otherwise; `downDistanceText` and `shortDownDistanceText` null
  while `down`/`distance` are set (`2` and `10`), then filled (`1st & 10 at DUKE 22`,
  `possessionText` `DUKE 22`) a poll later. `lastPlay` was `"End of Half."`. `isRedZone` stayed
  false for the whole captured half: still not seen true. The model already reads every one of
  these as optional.
* **`scoringPlays` appeared within seconds.** The 36-yard field goal (Q2 0:17) was in
  `summary.scoringPlays` at the first poll after it (clock 0:13 on the scoreboard). Types seen:
  `Field Goal Good`, `Rushing Touchdown`; nothing new. Each entry has period, clock, team,
  `awayScore`/`homeScore` and text.
* **Running scores in `scoringPlays` can be wrong.** In Oregon at Michigan State the same day, a
  Q3 0:00 entry read 18-0 straight after a 25-7 one. Never use those running scores; the board
  already takes who scored from the score change on the scoreboard.
* **Win probability is in the summary.** `winprobability` (188 points for this game, `playId` and
  `homeWinPercentage`): Duke began at 0.80 and fell to 0.0. `pickcenter` and `odds` carry the
  pre-game line. Not used by anything yet: an upset by odds (not by rank) is a possible alert,
  an owner's call.
* **Drives:** 26, with results `PUNT FG TD INT DOWNS MISSED FG END OF HALF END OF QUARTER`.
* **Ranks:** both teams `curatedRank` 99 on the scoreboard and no rank in the summary header;
  the same feed ranked Oregon 13 that night, so 99 does mean unranked.
* **Capture lesson:** `summary` is only fetched every 30 s, so most observation rows have no
  summary fields (by design, not a failure).

## College: the national championship game in past seasons (#641, checked 2026-12-03)

The scoreboard with `dates=YYYYMMDD` for the title game's day, `groups=80`, returned for 2024-01-08,
2025-01-20 and 2026-01-19: one event, `season.type` 3 (`post-season`), `status.type.name`
`STATUS_FINAL` / detail `Final`, a `winner` flag on each competitor (`true`/`false`, as for any
final) and the headline in `competitions[0].notes[].headline`: `CFP National Championship Pres. by
AT&T` (2024) and `College Football Playoff National Championship Presented by AT&T` (2025, 2026).
Both contain `national championship`, which is what `football/bowls.py` keys on (rounds: `semifinal`,
`quarterfinal`, `first round`). No champion or trophy field was found; the winner is the `winner`
flag (else the higher score).
