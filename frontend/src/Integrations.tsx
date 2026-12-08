import { useEffect, useRef, useState } from 'react'

import { TYPING_DELAY_MS } from './autosave'

// The Integrations tab (#660, epic #654): the MQTT broker, the alert profiles, the event switches
// and a log of what the board last sent. The server sends one `integrations` message; each card
// autosaves its own slice (`mqtt`, `alerts`, `integrations`) like every other section.

export interface MqttConfig {
  enabled: boolean
  host: string
  port: number
  username: string
  tls: boolean
  discovery: boolean
  discovery_prefix: string
  base_topic: string
  /** The server never sends the password, only whether one is set. */
  password_set?: boolean
  /** Typed here, sent only when non-empty; the echo after a save clears it. */
  password?: string
  clear_password?: boolean
}

export interface EventsConfig {
  enabled: boolean
  lead_only: boolean
  disabled: string[]
}

export interface AlertProfile {
  name: string
  icon: string
  /** `#rrggbb` */
  color: string
  seconds: number
  sound: string
  night_mode: boolean
  /** Added by the server for display; ignored on save. */
  shipped?: boolean
  custom?: boolean
}

export interface AlertsConfig {
  enabled: boolean
  profiles: AlertProfile[]
}

export interface IntegrationsData {
  mqtt: MqttConfig
  events: EventsConfig
  alerts: AlertsConfig
  live: IntegrationsLive
}

export interface RecentEvent {
  event?: string
  id?: string
  ts?: string
  sent?: boolean
  [key: string]: unknown
}

export interface IntegrationsLive {
  mqtt_status: string
  recent: RecentEvent[]
}

export interface IntegrationsAvailable {
  events: string[]
  icons: string[]
  /** Uploaded icons by profile name: nine rows of `#` (lit) and `.` (dark). */
  custom_icons: Record<string, string[]>
  seconds: [number, number]
  profiles_max: number
  text_max: number
  title_max: number
}

export const NO_INTEGRATIONS: IntegrationsAvailable = {
  events: [],
  icons: ['info'],
  custom_icons: {},
  seconds: [2, 15],
  profiles_max: 16,
  text_max: 22,
  title_max: 16,
}

interface Section<T> {
  edit(value: T, delayMs?: number, field?: string, invalid?: boolean): void
  flush(): void
  clearInvalid(): void
}

const EVENT_LABELS: Record<string, string> = {
  goal: 'Goal (your team)',
  opponent_goal: 'Goal against your team',
  touchdown: 'Touchdown',
  field_goal: 'Field goal',
  penalty: 'Penalty',
  game_start: 'Game start',
  intermission: 'Intermission',
  final: 'Final',
  streak: 'Streak',
  champion: 'National champion',
  alert_shown: 'Alert shown',
  alert_dismissed: 'Alert dismissed',
}

const PROFILE_NAME = /^[a-z0-9_]{1,20}$/

function formatTime(ts: string | undefined): string {
  if (!ts) return ''
  const when = new Date(ts)
  return Number.isNaN(when.getTime()) ? ts : when.toLocaleTimeString()
}

function stripForSave(profile: AlertProfile): AlertProfile {
  const { shipped: _shipped, custom: _custom, ...rest } = profile
  return rest as AlertProfile
}

type HornMsg = { team: string; text: string; ok: boolean } | null

export function IntegrationsTab({
  mqtt,
  mqttSection,
  events,
  eventsSection,
  alerts,
  alertsSection,
  available,
  live,
  uploadedSounds,
  soundMessage,
  onUploadSound,
  onPreviewSound,
  previewBusy,
  previewMessage,
  onSendTest,
  testMessage,
  onUploadIcon,
  onRemoveIcon,
  iconMessage,
  iconSaved,
}: {
  mqtt: MqttConfig | null
  mqttSection: Section<MqttConfig>
  events: EventsConfig | null
  eventsSection: Section<EventsConfig>
  alerts: AlertsConfig | null
  alertsSection: Section<AlertsConfig>
  available: IntegrationsAvailable
  live: IntegrationsLive
  /** Sound slugs with an upload (`alert_<slug>` on the Audio tab). */
  uploadedSounds: string[]
  soundMessage: { text: string; ok: boolean } | null
  onUploadSound: (slug: string, file: File) => void
  /** Play a profile's sound on the board (`ding` or an uploaded slug). */
  onPreviewSound: (sound: string) => void
  previewBusy: string | null
  previewMessage: HornMsg
  onSendTest: (fields: { profile: string; title: string; text: string }) => void
  testMessage: { text: string; ok: boolean } | null
  onUploadIcon: (slug: string, file: File) => void
  onRemoveIcon: (slug: string) => void
  iconMessage: { text: string; ok: boolean } | null
  /** Bumps each time the board stored an uploaded icon, naming its profile. */
  iconSaved: { profile: string; n: number } | null
}) {
  return (
    <>
      <p className="text-body-secondary small">
        Link the board to Home Assistant (or any MQTT broker): alerts come in, and goals, finals and
        the board's state go out. See <code>docs/home-assistant.md</code> for the topics and an
        example automation.
      </p>
      {mqtt ? <MqttCard value={mqtt} section={mqttSection} status={live.mqtt_status} /> : null}
      {alerts ? (
        <AlertsCard
          value={alerts}
          section={alertsSection}
          available={available}
          uploadedSounds={uploadedSounds}
          soundMessage={soundMessage}
          onUploadSound={onUploadSound}
          onPreviewSound={onPreviewSound}
          previewBusy={previewBusy}
          previewMessage={previewMessage}
          onSendTest={onSendTest}
          testMessage={testMessage}
          onUploadIcon={onUploadIcon}
          onRemoveIcon={onRemoveIcon}
          iconMessage={iconMessage}
          iconSaved={iconSaved}
        />
      ) : null}
      {events ? (
        <EventsCard value={events} section={eventsSection} available={available} live={live} />
      ) : null}
      {!mqtt && !alerts && !events && (
        <p className="text-body-secondary">waiting for server...</p>
      )}
    </>
  )
}

function MqttCard({
  value,
  section,
  status,
}: {
  value: MqttConfig
  section: Section<MqttConfig>
  status: string
}) {
  const typed = (patch: Partial<MqttConfig>, field: string, invalid = false) =>
    section.edit({ ...value, ...patch }, TYPING_DELAY_MS, field, invalid)
  const portText = String(value.port)
  return (
    <div className="card mb-4" id="mqtt-card">
      <div className="card-body">
        <h2 className="card-title h5">MQTT broker</h2>
        <p className="small mb-3" id="mqtt-status">
          <span className="text-body-secondary">Status: </span>
          {status || '(not available)'}
        </p>
        <form onSubmit={(e) => { e.preventDefault(); section.flush() }}>
          <div className="form-check form-switch mb-3">
            <input
              className="form-check-input"
              type="checkbox"
              role="switch"
              id="mqtt-enabled"
              checked={value.enabled}
              onChange={(e) => section.edit({ ...value, enabled: e.target.checked })}
            />
            <label className="form-check-label" htmlFor="mqtt-enabled">
              Connect (needs a broker host; with none the board stays off MQTT)
            </label>
          </div>
          <div className="row g-3">
            <div className="col-md-6">
              <label className="form-label" htmlFor="mqtt-host">Broker host</label>
              <input
                className="form-control"
                id="mqtt-host"
                type="text"
                placeholder="homeassistant.local"
                value={value.host}
                onChange={(e) => typed({ host: e.target.value }, 'mqtt-host')}
                onBlur={section.flush}
              />
            </div>
            <div className="col-md-3">
              <label className="form-label" htmlFor="mqtt-port">Port</label>
              <input
                className="form-control"
                id="mqtt-port"
                type="number"
                min={1}
                max={65535}
                value={portText}
                onChange={(e) => {
                  const n = Number(e.target.value)
                  typed(
                    { port: n },
                    'mqtt-port',
                    e.target.value === '' || !Number.isInteger(n) || n < 1 || n > 65535,
                  )
                }}
                onBlur={section.flush}
              />
            </div>
            <div className="col-md-3 d-flex align-items-end">
              <div className="form-check">
                <input
                  className="form-check-input"
                  type="checkbox"
                  id="mqtt-tls"
                  checked={value.tls}
                  onChange={(e) => section.edit({ ...value, tls: e.target.checked })}
                />
                <label className="form-check-label" htmlFor="mqtt-tls">TLS</label>
              </div>
            </div>
            <div className="col-md-6">
              <label className="form-label" htmlFor="mqtt-username">User name</label>
              <input
                className="form-control"
                id="mqtt-username"
                type="text"
                autoComplete="off"
                value={value.username}
                onChange={(e) => typed({ username: e.target.value }, 'mqtt-username')}
                onBlur={section.flush}
              />
            </div>
            <div className="col-md-6">
              <label className="form-label" htmlFor="mqtt-password">
                Password {value.password_set ? '(set; type to replace)' : '(none)'}
              </label>
              <div className="input-group">
                <input
                  className="form-control"
                  id="mqtt-password"
                  type="password"
                  autoComplete="new-password"
                  value={value.password ?? ''}
                  onChange={(e) =>
                    typed({ password: e.target.value, clear_password: false }, 'mqtt-password')
                  }
                  onBlur={section.flush}
                />
                {value.password_set && (
                  <button
                    type="button"
                    className="btn btn-outline-danger"
                    id="mqtt-clear-password"
                    onClick={() =>
                      section.edit({ ...value, password: '', clear_password: true })
                    }
                  >
                    Clear
                  </button>
                )}
              </div>
              <div className="form-text">
                The password is stored on the board and never shown again.
              </div>
            </div>
          </div>
          <hr />
          <div className="form-check form-switch mb-3">
            <input
              className="form-check-input"
              type="checkbox"
              role="switch"
              id="mqtt-discovery"
              checked={value.discovery}
              onChange={(e) => section.edit({ ...value, discovery: e.target.checked })}
            />
            <label className="form-check-label" htmlFor="mqtt-discovery">
              Appear in Home Assistant by itself (MQTT discovery)
            </label>
          </div>
          <div className="row g-3">
            <div className="col-md-6">
              <label className="form-label" htmlFor="mqtt-discovery-prefix">Discovery prefix</label>
              <input
                className="form-control"
                id="mqtt-discovery-prefix"
                type="text"
                value={value.discovery_prefix}
                onChange={(e) => typed({ discovery_prefix: e.target.value }, 'mqtt-prefix')}
                onBlur={section.flush}
              />
            </div>
            <div className="col-md-6">
              <label className="form-label" htmlFor="mqtt-base-topic">
                Topic base (blank for <code>scoreboard/&lt;name&gt;</code>)
              </label>
              <input
                className="form-control"
                id="mqtt-base-topic"
                type="text"
                value={value.base_topic}
                onChange={(e) => typed({ base_topic: e.target.value }, 'mqtt-base')}
                onBlur={section.flush}
              />
            </div>
          </div>
        </form>
      </div>
    </div>
  )
}

/** The sound slot a profile's sound plays from (matches the Audio tab's keys). */
function soundKey(sound: string): string {
  return sound === 'ding' ? 'ding' : `alert_${sound}`
}

/** The uploaded icon as the board will draw it: a 9x9 grid of lit and dark pixels. */
function IconPreview({ rows, color, name }: { rows?: string[]; color: string; name: string }) {
  if (!rows) return null
  return (
    <div
      id={`alerts-icon-preview-${name}`}
      role="img"
      aria-label={`Uploaded icon for ${name}`}
      style={{
        display: 'grid',
        gridTemplateColumns: 'repeat(9, 7px)',
        gap: 1,
        background: '#000',
        padding: 3,
      }}
    >
      {rows.flatMap((row, y) =>
        [...row].map((ch, x) => (
          <span
            key={`${y}-${x}`}
            style={{ width: 7, height: 7, background: ch === '#' ? color : '#1a1a1a' }}
          />
        )),
      )}
    </div>
  )
}

function AlertsCard({
  value,
  section,
  available,
  uploadedSounds,
  soundMessage,
  onUploadSound,
  onPreviewSound,
  previewBusy,
  previewMessage,
  onSendTest,
  testMessage,
  onUploadIcon,
  onRemoveIcon,
  iconMessage,
  iconSaved,
}: {
  value: AlertsConfig
  section: Section<AlertsConfig>
  available: IntegrationsAvailable
  uploadedSounds: string[]
  soundMessage: { text: string; ok: boolean } | null
  onUploadSound: (slug: string, file: File) => void
  onPreviewSound: (sound: string) => void
  previewBusy: string | null
  previewMessage: HornMsg
  onSendTest: (fields: { profile: string; title: string; text: string }) => void
  testMessage: { text: string; ok: boolean } | null
  onUploadIcon: (slug: string, file: File) => void
  onRemoveIcon: (slug: string) => void
  iconMessage: { text: string; ok: boolean } | null
  iconSaved: { profile: string; n: number } | null
}) {
  const [low, high] = available.seconds
  const [testProfile, setTestProfile] = useState('default')
  const [testTitle, setTestTitle] = useState('')
  const [testText, setTestText] = useState('TEST ALERT')
  const [newName, setNewName] = useState('')
  const rows = value.profiles
  const full = rows.length >= available.profiles_max
  const soundChoices = ['none', 'ding', ...uploadedSounds]

  const save = (profiles: AlertProfile[], delayMs = 0, field?: string, invalid?: boolean) =>
    section.edit({ ...value, profiles: profiles.map(stripForSave) }, delayMs, field, invalid)
  const change = (i: number, patch: Partial<AlertProfile>, delayMs = 0, field?: string, invalid?: boolean) =>
    save(rows.map((row, j) => (j === i ? { ...row, ...patch } : row)), delayMs, field, invalid)
  // A freshly uploaded icon is selected for its profile (the page can't know the file is stored
  // until the board says so); later renders of the same upload are ignored.
  const seenIcon = useRef(iconSaved?.n ?? 0)
  useEffect(() => {
    if (!iconSaved || iconSaved.n === seenIcon.current) return
    seenIcon.current = iconSaved.n
    const i = rows.findIndex((r) => r.name === iconSaved.profile)
    if (i >= 0 && rows[i].icon !== 'custom') change(i, { icon: 'custom' })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [iconSaved])

  // Removing a row you wrote restores the shipped profile of that name, if there is one.
  const remove = (i: number) => {
    section.clearInvalid()
    save(rows.filter((_, j) => j !== i))
  }
  const nameOk = PROFILE_NAME.test(newName) && !rows.some((r) => r.name === newName)
  const add = () => {
    if (!nameOk || full) return
    save([
      ...rows,
      { name: newName, icon: 'info', color: '#50a0ff', seconds: 4, sound: 'ding', night_mode: false },
    ])
    setNewName('')
  }

  return (
    <div className="card mb-4" id="alerts-card">
      <div className="card-body">
        <h2 className="card-title h5">Alerts</h2>
        <p className="text-body-secondary small">
          A message sent to the board names a profile; its icon, colour, time and sound come from
          here, so a sender can never pick a sound. A profile you edit replaces the shipped one of
          the same name.
        </p>
        <div className="form-check form-switch mb-3">
          <input
            className="form-check-input"
            type="checkbox"
            role="switch"
            id="alerts-enabled"
            checked={value.enabled}
            onChange={(e) => section.edit({ ...value, enabled: e.target.checked })}
          />
          <label className="form-check-label" htmlFor="alerts-enabled">
            Show alerts on the panel
          </label>
        </div>

        <ul className="list-group mb-3" id="alerts-profiles">
          {rows.map((p, i) => (
            <li className="list-group-item" key={p.name}>
              <div className="d-flex flex-wrap align-items-center gap-2 mb-2">
                <strong>{p.name}</strong>
                <span className="badge text-bg-secondary">
                  {p.custom ? (p.shipped ? 'edited' : 'yours') : 'shipped'}
                </span>
                {p.custom && (
                  <button
                    type="button"
                    className="btn btn-sm btn-outline-danger ms-auto"
                    id={`alerts-remove-${p.name}`}
                    onClick={() => remove(i)}
                  >
                    {p.shipped ? 'Restore shipped' : 'Remove'}
                  </button>
                )}
              </div>
              <div className="row g-2 align-items-end">
                <div className="col-6 col-md-2">
                  <label className="form-label small mb-1" htmlFor={`alerts-icon-${p.name}`}>Icon</label>
                  <select
                    className="form-select form-select-sm"
                    id={`alerts-icon-${p.name}`}
                    value={p.icon}
                    onChange={(e) => change(i, { icon: e.target.value })}
                  >
                    {available.icons.map((icon) => (
                      <option key={icon} value={icon}>{icon}</option>
                    ))}
                    {(available.custom_icons[p.name] || p.icon === 'custom') && (
                      <option value="custom">custom (uploaded)</option>
                    )}
                  </select>
                </div>
                <div className="col-6 col-md-2">
                  <label className="form-label small mb-1" htmlFor={`alerts-color-${p.name}`}>Colour</label>
                  <input
                    className="form-control form-control-sm form-control-color"
                    id={`alerts-color-${p.name}`}
                    type="color"
                    value={p.color}
                    onChange={(e) => change(i, { color: e.target.value }, TYPING_DELAY_MS)}
                    onBlur={section.flush}
                  />
                </div>
                <div className="col-6 col-md-2">
                  <label className="form-label small mb-1" htmlFor={`alerts-seconds-${p.name}`}>
                    Seconds
                  </label>
                  <input
                    className="form-control form-control-sm"
                    id={`alerts-seconds-${p.name}`}
                    type="number"
                    min={low}
                    max={high}
                    step={0.5}
                    value={p.seconds}
                    onChange={(e) => {
                      const n = Number(e.target.value)
                      change(
                        i,
                        { seconds: n },
                        TYPING_DELAY_MS,
                        `alerts-seconds-${p.name}`,
                        e.target.value === '' || Number.isNaN(n) || n < low || n > high,
                      )
                    }}
                    onBlur={section.flush}
                  />
                </div>
                <div className="col-6 col-md-3">
                  <label className="form-label small mb-1" htmlFor={`alerts-sound-${p.name}`}>Sound</label>
                  <select
                    className="form-select form-select-sm"
                    id={`alerts-sound-${p.name}`}
                    value={p.sound}
                    onChange={(e) => change(i, { sound: e.target.value })}
                  >
                    {(soundChoices.includes(p.sound) ? soundChoices : [...soundChoices, p.sound]).map(
                      (s) => (
                        <option key={s} value={s}>
                          {s === 'none' ? 'silent' : s === 'ding' ? 'ding (shipped)' : `${s} (uploaded)`}
                        </option>
                      ),
                    )}
                  </select>
                  {p.sound !== 'none' && (
                    <div className="mt-1">
                      <button
                        type="button"
                        className="btn btn-outline-secondary btn-sm"
                        id={`alerts-preview-${p.name}`}
                        disabled={previewBusy === soundKey(p.sound)}
                        onClick={() => onPreviewSound(p.sound)}
                      >
                        Preview sound
                      </button>
                      {previewMessage?.team === soundKey(p.sound) && (
                        <span
                          className={`small ms-2 ${previewMessage.ok ? 'text-success' : 'text-danger'}`}
                        >
                          {previewMessage.text}
                        </span>
                      )}
                    </div>
                  )}
                </div>
                <div className="col-12 col-md-3">
                  <div className="form-check">
                    <input
                      className="form-check-input"
                      type="checkbox"
                      id={`alerts-night-${p.name}`}
                      checked={p.night_mode}
                      onChange={(e) => change(i, { night_mode: e.target.checked })}
                    />
                    <label className="form-check-label small" htmlFor={`alerts-night-${p.name}`}>
                      Show during night mode
                    </label>
                  </div>
                </div>
              </div>
              <div className="mt-2 d-flex align-items-end gap-3 flex-wrap">
                <IconPreview rows={available.custom_icons[p.name]} color={p.color} name={p.name} />
                <div className="flex-grow-1">
                  <label className="form-label small mb-1" htmlFor={`alerts-icon-upload-${p.name}`}>
                    Upload an icon for {p.name} (PNG, JPEG, GIF or WebP)
                  </label>
                  <input
                    className="form-control form-control-sm"
                    id={`alerts-icon-upload-${p.name}`}
                    type="file"
                    accept="image/*"
                    onChange={(e) => {
                      const file = e.target.files?.[0]
                      if (file) onUploadIcon(p.name, file)
                      e.target.value = ''
                    }}
                  />
                  <div className="form-text">
                    Shrunk to a 9x9 one-colour shape in the profile's colour: a picture with a
                    transparent background works best, or a dark shape on a plain one.
                  </div>
                </div>
                {available.custom_icons[p.name] && (
                  <button
                    type="button"
                    className="btn btn-sm btn-outline-secondary"
                    id={`alerts-icon-remove-${p.name}`}
                    onClick={() => onRemoveIcon(p.name)}
                  >
                    Remove icon
                  </button>
                )}
              </div>
              <div className="mt-2">
                <label className="form-label small mb-1" htmlFor={`alerts-upload-${p.name}`}>
                  Upload a sound for {p.name} (WAV or MP3)
                </label>
                <input
                  className="form-control form-control-sm"
                  id={`alerts-upload-${p.name}`}
                  type="file"
                  accept=".wav,.mp3,audio/*"
                  onChange={(e) => {
                    const file = e.target.files?.[0]
                    if (file) onUploadSound(p.name, file)
                    e.target.value = ''
                  }}
                />
              </div>
            </li>
          ))}
        </ul>
        {iconMessage && (
          <p className={`small ${iconMessage.ok ? 'text-success' : 'text-danger'}`} id="alerts-icon-message">
            {iconMessage.text}
          </p>
        )}
        {soundMessage && (
          <p className={`small ${soundMessage.ok ? 'text-success' : 'text-danger'}`} id="alerts-sound-message">
            {soundMessage.text}
          </p>
        )}

        <div className="row g-2 align-items-end mb-4">
          <div className="col-md-5">
            <label className="form-label small mb-1" htmlFor="alerts-new-name">New profile name</label>
            <input
              className="form-control form-control-sm"
              id="alerts-new-name"
              type="text"
              maxLength={20}
              placeholder="lowercase letters, digits, _"
              value={newName}
              onChange={(e) => setNewName(e.target.value.toLowerCase())}
            />
          </div>
          <div className="col-auto">
            <button
              type="button"
              className="btn btn-sm btn-outline-primary"
              id="alerts-add-button"
              disabled={!nameOk || full}
              onClick={add}
            >
              {full ? `Full (${available.profiles_max})` : 'Add profile'}
            </button>
          </div>
        </div>

        <h3 className="h6">Send a test alert</h3>
        <div className="row g-2 align-items-end">
          <div className="col-md-3">
            <label className="form-label small mb-1" htmlFor="alerts-test-profile">Profile</label>
            <select
              className="form-select form-select-sm"
              id="alerts-test-profile"
              value={testProfile}
              onChange={(e) => setTestProfile(e.target.value)}
            >
              {rows.map((p) => (
                <option key={p.name} value={p.name}>{p.name}</option>
              ))}
            </select>
          </div>
          <div className="col-md-3">
            <label className="form-label small mb-1" htmlFor="alerts-test-title">Title (optional)</label>
            <input
              className="form-control form-control-sm"
              id="alerts-test-title"
              type="text"
              maxLength={available.title_max}
              value={testTitle}
              onChange={(e) => setTestTitle(e.target.value)}
            />
          </div>
          <div className="col-md-4">
            <label className="form-label small mb-1" htmlFor="alerts-test-text">Text</label>
            <input
              className="form-control form-control-sm"
              id="alerts-test-text"
              type="text"
              maxLength={available.text_max}
              value={testText}
              onChange={(e) => setTestText(e.target.value)}
            />
          </div>
          <div className="col-auto">
            <button
              type="button"
              className="btn btn-sm btn-primary"
              id="alerts-test-send"
              disabled={testText.trim() === ''}
              onClick={() => onSendTest({ profile: testProfile, title: testTitle, text: testText })}
            >
              Send
            </button>
          </div>
        </div>
        {testMessage && (
          <p className={`small mt-2 mb-0 ${testMessage.ok ? 'text-success' : 'text-danger'}`} id="alerts-test-message">
            {testMessage.text}
          </p>
        )}
      </div>
    </div>
  )
}

function EventsCard({
  value,
  section,
  available,
  live,
}: {
  value: EventsConfig
  section: Section<EventsConfig>
  available: IntegrationsAvailable
  live: IntegrationsLive
}) {
  const off = new Set(value.disabled)
  const toggle = (name: string, on: boolean) => {
    const next = new Set(off)
    if (on) next.delete(name)
    else next.add(name)
    section.edit({ ...value, disabled: available.events.filter((n) => next.has(n)) })
  }
  return (
    <div className="card mb-4" id="events-card">
      <div className="card-body">
        <h2 className="card-title h5">Events sent to Home Assistant</h2>
        <p className="text-body-secondary small">
          Each one is published once, when it happens (not kept by the broker). An event is dropped,
          not queued, while the broker is down. The horn mute button does not silence them.
        </p>
        <div className="form-check form-switch mb-2">
          <input
            className="form-check-input"
            type="checkbox"
            role="switch"
            id="events-enabled"
            checked={value.enabled}
            onChange={(e) => section.edit({ ...value, enabled: e.target.checked })}
          />
          <label className="form-check-label" htmlFor="events-enabled">Send events</label>
        </div>
        <div className="form-check mb-3">
          <input
            className="form-check-input"
            type="checkbox"
            id="events-lead-only"
            checked={value.lead_only}
            disabled={!value.enabled}
            onChange={(e) => section.edit({ ...value, lead_only: e.target.checked })}
          />
          <label className="form-check-label" htmlFor="events-lead-only">
            Only your top team's events (otherwise Home Assistant can filter on <code>lead</code>)
          </label>
        </div>
        <div className="row row-cols-1 row-cols-md-2 g-1 mb-4">
          {available.events.map((name) => (
            <div className="col" key={name}>
              <div className="form-check">
                <input
                  className="form-check-input"
                  type="checkbox"
                  id={`events-${name}`}
                  checked={!off.has(name)}
                  disabled={!value.enabled}
                  onChange={(e) => toggle(name, e.target.checked)}
                />
                <label className="form-check-label" htmlFor={`events-${name}`}>
                  {EVENT_LABELS[name] ?? name}
                </label>
              </div>
            </div>
          ))}
        </div>

        <h3 className="h6">Recently sent</h3>
        {live.recent.length === 0 ? (
          <p className="text-body-secondary small mb-0" id="events-recent-empty">
            Nothing since the board started.
          </p>
        ) : (
          <ul className="list-group list-group-flush small" id="events-recent">
            {live.recent.map((e, i) => (
              <li className="list-group-item px-0 d-flex gap-3" key={`${e.id ?? i}`}>
                <span className="text-body-secondary">{formatTime(e.ts)}</span>
                <strong>{String(e.event ?? '')}</strong>
                <span className="text-body-secondary">
                  {e.sent === false ? 'not sent (broker down or filtered)' : 'sent'}
                </span>
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  )
}
