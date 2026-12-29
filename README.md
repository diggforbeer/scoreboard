# scoreboard

A scoreboard for a HUB75 LED matrix, delivered as a ready-to-flash
Raspberry Pi image.

Flash the image with the official [Raspberry Pi Imager](https://www.raspberrypi.com/software/)
("Use custom") and power it on — if it has no ethernet and no WiFi details
yet, it walks you through joining a network from your phone (see
[First-time WiFi setup](#first-time-wifi-setup) below). Set a favourite
team by editing a text file on the boot partition, and the board comes up
showing live scores.

On first boot the board grows its root filesystem to fill the rest of the SD
card and reboots itself once to finish — this is expected, not a fault; give
it a couple of minutes on the very first power-up.

## First-time WiFi setup

If the board has no ethernet connection and no `[wifi]` details in
`scoreboard.toml` yet, it broadcasts its own WiFi network
(`Scoreboard-Setup` by default) and shows the network name, password,
and a join QR code right on the panel — scan it, or join that network
manually from your phone's WiFi settings.

- Your phone should pop up a "Sign in to network" page on its own — pick
  your real WiFi network from the list (or type its name if it's not
  there) and its password, and submit.
- If that page doesn't appear automatically — common; captive-portal
  detection isn't fully reliable across every phone and OS — open a
  browser and go to `http://10.42.0.1` directly.

The panel shows "Connected!" once the board joins your network, or
restarts its own setup network so you can try again if something (usually
the password) didn't work.

**No phone handy, or would rather not use it?** You can skip all of this
by editing `[wifi]` in `scoreboard.toml` directly on the boot partition
before ever powering the board on — the same way every other setting here
works, and still fully supported, not replaced by the flow above.

## Hardware

| Part | Target |
|------|--------|
| Computer | Raspberry Pi 4 (Pi 3B+ also supported) |
| Display | 2 × 64×32 **P2.5** HUB75 panels, daisy-chained → **128×32** (320 × 80 mm) |
| Adapter | Seengreat-style RGB Matrix Adapter Board (also sold as XICOOLEE, WatangTech) |
| Power | One 5 V supply into the adapter's DC barrel jack; it feeds the panels and back-powers the Pi |
| Audio (optional) | USB speaker or USB audio adapter, for the goal horn — see [Audio](#audio) |
| Light sensor (optional) | BH1750 breakout on I2C (SDA/SCL/VCC/GND), for `auto_brightness` (#44) |
| Button (optional) | Momentary push-button between GPIO 26 and GND, for `[button]` (#50) |
| Case (optional) | 3D-printed enclosure, see [Enclosure](#enclosure) |

The adapter board's pinout is the driver's `regular` mapping, with output-enable
on GPIO 18. That is the hardware-PWM pin, so you get flicker-free refresh with
no modification — the Adafruit Bonnet needs a solder bridge for the same result.
An Adafruit board still works: set `hardware_mapping = "adafruit-hat"`.

**Power notes.** The board accepts USB-C (5 V / 4 A) or a 5.5 × 2.1 mm barrel
jack (5 V / 8 A) and passes 5 V to the Pi through the GPIO header. Two 64×32
panels can each draw ~2 A at full white, plus ~1 A for the Pi, so use the barrel
jack with a supply rated 6 A or better. At the default `brightness = 60` and
mostly-dark scoreboard content the real draw is far lower, but headroom is what
keeps the supply from browning out on a bright frame. **Do not also connect a
USB-C supply to the Pi** — two supplies feeding the same 5 V rail is a good way
to damage one of them.

Panel geometry is configuration-driven, so a single 64×32 or a 128×64 stack
works too — see `[panel]` in the config file.

## Enclosure

A 3D-printed case for the Pi and the two panels, designed in OpenSCAD
([`enclosure/`](enclosure/)). It prints in two halves that bolt together
(too wide for most beds), the panels hold on with their own magnetic screws,
and it has a side power-jack hole, a light sensor and speaker grilles in the top
wall (as mounted), a port faceplate for the Pi, and vent slits.

[![The enclosure, front view with the open face, Pi side and ceiling grilles](enclosure/scoreboard-case-v3.png)](enclosure/scoreboard-case-v3.png)

- Ready-to-slice STLs sit beside the models: `enclosure/scoreboard-case-v3-left.stl` and
  `-right.stl` (Pi 4), or the `-pi3b` pair for a Pi 3B+. Left and right are as
  mounted (the case hangs upside down from how it is modelled), so the Pi is in
  the `-right` half. Each case file prints the version it was built from on the
  inside of the back wall.
- Optional retro 70s legs to glue on afterwards: [`enclosure/legs/`](enclosure/legs/)
  (print four of `scoreboard-legs-leg.stl`).

[![The retro legs under the case](enclosure/legs/scoreboard-legs.png)](enclosure/legs/scoreboard-legs.png)

Design notes, hardware list and the OpenSCAD commands are in
[`enclosure/README.md`](enclosure/README.md).

## Status

Early development. Working today:

- [x] hockey API client against `api-web.nhle.com` (live scores, period, clock)
- [x] 128×32 renderer with per-team accent colours
- [x] Hardware / emulator / headless display backends
- [x] rpi-image-gen image definition ([image/](image/))
- [x] CI pipelines — lint/test, plus an image build on native arm64 runners
- [x] Wi-Fi and settings applied from the boot partition on every boot
- [x] Team logos, rasterised at build time from the hockey's own artwork
- [x] Power play / empty net indicator for the favourite's game and the game on screen
- [x] Favourite mode: preview → countdown → live → final → next game's preview
- [x] Shots on goal, live, for every game; favourite's power play/empty net indicator
- [x] Favourite's conference standings, interleaved with the idle rotation
- [x] Opt-in season-series screen: the favourite's head-to-head record against their next opponent
- [x] Goal horn and GOAL celebration screen
- [x] Three stars of the game, once the favourite's game goes final
- [x] Auto-dim from an optional BH1750 ambient light sensor
- [x] Scheduled night mode that stays bright while a game is live
- [x] Root filesystem grows to fill the SD card on first boot
- [x] Optional web status page for headless debugging, with a config editor
- [x] `--demo` mode that loops every scene with synthetic data, no network needed
- [x] Optional push-button on GPIO 26: tap to mute the goal horn, hold to skip to the next game
- [x] Verified on real hardware

## Development

No LED panel required — the app falls back to
[RGBMatrixEmulator](https://github.com/ty-porter/RGBMatrixEmulator), which
renders to a browser window.

```bash
# One-shot setup: creates .venv, installs the dev extras, copies
# scoreboard.local.toml from the boot-partition template if it doesn't
# already exist, and fetches logos. Safe to re-run any time.
./scripts/setup-dev.sh
source .venv/bin/activate

# Print today's scores; needs no display at all
scoreboard --dump

# Run the board in the emulator, then open http://localhost:8888
# (edit scoreboard.local.toml first: add your teams under [[teams]])
scoreboard --backend RGBMatrixEmulator -c scoreboard.local.toml

# Loop every scene (live, goal, PP/EN, standings, ...) with made-up games,
# ~4s each, until Ctrl-C -- also works on the real panel with no network
scoreboard --demo --backend RGBMatrixEmulator -c scoreboard.local.toml
# (with --sport football it loops the football screens instead; never any sound)

# Print frames as ASCII art - fastest way to iterate on layout
python scripts/preview.py --team NSH
python scripts/preview.py --fixture      # offline, uses the test fixture

# Rendering tests: every scene is snapshot-compared against tests/snapshots/
pytest -s tests/test_render.py           # -s prints each frame
pytest --update-snapshots                # after an intentional layout change
```

## Configuration

The running image reads `/boot/firmware/scoreboard.toml`. Because the boot
partition is FAT32, you can edit it from any computer after flashing the card.

```toml
# Your teams, in priority order, hockey and football mixed (also editable on the admin page).
# Rank 1 is "the favourite" when it plays; lower ranks are followed. With none, every live game
# takes a turn.
[[teams]]
sport = "hockey"
team = "NSH"

[[teams]]
sport = "hockey"
team = "DAL"                # followed: their live games take turns on screen, goals jump in

[scoreboard]
prefer_favourite = true     # with no live/held favourite game, still show it first when rotating
countdown_hours = 2         # preview becomes a countdown this close to puck drop
final_hold_minutes = 30     # how long a final stays up before the next preview
timezone = "America/Chicago"
rotate_seconds = 8          # dwell per game with no favourite, and per idle scene below
poll_seconds = 60
live_poll_seconds = 15
show_logos = true           # false = three-letter abbreviations instead
logo_variant = "dark"       # the hockey's dark-background artwork; right for an LED panel
goal_flash_seconds = 6      # how long the GOAL screen stays up after your team scores
three_stars_seconds = 8     # how long the 3 STARS screen stays up once your team's game is final
broadcast_delay_seconds = 0  # hold the board this far behind the hockey data to match a TV broadcast (30-60 is typical)
show_clock_when_idle = true # clock when there's nothing left to preview; false = "NO GAMES"
show_standings = true       # favourite's conference playoff picture, once their season starts
show_clock_between_games = false  # also cycle the clock into the preview/standings alternation
scores_grid = false         # with no favourite game up, show today's games four at a time instead of one

# Optional: override the idle rotation's order and per-screen timing (see
# "What it shows" below). With no [[rotation]] tables, the list above
# (rotate_seconds/show_standings/show_clock_between_games) still applies.
# [[rotation]]
# screen = "countdown_preview"  # one of countdown_preview, standings, clock, matchup, top_west, top_east, division, leaders, holiday, scores_grid, address, dates
# seconds = 10
# "matchup" (season series vs. the next opponent, then each finished meeting),
# "top_west"/"top_east" (the whole conference, scrolling down), "division" (your team's division, scrolling), "leaders" (your team's top
# goal scorer, top point getter and top two goalies), "holiday" (Dec 1-25: a
# Christmas tree counting down to the 25th) and "scores_grid" (every game today, four
# to a frame, its seconds shared between the pages) and "address" (the admin page's
# IP and a QR code to it) and "dates" (your birthdays and anniversaries, see
# [[dates]]) only show if listed here. The address also appears by
# itself for a minute once the board first gets online.

[audio]
enabled = true
device = ""                 # ALSA device, e.g. "plughw:1,0"; empty = aplay's default
horn_dir = ""                # override the search path for the sound files
ding = true                  # secondary sound when a lower-ranked team of yours scores
wah_wah = true               # "wah wah" when the team playing your top team scores

[wifi]
ssid = ""                    # leave empty if you're using wired ethernet instead
password = ""
country = "CA"               # two-letter regulatory domain code, e.g. CA, US, GB
connect_timeout_seconds = 90 # how long a new SSID/password gets to connect before rolling back

[status]
enabled = true                # a web status page + config editor, for headless debugging; set false to turn off
port = 8080

[night_mode]
enabled = false              # dim overnight; never in the middle of a game
start_time = "22:30"         # 24-hour, local to timezone above; can wrap midnight
end_time = "07:00"
dim_brightness = 0           # 0-100; 0 blanks the panel outright instead of a dim screen
suppress_scope = "tracked"   # "tracked" = only the favourite's game holds off dimming; "all" = any live game
cooldown_minutes = 15        # how long after that game ends before dimming resumes

[holiday]
enabled = false              # seasonal decorations; each holiday only shows during its own dates
themes = ["halloween", "thanksgiving", "christmas", "new_year", "groundhog", "valentines", "st_patricks", "easter", "july_4th"]
flyby_frequency = "occasional"  # fly-bys (e.g. the Halloween ghost): "rare" ~1/hour, "occasional" ~every 20 min, "frequent" ~every 10 min

[panel]
rows = 32
cols = 64
chain_length = 2            # two panels daisy-chained = 128x32
pitch_mm = 2.5              # informational; 128x32 at P2.5 is 320x80 mm
pixel_mapper = ""           # e.g. "U-mapper" to stack two panels into 64x64
hardware_mapping = "regular"  # "adafruit-hat" for an Adafruit Bonnet/HAT
rgb_sequence = "RBG"        # "RGB" (the driver's own order) if colours look wrong
gpio_slowdown = 4           # 4 suits a Pi 4; try 2 on a Pi 3
brightness = 60
auto_brightness = false     # dim from a BH1750 ambient light sensor on I2C instead (#44)
min_brightness = 10         # clamp range for auto_brightness
max_brightness = 100
brightness_poll_seconds = 5
```

## SSH access

The board is headless — no monitor, no keyboard — so SSH is the way in for
anything the boot-partition TOML or the [status page](#status-page) can't
cover.

| | |
|---|---|
| Username | `scoreboard` |
| Password | `Scoreboard1!` |
| Host | `scoreboard-xxxx.local` (`xxxx` = last four hex digits of the board's MAC, set once on first boot so it never changes; rename it on the admin page's Status page card, and `scoreboard.local` also works when no other board has it). If your device can't resolve `.local`, use the IP from your router's DHCP client list |

**Change the password** (`passwd`) before putting the board on any network
you don't fully trust — this default is baked into every flashed image and
is public in this repository's source (`image/config/scoreboard.yaml`), the
same way a router's printed default password is. The account can `sudo`
(password-protected, not passwordless) for anything that needs it.

## What it shows

Every screen, with pictures, is in the [screen guide](screens.md).

With your teams ranked in `[[teams]]` (on the admin page: **My teams**), the board follows the day of the
highest-ranked team that has something on, your "favourite" of the moment:

In the football list you can also rank **Thursday**, **Sunday** and **Monday Night Football**: they follow that
night's games, whoever plays, and show them when nothing ranked above them is on.

| When | Board shows |
|---|---|
| Morning of a game (or no game today) | **Preview** — logos, `TONIGHT` / `TOMORROW` / `SAT OCT 4`, start time |
| Inside `countdown_hours` of puck drop | **Countdown** — start time and `IN 1H 29M`, ticking to `IN 00:59` |
| Game in progress | **Live** — scores, period and clock, power-play indicator |
| A team on your list scores in a sport that isn't on screen | A short card with the team, the score and the secondary sound |
| Your team scores | **GOAL** — "GOAL" and the team's name (`NASHVILLE`) in its colours, with the score, for `goal_flash_seconds`, then back to live |
| Game just went final | **3 STARS** — the hockey's three stars and their stat for the game, for `three_stars_seconds`, once they're named |
| Final, for `final_hold_minutes` | **Final** — the result stays up |
| After that | Preview of the next game on the schedule |

The next game comes from the team's season schedule, fetched once an hour.
While there's no favourite game to show live, the board cycles an **idle
rotation** of up to three screens: the preview/countdown above, your
**conference standings** (`show_standings`, once your team's season has
actually started), and, if `show_clock_between_games` is on, the **idle
clock**. By default each stays up for `rotate_seconds`; add `[[rotation]]`
entries to `scoreboard.toml` to reorder them, drop one, or give each its
own duration instead (see [Configuration](#configuration)) -- a screen with
nothing to show right now is skipped, not shown blank. With no
team ranked (or nothing left for it to show), the board instead
rotates through every game in the league today, `rotate_seconds` each,
favourite first (`prefer_favourite`) -- or, with `scores_grid` on, four at
a time (two on a single 64×32 panel), one compact column per game. The
same grid can also join the idle rotation as a `"scores_grid"` entry.

**Following more teams.** Rank more teams in `[[teams]]`: the other ranked hockey teams are followed. While your
favourite is live and the puck is in play, its game holds the screen and
the others only appear when they score. During your favourite's
intermission (or while its final is held), the other live followed games
take turns, `rotate_seconds` each, with a quick look back at your
favourite's score every cycle. When your favourite isn't playing, live
followed games take equal turns. When a followed team scores, the board
jumps straight to that game's GOAL screen (and the scorer after it) from
whichever game was up. The horn still only plays for your top team (a followed team's goal plays the secondary
sound instead, `audio.ding`; the other team scoring plays the "wah wah", `audio.wah_wah`), and
in your favourite's own game only its goals count: a followed team scoring
against your favourite is never celebrated.
Standings, leaders, the matchup and three stars stay your favourite's.

Overnight, `[night_mode]` can dim the panel on a schedule — but never while
a tracked game is live or was held recently, so a late finish stays
readable.

`[holiday]` adds seasonal decorations on top. In October, a ghost floats
across the board every so often (even during games, though never over a
GOAL screen) and jack-o'-lanterns flank the clock. From November 1 through
Thanksgiving (US, or Canadian if you tick it), a turkey walks along the bottom instead,
with autumn leaves beside the clock. Through December 26, Santa walks
across dropping presents, and snow falls on a pile of presents beside the
clock. New Year's Eve and Day bring fireworks and champagne; Groundhog Day,
a groundhog who may or may not see his shadow; and the week up to
Valentine's Day, hearts; St. Patrick's, a leprechaun collecting
gold coins; and the week before Easter, a hopping bunny and eggs painted in
team colours; and Canada Day and July 4th, fireworks and flags. Canadian
Thanksgiving (`thanksgiving_ca`) and Canada Day (`canada_day`) are
available but not ticked by default.

**Important dates.** Enter birthdays, anniversaries and other days on the admin page (Idle screen config tab,
"Important dates") and add a `dates` row to the idle rotation: each date counts down on its own screen
(a cake, balloon, heart, gift or star beside your label and `12 DAYS`, or `TURNS 8` for a birthday)
from as many days before as you choose, and celebrates on the day. Up to 10, 14 characters each; see
[screens.md](screens.md#dates-important-dates) for what it looks like.

**Stock ticker.** Up to five stocks (any Yahoo Finance symbol: `AAPL`, `^GSPC`, `BTC-USD`) in a strip that
starts fully painted, then scrolls right to left without stopping, green up and red down. Add them on the admin page (Idle screen config tab,
"Stock ticker") and add a `stocks` row to the idle rotation; no account or key is needed. See
[screens.md](screens.md#stocks-the-stock-ticker).

## Audio

The board can play a horn through a USB speaker or USB audio adapter when
your top team scores. This is the only sound the board can make — see
[Hardware](#hardware) for why the 3.5 mm jack and I2S DACs are unavailable.

A default siren is included (synthesized, not sampled — there's no way to
ship a real broadcast horn without infringing on someone's copyright) so
audio works with zero configuration once a speaker is plugged in. Sounds are
**roles, not teams**: your top team of each sport has a *primary* sound (the
hockey horn, the NFL's touchdown and field goal, college football's touchdown
and field goal), and one *secondary* sound plays when another team you follow
scores or the other team scores against your top team. Upload your own on the
admin page's Audio tab (or drop `_default.wav`, `_football_td.wav` and the rest
into the horn directory); changing your favourite needs no new upload. See
`[audio]` in [Configuration](#configuration).

**Uploaded sounds are loudness-normalized.** A sound uploaded
on the admin page is decoded once (with `ffmpeg`, so M4A, OGG and FLAC work
too; boards flashed before ffmpeg joined the image accept only WAV and MP3,
and say `sudo apt-get install -y ffmpeg` for anything else), scaled to the same RMS level
as the default horn (about -6.3 dBFS) with the peak held under -1 dBFS, and
stored as a mono WAV, so sounds from different files play at a similar
volume. The upload message says what was applied ("normalized, +6.0 dB"). A
clip longer than 60 seconds is rejected, and a silent file is stored
unchanged. Without ffmpeg, MP3s need `mpg123` for the decode. Uploads made
before this stay as they were; upload them again to normalize them.

## Status page

The board is headless by design, so diagnosing "why is it stuck" would
otherwise mean SSH-ing in and reading `journalctl -u scoreboard`. On by
default, the board instead serves a small HTML page at
`http://<name>.local/` (or the board's IP; `:8080` still works) showing the current scene, the last successful
API poll, the last error (if any) and the favourite team -- enough to check
on the board from a phone on the same network. It's
stdlib `http.server`, no framework, and has no login: it binds the local
network the board is already trusted on, not the internet, so don't
port-forward it. Set `[status] enabled = false` in the config to turn it
off.

Below that is a form per config section (scoreboard, audio, status,
night mode, panel, Wi-Fi) that edits `scoreboard.toml` directly -- no
SSH or SD card needed. Saving writes the file with `tomlkit` (comments in
the file survive) and the running board picks the change up within a
second, the same way it already does for a hand-edited file over SSH.
`[panel]` fields that need a process restart to take effect (geometry,
GPIO mapping, ...) are still editable here, just labelled as such. Saving
Wi-Fi settings restarts the board's network connection live -- briefly
interrupting it -- and rolls back automatically if the new network
doesn't come up, the same rollback `scoreboard-provision` already does at
boot. A submitted form is checked against the request's own `Host`
header to reject cross-site submissions, but there's still no login: as
with the rest of the page, this assumes the LAN itself is trusted.

### Following a branch (test builds)

Under **Software update** on the admin page, *Follow releases from* lists the
branches that have published test builds. The default, `main`, is the stable
channel. Picking another (for example `football`) makes the board follow that
branch's pre-releases instead, tagged like `v2026.11.13.2-football`, and
checks straight away. Choose `main` again to return to stable releases; the
card then offers the newest stable release even if it is dated earlier. It is
also the `branch` key under `[update]` in `scoreboard.toml`.

Pushes to a channel branch (listed in `.github/workflows/release.yml`) publish
a pre-release with the app bundle only: no flashable image, and GitHub's
"latest release" never points at one, so boards on `main` never see them.
Flash a `main` image once, then follow the branch from the admin page. Anything
the update can't change (see below) still needs a reflash.

### What the in-app update can't change

The admin page's software update replaces the app and the admin page only.
Scripts in `/usr/local/sbin`, systemd units and apt packages come from the
flashed image, so a release that changes one of them is not fully applied by
the update. Each release records a fingerprint of those files and the image's
package list; the update card compares it with the one the board was flashed
with and lists what differs, plus the `sudo apt-get install -y ...` command
for new packages. A board flashed before this has no record, so the card says
it can't tell and recommends a reflash. The app update still installs either
way. Not verified on hardware.

## Layout

With logos (the default):

```
┌──────────────────────────────────────┐
│ ▄▄▄▄▄▄                        ▄▄▄▄▄▄ │
│ █ TOR █      3    │    2      █ MTL █ │
│ █logo █     ─────────────     █logo █ │
│ ▀▀▀▀▀▀        2ND 12:34       ▀▀▀▀▀▀ │
└──────────────────────────────────────┘
```

The line under the scores shows shots on goal, `SOG 12-9`, for every game.
During a power play or with a goalie pulled it's replaced by an amber
indicator on the side of the team it applies to instead — `PP 1:23`,
`5v3 0:41`, `EN`. That state comes from a second, per-game API call, which is
made only for your favourite team's game and whichever game is on screen, so
other games in the rotation show shots on goal even when a penalty is
actually in effect.

Text fallback, used when `show_logos = false` or a team's artwork is missing:

```
┌──────────────────────────────────────┐
│  TOR      3   │   MTL             2  │
│──────────────────────────────────────│
│              2ND 12:34               │
└──────────────────────────────────────┘
```

Logos come from `assets.nhle.com`, the same source the hockey's score API links
per team. `scripts/fetch-logos.py` downloads the SVGs and rasterises them to
32×32 PNGs; CI runs it before every image build. The PNGs are git-ignored, so
this repository never redistributes the artwork.

Football mode (the `football` branch) has its own logos, fetched the same way from ESPN's team list:
`scripts/fetch-logos.py --sport football` writes 12px (for the end zones) and 16px PNGs under
`assets/logos/football/`, also git-ignored. They are kept apart from the hockey art because abbreviations
such as `BUF`, `CAR`, `DAL`, `DET` and `MIN` are different teams in each league.

College football (the `college-football` branch) is its own sport in the same list: on the admin page's **My
teams** card, search the FBS or open a conference and pick a school (`sport = "college"`, `team` is ESPN's
abbreviation). A ranked school shows its AP or committee number, the board gets the AP Top 25, the playoff
rankings, the conference table, the next game and an opt-in scores grid, and an upset alert fires only for a
game with one of your teams in it. `scripts/fetch-logos.py --sport college` fetches the crests (12px and 16px,
git-ignored, kept apart from the NFL's because `CIN` and `BUF` are different teams). `scoreboard --demo --sport
football` ends with every college screen; pictures are in [football_screen.md](football_screen.md).

## Licence

MIT — see [LICENSE](LICENSE). Bundled BDF fonts come from
[rpi-rgb-led-matrix](https://github.com/hzeller/rpi-rgb-led-matrix) and derive
from the public-domain X11 "misc-fixed" fonts; see [fonts/README.md](fonts/README.md).

Not affiliated with or endorsed by the National Hockey League.
