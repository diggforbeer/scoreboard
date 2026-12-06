# Integrations design: MQTT framework, alert pop-ins, events out (Home Assistant first, Bambu on top)

Status: **design draft v2, nothing built.** Written to become an epic; each section
ends up as one or more child issues (see "Epic breakdown"). v2 records the
owner's decisions of 2026-12-06 and reshapes the design around them.

## 0. Decisions so far

| # | Decision | Effect on the design |
|---|---|---|
| 1 | **MQTT is the transport**, used as much as possible (Home Assistant's own MQTT support). | No new HTTP listener, no webhook sink in v1. MQTT carries inbound alerts, outbound events, sensors and HA discovery. |
| 2 | **Alerts behave like the red-zone marker**: pop in fast, small, not annoying. **In a live game a bottom band; with no game on, the alert may take the whole screen** (owner, 2026-12-06). | Drawn *over* the current scene, not a scene that replaces it. Two presentations of one message (4.2). No priority tiers, no waiting behind a live game, no sticky alerts in v1. |
| 3 | **A sound can be assigned to an alert.** | Per-profile sound slots (section 5), reusing the Audio tab's upload mechanism. |
| 4 | **Short button press stops an alert**, one time only. | While an alert is showing, a short press dismisses it and stops its sound, and does *not* start the horn mute. Otherwise the press is unchanged. |
| 5 | **Bambu via Home Assistant only, first.** Build a framework, then add Bambu to it. | The board has no Bambu code in v1. Bambu is an HA blueprint that sends ordinary alerts. A direct source is a later add-on that enters the same inbound path. |

Still open: section 14.

## 1. Goals and non-goals

Goals

- **Inbound**: any MQTT publisher (HA automations, `mosquitto_pub`, other devices)
  can pop a short alert on the board, with an icon, colour and optional sound.
- **Outbound**: the board publishes what it already knows (Preds scored, game
  starting, final) as *events*, and its own state as *sensors*, so HA can run
  scenes and automations.
- **HA discovery**: the board appears in HA as one device with entities, no YAML.
- **Framework, not a feature**: a *source* is anything that produces alert
  messages. HA-over-MQTT is the first; a Bambu blueprint is the first *content*
  on it; a direct printer client could be a second in-process source later.
- Outbound events fire **at the same moment as the horn and goal screen** (after the
  broadcast delay), so lights flash in sync with the TV.

Non-goals (v1)

- Arbitrary pixel/image push, URLs, scripting, custom layouts: text + a fixed icon
  set + colour only (keeps "one render path, fixed fonts").
- Scene control from outside (force the standings screen). Alerts and tiles are the
  only inbound surface.
- An HTTP API, a webhook sink, a custom HACS integration (later, optional).
- Cloud anything. LAN only.

## 2. Vocabulary

| Term | Direction | Lifetime | Example |
|---|---|---|---|
| **Alert** | in | a few seconds, overlaid | "PRINT DONE  BENCHY" |
| **Profile** | config | permanent | `success`: check icon, green, 4 s, a chosen sound |
| **Tile** | in | until cleared/TTL; shown in a rotation screen | "BENCHY 63%  1H12 LEFT" |
| **Event** | out | instantaneous | goal, game_start, final |
| **Sensor** | out | latest value, retained | current scene, brightness, muted |

## 3. Architecture

```
                 ┌──────────────────── shell (Pi only) ────────────────────┐
 HA / any client │                                                          │
   ── MQTT ──────┼─► mqtt_bridge (paho thread) ─► InboundQueue (thread-safe)│
 (in-process     │      ▲   publishes ◄── OutboundQueue ◄── EventBus.emit() │
  sources later) │      │                                  ▲                │
                 │      │   run() loop (render thread):    │                │
                 │      │   drains InboundQueue ─► AlertManager ─► overlay  │
                 │      │   _on_goal / _on_football_sound / ... ─► emit     │
                 └──────┴──────────────────────────────────────────────────┘
```

Rules carried over from the codebase, because they are load-bearing:

1. **All state mutation on the render thread.** The MQTT thread only appends to a
   queue; `run()` drains it once per tick (same rule as `button.py`, `admin_server.py`).
2. **Pure core, shell I/O.** `alerts.py` (model, profiles, validation, queue,
   expiry, tiles) and `events.py` (event model, payloads, filtering) are pure and
   outside the shell set, so `tests/test_engine.py` stays green and the Android
   `Engine` can use them. The MQTT bridge is a shell module: add it to `SHELL`.
3. **Never block the render loop.** Publishing happens on the MQTT thread; a dead
   broker must not freeze the panel (the fetcher / football worker pattern).
4. **Time is injectable.** `AlertManager` takes the app's `monotonic`.
5. **Sources are plural by construction.** Everything inbound becomes the same
   validated `AlertMessage` and enters the same queue, whether it came from MQTT or
   an in-process source. That is the whole "framework" contract.

### 3.1 Finding: MQTT-only removes the POST-body problem

The admin server's `process_request` hook sees only the request head, so a normal
`POST` with a JSON body would have needed a second listener. With MQTT as the
transport there is no new listener at all: a smaller attack surface and nothing
to bind, yield or authenticate on the board. (`curl` users can use
`mosquitto_pub`; an HTTP API can come later if wanted.)

### 3.2 Finding: delay alignment comes free if we hook the right place

Goal detection (`_detect_goals` -> `_on_goal`, `_detect_opponent_goal`) runs on
games already applied through the `DelayQueue`; football's director calls
`on_sound` (-> `_on_football_sound`) from the delay-queued play. Emitting from
**the same call sites as the sound** inherits the broadcast delay and the
"baseline without firing" rule (a restart mid-game stays quiet) with no new delay
logic. Rule for implementers: *emit where the horn fires, never where the feed is read.*

### 3.3 Finding: audio is fire-and-forget today

`GoalHornPlayer` starts `aplay`/`mpg123` with a bare `Popen` and keeps no handle.
"Short press kills it" therefore needs the player to remember its current process
and expose a `stop()` (terminate, then kill after a beat). Small, but it touches
the audio module, and an alert sound must stop **only the alert's own** playback
(not a goal horn that started after it).

## 4. Alerts: the pop-in overlay

### 4.1 What it is

A short banner that slides onto the *current* scene, holds, and slides off, like
the red-zone marker: you notice it, the game stays readable, nothing is hidden for
long. It is drawn **after** the scene, the way the holiday overlay and the streaker
are (`draw_scene` -> overlay -> swap), so no scene knows alerts exist.

- Never drawn over `goal`, `goal_detail`, `penalty`, `three_stars`, `ap_setup`,
  `wifi_join` (extend the existing `NO_OVERLAY_SCENES`): the alert waits the few
  seconds for those to end, then pops in. Night-mode blanking suppresses it.
- Timing: slide in ~0.25 s, hold `seconds` (default 4, clamp 2-15), slide out
  ~0.25 s. The fast animation loop runs only during the two slides (pure function
  of age, like the other overlays); the hold uses the normal loop.
- Several alerts queue and play one after another (queue cap 5; same `id` replaces).
- It is part of the Live view's snapshot key, and waits for an in-flight slide to
  finish, like other animations.

### 4.2 Where it draws (decided: band in a game, full screen otherwise)

At 128x32 the scoreboard uses the top for the score line (baseline 13), a rule at
y=19, the indicator band, and the status line at the bottom (baseline H-2). One
message, two presentations, chosen by what is on screen when it pops in:

- **A live game on screen** (hockey `game` / intermission, football live scenes):
  a **bottom band**, ~9 px tall, full width, icon left + text, ~18-20 characters at
  5x7. It covers only the status line for a moment, so the score, logos and
  field stay readable.
- **Anything else** (clock, idle rotation, countdown/preview, held final, no
  games): the alert may **take the whole screen** as a card: large icon, title and
  text, same slide/fade timing. Nothing is being watched, so there is no reason
  to be shy.

The presentation is decided when the alert *starts* and held for its life (a game
starting mid-alert does not change it). Both are pure functions of age. Decide
exact artwork with rendered mockups first (the repo's mockup-script precedent,
`scripts/college-mockups.py`). At 64px: icon plus a short, truncated text in both
presentations.

### 4.3 Message schema (v1)

Sent as JSON on the alert topic. The *profile* carries the look and sound; the
message only needs to say what happened.

| Field | Type | Notes |
|---|---|---|
| `profile` | string | Name of a configured profile. Unknown or missing -> the `default` profile, logged. |
| `text` | string | Required. Cleaned like `important_dates.clean_text` (capitals, font charset, length cap ~20). |
| `title` | string, optional | Short lead-in (`PRINT DONE`) shown before the text if it fits. |
| `id` | string, optional | Replace/dedupe key, and the handle for dismiss. |
| `seconds` | number, optional | Override the profile's hold. Clamped 2-15. |
| `ttl_seconds` | number, optional | Drop unseen after this long (default 120): a "done" must not pop in an hour late. |
| `source` | string, optional | Free label (`homeassistant`, `bambu`); lets HA ignore its own echoes. |

Icon, colour and sound **come from the profile**, not the message, so a sender
can't pick an arbitrary sound or blast the horn. (A message may carry `icon`/
`color` overrides from the fixed sets; never a sound.) Any bad field rejects the
whole message and publishes a reason to the `alert/error` topic, as `[[teams]]`
and `[[dates]]` saves reject whole. Body cap ~1 KB, rate limit (e.g. 10/min),
queue cap 5.

### 4.4 Profiles: how Bambu becomes "just content"

`[[alerts.profiles]]`: `name`, `icon`, `color`, `seconds`, `sound` (a sound slot or
`none`), `night_mode` (default off: suppressed in the night window). A few ship
as defaults so the framework is useful immediately and Bambu needs no board
changes: `default`, `info`, `success`, `warning`, `error`, `doorbell`. The owner
adds more on the admin page. The Bambu HA blueprint then maps print finished ->
`success`, failed -> `error`, paused/filament runout -> `warning`.

Icons: a fixed pixel-sprite set (like `date_icons.py`): `check`, `warning`, `error`,
`info`, `printer`, `bell`, `door`, `washer`, `heart`, `star`, ...

## 5. Alert sounds

Each profile can have its own sound. This follows the #612 principle (*roles, not
names*): a profile is a role ("print done"), not a team.

- A sound slot key is derived from the profile name (validated slug
  `[a-z0-9_]{1,20}`, e.g. `alert_success`). Keys come from config, never from the
  wire, so no file name or path reaches the filesystem (`_horn_stem`'s rule). Slots
  appear on the Audio tab next to the existing ones, with the same upload,
  normalise (RMS match), play-test, download and delete.
- No uploaded file -> the shipped `ding` (the existing secondary sound). `none`
  makes a profile silent.
- Sounds start when the alert **pops in**, respect the `[audio]` switch and
  volume, and are not skipped by the horn mute (that mute is a goal-horn setting;
  an alert you assigned a sound to should sound). Decided by the owner,
  2026-12-06.
- No `horn` option for senders: an alert can never play the goal horn.

## 6. The button

Today a short press mutes the horn for `mute_minutes`, a hold advances. New rule,
by decision 4:

- **While an alert is showing** (or its sound is playing): a short press dismisses
  that alert, stops its sound, and is *consumed*. It does **not** start the horn
  mute. It is a one-time kill: the next alert pops in as normal.
- Otherwise: unchanged.
- Also dismissable over MQTT (`alert/dismiss`, by `id` or all), and by a sensor/
  button entity in HA, so an automation can clear an alert (for example, when you
  open the printer's door).

## 7. Tiles (the progress readout) -- phase 2

An alert says something happened; a tile says what is going on (Bambu progress).
Fields: `id`, `label`, `value`, `progress` 0-100, `icon`, `color`, `ttl_seconds`
(default 120, so a source that stops reporting disappears). New opt-in `tiles`
rotation screen, a shared screen (`config.SHARED_SCREENS`), skipped when none
live, several sharing the slot (the dates screen's `pick()` shape), 128px only for
football's idle turns. Not needed for the first Bambu alerts; build after the
alert path is proven.

## 8. Outbound: events and sensors

### 8.1 Event catalogue (v1)

| Event | Emitted from (today's call site) | Notes |
|---|---|---|
| `goal` | `_on_goal` | `lead` true if the lead team's. |
| `opponent_goal` | `_detect_opponent_goal` | |
| `touchdown`, `field_goal` | `_on_football_sound` | `lead` from `event.cue`. |
| `penalty` | favourite's penalty source | Existing scoping. |
| `game_start` | live transition | Baseline-without-firing. |
| `period_end` / `intermission` | game state change | |
| `final` | first-time-final branch | `result` win/loss/otl; watched games only (as three stars, streaker). |
| `streak` | `_queue_streaker` | 5-win / 3-loss milestones. |
| `champion` | `_on_champion` | |
| `alert_shown`, `alert_dismissed` | AlertManager | Lets HA clear things elsewhere. |

### 8.2 Payload

`{v, event, id, ts, sport, league, team, opponent, lead, followed, home, away,
score:{home,away}, period, clock, color, game_id}` plus event-specific extras.
`id` is unique per event (idempotency). No secrets, MAC or Wi-Fi details.

### 8.3 Filtering and mute

Send every event for ranked/followed teams with `lead`/`followed` flags and let HA
filter. Board settings: per-event enable and "lead team only" (default off). The
horn-mute button does **not** silence outbound events (a muted horn is about the
room, not the lights); a setting can change that.

### 8.4 Sensors (retained)

`scene`, `brightness`, `muted`, `night_mode_active`, availability (LWT), and the
lead team's `game_state` / score. Published on change (the Live view's scene-key
comparison is the model), retained.

## 9. MQTT contract

One optional client (`paho-mqtt`) to the user's broker (usually HA's Mosquitto).
Base topic `scoreboard/<device-id>/`; device id = the hostname already chosen by
`ensure_hostname()`, so two boards never collide.

| Topic | Dir | Retained | Payload |
|---|---|---|---|
| `availability` | out | yes | `online` / `offline` (LWT) |
| `event/<name>` | out | no | event JSON (QoS 1) |
| `state/<sensor>` | out | yes | value |
| `alert/set` | in | no | alert JSON (QoS 1) |
| `alert/dismiss` | in | no | `{id?}` or empty = current |
| `alert/error` | out | no | `{id?, reason}` for a rejected message |
| `tile/set`, `tile/clear` | in | no | tile JSON (phase 2) |
| `homeassistant/<component>/<id>/config` | out | yes | HA discovery |

**HA discovery** (device registry, one device per board): `event` entities (goal,
final, ...), `sensor`s (scene, lead-team game state), `binary_sensor` (online,
night mode), a mute `switch`, a brightness `number`, a "dismiss alert" `button`.
Sending an alert from HA is the stock `mqtt.publish` action to `alert/set`, which
a blueprint wraps. Stale alerts are bounded by `ttl_seconds` (and MQTT message
expiry where the broker supports it), so a board that was offline doesn't replay
yesterday's print.

Resilience: auto-reconnect with backoff; broker down means the board carries on
exactly as today and the Board status card says "MQTT: disconnected since ...".
No broker configured means the whole feature is off and no thread runs.

### 9.1 Dependency and the reflash cost **[OWNER]**

`python3-paho-mqtt` is a Debian package (verify the version on this image's
release). The in-app updater **cannot install apt packages (#284)**, so a board
flashed before this lands needs a **reflash** to get MQTT. Options:

- **Apt package in the image layer** (the project's apt-not-pip pattern). Reflash
  needed for existing boards. *Recommended: consistent, simple.*
- **Vendor the pure-Python paho into the app tree.** It ships through the in-app
  update, no reflash, at the cost of carrying a third-party copy (dual-licensed
  EPL/EDL, compatible). Worth it only if reflashing your board is a hardship.

## 10. Bambu via Home Assistant (first content on the framework)

No Bambu code on the board. Delivered as docs plus an HA blueprint:

- The `ha-bambulab` HACS integration exposes print state in HA.
- The blueprint triggers on print finished / failed / paused / filament runout /
  (later) progress, and publishes to `scoreboard/<id>/alert/set` with profile
  `success` / `error` / `warning` and the print name as `text`. Phase 2 adds
  progress to a `tile/set`.
- Coupling to Bambu is entirely in the blueprint; replacing it with a washing
  machine or a doorbell blueprint needs no board change. That is the test that
  the framework is general.
- **Later, optional**: a direct in-process Bambu source (printer LAN-mode MQTT,
  `device/<serial>/report`, `gcode_state` transitions) producing the same
  `AlertMessage`s. Gated on a spike against the real printer (firmware
  authorization changes, model differences); baseline-without-firing and
  fire-`FINISH`-only-after-`RUNNING` rules apply.

## 11. Security

- **No new listener.** The broker's authentication and ACLs are the gate. Document
  a minimal ACL: the board's user may read `scoreboard/<id>/alert/#`,
  `tile/#` and write the rest plus `homeassistant/#` discovery.
- The admin page has **no authentication today**; this design does not change that
  but does not widen it. File separately.
- Broker credentials live in `scoreboard.toml` on the FAT boot partition, plain
  text, like Wi-Fi credentials. The admin page masks them and the status snapshot
  **omits** them (never echoes a secret back; same care as `pitch_mm`).
- All inbound text is cleaned and length-capped; nothing inbound is fetched,
  interpreted or executed; no image upload; senders cannot choose sounds.
- Docs say plainly: don't expose the broker to the internet.

## 12. Configuration and admin UI

Provisional tables: `[mqtt]` (enabled, host, port, user, password, tls,
discovery_prefix, base topic override), `[alerts]` (enabled, default seconds, queue
cap, rate limit), `[[alerts.profiles]]`, `[integrations]` (event toggles,
`mute_events_with_button`). Unknown keys warn and are ignored.

Admin page: new **Integrations** tab (Home | Display | Audio | Holiday Cheer |
**Integrations** | Setup ...): MQTT (broker, status, test connection), Alert
profiles (icon, colour, seconds, sound with an upload/play button), "Send test
alert", Event toggles, recent alerts/events log (in-memory ring buffer). Sections
are sent **last** on connect; every other section's connect message is counted by
tests, so `_skip_initial` grows by the new count.

## 13. Testing and docs

- `alerts.py` / `events.py`: pure tests (validation table, profile fallback, queue
  order and cap, same-id replace, expiry with injected clock, tile TTL).
- Overlay: snapshots at several ages (slide in, hold, slide out) in both layouts, and
  structural assertions (nothing off-panel, text fits); a demo step and `screens.md`
  section (`test_screens_doc.py` enforces the picture). Live-view mirror test
  covers the overlay.
- Hooks: drive `ScoreboardApp` with `tests/test_flow.py`'s clock: each event fires
  once, after the delay, never on baseline, never for an unfollowed game.
- Button: short press with an alert showing kills it and *doesn't* mute; without
  one, mutes as before (mutation-check both). Player `stop()` stops only the alert's
  own process.
- MQTT: a fake client seam (no broker in CI): inbound parse/reject, publish on
  event, LWT, discovery payload shape, reconnect behaviour.
- Docs: README section, `docs/home-assistant.md` (broker setup, discovery
  walkthrough, `mqtt.publish` examples, the Bambu blueprint), CLAUDE.md facts.
- Cannot be verified here (file as hardware/real-HA issues, #4 style): the CPU cost of
  the MQTT thread and 20 fps slides on a Pi 4 with the HUB75 driver, a real HA
  discovery round trip, USB audio playback and stop, a real Bambu print.

## 14. Open decisions

Decided: transport, overlay behaviour (band in a live game, full screen
otherwise), sounds per alert, button, Bambu-via-HA-first (section 0); **paho from
apt, existing boards reflash** (9.1); **the horn mute does not silence alert
sounds** (the short-press kill is the control). Still to settle, with
recommendations (all default to the recommendation unless the owner objects):

3. **Unknown profile**: fall back to `default` and log, or reject. *Rec: fall back.*
4. **Outbound filtering**: send all with `lead`/`followed` flags. *Rec: yes.*
5. **Horn-mute button vs outbound events**: no effect. *Rec: no effect, setting.*
7. **Alerts in the night-mode window**: suppressed unless the profile opts in. *Rec: yes.*
8. **Goal scorer in the `goal` event** (arrives seconds later via `goal_detail`): *Rec: v1 omits it; add a `goal_detail` event later.*
9. **Admin-page authentication** as a separate issue. *Rec: file it.*
10. **Secrets on the boot partition** plain text. *Rec: accept, mask, document.*

## 15. Epic breakdown (proposed child issues, in order)

New label: `integration` (beside `display`, `hardware`, `image`, `audio`, `ci`).

1. **Alert core + overlay**: `alerts.py` (messages, profiles, queue, expiry), the
   overlay, default profiles and icons, demo steps, screens guide. *Starts with
   mockups to settle 14.1.* (display)
2. **MQTT bridge**: client thread, reconnect, status, config, inbound
   `alert/set` / `alert/dismiss` / `alert/error`; image layer adds
   `python3-paho-mqtt` (**reflash**). (image)
3. **Alert sounds + button**: per-profile slots on the Audio tab, player handle and
   `stop()`, short-press dismiss rule. (audio)
4. **Event bus + emit hooks + publish**: `events.py`, hooks at the 8.1 call sites,
   event topics, delay/baseline tests.
5. **HA discovery + sensors**: device, entities, retained state, availability.
6. **Integrations admin tab**: MQTT, profiles, test alert, event toggles, log.
7. **Tiles + `tiles` rotation screen** (phase 2).
8. **HA docs + Bambu blueprint**: `docs/home-assistant.md`, the blueprint, example
   automations.
9. **Hardware / real-HA / real-printer verification** (#4-style).
10. **Later, optional**: direct Bambu source (spike first); webhook sink / HTTP API;
    admin-page authentication (separate issue regardless).

Dependency sketch: 1 -> 3; 1 + 2 -> 6; 2 + 4 -> 5; 1 -> 7; 1 + 2 + 5 -> 8.
**A useful first release is 1 + 2 + 3 + 8** (alerts in over MQTT with sounds and the
Bambu blueprint); 4 + 5 add the outbound half (HA reacting to the Preds) right after.
