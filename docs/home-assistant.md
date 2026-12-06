# Home Assistant and the scoreboard

The board talks to Home Assistant (HA) over **MQTT**, through the same Mosquitto broker HA
already uses. This page is the how-to; the design and the reasons are in
[`integrations-design.md`](integrations-design.md).

Today (epic #654, first release) the direction is **in**: HA, or anything that can publish an MQTT
message, makes the board pop an alert. The board publishing events and sensors back to HA comes next
(#658, #659).

## 1. Get the board talking to your broker

1. **Run an MQTT broker.** In HA: Settings > Add-ons > Mosquitto broker, then add the MQTT
   integration. Make a login for the board (Settings > People > add a user, or a Mosquitto login).
2. **Put the broker in the board's config.** On the boot partition's `scoreboard.toml`:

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
| `availability` | from the board | `online` / `offline` (retained; `offline` is the last will) |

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

A sound with no upload plays the shipped ding; `none` is silent. Alert sounds are **not** silenced by
the goal-horn mute button. While an alert is showing, a **short press of the button dismisses it and
its sound, once**, without starting the horn mute; with nothing showing, a short press mutes the horn
as before. From HA, publish to `alert/dismiss` to clear one (`{"id": "bambu-print"}` for a named
alert, or an empty payload for whichever is showing).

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
the print's name is the text. To change the look or the sound, edit the profile on the board, not
the blueprint.

The state names the blueprint compares against (`finish`, `failed`, `pause`) are inputs, because they
come from the integration, not from this repo. They have not been checked against a real printer yet
(#663); if your printer reports other words, change the three inputs.

The same shape works for anything else: copy the blueprint, change the trigger, and publish to the same
topic with a different profile (a washing machine to `laundry`, a doorbell to `doorbell`).

## 5. Troubleshooting

- **Board status says `off (no broker set)`**: no `[mqtt] host`.
- **`disconnected from ... since ...`**: the broker is unreachable or refused the login; the board
  retries by itself (1-60 s backoff) and carries on as normal meanwhile. The journal has the reason:
  `journalctl -u scoreboard | grep MQTT`.
- **Nothing happens when you publish**: watch `scoreboard/<hostname>/alert/error` (HA: MQTT
  integration > Configure > Listen to a topic) for the reason, and check the topic spelling.
- **Alerts show but are silent**: the profile's `sound` is `none`, `[audio]` is off, or the USB audio
  device isn't set; Audio tab > Test sound.

Not yet verified on real hardware, a real broker or a real printer: tracked in #663.
