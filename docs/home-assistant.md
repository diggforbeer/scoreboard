# Home Assistant and the scoreboard

The board talks to Home Assistant (HA) over **MQTT**, through the same Mosquitto broker HA
already uses. This page is the how-to; the design and the reasons are in
[`integrations-design.md`](integrations-design.md).

The direction is both ways: HA, or anything that can publish an MQTT message, makes the board pop an
alert; the board tells HA when your team scores, a game ends and so on, and exposes a few sensors.

## 1. Get the board talking to your broker

1. **Run an MQTT broker.** In HA: Settings > Add-ons > Mosquitto broker, then add the MQTT
   integration. Make a login for the board (Settings > People > add a user, or a Mosquitto login).
2. **Put the broker in the board's config.** Easiest is the admin page's **Integrations** tab
   (broker, login, TLS, discovery, alert profiles, which events are sent, a "Send test alert" button
   and the last events sent). Or by hand, on the boot partition's `scoreboard.toml`:

   ```toml
   [mqtt]
   host = "homeassistant.local"   # or the broker's IP
   port = 1883                    # 8883 with tls = true
   username = "scoreboard"
   password = "..."
   ```

   An empty `host` means the feature is off and nothing runs. The credentials sit in that file in
   plain text, like the Wi-Fi password; the admin page's Board status shows only an `MQTT` line
   (`connected to homeassistant.local:1883 since ...`), never the login.
3. **Reflash if the board is older.** MQTT needs the `python3-paho-mqtt` package, which the in-app
   updater cannot install. A board flashed before this feature shows `MQTT: paho-mqtt is not
   installed`; flash a new image and everything else keeps working in the meantime.
4. **Find the board's topic.** It is `scoreboard/<hostname>/` (the board's `.local` name without
   `.local`, such as `scoreboard-a1b2`), or whatever `base_topic` you set.

Don't expose the broker to the internet. A minimal ACL for the board's login: read
`scoreboard/<hostname>/alert/#`, write `scoreboard/<hostname>/availability` and
`scoreboard/<hostname>/alert/error`.

## 2. Topics

| Topic (under `scoreboard/<hostname>/`) | Direction | Payload |
|---|---|---|
| `alert/set` | to the board | an alert, JSON (below) |
| `alert/dismiss` | to the board | empty, or `{"id": "..."}` |
| `alert/error` | from the board | `{"reason": "...", "id": "..."}` when a message was rejected |
| `tile/set` | to the board | a tile, JSON (section 3b) |
| `tile/clear` | to the board | empty (every tile), or `{"id": "..."}` |
| `tile/error` | from the board | `{"reason": "...", "id": "..."}` when a tile was rejected |
| `event/<name>` | from the board | an event, JSON (not retained) |
| `state/<name>` | from the board | a sensor value (retained) |
| `cmd/mute` | to the board | `ON` / `OFF` |
| `availability` | from the board | `online` / `offline` (retained; `offline` is the last will) |

### What appears in Home Assistant

With `[mqtt] discovery = true` (the default) the board announces itself on `homeassistant/...` and shows up
under Settings > Devices as **Scoreboard `<hostname>`** with:

- **Event entities** for each event the board sends (goal, opponent goal, touchdown, field goal, penalty,
  game start, intermission, final, streak, champion, alert shown, alert dismissed). Automations trigger on
  them; the event's attributes carry (every key of the board's JSON, `event_type` included) `team`, `lead`, `followed`, `score`, `opponent`... (`lead` is true when it is
  your lead team). `[integrations]` can switch events off or send only your lead team's.
- **Sensors**: `Scene` (what the panel is showing), `Brightness`, `Lead team game` (`none` / `pregame` / `live` /
  `final`, the hockey favourite's game today) and `Alert` (the text showing, else `none`).
- **Night mode** (binary sensor), **Goal horn muted** (a switch: turning it on mutes the horn like the button
  does), and a **Dismiss alert** button.

Events are moments, not states: they are not retained, and one that happens while the broker is down is dropped
rather than replayed later. States are retained and refreshed after every reconnect. Checked against a
real Home Assistant; the entity names above are the board's, so check Settings > Devices if one is missing.

Example: flash the lights when the Predators score, from the Goal event entity:

```yaml
triggers:
  - trigger: state
    entity_id: event.scoreboard_goal  # pick your board's "Goal" event entity
conditions:
  - "{{ trigger.to_state.attributes.lead }}"
actions:
  - action: light.turn_on
    target: {entity_id: light.living_room}
    data: {flash: long, color_name: yellow}
```

## 3. Sending an alert

From HA's Developer tools > Actions, or any automation:

```yaml
action: mqtt.publish
data:
  topic: scoreboard/scoreboard-a1b2/alert/set
  payload: '{"profile": "success", "title": "PRINT DONE", "text": "BENCHY"}'
```

Or from a shell: `mosquitto_pub -h homeassistant.local -u scoreboard -P ... -t scoreboard/scoreboard-a1b2/alert/set -m '{"text":"HELLO"}'`.

| Field | Notes |
|---|---|
| `text` | **Required.** Capitals, digits and a few marks; up to 22 characters. Anything else is cleaned or the message is rejected. |
| `title` | Optional lead-in, up to 16 characters. Shown before the text if both fit. |
| `profile` | The kind of alert (below). Unknown or missing means `default`. |
| `id` | Optional. A second alert with the same id replaces the first; also what `alert/dismiss` names. |
| `seconds` | Optional hold, clamped 2-15. |
| `ttl_seconds` | Optional. Dropped unseen after this long (default 120, so a "done" never pops in an hour late). |
| `icon`, `color` | Optional overrides from the fixed icon set / `#rrggbb`. |
| `source` | Optional free label. |

A bad field rejects the **whole** message and the board publishes why on `alert/error`. There is no
field for a sound: **the profile decides it**, so nothing that reaches the broker can play the
goal horn. The body is capped at 1 KB, the board takes at most 10 messages a minute, and at most 5
alerts wait their turn.

### How it looks

During a **live game** an alert is a one-line band along the bottom, so the score stays readable.
Anywhere else (the clock, idle screens, a final) it is a **full-screen card**. A goal, a penalty, the
three stars and the Wi-Fi screens are never covered; an alert waits for them to end.

### Profiles

A profile is a kind of alert: icon, colour, how long it stays, which sound, and whether it may
interrupt at night. Shipped: `default`, `info`, `success`, `warning`, `error`, `doorbell`. Add or
replace one in `scoreboard.toml`:

```toml
[[alerts.profiles]]
name = "laundry"
icon = "washer"        # check warning error info printer bell door washer heart star
color = "#40a0ff"
seconds = 6
sound = "laundry"      # none, ding, or a name whose upload is alert_laundry on the Audio tab
night_mode = false     # true = may show during the night-mode window
```

`icon = "custom"` uses a picture you upload for that profile: on the Integrations tab, each profile
has an "Upload an icon" box (PNG, JPEG, GIF or WebP, up to 1 MB). The board shrinks it to a 9x9
one-colour shape drawn in the profile's colour, as the shipped icons are, and shows a preview of
exactly that. A transparent background works best; an opaque picture keeps whatever differs from
its plain background. It is kept in `/var/lib/scoreboard/alert-icons/<profile>.txt`, so it survives
updates. A message can't ask for `custom`; only a profile has it.

A sound with no upload plays the shipped ding; `none` is silent. Alert sounds are **not** silenced by
the goal-horn mute button. While an alert is showing, a **short press of the button dismisses it and
its sound, once**, without starting the horn mute; with nothing showing, a short press mutes the horn
as before. From HA, publish to `alert/dismiss` to clear one (`{"id": "bambu-print"}` for a named
alert, or an empty payload for whichever is showing).

## 3b. Tiles: what is going on

An alert says something happened; a **tile** shows what is going on (a print at 62%, minutes left on the
washer). Publish to `tile/set` and keep re-sending; a tile whose source goes quiet disappears after its
`ttl_seconds`. Add `tiles` to the idle rotation (Idle screen config) to see them: the slot is shared
evenly between the live tiles and skipped when there are none.

```json
{"id": "bambu-progress", "label": "Print", "value": "62%", "progress": 62, "icon": "info", "ttl_seconds": 120}
```

`id` and `label` are required (label up to 16 characters, value 14, same letters as alerts); `progress`
is 0-100 (omit for no bar); `ttl_seconds` 5-3600 (default 120); `icon` and `color` as for alerts. The same
`id` replaces its tile in place. At most 8 tiles; a ninth id replaces the one that has waited longest.
A rejected message is answered on `tile/error`. `tile/clear` removes one tile or all.

## 4. A Bambu Lab printer

The board has no Bambu code. Home Assistant already knows your printer through the
[ha-bambulab](https://github.com/greghesp/ha-bambulab) integration; a blueprint turns its
print-status changes into alerts:

1. Install ha-bambulab (HACS) and add your printer.
2. Import [`home-assistant/bambu_print_alerts.yaml`](home-assistant/bambu_print_alerts.yaml) as a
   blueprint (Settings > Automations > Blueprints > Import, or copy the file into
   `config/blueprints/automation/`).
3. Create an automation from it: pick the printer's **Print status** and **Task name** sensors and
   enter the board's topic (`scoreboard/<hostname>`).

Finished prints become a green `success` alert, failures a red `error`, pauses an amber `warning`;
the print's name is the text (characters the panel can't draw, such as `_` and brackets, become spaces;
if you imported the blueprint before this, import it again). To change the look or the sound, edit the profile on the board, not
the blueprint.

The state names the blueprint compares against (`finish`, `failed`, `pause`) are inputs, because they
come from the integration, not from this repo. They match the **Print status** sensor's options on a real
A1 mini (checked 2026-12-06): `idle`, `init`, `slicing`, `prepare`, `running`, `pause`, `finish`,
`failed`, `offline`, `unknown`. If your printer reports other words, change the three inputs.

A print starting is `prepare` (or `slicing`/`init`) to `running`, and a resume is `pause` to `running`.
The blueprint does not alert on those; an automation of your own can publish an `info` alert for them.
Leave `offline` and `unknown` out of its `from` list, so the printer reconnecting mid-print is not
announced as a new print. The topic is the board's base topic exactly as its MQTT status shows it (it
is `scoreboard` when the Topic base field says so, else `scoreboard/<hostname>`).

The same shape works for anything else: copy the blueprint, change the trigger, and publish to the same
topic with a different profile (a washing machine to `laundry`, a doorbell to `doorbell`).

### Progress while it prints

[`home-assistant/bambu_print_progress.yaml`](home-assistant/bambu_print_progress.yaml) is a second
blueprint that keeps a tile (section 3b) up to date: `PRINTING`, `22% 2H 55M` and a progress bar. Import
it the same way, then pick the **Print status**, **Print progress** and **Remaining time** sensors and
enter the board's topic. Add `tiles` to the idle rotation to see it. It re-sends every minute while the
printer is preparing, running or paused, and removes the tile when the print ends.

## 5. Troubleshooting

- **Board status says `off (no broker set)`**: no `[mqtt] host`.
- **`disconnected from ... since ...`**: the broker is unreachable or refused the login; the board
  retries by itself (1-60 s backoff) and carries on as normal meanwhile. The journal has the reason:
  `journalctl -u scoreboard | grep MQTT`.
- **Home Assistant never shows the device**: listen to `#` in HA's MQTT page and read the topic of a
  `.../config` message. It must start with `homeassistant/` (the **Discovery prefix** field); a stray
  `:8123` or a trailing slash there publishes the config where HA does not look. Also use the broker's IP
  address, not `homeassistant.local`, if the board cannot resolve mDNS names (`getent hosts <name>`).
- **Nothing happens when you publish**: watch `scoreboard/<hostname>/alert/error` (HA: MQTT
  integration > Configure > Listen to a topic) for the reason, and check the topic spelling.
- **Alerts show but are silent**: the profile's `sound` is `none`, `[audio]` is off, or the USB audio
  device isn't set; Audio tab > Test sound.

Verified on a real board with a real broker, Home Assistant and Bambu printer.
