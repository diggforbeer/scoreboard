# Integrations design: alerts in, events out (Home Assistant, Bambu, anything)

Status: **design draft, nothing built.** Written to become an epic; each section
ends up as one or more child issues (see "Epic breakdown"). Decisions marked
**[OWNER]** need a call before the work they gate.

## 1. Goals and non-goals

Goals

- **Inbound**: anything on the LAN can put a message on the board (a Bambu print
  finishing, a washing machine, a doorbell, CI) as a transient *alert* or a
  persistent *tile* (a progress readout).
- **Outbound**: the board publishes what it already knows (Preds scored, game
  starting, final, win/loss) as *events*, and its own state as *sensors*, so Home
  Assistant (or anything) can run scenes and automations from them.
- **Home Assistant is the headline integration, not a dependency.** The board is
  useful with a bare `curl`; HA gets a nicer path (MQTT discovery) on top.
- Every outbound event fires **at the same moment as the horn and goal screen**
  (after the broadcast delay), so lights flash in sync with the TV.

Non-goals (v1)

- Arbitrary pixel/image push, URLs, scripting or custom layouts. Alerts are
  text + one of a fixed icon set + colour. (Keeps the "one render path, fixed
  fonts" rule and the attack surface small.)
- Pushing *scene control* from outside (force the board to show standings). Alerts
  and tiles are the only inbound surface. A later issue if wanted.
- A custom HACS integration. MQTT discovery gets ~90% of it for ~10% of the work.
- Cloud anything. LAN only; no accounts.

## 2. Vocabulary

| Term | Direction | Lifetime | Example |
|---|---|---|---|
| **Alert** | in | transient (seconds), or sticky until dismissed | "PRINT DONE: Benchy" |
| **Tile** | in | persistent until cleared or TTL; shown in a rotation screen | "BENCHY 63%  1H12 LEFT" |
| **Event** | out | instantaneous | goal, game_start, final |
| **Sensor** | out | latest value, retained | current scene, brightness, muted, live game score |

## 3. Architecture

```
            ┌───────────── shell (Pi only) ─────────────┐
 HA / curl ─┤ http_api (stdlib listener)  ┐              │
 HA / MQTT ─┤ mqtt client (paho)          ├─► InboundQueue (thread-safe)
 printer   ─┤ bambu source (MQTT/TLS)     ┘              │
            │                                             │
            │   run() loop (render thread) drains queue ──┼─► AlertManager ─► Scene("alert")
            │                                             │        (pure: validate, queue, expire)
            │   _on_goal / _on_football_sound / ... ──────┼─► EventBus.emit() ─► OutboundQueue
            │                                             │                        │
            └─────────────────────────────────────────────┘          sink worker thread(s):
                                                                     webhook POST, MQTT publish
```

Rules carried over from the existing code, because they are load-bearing:

1. **All state mutation on the render thread.** Network threads only append to a
   thread-safe queue; `run()` drains it once per tick (same as `button.py` and
   `admin_server.py`).
2. **Pure core, shell I/O.** `alerts.py` (model, validation, queue, expiry, tiles)
   and `events.py` (event model, payload building, filtering) are pure and live
   outside the shell set so `tests/test_engine.py` stays green and the Android
   `Engine` can use them. HTTP, MQTT and the Bambu client are shell modules; add
   them to `SHELL`.
3. **Never block the render loop.** Outbound sends run on a worker with short
   timeouts (the football worker / fetcher pattern); a dead HA must not freeze
   the panel.
4. **Time is injectable.** `AlertManager` takes the app's `monotonic`, so tests
   walk expiry without sleeping.

### 3.1 Finding: the admin server cannot take a POST body

`admin_server.py` serves static files and the WebSocket from `websockets`'
`process_request` hook. That hook sees the request *head* only (verify against
the pinned version before relying on this), so a normal `POST /api/alert` with a
JSON body doesn't fit there. Options:

- **A. Small separate stdlib `http.server` listener** on its own port (e.g. 8081,
  `[integrations] api_port`), same pattern as `setup_server.py`. Independent of
  the admin page's port-80/AP-mode yielding. **Recommended.**
- B. GET with query parameters on the admin port. Works, but ugly and leaks
  tokens into logs and history. No.
- C. MQTT only for inbound. Fine for HA users, no use to `curl`/IFTTT. Keep as
  an additional path, not the only one.

### 3.2 Finding: delay alignment comes free if we hook the right place

Goal detection (`_detect_goals` -> `_on_goal`, `_detect_opponent_goal`) runs on
games already applied through the `DelayQueue`; football's director calls
`on_sound` (-> `_on_football_sound`) from the delay-queued play. So **emitting
from the same call sites as the sound** inherits the broadcast delay and the
"baseline without firing" rule (a restart mid-game stays quiet) with no new
delay logic. The rule for implementers: *emit where the horn fires, never where
the feed is read.*

## 4. Inbound: alerts

### 4.1 Message schema (v1)

| Field | Type | Notes |
|---|---|---|
| `id` | string, optional | Dedupe/replace key. Same `id` replaces the queued/showing alert; also the handle for dismiss. |
| `title` | string | Required. Cleaned like `important_dates.clean_text` (capitals, one font charset, length cap). |
| `text` | string, optional | Second line. Same cleaning. |
| `icon` | enum | Fixed pixel sprites: `printer`, `check`, `warning`, `bell`, `door`, `washer`, `info`, `heart`, `star`... (like `date_icons.py`). Unknown = `info`. |
| `color` | enum or `#rrggbb` | Clamped to LED-safe brightness (reuse the team-colour lift). |
| `seconds` | number | Default 10, clamp 3-60. Ignored when `sticky`. |
| `sticky` | bool | Stays until dismissed (button, API, or `max_sticky_minutes` expiry, default 30). |
| `priority` | `idle` / `normal` / `urgent` | See 4.3. Default `normal`. |
| `sound` | `none` / `ding` / `horn` | Default `ding` (the existing secondary sound). `horn` only if the sender asks *and* the board allows it. |
| `source` | string | Free label (`homeassistant`, `bambu`). Shown in the admin log; lets HA ignore its own echoes. |
| `ttl_seconds` | number | Drop unseen after this long (a "done" must not show an hour late). Default 600. |

Rejected whole (HTTP 400 / MQTT error topic) on any bad field, like `[[teams]]` and
`[[dates]]` saves: a person sending alerts should see exactly what is wrong.
Body cap (e.g. 2 KB), rate limit (e.g. 10/min per token), queue cap (e.g. 20; oldest
`idle` dropped first).

### 4.2 Scene

A new `Scene` kind `alert`, data only (title, text, icon, colour, age). Layout at
128px: icon left, title (7x13B, truncated to fit) over text (5x7), optional thin
progress rule under it. At 64px: icon above or omitted, title only. A pure
function of age for any animation (a pulsing icon at 2 fps, no fast loop), like
the dates screen, so the Live view key stays stable and snapshots are testable.

### 4.3 Where it sits, and priority **[OWNER]**

`select_scene` already has takeovers (wifi_join, ap_setup, address, upset,
champion, peek). Alerts slot in beside upset/champion:

- **`urgent`**: takes the board over any sport scene, even a live game, but never
  over wifi_join / ap_setup and never cuts the favourite's **goal light** in
  progress (that is a few seconds; the alert waits for it).
- **`normal`** (default): shows at once unless the lead team's game is live, in
  which case it waits for a natural break (intermission, final hold, or the game
  ending) and shows then. ("Your print finished" should not hide the third
  period, but should not wait until tomorrow either; `ttl_seconds` bounds it.)
- **`idle`**: only in the idle rotation (no live games), as a rotation-slot style
  appearance.

Recommendation: ship exactly these three; make "does `normal` defer behind the
live favourite" a setting (`[alerts] defer_during_live_game`, default on).

### 4.4 Dismissal and the button

The GPIO button's short press currently mutes the horn. While a **sticky** alert is
on screen, a short press **dismisses it instead** (and does not mute); otherwise
unchanged. Also dismissable via API (`DELETE`/`dismiss` by `id`) and the admin
page. Night mode suppresses alerts except `urgent`, and `dim_brightness = 0`
blanking still blanks (an urgent alert does not light a deliberately dark board
unless `night_mode.allow_urgent` is set, default off).

### 4.4a Audio

Alerts reuse the existing sound slots: `ding` is the default; `horn` plays the
hockey horn slot. No new slot in v1. All of it respects `[audio]` switches and
the button mute. (A per-source custom sound is a v2 question; roles, not names,
was the #612 principle.)

## 5. Inbound: tiles (the progress readout)

An alert says something happened; a tile says what is going on. Tile fields:
`id`, `label`, `value` (text), `progress` (0-100, optional), `icon`, `color`,
`ttl_seconds` (default 120: a source that stops reporting disappears, so a
crashed printer feed doesn't leave "63%" up forever).

New opt-in rotation screen `tiles` (absent from defaults, like `matchup`,
`stocks`, `dates`), a **shared** screen (`config.SHARED_SCREENS`) so either
sport's turn shows it, skipped when no tile is live. Several tiles share the slot
evenly (the dates screen's `pick()` shape), nearest-to-done first. 128px only for
football's idle turns, as the other shared screens. A tile that completes can
raise its own alert (the Bambu source does this).

## 6. Outbound: events and sensors

### 6.1 Event catalogue (v1)

| Event | Emitted from (today's call site) | Notes |
|---|---|---|
| `goal` | `_on_goal` | `lead` true if the lead team's; payload has scorer when known later via `goal_detail`? **No**: scorer arrives after; v1 sends at detection, v2 may add `goal_detail`. |
| `opponent_goal` | `_detect_opponent_goal` | |
| `touchdown`, `field_goal` | `_on_football_sound` (event.team, event.cue) | `lead` from `cue`. |
| `penalty` | `_penalty_override` source | Favourite's game only (existing scoping). |
| `game_start` | live transition in `_apply_games` | Baseline-without-firing applies. |
| `period_end` / `intermission` | game state change | Hockey and football quarters. |
| `final` | first-time-final branch | `result`: `win`/`loss`/`otl`, final score. Only for watched games (same rule as three stars and the streaker). |
| `streak` | `_queue_streaker` | The 5-win / 3-loss milestones. |
| `champion` | `_on_champion` | |
| `alert_shown`, `alert_dismissed` | AlertManager | So HA can dismiss a sticky alert elsewhere. |

### 6.2 Payload (all events)

`{v, event, id, ts, sport, league, team, opponent, lead (bool), followed (bool),
home, away, score: {home, away}, period, clock, color (team colour), game_id}` plus
event-specific extras. `id` is unique per event (idempotency for HA). The board
never sends secrets, MAC or Wi-Fi details.

### 6.3 Filtering **[OWNER]**

Send every event for ranked/followed teams with `lead`/`followed` flags and let
HA filter (recommended: less board config, more flexibility). Board-side
settings: per-event enable toggles and "lead team only" (default off). The mute
button does **not** silence outbound events by default (`[integrations]
mute_events_with_button`, default off): a muted horn is about a noisy room, not
about the lights.

### 6.4 Sensors (retained state)

`scene` (current kind), `brightness`, `muted`, `night_mode_active`, `online`
(availability/LWT), and per-lead-team `live_score` / `game_state`. Published on
change (the Live-view scene key is the model: compare a key, publish on
difference), retained over MQTT; not available over plain webhooks (events only).

## 7. Transports

### 7.1 Inbound HTTP (stdlib listener, section 3.1)

`POST /api/v1/alert`, `POST /api/v1/tile`, `DELETE /api/v1/alert/{id}`,
`GET /api/v1/status` (cheap health check HA can poll). `Authorization: Bearer
<token>` required whenever the listener is on (it is **off by default**). The
admin card generates/rotates the token and has a "send test alert" button.

### 7.2 Outbound webhook sink

`[[integrations.webhooks]]` rows: `url`, `events` (list or all), optional `secret`
(HMAC-SHA256 of the body in a header so a receiver can verify). POST JSON, 3 s
timeout, **no** infinite retry: 2 quick retries with backoff, then drop and count
the failure (visible in Board status like the fetch worker's totals). HA's
"webhook" automation trigger consumes this directly with no broker.

### 7.3 MQTT (both directions, one connection)

One optional client (`paho-mqtt`) to the user's broker (usually HA's Mosquitto).

- Topics under `scoreboard/<device-id>/`: `event/<name>` (not retained),
  `state/<sensor>` (retained), `availability` (LWT `online`/`offline`),
  `alert/set` and `tile/set` (inbound, same JSON schema as HTTP), `alert/dismiss`.
- **HA discovery** (`homeassistant/...config`): an HA *device* with `event`
  entities (goal, final, ...), sensors (scene, brightness), a mute `switch`, a
  `notify`-style "send alert" via the `alert/set` topic, and availability. The
  board then appears in HA without YAML.
- Device id = the hostname already chosen by `ensure_hostname()` (`scoreboard-xxxx`
  or the owner's name), so two boards never collide.
- TLS/credentials: username/password in config; TLS optional with CA path.

Dependency note: `python3-paho-mqtt` is a Debian package (verify the version on
this image's release). **The in-app updater cannot install apt packages (#284),
so MQTT needs the package in the image layer and reaches existing boards only on a
reflash.** The HTTP API and webhook sink need nothing new (stdlib + existing
`websockets`) and can ship via the normal in-app update. This is the main reason
to phase HTTP/webhook first.

## 8. Bambu Lab source

Two routes; build the first, offer the second.

1. **Via Home Assistant (v1, no board code).** The `ha-bambulab` HACS integration
   exposes print state; a documented HA blueprint turns "print finished /
   failed / paused / filament runout" into `alert` calls and progress into `tile`
   calls. Needs only the inbound API.
2. **Direct (v2, optional).** The board subscribes to the printer's LAN-mode
   MQTT (TLS, port 8883, user `bblp`, password = the printer's access code, topic
   `device/<serial>/report`) with `[bambu] host, serial, access_code`. Maps
   `gcode_state` (`RUNNING` -> `FINISH`/`FAILED`/`PAUSE`), `mc_percent`,
   `mc_remaining_time`, `subtask_name`, error/HMS codes to alerts and a tile.
   Rules: **baseline without firing** (a printer already in `FINISH` at boot
   isn't an event), **fire `FINISH` only after seeing `RUNNING`** (watched, as
   with finals), dedupe by task id, tile TTL so a lost connection clears it.
   Unverified: current firmware's LAN-mode/authorization restrictions, field
   differences between X1/P1/A1, and certificate handling. Do a spike issue
   against the real printer before committing to this.

Failures and pauses are likely worth more than "done": ship them as `urgent`
or `normal` + sticky by default, configurable.

## 9. Security **[OWNER]**

- The admin page has **no authentication today.** This design does not fix that,
  but it must not make it worse: the new listener is off by default, bearer-token
  protected, body- and rate-limited, LAN-only by documentation. Do not expose it
  to the internet (say so in the docs).
- Secrets (API token, webhook HMAC secret, MQTT password, Bambu access code) live
  in `scoreboard.toml` on the FAT boot partition, plain text, like Wi-Fi
  credentials do today. The admin page shows them masked and never echoes them in
  the snapshot (`asdict` payloads must **omit** them, not mask client-side; same
  care as `pitch_mm`'s "received, not sent back").
- All inbound text is cleaned to the font's charset and length-capped; nothing
  inbound is ever interpreted, fetched or executed. No icon/image upload.
- Alerts can wake a dark panel or play a horn: sound `horn` and night-mode
  override are off unless the board owner enables them, regardless of what a
  sender requests.

## 10. Configuration and admin UI

New tables (names provisional): `[alerts]` (enabled, defer_during_live_game,
default seconds, max_sticky_minutes, queue cap, allow_horn), `[integrations]`
(api_enabled, api_port, api_token, mute_events_with_button), `[mqtt]` (host, port,
user, password, tls, discovery_prefix, enabled), `[[integrations.webhooks]]`,
`[bambu]`. Unknown keys warn and are ignored, as always.

Admin page: a new **Integrations** tab (Home | Display | Audio | Holiday Cheer |
**Integrations** | Setup ...) with cards: API & token (+ test alert), Webhooks (+ test
event), MQTT (+ status), Alert defaults, Bambu (v2). Sections are sent **last**
on connect; every other section's connect message is counted by the tests, so
`_skip_initial` grows by the new count (as it did for dates, college_teams,
stocks). Recent-alerts/events log shown on the tab (ring buffer, in memory).

## 11. Testing and docs

- `alerts.py` / `events.py`: pure unit tests (validation table, queue ordering,
  priority gating, expiry with injected clock, dedupe/replace, tile TTL).
- Scene: snapshot per layout + structural assertions (`assert_centered`, nothing
  off-panel) and a demo step + `screens.md` section; `test_screens_doc.py`
  enforces the picture exists.
- Hooks: tests drive `ScoreboardApp` with `tests/test_flow.py`'s clock to assert
  each event fires once, after the delay, never on baseline, never for an
  unfollowed game.
- Transports: HTTP listener tested against a real socket in-process; MQTT with a
  fake client seam (no broker in CI); webhook with a local `http.server`.
  Mutation-check the auth and the don't-fire-on-baseline rules.
- Docs: README section, `docs/home-assistant.md` (copy-paste `rest_command`,
  webhook-trigger automation, MQTT discovery walkthrough, a Bambu blueprint), CLAUDE.md
  section for the design facts.
- Unverifiable here (file as #4-style hardware issues): CPU cost of an extra MQTT
  thread on the Pi 4 with the HUB75 driver, a real HA discovery round-trip, a real
  Bambu printer.

## 12. Epic breakdown (proposed child issues, in order)

New label: `integration` (alongside `display`, `hardware`, `image`, `audio`, `ci`).

1. **Alert core**: `alerts.py` model/validation/queue, `alert` scene + icons, demo
   steps, screens guide, priority/defer rules, button dismiss. (display)
2. **Inbound HTTP API**: stdlib listener, token, limits, `status`, admin card with
   test alert. Needs a decision on 3.1 first. (no apt, ships via updater)
3. **Event bus + emit hooks**: `events.py`, hook the call sites in 6.1, event log,
   payload tests. (no transport yet)
4. **Outbound webhook sink**: worker, HMAC, retry/drop, status counters, admin
   card with test event.
5. **MQTT client**: both directions, availability, retained sensors; image layer
   adds `python3-paho-mqtt` (**reflash required**, say so loudly in the issue).
6. **HA discovery**: entities, device, mute switch, send-alert; HA walkthrough.
7. **Tiles + `tiles` rotation screen**.
8. **HA docs + Bambu blueprint** (`docs/home-assistant.md`).
9. **Bambu direct source** (spike first; may be dropped if HA route suffices).
10. **Verification on hardware / real HA / real printer** (the #4-style issue).

Dependency sketch: 1 -> 2 -> 8; 3 -> 4; 1+3 -> 5 -> 6; 1 -> 7; 5 -> 9.
A useful first release is 1+2+3+4+8: alerts in, events out, HA recipes, no apt
change.

## 13. Open decisions (with recommendations)

1. **Inbound HTTP transport**: separate stdlib listener (A) vs MQTT-only. *Rec: A.*
2. **Alert priority model and live-game behaviour**: three tiers; `normal` defers
   behind the live lead-team game. *Rec: as 4.3.*
3. **Button**: short press dismisses a sticky alert instead of muting. *Rec: yes.*
4. **Outbound filtering**: send all with `lead`/`followed` flags, filter in HA.
   *Rec: yes.*
5. **Mute button silences events?** *Rec: no, setting available.*
6. **MQTT in v1 or v2?** It forces a reflash for existing boards. *Rec: v1 ships
   without it (HTTP + webhook), MQTT as the second release.*
7. **Direct Bambu source vs HA-only.** *Rec: HA-only first; direct source after a
   spike proves the printer side.*
8. **Auth for the admin page itself** is out of scope here but this feature raises
   its stakes. *Rec: file as a separate issue.*
9. **Secrets storage** on the boot partition is plain text. *Rec: accept for v1,
   mask in UI, document.*
10. **Scope of events**: goal scorer name in the `goal` event (arrives seconds
    later via `goal_detail`)? *Rec: v1 omits it, v2 adds `goal_detail` as its own
    event.*
