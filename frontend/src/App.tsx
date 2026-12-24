import { useEffect, useRef, useState } from 'react'

import { TYPING_DELAY_MS, useAutosave } from './autosave'
import { LiveView, type PanelFrame } from './LiveView'
import { AutosaveToast } from './AutosaveToast'
import {
  IntegrationsTab,
  NO_INTEGRATIONS,
  type AlertsConfig,
  type EventsConfig,
  type IntegrationsAvailable,
  type IntegrationsData,
  type IntegrationsLive,
  type MqttConfig,
} from './Integrations'

// Python admin server (scoreboard.admin_server) -- one port serves both
// this page's own production build and its WebSocket (#178 story 10); in
// local dev, run it separately alongside the Vite dev server:
// `python -m scoreboard.admin_server`. See its own docstring for the
// message protocol and what's been ported over so far.
//
// A real, shipped bug (found live against the actual board, not caught by
// any local verification): this used to be hardcoded to
// 'ws://localhost:8765/' unconditionally. That's only ever correct when
// the browser and the server happen to be the same machine -- true for
// every local-dev check this project's own testing did (Vite on 5173,
// admin_server.py on 8765, both on localhost), and also true, by pure
// coincidence, whenever *this dev machine's own* leftover local
// admin_server.py instance is still running -- which is exactly how this
// slipped through every "verified against the real board" check: the
// browser silently connected to that stray localhost:8765 process
// instead of the board's own server, showing whatever *that* process's
// state happened to be (whatever team was last set in local testing, an
// empty "no live app" snapshot from dev mode) rather than erroring
// loudly. On a real device, opened from a real remote browser with
// nothing coincidentally listening on that port, this would just fail to
// connect outright. In production (the built page served by
// admin_server.py itself, story 10's whole "one port serves both" point)
// the WebSocket must be derived from wherever the page was actually
// loaded from. import.meta.env.DEV (true only under `npm run dev`) keeps
// local dev's own two-port split (Vite on 5173, admin_server.py fixed at
// 8765) working exactly as before.
const WS_URL = import.meta.env.DEV
  ? 'ws://localhost:8765/'
  : `${window.location.protocol === 'https:' ? 'wss' : 'ws'}://${window.location.host}/`

// Mirrors config.py's VALID_ROTATION_SCREENS -- hardcoded here rather than
// asked of the server, same "one section's worth of evidence isn't enough
// to generalise yet" call the backend docstring makes.
const ROTATION_SCREENS = [
  'countdown_preview',
  'standings',
  'clock',
  'matchup',
  'top_west',
  'top_east',
  'division',
  'wildcard',
  'leaders',
  'holiday',
  'scores_grid',
  'address',
  'dates',
  'stocks',
  'tiles',
] as const
// The screens that belong to no sport (config.py's SHARED_SCREENS): either sport shows them.
const SHARED_ROTATION_SCREENS = ['clock', 'dates', 'stocks', 'tiles'] as const
const HOCKEY_ROTATION_SCREENS = ROTATION_SCREENS.filter(
  (screen) => !(SHARED_ROTATION_SCREENS as readonly string[]).includes(screen),
)
// The football screens the same list can hold (config.py's FOOTBALL_SCREENS); the clock is shared.
const FOOTBALL_ROTATION_SCREENS = ['fb_preview', 'fb_standings', 'fb_week', 'fb_schedule'] as const
// The college football screens (config.py's COLLEGE_SCREENS): their own names, and a turn of their
// own beside the NFL's. One not built yet is skipped by the board.
const COLLEGE_ROTATION_SCREENS = [
  'cfb_preview',
  'cfb_ap',
  'cfb_cfp',
  'cfb_conference',
  'cfb_week',
  'cfb_schedule',
  'cfb_scores',
  'cfb_bowls',
  'cfb_rivalries',
] as const
// One cached thing on the Cache tab (cache_view.py): what it is, how old, and its data.
interface CacheItem {
  key: string
  sport: 'hockey' | 'football'
  label: string
  age_seconds: number | null
  summary: string
  data: string
  truncated: boolean
  clearable: boolean
}

function ageLabel(seconds: number | null): string {
  if (seconds === null) return 'live'
  if (seconds < 90) return `${Math.round(seconds)}s old`
  if (seconds < 5400) return `${Math.round(seconds / 60)} min old`
  return `${(seconds / 3600).toFixed(1)} h old`
}

const ROTATION_MAX_ROWS = 20
// Mirrors admin_server.py's HORN_MAX_BYTES; the server re-checks.
const ALERT_ICON_MAX_BYTES = 1024 * 1024
const HORN_MAX_BYTES = 16 * 1024 * 1024

// Abbreviations match display/teams.py's TEAM_COLORS keys exactly -- the
// only place this project otherwise enumerates every team. Full names are
// for this dropdown's own readability; the value saved is still just the
// 3-letter abbreviation config.py has always expected. Sorted by name.
const HOCKEY_TEAMS = [
  ['ANA', 'Anaheim Ducks'],
  ['BOS', 'Boston Bruins'],
  ['BUF', 'Buffalo Sabres'],
  ['CGY', 'Calgary Flames'],
  ['CAR', 'Carolina Hurricanes'],
  ['CHI', 'Chicago Blackhawks'],
  ['COL', 'Colorado Avalanche'],
  ['CBJ', 'Columbus Blue Jackets'],
  ['DAL', 'Dallas Stars'],
  ['DET', 'Detroit Red Wings'],
  ['EDM', 'Edmonton Oilers'],
  ['FLA', 'Florida Panthers'],
  ['LAK', 'Los Angeles Kings'],
  ['MIN', 'Minnesota Wild'],
  ['MTL', 'Montreal Canadiens'],
  ['NSH', 'Nashville Predators'],
  ['NJD', 'New Jersey Devils'],
  ['NYI', 'New York Islanders'],
  ['NYR', 'New York Rangers'],
  ['OTT', 'Ottawa Senators'],
  ['PHI', 'Philadelphia Flyers'],
  ['PIT', 'Pittsburgh Penguins'],
  ['SJS', 'San Jose Sharks'],
  ['SEA', 'Seattle Kraken'],
  ['STL', 'St. Louis Blues'],
  ['TBL', 'Tampa Bay Lightning'],
  ['TOR', 'Toronto Maple Leafs'],
  ['UTA', 'Utah Mammoth'],
  ['VAN', 'Vancouver Canucks'],
  ['VGK', 'Vegas Golden Knights'],
  ['WSH', 'Washington Capitals'],
  ['WPG', 'Winnipeg Jets'],
] as const

// Common US timezones only, per the owner's request -- not every IANA zone.
// scoreboard.timezone accepts any IANA name, so a config already set to
// something outside this list is added as an extra option rather than
// silently dropped (see the Scoreboard form below).
const US_TIMEZONES = [
  ['America/New_York', 'Eastern (America/New_York)'],
  ['America/Chicago', 'Central (America/Chicago)'],
  ['America/Denver', 'Mountain (America/Denver)'],
  ['America/Phoenix', 'Mountain, no DST (America/Phoenix)'],
  ['America/Los_Angeles', 'Pacific (America/Los_Angeles)'],
  ['America/Anchorage', 'Alaska (America/Anchorage)'],
  ['Pacific/Honolulu', 'Hawaii (Pacific/Honolulu)'],
] as const

const NOT_CONNECTED_ERROR = 'Not connected to the board -- wait for reconnect and try again.'

type ConnectionState = 'connecting' | 'open' | 'closed'
type SaveStatus = 'idle' | 'saving' | 'saved' | 'error'

interface AudioConfig {
  enabled: boolean
  device: string
  horn_dir: string
  volume: number
  ding: boolean
  wah_wah: boolean
}

// One row per sound actually sitting in the admin page's writable upload directory
// (admin_server.py's _list_uploaded_horns); team is one of the slot keys in HORN_SLOTS.
interface HornEntry {
  team: string
  filename: string
}

// The sound slots (admin_server.py's HORN_SLOTS): a primary sound per sport for your top team,
// and one secondary sound for everyone else's score. No team is ever chosen here (#612).
const HORN_SLOTS: [string, string][] = [
  ['default', 'Hockey: your team scores'],
  ['fb_td', 'NFL: your team scores a touchdown'],
  ['fb_fg', 'NFL: your team kicks a field goal'],
  ['cfb_td', 'College football: your team scores a touchdown'],
  ['cfb_fg', 'College football: your team kicks a field goal'],
  ['ding', 'Secondary: a team you follow scores'],
  ['wah_wah', 'Wah wah: the team you are playing scores'],
]

function hornLabel(team: string): string {
  return HORN_SLOTS.find(([key]) => key === team)?.[1] ?? team
}

interface ScoreboardConfig {
  timezone: string
  rotate_seconds: number
  poll_seconds: number
  live_poll_seconds: number
  shootout_poll_seconds: number
  show_clock_when_idle: boolean
  prefer_favourite: boolean
  show_logos: boolean
  logo_variant: string
  goal_flash_seconds: number
  goal_detail_seconds: number
  three_stars_seconds: number
  broadcast_delay_seconds: number
  countdown_hours: number
  final_hold_minutes: number
  show_standings: boolean
  show_clock_between_games: boolean
  scores_grid: boolean
}

interface FootballRotationConfig {
  final_hold_minutes: number
  countdown_minutes: number
  page_seconds: number
  timings: Record<string, number>
  show_countdown: boolean
  show_bye: boolean
  show_final: boolean
  show_redzone: boolean
  // The college settings (#565), also ``[football]``.
  college_poll: string
  college_scores: string
  upset_alert: boolean
  champion_screen: boolean
  upset_seconds: number
  upset_min_gap: number
  cfp_field: number
}

// What the board says the college controls may hold (admin_server.py's ``college`` block).
interface CollegeChoices {
  polls: string[]
  scores: string[]
  upset_seconds: [number, number]
  upset_min_gap: [number, number]
  cfp_field: [number, number]
}

const COLLEGE_POLL_LABELS: Record<string, string> = {
  ap: 'AP Top 25',
  usa: 'Coaches Poll',
  cfp: 'CFP Rankings (AP until the committee publishes) (default)',
}

const COLLEGE_SCORES_LABELS: Record<string, string> = {
  all: 'Every game on the slate',
  ranked: 'Only games with a ranked team',
}

interface FootballTeamOption {
  abbrev: string
  name: string
}

// The ranked list of teams, hockey and football mixed, rank 1 first (epic #470).
interface TeamRow {
  sport: 'hockey' | 'football' | 'college'
  team: string
}

// The FBS table the college picker offers (college_picker.py, #543): conferences with their
// teams, sent by the board. ``ready`` is false until the board has fetched it from ESPN.
interface CollegeTeamOption {
  id: number
  abbrev: string
  name: string
  short_name: string
  color: [number, number, number]
}

interface CollegeConference {
  name: string
  short: string
  teams: CollegeTeamOption[]
}

interface CollegeTeams {
  ready: boolean
  conferences: CollegeConference[]
}

interface TeamsConfig {
  teams: TeamRow[]
}

interface TeamsAvailable {
  hockey: string[]
  football: FootballTeamOption[]
  college_slots: FootballTeamOption[]
}

// The owner's important dates (#524): birthdays, anniversaries and other days the "dates"
// rotation screen counts down to. ``date`` is what the browser's date picker holds (YYYY-MM-DD).
const DATE_ICONS = ['cake', 'balloon', 'heart', 'gift', 'star'] as const
type DateIcon = (typeof DATE_ICONS)[number]

interface DateRow {
  date: string
  text: string
  icon: DateIcon
  repeat: boolean
  show_years: boolean
  days_before: number
}

interface DatesConfig {
  dates: DateRow[]
}

interface DatesAvailable {
  icons: string[]
  text_max: number
  days_before: [number, number]
  days_before_default: number
}

// The stock ticker (stocks.py): up to five symbols, Yahoo's spelling, shown by the "stocks"
// rotation screen as a strip that paints in full, then scrolls right to left without stopping.
interface StocksConfig {
  symbols: string[]
  refresh_seconds: number
  speed: number
}

interface StocksAvailable {
  max: number
  symbol_max: number
  refresh: [number, number]
  speed: [number, number]
}

interface StatusConfig {
  enabled: boolean
  port: number
  alias_port: number
  hostname: string
  local_alias: boolean
  // What the board is called right now; sent for display, never saved.
  board_name?: string
}

// Mirrors PanelConfig (config.py) except pitch_mm -- informational only,
// the driver never reads it, so status_server.py's own form has never
// exposed it either. Still typed here since the server's payload
// (dataclasses.asdict of the whole dataclass) includes it regardless;
// savePanel strips it back out before sending.
interface PanelConfig {
  rows: number
  cols: number
  chain_length: number
  parallel: number
  pitch_mm: number
  hardware_mapping: string
  rgb_sequence: string
  gpio_slowdown: number
  pwm_bits: number
  pwm_lsb_nanoseconds: number
  brightness: number
  limit_refresh_rate_hz: number
  disable_hardware_pulsing: boolean
  pixel_mapper: string
  auto_brightness: boolean
  min_brightness: number
  max_brightness: number
  brightness_poll_seconds: number
}

// Mirrors NightModeConfig's own *editable* fields (config.py) -- not
// start/end, which are derived datetime.time values the server never
// sends (see admin_server.py's _night_mode_payload).
interface NightModeConfig {
  enabled: boolean
  start_time: string
  end_time: string
  dim_brightness: number
  suppress_scope: string
  cooldown_minutes: number
}

// Mirrors WifiConfig (config.py) -- ssid/password/country live in the
// same [wifi] TOML table but aren't modelled here at all: actually
// joining a network is setup_server.py's job (the offline-first
// captive-portal page), out of scope for this whole rebuild.
interface WifiConfig {
  connect_timeout_seconds: number
}

// Mirrors HolidayConfig (config.py, #237). `themes` is the ticked subset
// of the `available` list the server sends alongside it (#238).
interface HolidayConfig {
  enabled: boolean
  themes: string[]
  flyby_frequency: string
}

// One entry in display/holiday.py's HOLIDAYS registry.
interface HolidayOption {
  name: string
  label: string
  window: string
}

// One entry in config.py's FLYBY_FREQUENCIES.
interface FlybyFrequencyOption {
  name: string
  label: string
  description: string
}

interface RotationRow {
  screen: string
  seconds: number
}

interface UpdateConfig {
  installed: string
  latest: string
  checked_at: string
  error: string
  reason: string
  available: boolean
  applicable: boolean
  last_apply: string
  image_changes: ImageChanges | null
  // The branch this board follows, and the branches the last check saw
  // releases for (#341). "main" is the stable channel.
  branch: string
  // Install a newer stable release by itself, overnight.
  auto_apply: boolean
  channels: string[]
}

// What a release changes that the in-app update can't install (#284).
interface ImageChanges {
  status: 'match' | 'differs' | 'unknown'
  files: string[]
  packages: string[]
  command: string
}

// ScoreboardApp.status_snapshot()'s dict, handed straight through by
// admin_server.py's own "snapshot" message (#178 story 10) -- this page
// has no more idea what a scene or a game is than the server does, so
// keys are rendered generically rather than modelled one field at a time.
type SnapshotData = Record<string, string>

// One journal line from admin_server.py's Logs tab (#197). `level` is a
// syslog priority (lower = worse), `t` epoch milliseconds.
interface LogEntry {
  cursor: string
  t: number
  level: number
  msg: string
}

// Keep the last N lines only, so a chatty DEBUG session can't grow a
// long-open tab's memory without bound.
const LOG_MAX_LINES = 1000

type ServerMessage =
  | { type: 'version'; value: string }
  | { type: 'config'; section: 'audio'; data: AudioConfig }
  | { type: 'config'; section: 'scoreboard'; data: ScoreboardConfig }
  | { type: 'config'; section: 'teams'; data: TeamsConfig; available: TeamsAvailable; max: number }
  | { type: 'config'; section: 'college_teams'; data: CollegeTeams }
  | { type: 'config'; section: 'dates'; data: DatesConfig; available: DatesAvailable; max: number }
  | { type: 'config'; section: 'stocks'; data: StocksConfig; available: StocksAvailable }
  | {
      type: 'config'
      section: 'integrations'
      data: IntegrationsData
      available: IntegrationsAvailable
    }
  | { type: 'integrations_status'; data: IntegrationsLive }
  | { type: 'alert_test_sent' }
  | { type: 'alert_icon_saved'; profile: string }
  | { type: 'config'; section: 'status'; data: StatusConfig }
  | { type: 'config'; section: 'panel'; data: PanelConfig }
  | { type: 'config'; section: 'night_mode'; data: NightModeConfig }
  | { type: 'config'; section: 'wifi'; data: WifiConfig }
  | { type: 'config'; section: 'rotation'; data: RotationRow[] }
  | {
      type: 'config'
      section: 'football_rotation'
      data: FootballRotationConfig
      timing_ranges: Record<string, [number, number, number]>
      college: CollegeChoices
    }
  | {
      type: 'config'
      section: 'holiday'
      data: HolidayConfig
      available: HolidayOption[]
      frequencies: FlybyFrequencyOption[]
    }
  | { type: 'config'; section: 'update'; data: UpdateConfig }
  | { type: 'snapshot'; data: SnapshotData }
  | { type: 'logs'; backlog?: boolean; entries: LogEntry[] }
  | { type: 'cache'; items: CacheItem[] }
  | { type: 'cache_cleared'; scope: string }
  | { type: 'saved'; section: string }
  | { type: 'error'; section?: string; message: string }
  | { type: 'checking' }
  | { type: 'applying' }
  | { type: 'rebooting' }
  | { type: 'shutting_down' }
  | { type: 'horn_tested'; played: boolean; reason: string }
  | { type: 'horn_uploaded'; name: string; note?: string; gain_db?: number | null }
  | { type: 'horn_list'; horns: HornEntry[] }
  | { type: 'horn_played'; team: string; played: boolean; reason: string }
  | { type: 'horn_deleted'; team: string }
  | { type: 'horn_download'; team: string; filename: string; data: string }
  | PanelFrame

// Bounds the server enforces on a live save (admin_server.py's _FieldSpec
// minimum/maximum, from config.py's GOAL_FLASH_MIN/MAX_SECONDS, #338). Shown
// here so the box itself steers away from a value the save would reject.
const NUMBER_LIMITS: Partial<Record<string, { min: number; max: number }>> = {
  goal_flash_seconds: { min: 4, max: 15 },
}

function connectionBadge(state: ConnectionState) {
  const variant = state === 'open' ? 'success' : state === 'connecting' ? 'secondary' : 'danger'
  return <span className={`badge text-bg-${variant}`}>{state}</span>
}

function saveFeedback(status: SaveStatus, error: string | null) {
  if (status === 'saved') return <span className="text-success">Saved.</span>
  if (status === 'error') return <span className="text-danger">{error}</span>
  return null
}

// The ranked list of teams (epic #470): one list for both sports, best first. The first team of
// each sport is its lead: it gets the horn and the idle screens, so it is marked.
// The night-game entries of the football list: not clubs, but every Sunday / Monday night game.
const NIGHT_SLOTS = ['TNF', 'SNF', 'MNF']
// The bowl-season entries of the college list: every Playoff game, the New Year's Six, any bowl.
const COLLEGE_SLOTS = ['CFP', 'NY6', 'BOWLS']
const isSlot = (row: TeamRow) =>
  (row.sport === 'football' && NIGHT_SLOTS.includes(row.team)) ||
  (row.sport === 'college' && COLLEGE_SLOTS.includes(row.team))

function teamLabel(row: TeamRow, available: TeamsAvailable): string {
  if (row.sport === 'hockey') {
    return HOCKEY_TEAMS.find(([code]) => code === row.team)?.[1] ?? row.team
  }
  return available.football.find((t) => t.abbrev === row.team)?.name ?? row.team
}

// A college team's name from the picker's table, else its abbreviation (the table may not have
// arrived yet, or the team may have left FBS).
function collegeName(college: CollegeTeams, abbrev: string): string {
  for (const conference of college.conferences) {
    const found = conference.teams.find((t) => t.abbrev === abbrev)
    if (found) return found.name
  }
  return abbrev
}

// The expanding conference list with a search box (#544). Conferences open and close; a search
// filters every conference at once and opens the ones with a match. Picking a team adds it to the
// ranked list; at the cap the teams are disabled and the reason is on the page.
function CollegePicker({
  college,
  taken,
  full,
  max,
  onPick,
}: {
  college: CollegeTeams
  taken: (abbrev: string) => boolean
  full: boolean
  max: number
  onPick: (abbrev: string) => void
}) {
  const [query, setQuery] = useState('')
  const [open, setOpen] = useState<Record<string, boolean>>({})
  const needle = query.trim().toLowerCase()
  const matches = (t: CollegeTeamOption) =>
    !needle ||
    t.name.toLowerCase().includes(needle) ||
    t.short_name.toLowerCase().includes(needle) ||
    t.abbrev.toLowerCase().includes(needle)
  const shown = college.conferences
    .map((c) => ({ ...c, teams: c.teams.filter(matches) }))
    .filter((c) => c.teams.length > 0)
  if (!college.ready) {
    return (
      <p className="text-body-secondary small mb-0" id="college-loading">
        Loading the college team list from ESPN... (the board fetches it the first time it is
        needed)
      </p>
    )
  }
  return (
    <div id="college-picker">
      <input
        type="search"
        className="form-control mb-2"
        id="college-search"
        aria-label="Search college teams"
        placeholder="Search college teams..."
        value={query}
        onChange={(e) => setQuery(e.target.value)}
      />
      {full && (
        <div className="alert alert-warning py-2" id="college-full">
          Your list is full ({max} teams). Remove a team above to add another.
        </div>
      )}
      {shown.length === 0 && (
        <p className="text-body-secondary small" id="college-none">
          No college team matches &ldquo;{query}&rdquo;.
        </p>
      )}
      {shown.map((conference) => {
        const expanded = needle ? true : !!open[conference.name]
        return (
          <div className="mb-1" key={conference.name} data-conference={conference.name}>
            <button
              type="button"
              className="btn btn-outline-secondary btn-sm w-100 text-start d-flex justify-content-between"
              aria-expanded={expanded}
              onClick={() => setOpen({ ...open, [conference.name]: !open[conference.name] })}
            >
              <span>{conference.name}</span>
              <span className="text-body-secondary">
                {conference.teams.length} {expanded ? '\u25B2' : '\u25BC'}
              </span>
            </button>
            {expanded && (
              <ul className="list-group list-group-flush college-teams">
                {conference.teams.map((t) => {
                  const have = taken(t.abbrev)
                  return (
                    <li
                      className="list-group-item d-flex align-items-center gap-2 py-1"
                      key={t.abbrev}
                      data-team={t.abbrev}
                    >
                      <span
                        className="d-inline-block rounded-circle flex-shrink-0"
                        style={{
                          width: '0.8rem',
                          height: '0.8rem',
                          background: `rgb(${t.color.join(',')})`,
                        }}
                      />
                      <span className="flex-grow-1">
                        {t.name} ({t.abbrev})
                      </span>
                      <button
                        type="button"
                        className="btn btn-sm btn-primary"
                        aria-label={`Add ${t.name}`}
                        disabled={have || full}
                        onClick={() => onPick(t.abbrev)}
                      >
                        {have ? 'Added' : 'Add'}
                      </button>
                    </li>
                  )
                })}
              </ul>
            )}
          </div>
        )
      })}
    </div>
  )
}

function TeamsCard({
  value,
  available,
  college,
  max,
  onChange,
}: {
  value: TeamsConfig
  available: TeamsAvailable
  college: CollegeTeams
  max: number
  onChange: (next: TeamsConfig) => void
}) {
  const [pick, setPick] = useState('')
  const teams = value.teams
  const hockeyNames = Object.fromEntries(HOCKEY_TEAMS)
  const nameOf = (row: TeamRow) =>
    row.sport === 'hockey'
      ? (hockeyNames[row.team] ?? row.team)
      : row.sport === 'college'
        ? COLLEGE_SLOTS.includes(row.team)
          ? (available.college_slots.find((t) => t.abbrev === row.team)?.name ?? row.team)
          : collegeName(college, row.team)
        : (available.football.find((t) => t.abbrev === row.team)?.name ?? row.team)
  const isLead = (row: TeamRow, index: number) =>
    !isSlot(row) && teams.findIndex((t) => t.sport === row.sport && !isSlot(t)) === index
  const taken = (sport: string, team: string) => teams.some((t) => t.sport === sport && t.team === team)
  const full = teams.length >= max
  const move = (index: number, by: number) => {
    const next = [...teams]
    const [row] = next.splice(index, 1)
    next.splice(index + by, 0, row)
    onChange({ teams: next })
  }
  const addCollege = (abbrev: string) => {
    if (full || taken('college', abbrev)) return
    onChange({ teams: [...teams, { sport: 'college', team: abbrev }] })
  }
  const add = () => {
    const [sport, team] = pick.split(':')
    if (!sport || !team || full || taken(sport, team)) return
    onChange({ teams: [...teams, { sport: sport as TeamRow['sport'], team }] })
    setPick('')
  }
  return (
    <>
      <p className="text-body-secondary small">
        Your teams in priority order, hockey and football together. The highest-ranked team that is
        playing gets the screen. The first team of each sport (marked with a horn) gets the goal or
        touchdown horn and the screens between games. Thursday, Sunday or Monday Night Football (in
        the football list) follows that night&apos;s games, whoever plays, when nothing ranked above
        it is on; so do the college Playoff, New Year&apos;s Six and Bowl games entries (several
        at once take turns, the biggest first).
      </p>
      {teams.length === 0 && (
        <div className="alert alert-info py-2" id="teams-empty">
          No teams yet. Add your team below; until you do, every live game takes a turn.
        </div>
      )}
      <ol className="list-group list-group-numbered mb-3" id="teams-list">
        {teams.map((row, index) => (
          <li
            className="list-group-item d-flex align-items-center gap-2"
            key={`${row.sport}:${row.team}`}
            data-sport={row.sport}
            data-team={row.team}
          >
            <span className="flex-grow-1">
              {nameOf(row)} ({row.team}){' '}
              <span
                className={`badge ${
                  row.sport === 'hockey'
                    ? 'text-bg-primary'
                    : row.sport === 'college'
                      ? 'text-bg-danger'
                      : 'text-bg-success'
                }`}
              >
                {row.sport}
              </span>{' '}
              {index === 0 && <span className="badge text-bg-warning teams-top">top priority</span>}{' '}
              {isSlot(row) && (
                <span
                  className="badge text-bg-info teams-slot"
                  title="Every game in this time slot, whoever plays, when nothing ranked above it is on"
                >
                  {row.sport === 'college' ? 'bowl games' : 'night game'}
                </span>
              )}{' '}
              {isLead(row, index) && (
                <span
                  className="badge text-bg-secondary teams-horn"
                  title={`The horn and the between-game screens are for your top ${row.sport} team`}
                >
                  horn
                </span>
              )}
            </span>
            <button
              type="button"
              className="btn btn-sm btn-outline-secondary"
              aria-label={`Move ${nameOf(row)} up`}
              disabled={index === 0}
              onClick={() => move(index, -1)}
            >
              &uarr;
            </button>
            <button
              type="button"
              className="btn btn-sm btn-outline-secondary"
              aria-label={`Move ${nameOf(row)} down`}
              disabled={index === teams.length - 1}
              onClick={() => move(index, 1)}
            >
              &darr;
            </button>
            <button
              type="button"
              className="btn btn-sm btn-outline-danger"
              aria-label={`Remove ${nameOf(row)}`}
              onClick={() => onChange({ teams: teams.filter((_, i) => i !== index) })}
            >
              &times;
            </button>
          </li>
        ))}
      </ol>
      <div className="d-flex gap-2">
        <select
          className="form-select"
          id="teams-add"
          aria-label="Add a team"
          value={pick}
          disabled={full}
          onChange={(e) => setPick(e.target.value)}
        >
          <option value="">{full ? `Full (${max} teams)` : 'Add a team...'}</option>
          <optgroup label="Hockey">
            {available.hockey
              .filter((abbrev) => !taken('hockey', abbrev))
              .map((abbrev) => (
                <option key={abbrev} value={`hockey:${abbrev}`}>
                  {hockeyNames[abbrev] ?? abbrev} ({abbrev})
                </option>
              ))}
          </optgroup>
          <optgroup label="Football">
            {available.football
              .filter((t) => !taken('football', t.abbrev))
              .map((t) => (
                <option key={t.abbrev} value={`football:${t.abbrev}`}>
                  {t.name} ({t.abbrev})
                </option>
              ))}
          </optgroup>
          <optgroup label="College bowl season">
            {available.college_slots
              .filter((t) => !taken('college', t.abbrev))
              .map((t) => (
                <option key={t.abbrev} value={`college:${t.abbrev}`}>
                  {t.name} ({t.abbrev})
                </option>
              ))}
          </optgroup>
        </select>
        <button
          type="button"
          className="btn btn-primary"
          id="teams-add-button"
          disabled={!pick || full}
          onClick={add}
        >
          Add
        </button>
      </div>
      <h3 className="h6 mt-3">College teams</h3>
      <CollegePicker
        college={college}
        taken={(abbrev) => taken('college', abbrev)}
        full={full}
        max={max}
        onPick={addCollege}
      />
    </>
  )
}

// What a stock symbol may hold (stocks.symbol_problem): capitals, digits and . - = ^. The page
// drops the rest as it is typed; the server checks again.
const cleanSymbol = (raw: string, max: number) =>
  raw.toUpperCase().replace(/[^A-Z0-9.\-=^]/g, '').slice(0, max)

function StocksCard({
  section,
  value,
  available,
  rotationHasStocks,
  rotationCanTakeRow,
  onAddToRotation,
}: {
  section: {
    edit(value: StocksConfig, delayMs?: number, field?: string, invalid?: boolean): void
    flush(): void
    clearInvalid(): void
  }
  value: StocksConfig
  available: StocksAvailable
  rotationHasStocks: boolean
  rotationCanTakeRow: boolean
  onAddToRotation: () => void
}) {
  const rows = value.symbols
  const full = rows.length >= available.max
  const [refreshLow, refreshHigh] = available.refresh
  const [speedLow, speedHigh] = available.speed
  const changeSymbol = (i: number, symbol: string) =>
    section.edit(
      { ...value, symbols: rows.map((row, j) => (j === i ? symbol : row)) },
      TYPING_DELAY_MS,
      `stocks-symbol-${i}`,
      symbol === '',
    )
  const remove = (i: number) => {
    section.clearInvalid()
    section.edit({ ...value, symbols: rows.filter((_, j) => j !== i) })
  }
  // Nothing is sent until the new row has a symbol.
  const add = () =>
    section.edit({ ...value, symbols: [...rows, ''] }, 0, `stocks-symbol-${rows.length}`, true)
  const changeNumber = (key: 'refresh_seconds' | 'speed', raw: string, low: number, high: number) => {
    const n = Number(raw)
    section.edit(
      { ...value, [key]: n },
      TYPING_DELAY_MS,
      `stocks-${key}`,
      raw === '' || Number.isNaN(n) || n < low || n > high,
    )
  }
  return (
    <>
      <p className="text-body-secondary small">
        A ticker of up to {available.max} stocks that paints in full, then scrolls right to left without stopping. Add
        a <code>stocks</code> row to the Idle rotation to show it. Symbols are Yahoo Finance's: AAPL,
        BRK-B, ^GSPC (an index), BTC-USD, EURUSD=X. Prices can be up to 15 minutes old.
      </p>
      {!rotationHasStocks && (
        <div className="alert alert-info py-2 small d-flex align-items-center gap-2" id="stocks-hint">
          <span className="flex-grow-1">
            {rotationCanTakeRow
              ? 'The Idle rotation has no stocks row yet, so the ticker will not show.'
              : 'Add a stocks row to the Idle rotation to show the ticker.'}
          </span>
          {rotationCanTakeRow && (
            <button type="button" className="btn btn-sm btn-primary" id="stocks-add-to-rotation" onClick={onAddToRotation}>
              Add to rotation
            </button>
          )}
        </div>
      )}
      {rows.length === 0 && (
        <p className="text-body-secondary" id="stocks-empty">
          No stocks yet.
        </p>
      )}
      <ul className="list-group mb-3" id="stocks-list">
        {rows.map((symbol, i) => (
          <li className="list-group-item d-flex align-items-center gap-2" key={i} data-stock-row={i}>
            <form
              className="d-flex align-items-center gap-2 flex-grow-1"
              onSubmit={(event) => {
                event.preventDefault()
                section.flush()
              }}
            >
              <input
                className="form-control"
                style={{ width: '12rem', textTransform: 'uppercase' }}
                type="text"
                maxLength={available.symbol_max}
                placeholder="SYMBOL (e.g. AAPL)"
                aria-label={`symbol ${i + 1}`}
                id={`stocks-symbol-${i}`}
                value={symbol}
                onChange={(e) => changeSymbol(i, cleanSymbol(e.target.value, available.symbol_max))}
                onBlur={section.flush}
              />
              <button
                type="button"
                className="btn btn-outline-danger btn-sm"
                aria-label={`remove ${symbol || `stock ${i + 1}`}`}
                onClick={() => remove(i)}
              >
                Remove
              </button>
            </form>
          </li>
        ))}
      </ul>
      <button
        type="button"
        className="btn btn-outline-secondary mb-3"
        id="stocks-add-button"
        onClick={add}
        disabled={full}
      >
        {full ? `Full (${available.max} stocks)` : 'Add a stock'}
      </button>
      <div className="d-flex flex-wrap gap-3">
        <div>
          <label className="form-label small mb-1" htmlFor="stocks-refresh_seconds">
            Refresh every (seconds)
          </label>
          <input
            className="form-control"
            style={{ width: '8rem' }}
            type="number"
            step="1"
            min={refreshLow}
            max={refreshHigh}
            id="stocks-refresh_seconds"
            value={value.refresh_seconds}
            onChange={(e) => changeNumber('refresh_seconds', e.target.value, refreshLow, refreshHigh)}
            onBlur={section.flush}
          />
        </div>
        <div>
          <label className="form-label small mb-1" htmlFor="stocks-speed">
            Scroll speed (pixels per second)
          </label>
          <input
            className="form-control"
            style={{ width: '8rem' }}
            type="number"
            step="1"
            min={speedLow}
            max={speedHigh}
            id="stocks-speed"
            value={value.speed}
            onChange={(e) => changeNumber('speed', e.target.value, speedLow, speedHigh)}
            onBlur={section.flush}
          />
        </div>
      </div>
    </>
  )
}

// What a date's text may hold (important_dates.DATE_TEXT_CHARS): the page capitalises and drops
// the rest as it is typed, so the panel is never asked to draw something it cannot; the server
// checks again.
const DATE_TEXT_FILTER = /[^A-Z0-9 .,'!&?-]/g
const cleanDateText = (raw: string, max: number) =>
  raw.toUpperCase().replace(DATE_TEXT_FILTER, '').replace(/ {2,}/g, ' ').slice(0, max)

const DATE_ICON_LABELS: Record<DateIcon, [string, string]> = {
  cake: ['\u{1F382}', 'Cake'],
  balloon: ['\u{1F388}', 'Balloon'],
  heart: ['❤️', 'Heart'],
  gift: ['\u{1F381}', 'Gift'],
  star: ['⭐', 'Star'],
}

// Today as the picker spells it, in the browser's own time zone.
function todayInput(): string {
  const now = new Date()
  const month = String(now.getMonth() + 1).padStart(2, '0')
  const day = String(now.getDate()).padStart(2, '0')
  return `${now.getFullYear()}-${month}-${day}`
}

function DatesCard({
  section,
  value,
  available,
  max,
  rotationHasDates,
  rotationCanTakeRow,
  onAddToRotation,
}: {
  section: {
    edit(value: DatesConfig, delayMs?: number, field?: string, invalid?: boolean): void
    flush(): void
    clearInvalid(): void
  }
  value: DatesConfig
  available: DatesAvailable
  max: number
  rotationHasDates: boolean
  rotationCanTakeRow: boolean
  onAddToRotation: () => void
}) {
  const rows = value.dates
  const [lowest, highest] = available.days_before
  const full = rows.length >= max
  // Change one row. ``delayMs`` 0 saves now (a click); typed fields wait for a pause, and a field
  // that is empty or incomplete holds the whole save until it is not.
  const change = (i: number, patch: Partial<DateRow>, delayMs = 0, field?: string, invalid = false) =>
    section.edit(
      { dates: rows.map((row, j) => (j === i ? { ...row, ...patch } : row)) },
      delayMs,
      field,
      invalid,
    )
  const remove = (i: number) => {
    section.clearInvalid()
    section.edit({ dates: rows.filter((_, j) => j !== i) })
  }
  const add = () => {
    const fresh: DateRow = {
      date: todayInput(),
      text: '',
      icon: 'cake',
      repeat: true,
      show_years: false,
      days_before: available.days_before_default,
    }
    // Nothing is sent until it has some text.
    section.edit({ dates: [...rows, fresh] }, 0, `dates-text-${rows.length}`, true)
  }
  return (
    <>
      <p className="text-body-secondary small">
        Birthdays, anniversaries and other days to count down to. Add a <code>dates</code> row to the
        Idle rotation to show them: each appears that many days before, with a countdown, and
        celebrates on the day. Up to {max}.
      </p>
      {!rotationHasDates && (
        <div className="alert alert-info py-2 small d-flex align-items-center gap-2" id="dates-hint">
          <span className="flex-grow-1">
            {rotationCanTakeRow
              ? 'The Idle rotation has no dates row yet, so these will not show.'
              : 'Add a dates row to the Idle rotation to show these.'}
          </span>
          {rotationCanTakeRow && (
            <button type="button" className="btn btn-sm btn-primary" onClick={onAddToRotation}>
              Add to rotation
            </button>
          )}
        </div>
      )}
      {rows.length === 0 && (
        <p className="text-body-secondary" id="dates-empty">
          No dates yet.
        </p>
      )}
      <ul className="list-group mb-3" id="dates-list">
        {rows.map((row, i) => (
          <li className="list-group-item" key={i} data-date-row={i}>
            <form
              onSubmit={(event) => {
                event.preventDefault()
                section.flush()
              }}
            >
              <div className="d-flex flex-wrap align-items-center gap-2 mb-2">
                <input
                  className="form-control"
                  style={{ width: 'auto' }}
                  type="date"
                  aria-label={`date ${i + 1}`}
                  value={row.date}
                  onChange={(e) =>
                    change(
                      i,
                      { date: e.target.value },
                      TYPING_DELAY_MS,
                      `dates-date-${i}`,
                      e.target.value === '' || e.target.validity.badInput,
                    )
                  }
                  onBlur={section.flush}
                />
                <input
                  className="form-control"
                  style={{ width: '12rem', textTransform: 'uppercase' }}
                  type="text"
                  maxLength={available.text_max}
                  placeholder="TEXT (e.g. MOM)"
                  aria-label={`text ${i + 1}`}
                  value={row.text}
                  onChange={(e) => {
                    const text = cleanDateText(e.target.value, available.text_max)
                    change(i, { text }, TYPING_DELAY_MS, `dates-text-${i}`, text.trim() === '')
                  }}
                  onBlur={section.flush}
                />
                <span className="text-body-secondary small">
                  {row.text.length}/{available.text_max}
                </span>
                <button
                  type="button"
                  className="btn btn-outline-danger btn-sm ms-auto"
                  onClick={() => remove(i)}
                  aria-label={`Remove date ${i + 1}`}
                >
                  Remove
                </button>
              </div>
              <div
                className="d-flex flex-wrap gap-3 mb-2"
                role="radiogroup"
                aria-label={`icon ${i + 1}`}
              >
                {DATE_ICONS.filter((icon) => available.icons.includes(icon)).map((icon) => (
                  <div className="form-check" key={icon}>
                    <input
                      className="form-check-input"
                      type="radio"
                      name={`dates-icon-${i}`}
                      id={`dates-icon-${i}-${icon}`}
                      checked={row.icon === icon}
                      onChange={() => change(i, { icon })}
                    />
                    <label className="form-check-label" htmlFor={`dates-icon-${i}-${icon}`}>
                      <span aria-hidden="true">{DATE_ICON_LABELS[icon][0]}</span>{' '}
                      {DATE_ICON_LABELS[icon][1]}
                    </label>
                  </div>
                ))}
              </div>
              <div className="d-flex flex-wrap align-items-center gap-3">
                <div className="form-check">
                  <input
                    className="form-check-input"
                    type="checkbox"
                    id={`dates-repeat-${i}`}
                    checked={row.repeat}
                    onChange={(e) =>
                      change(i, {
                        repeat: e.target.checked,
                        show_years: e.target.checked && row.show_years,
                      })
                    }
                  />
                  <label className="form-check-label" htmlFor={`dates-repeat-${i}`}>
                    Every year
                  </label>
                </div>
                <div className="form-check">
                  <input
                    className="form-check-input"
                    type="checkbox"
                    id={`dates-years-${i}`}
                    checked={row.show_years}
                    disabled={!row.repeat}
                    onChange={(e) => change(i, { show_years: e.target.checked })}
                  />
                  <label className="form-check-label" htmlFor={`dates-years-${i}`}>
                    Show the years (TURNS 8)
                  </label>
                </div>
                <div className="d-flex align-items-center gap-2">
                  <label className="small" htmlFor={`dates-days-${i}`}>
                    Show it
                  </label>
                  <input
                    className="form-control"
                    style={{ width: '5.5rem' }}
                    type="number"
                    step="1"
                    min={lowest}
                    max={highest}
                    id={`dates-days-${i}`}
                    value={row.days_before}
                    onChange={(e) =>
                      change(
                        i,
                        { days_before: Number(e.target.value) },
                        TYPING_DELAY_MS,
                        `dates-days-${i}`,
                        e.target.value === '' || e.target.validity.badInput,
                      )
                    }
                    onBlur={section.flush}
                  />
                  <span className="small">days before</span>
                </div>
              </div>
            </form>
          </li>
        ))}
      </ul>
      <button
        type="button"
        className="btn btn-outline-secondary"
        id="dates-add-button"
        onClick={add}
        disabled={full}
      >
        {full ? `Full (${max} dates)` : 'Add a date'}
      </button>
    </>
  )
}

// One line, colour-coded, for the "Software update" status box -- the same
// four states the Software update card itself distinguishes, just
// summarised at a glance rather than with its own Check/Install buttons.
function updateStatusLine(update: UpdateConfig | null) {
  if (!update) return <span className="text-body-secondary">waiting...</span>
  if (update.error) return <span className="text-danger">Check failed</span>
  if (update.available && update.applicable) {
    return <span className="text-warning">Update available: {update.latest}</span>
  }
  return <span className="text-success">Up to date</span>
}

function App() {
  const [connection, setConnection] = useState<ConnectionState>('connecting')
  const [version, setVersion] = useState<string | null>(null)

  // Sections that autosave (#273). Panel and Status keep a Save button:
  // a wrong Panel setting can leave the panel dark, and unticking Status
  // "enabled" turns this very page off, where Undo can't reach it.
  const [audioState, audioSave] = useAutosave<AudioConfig>(
    (v) => save('audio', v),
    NOT_CONNECTED_ERROR,
  )
  const audio = audioState.value
  const [hornTesting, setHornTesting] = useState(false)
  const [hornTestMessage, setHornTestMessage] = useState<{ text: string; ok: boolean } | null>(
    null,
  )
  const [hornList, setHornList] = useState<HornEntry[]>([])
  // Which row's Play/Delete is in flight, so only that row's buttons
  // disable -- a slow Delete on one team shouldn't block playing another.
  const [hornActionBusy, setHornActionBusy] = useState<string | null>(null)
  const [hornActionMessage, setHornActionMessage] = useState<{
    team: string
    text: string
    ok: boolean
  } | null>(null)

  const [scoreboardState, scoreboardSave] = useAutosave<ScoreboardConfig>((v) => {
    // show_standings is in the payload the server sends (it's a real
    // ScoreboardConfig field, still read for the derived-default rotation
    // on a board with no explicit [[rotation]]) but no longer one this
    // page edits directly or validates on save -- the Rotation section's
    // own list is the authoritative, admin-editable control for whether
    // "standings" appears in the idle rotation now (#150/#151). Same
    // strip-before-send precedent as savePanel's pitch_mm below.
    const { show_standings: _showStandings, ...data } = v
    return save('scoreboard', data)
  }, NOT_CONNECTED_ERROR)
  const scoreboard = scoreboardState.value

  const [teamsState, teamsSave] = useAutosave<TeamsConfig>(
    (v) => save('teams', v),
    NOT_CONNECTED_ERROR,
  )
  const [teamsAvailable, setTeamsAvailable] = useState<TeamsAvailable>({
    hockey: [],
    football: [],
    college_slots: [],
  })
  const [teamsMax, setTeamsMax] = useState(12)
  const [collegeTeams, setCollegeTeams] = useState<CollegeTeams>({ ready: false, conferences: [] })
  // Whether football's section of the Idle rotation card shows: a football team is ranked
  // or nothing is yet.
  const rankedSports = teamsState.value?.teams.map((t) => t.sport) ?? []
  const showsFootball = rankedSports.length === 0 || rankedSports.includes('football')
  const showsCollege = rankedSports.includes('college')

  const [datesState, datesSave] = useAutosave<DatesConfig>(
    (v) => save('dates', v),
    NOT_CONNECTED_ERROR,
  )
  const [datesAvailable, setDatesAvailable] = useState<DatesAvailable>({
    icons: [...DATE_ICONS],
    text_max: 14,
    days_before: [1, 365],
    days_before_default: 30,
  })
  const [datesMax, setDatesMax] = useState(10)

  const [mqttState, mqttSave] = useAutosave<MqttConfig>((v) => {
    const { password_set: _set, ...data } = v
    // The password goes only when typed (or cleared on purpose); the server keeps the old one.
    if (!data.password) delete data.password
    if (!data.clear_password) delete data.clear_password
    return save('mqtt', data)
  }, NOT_CONNECTED_ERROR)
  const [eventsState, eventsSave] = useAutosave<EventsConfig>(
    (v) => save('integrations', v),
    NOT_CONNECTED_ERROR,
  )
  const [alertsState, alertsSave] = useAutosave<AlertsConfig>(
    (v) => save('alerts', v),
    NOT_CONNECTED_ERROR,
  )
  const [integrationsAvailable, setIntegrationsAvailable] =
    useState<IntegrationsAvailable>(NO_INTEGRATIONS)
  const [integrationsLive, setIntegrationsLive] = useState<IntegrationsLive>({
    mqtt_status: '',
    recent: [],
  })
  const [alertTestMessage, setAlertTestMessage] = useState<{ text: string; ok: boolean } | null>(
    null,
  )
  const [alertIconMessage, setAlertIconMessage] = useState<{ text: string; ok: boolean } | null>(null)
  const [alertIconSaved, setAlertIconSaved] = useState<{ profile: string; n: number } | null>(null)
  const [alertSoundMessage, setAlertSoundMessage] = useState<{ text: string; ok: boolean } | null>(
    null,
  )

  const [stocksState, stocksSave] = useAutosave<StocksConfig>(
    (v) => save('stocks', v),
    NOT_CONNECTED_ERROR,
  )
  const [stocksAvailable, setStocksAvailable] = useState<StocksAvailable>({
    max: 5,
    symbol_max: 12,
    refresh: [60, 3600],
    speed: [8, 60],
  })

  const [status, setStatus] = useState<StatusConfig | null>(null)
  const [statusSaveStatus, setStatusSaveStatus] = useState<SaveStatus>('idle')
  const [statusSaveError, setStatusSaveError] = useState<string | null>(null)

  const [panel, setPanel] = useState<PanelConfig | null>(null)
  const [panelSaveStatus, setPanelSaveStatus] = useState<SaveStatus>('idle')
  const [panelSaveError, setPanelSaveError] = useState<string | null>(null)

  const [nightModeState, nightModeSave] = useAutosave<NightModeConfig>(
    (v) => save('night_mode', v),
    NOT_CONNECTED_ERROR,
  )
  const nightMode = nightModeState.value

  const [wifiState, wifiSave] = useAutosave<WifiConfig>((v) => save('wifi', v), NOT_CONNECTED_ERROR)
  const wifi = wifiState.value

  const [rotationState, rotationSave] = useAutosave<RotationRow[]>(
    (v) => save('rotation', v),
    NOT_CONNECTED_ERROR,
  )
  const rotation = rotationState.value

  const [footballRotationState, footballRotationSave] = useAutosave<FootballRotationConfig>(
    (v) => save('football_rotation', v),
    NOT_CONNECTED_ERROR,
  )
  const footballRotation = footballRotationState.value
  const [footballTimingRanges, setFootballTimingRanges] = useState<Record<string, [number, number, number]>>({})
  const [collegeChoices, setCollegeChoices] = useState<CollegeChoices | null>(null)

  const [holidayState, holidaySave] = useAutosave<HolidayConfig>(
    (v) => save('holiday', v),
    NOT_CONNECTED_ERROR,
  )
  const holiday = holidayState.value
  const [holidayOptions, setHolidayOptions] = useState<HolidayOption[]>([])
  const [flybyFrequencies, setFlybyFrequencies] = useState<FlybyFrequencyOption[]>([])

  const [update, setUpdate] = useState<UpdateConfig | null>(null)
  // 'checking'/'applying' cover the gap between clicking the button and the
  // watcher's broadcast landing once the real check/apply (out of process)
  // finishes -- this is the actual thing story 4 is for.
  const [updatePhase, setUpdatePhase] = useState<'idle' | 'checking' | 'applying'>('idle')
  const [updateActionError, setUpdateActionError] = useState<string | null>(null)
  const [rebooting, setRebooting] = useState(false)
  const [rebootError, setRebootError] = useState<string | null>(null)
  const [shuttingDown, setShuttingDown] = useState(false)

  const [snapshot, setSnapshot] = useState<SnapshotData | null>(null)

  // Live view (#268): opt-in, like Logs. The board sends a new snapshot
  // whenever the scene changes, never a stream.
  const [liveView, setLiveView] = useState(false)
  const [frame, setFrame] = useState<PanelFrame | null>(null)
  const [liveViewError, setLiveViewError] = useState<string | null>(null)
  const [pageVisible, setPageVisible] = useState(!document.hidden)

  // Two pages don't justify a router (#193): plain view state.
  const [page, setPage] = useState<
    'home' | 'idle' | 'display' | 'audio' | 'holidays' | 'integrations' | 'setup' | 'cache' | 'logs'
  >('home')
  const [cacheItems, setCacheItems] = useState<CacheItem[] | null>(null)
  const [logLines, setLogLines] = useState<LogEntry[]>([])
  const [logError, setLogError] = useState<string | null>(null)
  const logBoxRef = useRef<HTMLPreElement | null>(null)
  const [hornUploadTeam, setHornUploadTeam] = useState('default')
  const [hornUploadFile, setHornUploadFile] = useState<File | null>(null)
  const [hornUploading, setHornUploading] = useState(false)
  const [hornUploadMessage, setHornUploadMessage] = useState<{ text: string; ok: boolean } | null>(
    null,
  )

  const socketRef = useRef<WebSocket | null>(null)
  // The profile whose sound is uploading from the Integrations tab (shares upload_horn).
  const alertUploadRef = useRef<string | null>(null)
  const hornTestTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const hornActionTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  // The websocket's onmessage closure is created once (empty effect deps
  // below) and never sees later renders' state, so it can't read
  // hornActionBusy directly without going stale -- a ref tracks "which
  // team's action is in flight" for the one case that needs it (the
  // generic horn_action error, which carries no team of its own).
  const hornActionTeamRef = useRef<string | null>(null)

  useEffect(() => {
    let cancelled = false
    const autosaved = [
      audioSave,
      scoreboardSave,
      nightModeSave,
      wifiSave,
      rotationSave,
      holidaySave,
      datesSave,
      stocksSave,
      mqttSave,
      eventsSave,
      alertsSave,
    ]
    let reconnectTimer: ReturnType<typeof setTimeout> | undefined

    function connect() {
      const socket = new WebSocket(WS_URL)
      socketRef.current = socket

      socket.onopen = () => {
        setConnection('open')
        // A reconnect after a real reboot is the normal way this ever
        // clears -- the board goes down (socket closes), comes back up,
        // and the reconnect loop above lands here. Nothing else ever set
        // this back to false, so without this the Reboot card stayed
        // stuck on "Rebooting the board now..." forever, even once the
        // board was demonstrably back and answering again.
        setRebooting(false)
        for (const section of autosaved) section.retryUnsent()
      }
      // No reconnect loop here originally meant a dropped connection (a
      // backgrounded phone browser tab, a brief WiFi blip) stayed dead
      // until a manual page reload -- and worse, silently: the dropdown/
      // form still shows whatever was last picked locally, since that's
      // separate React state from whether a save actually reached the
      // server, so a save clicked while disconnected looked like it
      // worked when nothing was ever sent. Retry with a fixed short
      // delay -- this is a LAN admin page, not worth exponential backoff.
      socket.onclose = () => {
        setConnection('closed')
        for (const section of autosaved) section.connectionLost()
        if (!cancelled) reconnectTimer = setTimeout(connect, 2000)
      }
      socket.onmessage = (event) => {
        const message = JSON.parse(event.data) as ServerMessage
        switch (message.type) {
          case 'version':
            setVersion(message.value)
            break
          case 'config':
            if (message.section === 'audio') audioSave.receiveConfig(message.data)
            else if (message.section === 'scoreboard') scoreboardSave.receiveConfig(message.data)
            else if (message.section === 'teams') {
              teamsSave.receiveConfig(message.data)
              setTeamsAvailable(message.available)
              setTeamsMax(message.max)
            }
            else if (message.section === 'college_teams') setCollegeTeams(message.data)
            else if (message.section === 'dates') {
              datesSave.receiveConfig(message.data)
              setDatesAvailable(message.available)
              setDatesMax(message.max)
            }
            else if (message.section === 'stocks') {
              stocksSave.receiveConfig(message.data)
              setStocksAvailable(message.available)
            }
            else if (message.section === 'integrations') {
              mqttSave.receiveConfig(message.data.mqtt)
              eventsSave.receiveConfig(message.data.events)
              alertsSave.receiveConfig(message.data.alerts)
              setIntegrationsAvailable(message.available)
              setIntegrationsLive(message.data.live)
            }
            else if (message.section === 'status') setStatus(message.data)
            else if (message.section === 'panel') setPanel(message.data)
            else if (message.section === 'night_mode') nightModeSave.receiveConfig(message.data)
            else if (message.section === 'wifi') wifiSave.receiveConfig(message.data)
            else if (message.section === 'rotation') rotationSave.receiveConfig(message.data)
            else if (message.section === 'football_rotation') {
              footballRotationSave.receiveConfig(message.data)
              setFootballTimingRanges(message.timing_ranges)
              setCollegeChoices(message.college)
            }
            else if (message.section === 'holiday') {
              holidaySave.receiveConfig(message.data)
              setHolidayOptions(message.available)
              setFlybyFrequencies(message.frequencies)
            } else if (message.section === 'update') {
              setUpdate(message.data)
              setUpdatePhase('idle') // real data just arrived -- whatever was in flight is done
            }
            break
          case 'snapshot':
            setSnapshot(message.data)
            break
          case 'frame':
            setFrame(message)
            break
          case 'cache':
            setCacheItems(message.items)
            break
          case 'cache_cleared':
            socketRef.current?.send(JSON.stringify({ type: 'cache_get' }))
            break
          case 'logs':
            setLogError(null)
            if (message.backlog) setLogLines(message.entries.slice(-LOG_MAX_LINES))
            else
              setLogLines((previous) => {
                // The server starts following before it reads the backlog,
                // so a line can arrive twice -- drop repeats by cursor.
                const seen = new Set(previous.slice(-50).map((line) => line.cursor))
                const fresh = message.entries.filter((line) => !seen.has(line.cursor))
                return fresh.length ? [...previous, ...fresh].slice(-LOG_MAX_LINES) : previous
              })
            break
          case 'saved':
            if (message.section === 'audio') audioSave.receiveSaved()
            else if (message.section === 'scoreboard') scoreboardSave.receiveSaved()
            else if (message.section === 'teams') teamsSave.receiveSaved()
            else if (message.section === 'dates') datesSave.receiveSaved()
            else if (message.section === 'stocks') stocksSave.receiveSaved()
            else if (message.section === 'mqtt') mqttSave.receiveSaved()
            else if (message.section === 'integrations') eventsSave.receiveSaved()
            else if (message.section === 'alerts') alertsSave.receiveSaved()
            else if (message.section === 'football_rotation') footballRotationSave.receiveSaved()
            else if (message.section === 'status') setStatusSaveStatus('saved')
            else if (message.section === 'panel') setPanelSaveStatus('saved')
            else if (message.section === 'night_mode') nightModeSave.receiveSaved()
            else if (message.section === 'wifi') wifiSave.receiveSaved()
            else if (message.section === 'rotation') rotationSave.receiveSaved()
            else if (message.section === 'holiday') holidaySave.receiveSaved()
            break
          case 'horn_uploaded':
            if (alertUploadRef.current) {
              const slug = alertUploadRef.current
              alertUploadRef.current = null
              setAlertSoundMessage({
                text: `Uploaded the sound for ${slug}. Choose "${slug}" in its Sound list to use it.`,
                ok: true,
              })
              break
            }
            setHornUploading(false)
            setHornUploadMessage({
              text: `Uploaded ${message.name}${message.note ? ` (${message.note})` : ''}.`,
              ok: true,
            })
            break
          case 'alert_icon_saved':
            setAlertIconMessage({ text: `Saved the icon for ${message.profile}.`, ok: true })
            setAlertIconSaved((prev) => ({ profile: message.profile, n: (prev?.n ?? 0) + 1 }))
            break
          case 'horn_list':
            setHornList(message.horns)
            break
          case 'integrations_status':
            setIntegrationsLive(message.data)
            break
          case 'alert_test_sent':
            setAlertTestMessage({ text: 'Sent: it is on the panel now.', ok: true })
            break
          case 'horn_played':
            setHornActionBusy(null)
            if (hornActionTimerRef.current) clearTimeout(hornActionTimerRef.current)
            setHornActionMessage({
              team: message.team,
              text: message.played ? 'Playing...' : message.reason,
              ok: message.played,
            })
            if (message.played) {
              // Playback is fire-and-forget server-side, same as Test horn
              // above -- nothing else ever clears this otherwise.
              hornActionTimerRef.current = setTimeout(() => setHornActionMessage(null), 4000)
            }
            break
          case 'horn_deleted':
            setHornActionBusy(null)
            setHornActionMessage({ team: message.team, text: 'Deleted.', ok: true })
            break
          case 'horn_download': {
            setHornActionBusy(null)
            const bytes = Uint8Array.from(atob(message.data), (c) => c.charCodeAt(0))
            const blob = new Blob([bytes], {
              type: message.filename.endsWith('.mp3') ? 'audio/mpeg' : 'audio/wav',
            })
            const url = URL.createObjectURL(blob)
            const link = document.createElement('a')
            link.href = url
            link.download = message.filename
            document.body.appendChild(link)
            link.click()
            link.remove()
            URL.revokeObjectURL(url)
            setHornActionMessage({ team: message.team, text: 'Downloaded.', ok: true })
            break
          }
          case 'error':
            if (message.section === 'logs') {
              setLogError(message.message)
            } else if (message.section === 'live_view') {
              setLiveViewError(message.message)
            } else if (message.section === 'alert_icon') {
              setAlertIconMessage({ text: message.message, ok: false })
            } else if (message.section === 'horn_upload' && alertUploadRef.current) {
              alertUploadRef.current = null
              setAlertSoundMessage({ text: message.message, ok: false })
            } else if (message.section === 'horn_upload') {
              setHornUploading(false)
              setHornUploadMessage({ text: message.message, ok: false })
            } else if (message.section === 'horn_action') {
              setHornActionBusy(null)
              const team = hornActionTeamRef.current
              setHornActionMessage(team ? { team, text: message.message, ok: false } : null)
            } else if (message.section === 'audio') {
              audioSave.receiveError(message.message)
            } else if (message.section === 'scoreboard') {
              scoreboardSave.receiveError(message.message)
            } else if (message.section === 'football_rotation') {
              footballRotationSave.receiveError(message.message)
            } else if (message.section === 'teams') {
              teamsSave.receiveError(message.message)
            } else if (message.section === 'dates') {
              datesSave.receiveError(message.message)
            } else if (message.section === 'stocks') {
              stocksSave.receiveError(message.message)
            } else if (message.section === 'mqtt') {
              mqttSave.receiveError(message.message)
            } else if (message.section === 'integrations') {
              eventsSave.receiveError(message.message)
            } else if (message.section === 'alerts') {
              alertsSave.receiveError(message.message)
            } else if (message.section === 'alert_test') {
              setAlertTestMessage({ text: message.message, ok: false })
            } else if (message.section === 'status') {
              setStatusSaveStatus('error')
              setStatusSaveError(message.message)
            } else if (message.section === 'panel') {
              setPanelSaveStatus('error')
              setPanelSaveError(message.message)
            } else if (message.section === 'night_mode') {
              nightModeSave.receiveError(message.message)
            } else if (message.section === 'wifi') {
              wifiSave.receiveError(message.message)
            } else if (message.section === 'rotation') {
              rotationSave.receiveError(message.message)
            } else if (message.section === 'holiday') {
              holidaySave.receiveError(message.message)
            }
            break
          case 'checking':
            setUpdatePhase('checking')
            setUpdateActionError(null)
            break
          case 'applying':
            setUpdatePhase('applying')
            setUpdateActionError(null)
            break
          case 'rebooting':
            setRebooting(true)
            setRebootError(null)
            break
          case 'shutting_down':
            setShuttingDown(true)
            setRebootError(null)
            break
          case 'horn_tested':
            setHornTesting(false)
            if (hornTestTimerRef.current) clearTimeout(hornTestTimerRef.current)
            if (message.played) {
              setHornTestMessage({ text: 'Playing...', ok: true })
              // Playback is fire-and-forget server-side (admin_server.py
              // has no way to report "finished"), so nothing else ever
              // clears this -- left as-is it said "Playing..." forever.
              // A few seconds is enough for any real horn WAV to finish.
              hornTestTimerRef.current = setTimeout(() => setHornTestMessage(null), 4000)
            } else {
              setHornTestMessage({
                text:
                  message.reason ||
                  'No horn available -- check Audio is enabled and a horn file exists.',
                ok: false,
              })
            }
            break
        }
      }
    }

    connect()

    return () => {
      cancelled = true
      if (reconnectTimer) clearTimeout(reconnectTimer)
      socketRef.current?.close()
    }
  }, [
    audioSave,
    scoreboardSave,
    footballRotationSave,
    teamsSave,
    datesSave,
    stocksSave,
    mqttSave,
    eventsSave,
    alertsSave,
    nightModeSave,
    wifiSave,
    rotationSave,
    holidaySave,
  ])

  // The Integrations tab refreshes the MQTT line and the recent events while it is up.
  useEffect(() => {
    if (page !== 'integrations' || connection !== 'open') return
    const ask = () => {
      if (socketRef.current?.readyState === WebSocket.OPEN) {
        socketRef.current.send(JSON.stringify({ type: 'integrations_status' }))
      }
    }
    ask()
    const timer = setInterval(ask, 5000)
    return () => clearInterval(timer)
  }, [page, connection])

  // The Cache tab asks for what is cached when it opens and every few seconds while it is up.
  useEffect(() => {
    if (page !== 'cache' || connection !== 'open') return
    const ask = () => {
      if (socketRef.current?.readyState === WebSocket.OPEN) {
        socketRef.current.send(JSON.stringify({ type: 'cache_get' }))
      }
    }
    ask()
    const timer = window.setInterval(ask, 5000)
    return () => window.clearInterval(timer)
  }, [page, connection])

  function clearCache(scope: string) {
    socketRef.current?.send(JSON.stringify({ type: 'cache_clear', scope }))
  }

  // Logs are opt-in (#197): subscribe only while the tab is showing, and
  // again after a reconnect (`connection` flips back to 'open').
  useEffect(() => {
    if (page !== 'logs' || connection !== 'open') return
    const socket = socketRef.current
    socket?.send(JSON.stringify({ type: 'logs_subscribe' }))
    return () => {
      if (socket?.readyState === WebSocket.OPEN) {
        socket.send(JSON.stringify({ type: 'logs_unsubscribe' }))
      }
    }
  }, [page, connection])

  // The live view is watched only while it's open, on the Home tab, in a
  // tab the browser is actually showing -- a phone left on the page in a
  // pocket stops it -- and resubscribes after a reconnect.
  useEffect(() => {
    function onVisibility() {
      setPageVisible(!document.hidden)
    }
    document.addEventListener('visibilitychange', onVisibility)
    return () => document.removeEventListener('visibilitychange', onVisibility)
  }, [])

  useEffect(() => {
    if (!liveView || page !== 'home' || !pageVisible || connection !== 'open') return
    const socket = socketRef.current
    socket?.send(JSON.stringify({ type: 'frame_subscribe' }))
    return () => {
      setFrame(null)
      if (socket?.readyState === WebSocket.OPEN) {
        socket.send(JSON.stringify({ type: 'frame_unsubscribe' }))
      }
    }
  }, [liveView, page, pageVisible, connection])

  // Newest line renders at the top (see the reverse() in the Logs card
  // below), so "following the tail" means staying pinned to the top --
  // unless the reader has scrolled down to look at older history.
  useEffect(() => {
    const box = logBoxRef.current
    if (box && box.scrollTop < 60) {
      box.scrollTop = 0
    }
  }, [logLines])

  // Returns whether the message actually went out. A closed/reconnecting
  // socket used to fail here silently (a plain `return`, no signal to the
  // caller) -- every saveXxx handler below now surfaces that as a visible
  // error instead of leaving the button's status stuck on "saving" forever
  // with no feedback, which is exactly what made a save-while-disconnected
  // look like it had worked: the form field itself is separate local state
  // that already reflects whatever was picked, whether or not a save ever
  // reached the server.
  function save(section: string, data: unknown): boolean {
    if (socketRef.current?.readyState !== WebSocket.OPEN) return false
    socketRef.current.send(JSON.stringify({ type: 'save', section, data }))
    return true
  }

  // A typed number box: waits for the pause, and an empty or unparseable
  // box ("", "8e") holds its section's save until it's a number again.
  function numberEdit<T>(
    section: { edit(value: T, delayMs: number, field: string, invalid: boolean): void },
    event: React.ChangeEvent<HTMLInputElement>,
    next: T,
    field = event.target.id,
  ) {
    const input = event.target
    section.edit(next, TYPING_DELAY_MS, field, input.value === '' || input.validity.badInput)
  }

  // Enter in a typed field saves now instead of waiting for the pause.
  function flushOnSubmit(section: { flush(): void }) {
    return (event: React.FormEvent) => {
      event.preventDefault()
      section.flush()
    }
  }

  function saveStatus(event: React.FormEvent) {
    event.preventDefault()
    if (!status) return
    setStatusSaveStatus('saving')
    setStatusSaveError(null)
    const { board_name: _boardName, ...editable } = status
    if (!save('status', editable)) {
      setStatusSaveStatus('error')
      setStatusSaveError(NOT_CONNECTED_ERROR)
    }
  }

  function savePanel(event: React.FormEvent) {
    event.preventDefault()
    if (!panel) return
    setPanelSaveStatus('saving')
    setPanelSaveError(null)
    // pitch_mm is in the payload the server sends (it's a real PanelConfig
    // field) but not one it validates on save -- status_server.py's own
    // form never exposed it either, since it's informational only.
    const { pitch_mm: _pitchMm, ...data } = panel
    if (!save('panel', data)) {
      setPanelSaveStatus('error')
      setPanelSaveError(NOT_CONNECTED_ERROR)
    }
  }

  // Brightness lives on the Display tab but is one slice of the Panel section.
  // Send only those fields: the rest of Panel is restart-required and has its
  // own Save, so a half-edited Setup form must not ride along.
  function saveBrightness(event: React.FormEvent) {
    event.preventDefault()
    if (!panel) return
    setPanelSaveStatus('saving')
    setPanelSaveError(null)
    const { brightness, auto_brightness, min_brightness, max_brightness, brightness_poll_seconds } =
      panel
    if (
      !save('panel', {
        brightness,
        auto_brightness,
        min_brightness,
        max_brightness,
        brightness_poll_seconds,
      })
    ) {
      setPanelSaveStatus('error')
      setPanelSaveError(NOT_CONNECTED_ERROR)
    }
  }

  function toggleHolidayTheme(name: string, ticked: boolean) {
    if (!holiday) return
    // Keep registry order, whatever order the boxes were ticked in.
    const themes = holidayOptions
      .map((option) => option.name)
      .filter((n) => (n === name ? ticked : holiday.themes.includes(n)))
    holidaySave.edit({ ...holiday, themes })
  }

  function updateRow(index: number, row: RotationRow) {
    if (!rotation) return
    rotationSave.edit(rotation.map((r, i) => (i === index ? row : r)))
  }

  function removeRow(index: number) {
    if (!rotation) return
    rotationSave.edit(rotation.filter((_, i) => i !== index))
  }

  function addRow() {
    if (!rotation || rotation.length >= ROTATION_MAX_ROWS) return
    rotationSave.edit([...rotation, { screen: ROTATION_SCREENS[0], seconds: 8 }])
  }

  function moveRow(index: number, delta: -1 | 1) {
    if (!rotation) return
    const target = index + delta
    if (target < 0 || target >= rotation.length) return
    const next = [...rotation]
    ;[next[index], next[target]] = [next[target], next[index]]
    rotationSave.edit(next)
  }

  function checkForUpdate() {
    setUpdateActionError(null)
    if (socketRef.current?.readyState !== WebSocket.OPEN) {
      setUpdateActionError(NOT_CONNECTED_ERROR)
      return
    }
    socketRef.current.send(JSON.stringify({ type: 'update_check' }))
  }

  // Switch which branch's releases the board follows, then look straight away
  // so the card shows what that channel would install. Both messages ride the
  // same socket, which the server handles in order.
  function chooseBranch(branch: string) {
    setUpdateActionError(null)
    if (!save('update', { branch })) {
      setUpdateActionError(NOT_CONNECTED_ERROR)
      return
    }
    socketRef.current?.send(JSON.stringify({ type: 'update_check' }))
  }

  function chooseAutoApply(on: boolean) {
    setUpdateActionError(null)
    if (!save('update', { auto_apply: on })) setUpdateActionError(NOT_CONNECTED_ERROR)
  }

  function applyUpdate() {
    setUpdateActionError(null)
    if (socketRef.current?.readyState !== WebSocket.OPEN) {
      setUpdateActionError(NOT_CONNECTED_ERROR)
      return
    }
    socketRef.current.send(JSON.stringify({ type: 'update_apply' }))
  }

  function rebootBoard() {
    setRebootError(null)
    if (socketRef.current?.readyState !== WebSocket.OPEN) {
      setRebootError(NOT_CONNECTED_ERROR)
      return
    }
    socketRef.current.send(JSON.stringify({ type: 'reboot' }))
  }

  function shutdownBoard() {
    setRebootError(null)
    if (socketRef.current?.readyState !== WebSocket.OPEN) {
      setRebootError(NOT_CONNECTED_ERROR)
      return
    }
    if (!window.confirm('Shut the board down? It stays off until someone power-cycles it.')) return
    socketRef.current.send(JSON.stringify({ type: 'shutdown' }))
  }

  function uploadHorn() {
    if (!hornUploadFile) return
    setHornUploadMessage(null)
    if (hornUploadFile.size > HORN_MAX_BYTES) {
      setHornUploadMessage({ text: 'File is too large (max 8 MB).', ok: false })
      return
    }
    if (socketRef.current?.readyState !== WebSocket.OPEN) {
      setHornUploadMessage({ text: NOT_CONNECTED_ERROR, ok: false })
      return
    }
    const socket = socketRef.current
    const team = hornUploadTeam
    setHornUploading(true)
    const reader = new FileReader()
    reader.onerror = () => {
      setHornUploading(false)
      setHornUploadMessage({ text: 'Could not read the file.', ok: false })
    }
    reader.onload = () => {
      // readAsDataURL yields "data:...;base64,<payload>"; the server wants just the payload.
      const data = String(reader.result).split(',', 2)[1] ?? ''
      socket.send(JSON.stringify({ type: 'upload_horn', team, data }))
    }
    reader.readAsDataURL(hornUploadFile)
  }

  function sendAlertTest(fields: { profile: string; title: string; text: string }) {
    setAlertTestMessage(null)
    if (socketRef.current?.readyState !== WebSocket.OPEN) {
      setAlertTestMessage({ text: NOT_CONNECTED_ERROR, ok: false })
      return
    }
    socketRef.current.send(JSON.stringify({ type: 'alert_test', ...fields }))
  }

  function uploadAlertSound(slug: string, file: File) {
    setAlertSoundMessage(null)
    if (file.size > HORN_MAX_BYTES) {
      setAlertSoundMessage({ text: 'File is too large (max 8 MB).', ok: false })
      return
    }
    const socket = socketRef.current
    if (socket?.readyState !== WebSocket.OPEN) {
      setAlertSoundMessage({ text: NOT_CONNECTED_ERROR, ok: false })
      return
    }
    alertUploadRef.current = slug
    const reader = new FileReader()
    reader.onerror = () => {
      alertUploadRef.current = null
      setAlertSoundMessage({ text: 'Could not read the file.', ok: false })
    }
    reader.onload = () => {
      const data = String(reader.result).split(',', 2)[1] ?? ''
      socket.send(JSON.stringify({ type: 'upload_horn', team: `alert_${slug}`, data }))
    }
    reader.readAsDataURL(file)
  }

  function uploadAlertIcon(slug: string, file: File) {
    setAlertIconMessage(null)
    if (file.size > ALERT_ICON_MAX_BYTES) {
      setAlertIconMessage({ text: 'Image is too large (max 1 MB).', ok: false })
      return
    }
    const socket = socketRef.current
    if (socket?.readyState !== WebSocket.OPEN) {
      setAlertIconMessage({ text: NOT_CONNECTED_ERROR, ok: false })
      return
    }
    const reader = new FileReader()
    reader.onerror = () => setAlertIconMessage({ text: 'Could not read the file.', ok: false })
    reader.onload = () => {
      const data = String(reader.result).split(',', 2)[1] ?? ''
      socket.send(JSON.stringify({ type: 'upload_alert_icon', profile: slug, data }))
    }
    reader.readAsDataURL(file)
  }

  function removeAlertIcon(slug: string) {
    setAlertIconMessage(null)
    socketRef.current?.send(JSON.stringify({ type: 'delete_alert_icon', profile: slug }))
  }

  function setDemoMode(enabled: boolean) {
    if (socketRef.current?.readyState !== WebSocket.OPEN) return
    socketRef.current.send(JSON.stringify({ type: 'demo_mode', enabled }))
  }

  const demoOn = snapshot?.['demo mode'] === 'on'
  const demoAvailable = snapshot !== null && 'demo mode' in snapshot

  function testHorn() {
    if (hornTestTimerRef.current) clearTimeout(hornTestTimerRef.current)
    setHornTestMessage(null)
    if (socketRef.current?.readyState !== WebSocket.OPEN) {
      setHornTestMessage({ text: NOT_CONNECTED_ERROR, ok: false })
      return
    }
    setHornTesting(true)
    socketRef.current.send(JSON.stringify({ type: 'test_horn' }))
  }

  function playHorn(team: string) {
    if (hornActionTimerRef.current) clearTimeout(hornActionTimerRef.current)
    hornActionTeamRef.current = team
    setHornActionMessage(null)
    if (socketRef.current?.readyState !== WebSocket.OPEN) {
      setHornActionMessage({ team, text: NOT_CONNECTED_ERROR, ok: false })
      return
    }
    setHornActionBusy(team)
    socketRef.current.send(JSON.stringify({ type: 'play_horn', team }))
  }

  function downloadHorn(team: string) {
    if (hornActionTimerRef.current) clearTimeout(hornActionTimerRef.current)
    hornActionTeamRef.current = team
    setHornActionMessage(null)
    if (socketRef.current?.readyState !== WebSocket.OPEN) {
      setHornActionMessage({ team, text: NOT_CONNECTED_ERROR, ok: false })
      return
    }
    setHornActionBusy(team)
    setHornActionMessage({ team, text: 'Downloading...', ok: true })
    socketRef.current.send(JSON.stringify({ type: 'download_horn', team }))
  }

  function deleteHorn(team: string) {
    const label = hornLabel(team)
    if (!window.confirm(`Delete ${label}? This reverts to the shipped default.`)) return
    hornActionTeamRef.current = team
    setHornActionMessage(null)
    if (socketRef.current?.readyState !== WebSocket.OPEN) {
      setHornActionMessage({ team, text: NOT_CONNECTED_ERROR, ok: false })
      return
    }
    setHornActionBusy(team)
    socketRef.current.send(JSON.stringify({ type: 'delete_horn', team }))
  }

  return (
    <div className="container py-4" style={{ maxWidth: '75rem' }}>
      <header className="mb-4">
        <h1 className="h3 mb-0">Scoreboard</h1>
      </header>

      <div className="row g-3 mb-4">
        <div className="col-6 col-md-3">
          <div className="card h-100">
            <div className="card-body text-center py-2">
              <div className="text-body-secondary small">Connection</div>
              <div className="fs-5">{connectionBadge(connection)}</div>
            </div>
          </div>
        </div>
        <div className="col-6 col-md-3">
          <div className="card h-100">
            <div className="card-body text-center py-2">
              <div className="text-body-secondary small">Version</div>
              <div className="fs-5">{version ?? 'waiting...'}</div>
            </div>
          </div>
        </div>
        <div className="col-6 col-md-3">
          <div className="card h-100">
            <div className="card-body text-center py-2">
              <div className="text-body-secondary small">Software update</div>
              <div className="fs-5">{updateStatusLine(update)}</div>
            </div>
          </div>
        </div>
        <div className="col-6 col-md-3">
          <div className="card h-100">
            <div className="card-body text-center py-2">
              <div className="text-body-secondary small">Top team</div>
              <div className="fs-5">
                {!teamsState.value
                  ? 'waiting...'
                  : teamsState.value.teams.length
                    ? teamLabel(teamsState.value.teams[0], teamsAvailable)
                    : '(none yet)'}
              </div>
            </div>
          </div>
        </div>
      </div>

      <ul className="nav nav-tabs mb-4">
        {(['home', 'idle', 'display', 'audio', 'holidays', 'integrations', 'setup', 'cache', 'logs'] as const).map((name) => (
          <li className="nav-item" key={name}>
            <button
              type="button"
              className={`nav-link${page === name ? ' active' : ''}`}
              onClick={() => setPage(name)}
            >
              {
                {
                  home: 'Home',
                  idle: 'Idle screen config',
                  display: 'Display',
                  audio: 'Audio',
                  holidays: 'Holiday Cheer',
                  integrations: 'Integrations',
                  setup: 'Setup',
                  cache: 'Cache',
                  logs: 'Logs',
                }[name]
              }
            </button>
          </li>
        ))}
      </ul>

      {page === 'home' && (
        <>
      <div className="card mb-4">
        <div className="card-body">
          <h2 className="card-title h5">Board status</h2>
          {snapshot ? (
            Object.keys(snapshot).length === 0 ? (
              <p className="text-body-secondary mb-0">
                No live app to report on (local dev, or a board with no ScoreboardApp attached).
              </p>
            ) : (
              <div className="row row-cols-2 row-cols-md-4 g-2">
                {Object.entries(snapshot).map(([key, value]) => (
                  <div className="col" key={key}>
                    <div className="text-body-secondary small text-capitalize">{key}</div>
                    {/* pre-line: "Hockey recent problems" lists one problem per line (#317) */}
                    <div style={{ whiteSpace: 'pre-line', overflowWrap: 'anywhere' }}>
                      {value || '(none)'}
                    </div>
                  </div>
                ))}
              </div>
            )
          ) : (
            <p className="text-body-secondary mb-0">waiting for server...</p>
          )}
          {demoAvailable && (
            <div className="mt-3 d-flex align-items-center gap-2">
              {demoOn ? (
                <button type="button" className="btn btn-warning" onClick={() => setDemoMode(false)}>
                  End demo
                </button>
              ) : (
                <button type="button" className="btn btn-outline-primary" onClick={() => setDemoMode(true)}>
                  Start demo
                </button>
              )}
              {demoOn && (
                <span className="text-warning-emphasis small">
                  Demo mode is on: the panel shows synthetic scores, not real games.
                </span>
              )}
            </div>
          )}
        </div>
      </div>

      <LiveView
        enabled={liveView}
        onToggle={(enabled) => {
          setLiveViewError(null)
          setLiveView(enabled)
        }}
        onRefresh={() => {
          const socket = socketRef.current
          if (socket?.readyState === WebSocket.OPEN) {
            socket.send(JSON.stringify({ type: 'frame_refresh' }))
          }
        }}
        frame={frame}
        error={liveViewError}
      />

      <div className="row g-4">
      <div className="col-lg-6">

      <div className="card mb-4">
        <div className="card-body">
          <h2 className="card-title h5">My teams</h2>
          {teamsState.value ? (
            <TeamsCard
              value={teamsState.value}
              available={teamsAvailable}
              college={collegeTeams}
              max={teamsMax}
              onChange={(next) => teamsSave.edit(next)}
            />
          ) : (
            <p className="text-body-secondary mb-0">waiting for server...</p>
          )}
        </div>
      </div>


      </div>
      </div>
        </>
      )}

      {page === 'idle' && (
        <>
      <div className="row g-4">
      <div className="col-lg-6">

      <div className="card mb-4">
        <div className="card-body">
          <h2 className="card-title h5">Idle rotation</h2>
          {rotation ? (
            <form onSubmit={flushOnSubmit(rotationSave)}>
              <p className="text-body-secondary small">
                Screens shown when nothing you follow is on, in this order, the sports mixed.
                Consecutive rows of one sport show together, then the board moves to the other
                sport's; a sport with nothing to show is skipped. Up to {ROTATION_MAX_ROWS} rows.
                Empty falls back to each sport's built-in default.
              </p>
              {rotation.map((row, i) => (
                <div className="d-flex align-items-center gap-2 mb-2" key={i}>
                  <select
                    className="form-select"
                    style={{ width: 'auto' }}
                    aria-label={`rotation screen ${i + 1}`}
                    value={row.screen}
                    onChange={(e) => updateRow(i, { ...row, screen: e.target.value })}
                  >
                    <optgroup label="Hockey">
                      {HOCKEY_ROTATION_SCREENS.map((screen) => (
                        <option key={screen} value={screen}>
                          {screen}
                        </option>
                      ))}
                    </optgroup>
                    <optgroup label="Football">
                      {FOOTBALL_ROTATION_SCREENS.map((screen) => (
                        <option key={screen} value={screen}>
                          {screen}
                        </option>
                      ))}
                    </optgroup>
                    <optgroup label="College football">
                      {COLLEGE_ROTATION_SCREENS.map((screen) => (
                        <option key={screen} value={screen}>
                          {screen}
                        </option>
                      ))}
                    </optgroup>
                    <optgroup label="All sports">
                      {SHARED_ROTATION_SCREENS.map((screen) => (
                        <option key={screen} value={screen}>
                          {screen}
                        </option>
                      ))}
                    </optgroup>
                  </select>
                  <input
                    className="form-control"
                    style={{ width: '6rem' }}
                    type="number"
                    step="any"
                    min="0"
                    aria-label={`rotation seconds ${i + 1}`}
                    value={row.seconds}
                    onChange={(e) =>
                      numberEdit(
                        rotationSave,
                        e,
                        rotation.map((r, j) =>
                          j === i ? { ...row, seconds: Number(e.target.value) } : r,
                        ),
                        `rotation-seconds-${i}`,
                      )
                    }
                    onBlur={rotationSave.flush}
                  />
                  <span className="text-body-secondary small">seconds</span>
                  <button
                    type="button"
                    className="btn btn-outline-secondary btn-sm"
                    onClick={() => moveRow(i, -1)}
                    disabled={i === 0}
                    aria-label="Move up"
                  >
                    ↑
                  </button>
                  <button
                    type="button"
                    className="btn btn-outline-secondary btn-sm"
                    onClick={() => moveRow(i, 1)}
                    disabled={i === rotation.length - 1}
                    aria-label="Move down"
                  >
                    ↓
                  </button>
                  <button
                    type="button"
                    className="btn btn-outline-danger btn-sm"
                    onClick={() => removeRow(i)}
                  >
                    Remove
                  </button>
                </div>
              ))}
              <div className="d-flex align-items-center gap-3 mt-3">
                <button
                  type="button"
                  className="btn btn-outline-secondary"
                  onClick={addRow}
                  disabled={rotation.length >= ROTATION_MAX_ROWS}
                >
                  Add row
                </button>
              </div>
            </form>
          ) : (
            <p className="text-body-secondary mb-0">waiting for server...</p>
          )}
        </div>
      </div>

      </div>
      <div className="col-lg-6">

      <div className="card mb-4">
        <div className="card-body">
          <h2 className="card-title h5">Important dates</h2>
          {datesState.value ? (
            <DatesCard
              section={datesSave}
              value={datesState.value}
              available={datesAvailable}
              max={datesMax}
              rotationHasDates={rotation?.some((row) => row.screen === 'dates') ?? false}
              rotationCanTakeRow={!!rotation && rotation.length > 0 && rotation.length < ROTATION_MAX_ROWS}
              onAddToRotation={() => {
                if (rotation) rotationSave.edit([...rotation, { screen: 'dates', seconds: 8 }])
              }}
            />
          ) : (
            <p className="text-body-secondary mb-0">waiting for server...</p>
          )}
        </div>
      </div>

      <div className="card mb-4">
        <div className="card-body">
          <h2 className="card-title h5">Stock ticker</h2>
          {stocksState.value ? (
            <StocksCard
              section={stocksSave}
              value={stocksState.value}
              available={stocksAvailable}
              rotationHasStocks={rotation?.some((row) => row.screen === 'stocks') ?? false}
              rotationCanTakeRow={!!rotation && rotation.length > 0 && rotation.length < ROTATION_MAX_ROWS}
              onAddToRotation={() => {
                if (rotation) rotationSave.edit([...rotation, { screen: 'stocks', seconds: 20 }])
              }}
            />
          ) : (
            <p className="text-body-secondary mb-0">waiting for server...</p>
          )}
        </div>
      </div>

      </div>
      </div>
        </>
      )}

      {page === 'display' && (
        <>
      <div className="row g-4">
      <div className="col-lg-6">

      <div className="card mb-4">
        <div className="card-body">
          <h2 className="card-title h5">Screens</h2>
          {scoreboard ? (
            <form onSubmit={flushOnSubmit(scoreboardSave)}>
              {(
                [
                  ['show_clock_when_idle', 'Show clock when there are no games'],
                  ['show_clock_between_games', "Show clock between favourite's games"],
                  ['scores_grid', 'Show other games several at a time'],
                  ['show_logos', 'Show team logos'],
                  ['prefer_favourite', 'Prefer favourite when choosing a game'],
                ] as const
              ).map(([key, label]) => (
                <div className="form-check mb-2" key={key}>
                  <input
                    className="form-check-input"
                    type="checkbox"
                    id={`sb-${key}`}
                    checked={scoreboard[key]}
                    onChange={(e) =>
                      scoreboardSave.edit({ ...scoreboard, [key]: e.target.checked })
                    }
                  />
                  <label className="form-check-label" htmlFor={`sb-${key}`}>
                    {label}
                  </label>
                </div>
              ))}
              <div className="mb-3 mt-2">
                <label className="form-label" htmlFor="sb-logo-variant">
                  Logo variant
                </label>
                <select
                  className="form-select"
                  style={{ width: 'auto' }}
                  id="sb-logo-variant"
                  value={scoreboard.logo_variant}
                  onChange={(e) =>
                    scoreboardSave.edit({ ...scoreboard, logo_variant: e.target.value })
                  }
                >
                  <option value="dark">dark</option>
                  <option value="light">light</option>
                </select>
              </div>
            </form>
          ) : (
            <p className="text-body-secondary mb-0">waiting for server...</p>
          )}
        </div>
      </div>


      <div className="card mb-4">
        <div className="card-body">
          <h2 className="card-title h5">Game timing</h2>
          {scoreboard ? (
            <form onSubmit={flushOnSubmit(scoreboardSave)}>
              {(
                [
                  ['rotate_seconds', 'Seconds per game in rotation'],
                  ['poll_seconds', 'Score poll interval (seconds)'],
                  ['live_poll_seconds', 'Live score poll interval (seconds)'],
                  ['shootout_poll_seconds', 'Shootout poll interval (seconds)'],
                  ['countdown_hours', 'Countdown window before puck drop (hours)'],
                  ['final_hold_minutes', 'Final score hold time (minutes)'],
                  ['goal_flash_seconds', 'Goal celebration duration (seconds, 4–15)'],
                  ['goal_detail_seconds', 'Goal detail duration (seconds)'],
                  ['three_stars_seconds', 'Three stars duration (seconds)'],
                  ['broadcast_delay_seconds', 'TV broadcast delay (seconds)'],
                ] as const
              ).map(([key, label]) => (
                <div className="mb-3" key={key}>
                  <label className="form-label" htmlFor={`sb-${key}`}>
                    {label}
                  </label>
                  <input
                    className="form-control"
                    style={{ maxWidth: '10rem' }}
                    id={`sb-${key}`}
                    type="number"
                    step="any"
                    {...(NUMBER_LIMITS[key] ?? {})}
                    value={scoreboard[key]}
                    onChange={(e) =>
                      numberEdit(scoreboardSave, e, { ...scoreboard, [key]: Number(e.target.value) })
                    }
                    onBlur={scoreboardSave.flush}
                  />
                </div>
              ))}
            </form>
          ) : (
            <p className="text-body-secondary mb-0">waiting for server...</p>
          )}
        </div>
      </div>


      <div className="card mb-4">
        <div className="card-body">
          <h2 className="card-title h5">Brightness</h2>
          {panel ? (
            <form onSubmit={saveBrightness}>
              <div className="mb-3">
                <label className="form-label" htmlFor="panel-brightness">
                  Brightness (1-100)
                </label>
                <input
                  className="form-control"
                  style={{ maxWidth: '10rem' }}
                  id="panel-brightness"
                  type="number"
                  step="1"
                  min="1"
                  max="100"
                  value={panel.brightness}
                  onChange={(e) => setPanel({ ...panel, brightness: Number(e.target.value) })}
                />
              </div>
              <div className="form-check mb-3">
                <input
                  className="form-check-input"
                  type="checkbox"
                  id="panel-auto-brightness"
                  checked={panel.auto_brightness}
                  onChange={(e) => setPanel({ ...panel, auto_brightness: e.target.checked })}
                />
                <label className="form-check-label" htmlFor="panel-auto-brightness">
                  Auto brightness from ambient sensor
                </label>
              </div>
              {(
                [
                  ['min_brightness', 'Auto-brightness minimum'],
                  ['max_brightness', 'Auto-brightness maximum'],
                ] as const
              ).map(([key, label]) => (
                <div className="mb-3" key={key}>
                  <label className="form-label" htmlFor={`panel-${key}`}>
                    {label}
                  </label>
                  <input
                    className="form-control"
                    style={{ maxWidth: '10rem' }}
                    id={`panel-${key}`}
                    type="number"
                    step="1"
                    min="1"
                    max="100"
                    value={panel[key]}
                    onChange={(e) => setPanel({ ...panel, [key]: Number(e.target.value) })}
                  />
                </div>
              ))}
              <div className="mb-3">
                <label className="form-label" htmlFor="panel-brightness-poll-seconds">
                  Brightness sensor poll interval (seconds)
                </label>
                <input
                  className="form-control"
                  style={{ maxWidth: '10rem' }}
                  id="panel-brightness-poll-seconds"
                  type="number"
                  step="any"
                  value={panel.brightness_poll_seconds}
                  onChange={(e) =>
                    setPanel({ ...panel, brightness_poll_seconds: Number(e.target.value) })
                  }
                />
              </div>
              <div className="d-flex align-items-center gap-3 mt-3">
                <button type="submit" className="btn btn-primary" disabled={panelSaveStatus === 'saving'}>
                  Save brightness
                </button>
                {saveFeedback(panelSaveStatus, panelSaveError)}
              </div>
            </form>
          ) : (
            <p className="text-body-secondary mb-0">waiting for server...</p>
          )}
        </div>
      </div>


      </div>
      <div className="col-lg-6">

      {showsCollege && footballRotation && collegeChoices && (
        <div className="card mb-4" id="college-settings">
          <div className="card-body">
            <h2 className="card-title h5">College football</h2>
            <form onSubmit={flushOnSubmit(footballRotationSave)}>
              <div className="row g-3">
                <div className="col-sm-6">
                  <label className="form-label" htmlFor="college-poll">
                    Which poll means &ldquo;ranked&rdquo;
                  </label>
                  <select
                    className="form-select"
                    id="college-poll"
                    value={footballRotation.college_poll}
                    onChange={(e) =>
                      footballRotationSave.edit({ ...footballRotation, college_poll: e.target.value })
                    }
                  >
                    {collegeChoices.polls.map((poll) => (
                      <option key={poll} value={poll}>
                        {COLLEGE_POLL_LABELS[poll] ?? poll}
                      </option>
                    ))}
                  </select>
                  <div className="form-text">
                    The rank numbers on the screens and the upset alert all follow this one poll.
                  </div>
                </div>
                <div className="col-sm-6">
                  <label className="form-label" htmlFor="college-scores">
                    Scores grid shows
                  </label>
                  <select
                    className="form-select"
                    id="college-scores"
                    value={footballRotation.college_scores}
                    onChange={(e) =>
                      footballRotationSave.edit({
                        ...footballRotation,
                        college_scores: e.target.value,
                      })
                    }
                  >
                    {collegeChoices.scores.map((choice) => (
                      <option key={choice} value={choice}>
                        {COLLEGE_SCORES_LABELS[choice] ?? choice}
                      </option>
                    ))}
                  </select>
                  <div className="form-text">
                    For the <code>cfb_scores</code> screen in the Idle rotation; ranked games come
                    first either way.
                  </div>
                </div>
              </div>
              <div className="form-check mt-3">
                <input
                  className="form-check-input"
                  type="checkbox"
                  id="college-champion-screen"
                  checked={footballRotation.champion_screen}
                  onChange={(e) =>
                    footballRotationSave.edit({
                      ...footballRotation,
                      champion_screen: e.target.checked,
                    })
                  }
                />
                <label className="form-check-label" htmlFor="college-champion-screen">
                  National champion
                </label>
                <div className="form-text">
                  A gold trophy on the championship game's preview, and a NATIONAL CHAMPIONS screen
                  for the winner once it is final (held for the final hold). Your lead team's
                  touchdown sound plays only if it wins the title; anyone else's is silent.
                </div>
              </div>
              <div className="form-check mt-3">
                <input
                  className="form-check-input"
                  type="checkbox"
                  id="college-upset-alert"
                  checked={footballRotation.upset_alert}
                  onChange={(e) =>
                    footballRotationSave.edit({ ...footballRotation, upset_alert: e.target.checked })
                  }
                />
                <label className="form-check-label" htmlFor="college-upset-alert">
                  Upset alert
                </label>
                <div className="form-text">
                  When a ranked team is losing to a lower-ranked or unranked one from halftime on, or
                  has lost, and one of the two is in your list (your team being upset, or your team
                  pulling the upset), the board interrupts with a card naming both teams. It is
                  silent, and a game with neither team in your list never alerts.
                </div>
              </div>
              <div className="row g-3 mt-1">
                <div className="col-sm-6">
                  <label className="form-label" htmlFor="college-cfp-field">
                    Playoff field (teams)
                  </label>
                  <input
                    className="form-control"
                    id="college-cfp-field"
                    type="number"
                    step="1"
                    min={collegeChoices.cfp_field[0]}
                    max={collegeChoices.cfp_field[1]}
                    value={footballRotation.cfp_field}
                    onChange={(e) =>
                      numberEdit(footballRotationSave, e, {
                        ...footballRotation,
                        cfp_field: Number(e.target.value),
                      })
                    }
                    onBlur={footballRotationSave.flush}
                  />
                  <div className="form-text">
                    A line on the CFP Rankings screen after this many teams. 12 is the 12-team
                    playoff; change it if the format does.
                  </div>
                </div>
              </div>
              <div className="row g-3 mt-1">
                <div className="col-sm-6">
                  <label className="form-label" htmlFor="college-upset-seconds">
                    Alert stays up for (seconds)
                  </label>
                  <input
                    className="form-control"
                    id="college-upset-seconds"
                    type="number"
                    step="any"
                    min={collegeChoices.upset_seconds[0]}
                    max={collegeChoices.upset_seconds[1]}
                    value={footballRotation.upset_seconds}
                    onChange={(e) =>
                      numberEdit(footballRotationSave, e, {
                        ...footballRotation,
                        upset_seconds: Number(e.target.value),
                      })
                    }
                    onBlur={footballRotationSave.flush}
                  />
                  <div className="form-text">
                    {collegeChoices.upset_seconds[0]} to {collegeChoices.upset_seconds[1]}.
                  </div>
                </div>
                <div className="col-sm-6">
                  <label className="form-label" htmlFor="college-upset-gap">
                    Smallest upset (places)
                  </label>
                  <input
                    className="form-control"
                    id="college-upset-gap"
                    type="number"
                    step="1"
                    min={collegeChoices.upset_min_gap[0]}
                    max={collegeChoices.upset_min_gap[1]}
                    value={footballRotation.upset_min_gap}
                    onChange={(e) =>
                      numberEdit(footballRotationSave, e, {
                        ...footballRotation,
                        upset_min_gap: Number(e.target.value),
                      })
                    }
                    onBlur={footballRotationSave.flush}
                  />
                  <div className="form-text">
                    How many places lower the leading team must be ranked. 1 is any lower-ranked
                    team and every unranked one; with 5, a #3 team losing to a #6 does not alert but
                    losing to a #8 does.
                  </div>
                </div>
              </div>
            </form>
          </div>
        </div>
      )}

      {showsFootball && footballRotation && (
        <div className="card mb-4">
          <div className="card-body">
            <h2 className="card-title h5">Football between games</h2>
            <form onSubmit={flushOnSubmit(footballRotationSave)}>
                  <p className="text-body-secondary small">
                    The countdown, the final and the bye-week screen join the rotation by themselves
                    when they apply (128px panels only). How long they wait and last:
                  </p>
                <div className="row g-3">
                  <div className="col-sm-6">
                    <label className="form-label" htmlFor="football-final-hold">
                      Hold the final for (minutes)
                    </label>
                    <input
                      className="form-control"
                      id="football-final-hold"
                      type="number"
                      step="any"
                      min="1"
                      max="720"
                      value={footballRotation.final_hold_minutes}
                      onChange={(e) =>
                        numberEdit(footballRotationSave, e, {
                          ...footballRotation,
                          final_hold_minutes: Number(e.target.value),
                        })
                      }
                      onBlur={footballRotationSave.flush}
                    />
                  </div>
                  <div className="col-sm-6">
                    <label className="form-label" htmlFor="football-countdown-window">
                      Countdown starts before kickoff (minutes)
                    </label>
                    <input
                      className="form-control"
                      id="football-countdown-window"
                      type="number"
                      step="any"
                      min="1"
                      max="720"
                      value={footballRotation.countdown_minutes}
                      onChange={(e) =>
                        numberEdit(footballRotationSave, e, {
                          ...footballRotation,
                          countdown_minutes: Number(e.target.value),
                        })
                      }
                      onBlur={footballRotationSave.flush}
                    />
                    <div className="col-sm-6">
                    <label className="form-label" htmlFor="football-page-seconds">
                      Seconds per page, standings and week (0 = split the row&apos;s seconds)
                    </label>
                    <input
                      className="form-control"
                      id="football-page-seconds"
                      type="number"
                      step="any"
                      min="0"
                      max="60"
                      value={footballRotation.page_seconds}
                      onChange={(e) =>
                        numberEdit(footballRotationSave, e, {
                          ...footballRotation,
                          page_seconds: Number(e.target.value),
                        })
                      }
                      onBlur={footballRotationSave.flush}
                    />
                  </div>
                </div>
                </div>
                <div className="mt-3">
                  {(
                    [
                      ['show_countdown', 'Countdown before kickoff'],
                      ['show_bye', 'Bye-week screen'],
                      ['show_final', 'Hold the final after a game'],
                      ['show_redzone', 'Red zone alert over the idle screens'],
                    ] as const
                  ).map(([key, label]) => (
                    <div className="form-check" key={key}>
                      <input
                        className="form-check-input"
                        type="checkbox"
                        id={`football-${key}`}
                        checked={footballRotation[key]}
                        onChange={(e) =>
                          footballRotationSave.edit({ ...footballRotation, [key]: e.target.checked })
                        }
                      />
                      <label className="form-check-label" htmlFor={`football-${key}`}>
                        {label}
                      </label>
                    </div>
                  ))}
                </div>
            </form>
          </div>
        </div>
      )}

      {showsFootball && footballRotation && (
        <div className="card mb-4">
          <div className="card-body">
            <h2 className="card-title h5">Football game screen lengths</h2>
            <p className="text-body-secondary small">
              How long each in-game screen stays up, in seconds. Each is held to its range.
            </p>
            <div className="row g-3">
              {(
                [
                  ['play', 'Play animation'],
                  ['playtext', 'Play text'],
                  ['score', 'Score celebration'],
                  ['score_detail', 'Score detail card'],
                  ['quick', "Followed team's score"],
                  ['fg_miss', 'Missed field goal'],
                  ['turnover', 'Turnover'],
                  ['reversal', 'Reversal'],
                  ['cointoss', 'Coin toss'],
                  ['stats', 'Team stats page (official timeout)'],
                  ['redzone', 'Red zone alert (over the idle screens)'],
                ] as const
              ).map(([key, label]) => {
                const range = footballTimingRanges[key]
                return (
                  <div className="col-sm-4" key={key}>
                    <label className="form-label" htmlFor={`football-timing-${key}`}>
                      {label}
                    </label>
                    <input
                      className="form-control"
                      id={`football-timing-${key}`}
                      type="number"
                      step="any"
                      min={range?.[1]}
                      max={range?.[2]}
                      value={footballRotation.timings[key] ?? ''}
                      onChange={(e) =>
                        numberEdit(footballRotationSave, e, {
                          ...footballRotation,
                          timings: { ...footballRotation.timings, [key]: Number(e.target.value) },
                        })
                      }
                      onBlur={footballRotationSave.flush}
                    />
                  </div>
                )
              })}
            </div>
          </div>
        </div>
      )}

      <div className="card mb-4">
        <div className="card-body">
          <h2 className="card-title h5">Night mode</h2>
          {nightMode ? (
            <form onSubmit={flushOnSubmit(nightModeSave)}>
              <div className="form-check mb-3">
                <input
                  className="form-check-input"
                  type="checkbox"
                  id="night-mode-enabled"
                  checked={nightMode.enabled}
                  onChange={(e) => nightModeSave.edit({ ...nightMode, enabled: e.target.checked })}
                />
                <label className="form-check-label" htmlFor="night-mode-enabled">
                  Night mode enabled
                </label>
              </div>
              <div className="d-flex gap-3">
                <div className="mb-3">
                  <label className="form-label" htmlFor="night-mode-start-time">
                    Dim window start (24-hour HH:MM)
                  </label>
                  <input
                    className="form-control"
                    style={{ maxWidth: '8rem' }}
                    id="night-mode-start-time"
                    type="text"
                    value={nightMode.start_time}
                    onChange={(e) =>
                      nightModeSave.edit(
                        { ...nightMode, start_time: e.target.value },
                        TYPING_DELAY_MS,
                      )
                    }
                    onBlur={nightModeSave.flush}
                  />
                </div>
                <div className="mb-3">
                  <label className="form-label" htmlFor="night-mode-end-time">
                    Dim window end (24-hour HH:MM)
                  </label>
                  <input
                    className="form-control"
                    style={{ maxWidth: '8rem' }}
                    id="night-mode-end-time"
                    type="text"
                    value={nightMode.end_time}
                    onChange={(e) =>
                      nightModeSave.edit(
                        { ...nightMode, end_time: e.target.value },
                        TYPING_DELAY_MS,
                      )
                    }
                    onBlur={nightModeSave.flush}
                  />
                </div>
              </div>
              <div className="mb-3">
                <label className="form-label" htmlFor="night-mode-dim-brightness">
                  Dimmed brightness (0-100)
                </label>
                <input
                  className="form-control"
                  style={{ maxWidth: '10rem' }}
                  id="night-mode-dim-brightness"
                  type="number"
                  step="1"
                  min="0"
                  max="100"
                  value={nightMode.dim_brightness}
                  onChange={(e) =>
                    numberEdit(nightModeSave, e, {
                      ...nightMode,
                      dim_brightness: Number(e.target.value),
                    })
                  }
                  onBlur={nightModeSave.flush}
                />
              </div>
              <div className="mb-3">
                <label className="form-label" htmlFor="night-mode-suppress-scope">
                  Suppress scope
                </label>
                <select
                  className="form-select"
                  style={{ width: 'auto' }}
                  id="night-mode-suppress-scope"
                  value={nightMode.suppress_scope}
                  onChange={(e) =>
                    nightModeSave.edit({ ...nightMode, suppress_scope: e.target.value })
                  }
                >
                  <option value="tracked">tracked (favourite's game only)</option>
                  <option value="all">all (any live game)</option>
                </select>
              </div>
              <div className="mb-3">
                <label className="form-label" htmlFor="night-mode-cooldown-minutes">
                  Cooldown after game ends (minutes)
                </label>
                <input
                  className="form-control"
                  style={{ maxWidth: '10rem' }}
                  id="night-mode-cooldown-minutes"
                  type="number"
                  step="any"
                  min="0"
                  value={nightMode.cooldown_minutes}
                  onChange={(e) =>
                    numberEdit(nightModeSave, e, {
                      ...nightMode,
                      cooldown_minutes: Number(e.target.value),
                    })
                  }
                  onBlur={nightModeSave.flush}
                />
              </div>
            </form>
          ) : (
            <p className="text-body-secondary mb-0">waiting for server...</p>
          )}
        </div>
      </div>

      </div>
      </div>
        </>
      )}

      {page === 'setup' && (
        <>
      <div className="row g-4">
      <div className="col-lg-6">

      <div className="card mb-4">
        <div className="card-body">
          <h2 className="card-title h5">Panel</h2>
          {panel ? (
            <form onSubmit={savePanel}>
              <h3 className="h6 text-body-secondary mt-2">
                Geometry <span className="badge text-bg-secondary fw-normal">restart required</span>
              </h3>
              {(
                [
                  ['rows', 'Rows per panel'],
                  ['cols', 'Columns per panel'],
                  ['chain_length', 'Chain length'],
                  ['parallel', 'Parallel chains'],
                ] as const
              ).map(([key, label]) => (
                <div className="mb-3" key={key}>
                  <label className="form-label" htmlFor={`panel-${key}`}>
                    {label}
                  </label>
                  <input
                    className="form-control"
                    style={{ maxWidth: '10rem' }}
                    id={`panel-${key}`}
                    type="number"
                    step="1"
                    value={panel[key]}
                    onChange={(e) => setPanel({ ...panel, [key]: Number(e.target.value) })}
                  />
                </div>
              ))}

              <h3 className="h6 text-body-secondary mt-4">
                Driver / PWM <span className="badge text-bg-secondary fw-normal">restart required</span>
              </h3>
              <div className="mb-3">
                <label className="form-label" htmlFor="panel-hardware-mapping">
                  Adapter board (hardware mapping)
                </label>
                <select
                  className="form-select"
                  style={{ width: 'auto' }}
                  id="panel-hardware-mapping"
                  value={panel.hardware_mapping}
                  onChange={(e) => setPanel({ ...panel, hardware_mapping: e.target.value })}
                >
                  {/* Board names, not driver names (#172) -- same wording as
                      config.py's PANEL_HARDWARE_MAPPING_LABELS on the setup page. */}
                  <option value="regular">Standard HUB75 adapter (Seengreat, XICOOLEE, WatangTech)</option>
                  <option value="adafruit-hat">Adafruit RGB Matrix Bonnet or HAT</option>
                  <option value="adafruit-hat-pwm">
                    Adafruit Bonnet or HAT with the GPIO4-GPIO18 solder mod
                  </option>
                </select>
              </div>
              <div className="mb-3">
                <label className="form-label" htmlFor="panel-rgb-sequence">
                  RGB sequence (colour wire order)
                </label>
                <select
                  className="form-select"
                  style={{ width: 'auto' }}
                  id="panel-rgb-sequence"
                  value={panel.rgb_sequence}
                  onChange={(e) => setPanel({ ...panel, rgb_sequence: e.target.value })}
                >
                  {(['RGB', 'RBG', 'GRB', 'GBR', 'BRG', 'BGR'] as const).map((seq) => (
                    <option key={seq} value={seq}>
                      {seq}
                    </option>
                  ))}
                </select>
              </div>
              {(
                [
                  ['gpio_slowdown', 'GPIO slowdown'],
                  ['pwm_bits', 'PWM bits'],
                  ['pwm_lsb_nanoseconds', 'PWM LSB nanoseconds'],
                  ['limit_refresh_rate_hz', 'Refresh rate limit (Hz, 0 = unlimited)'],
                ] as const
              ).map(([key, label]) => (
                <div className="mb-3" key={key}>
                  <label className="form-label" htmlFor={`panel-${key}`}>
                    {label}
                  </label>
                  <input
                    className="form-control"
                    style={{ maxWidth: '10rem' }}
                    id={`panel-${key}`}
                    type="number"
                    step="1"
                    value={panel[key]}
                    onChange={(e) => setPanel({ ...panel, [key]: Number(e.target.value) })}
                  />
                </div>
              ))}
              <div className="form-check mb-3">
                <input
                  className="form-check-input"
                  type="checkbox"
                  id="panel-disable-hardware-pulsing"
                  checked={panel.disable_hardware_pulsing}
                  onChange={(e) =>
                    setPanel({ ...panel, disable_hardware_pulsing: e.target.checked })
                  }
                />
                <label className="form-check-label" htmlFor="panel-disable-hardware-pulsing">
                  Disable hardware pulsing
                </label>
              </div>
              <div className="mb-3">
                <label className="form-label" htmlFor="panel-pixel-mapper">
                  Pixel mapper (blank for none)
                </label>
                <input
                  className="form-control"
                  id="panel-pixel-mapper"
                  type="text"
                  value={panel.pixel_mapper}
                  onChange={(e) => setPanel({ ...panel, pixel_mapper: e.target.value })}
                />
              </div>

              <div className="d-flex align-items-center gap-3 mt-3">
                <button
                  type="submit"
                  className="btn btn-primary"
                  disabled={panelSaveStatus === 'saving'}
                >
                  Save Panel
                </button>
                {saveFeedback(panelSaveStatus, panelSaveError)}
              </div>
            </form>
          ) : (
            <p className="text-body-secondary mb-0">waiting for server...</p>
          )}
        </div>
      </div>

      </div>
      <div className="col-lg-6">

      <div className="card mb-4">
        <div className="card-body">
          <h2 className="card-title h5">Time zone</h2>
          {scoreboard ? (
            <form onSubmit={flushOnSubmit(scoreboardSave)}>
              <div className="mb-3">
                <label className="form-label" htmlFor="sb-timezone">
                  Timezone
                </label>
                <select
                  className="form-select"
                  style={{ width: 'auto' }}
                  id="sb-timezone"
                  value={scoreboard.timezone}
                  onChange={(e) => scoreboardSave.edit({ ...scoreboard, timezone: e.target.value })}
                >
                  {!US_TIMEZONES.some(([zone]) => zone === scoreboard.timezone) && (
                    <option value={scoreboard.timezone}>{scoreboard.timezone}</option>
                  )}
                  {US_TIMEZONES.map(([zone, label]) => (
                    <option key={zone} value={zone}>
                      {label}
                    </option>
                  ))}
                </select>
              </div>
            </form>
          ) : (
            <p className="text-body-secondary mb-0">waiting for server...</p>
          )}
        </div>
      </div>


      <div className="card mb-4">
        <div className="card-body">
          <h2 className="card-title h5">Status page</h2>
          {status ? (
            <form onSubmit={saveStatus}>
              <div className="form-check mb-3">
                <input
                  className="form-check-input"
                  type="checkbox"
                  id="status-enabled"
                  checked={status.enabled}
                  onChange={(e) => setStatus({ ...status, enabled: e.target.checked })}
                />
                <label className="form-check-label" htmlFor="status-enabled">
                  Status page enabled
                </label>
              </div>
              <div className="mb-3">
                <label className="form-label" htmlFor="status-hostname">
                  Board name
                </label>
                <div className="input-group" style={{ maxWidth: '24rem' }}>
                  <input
                    className="form-control"
                    id="status-hostname"
                    type="text"
                    placeholder={status.board_name ?? 'scoreboard-xxxx'}
                    value={status.hostname}
                    onChange={(e) => setStatus({ ...status, hostname: e.target.value })}
                  />
                  <span className="input-group-text">.local</span>
                </div>
                <div className="form-text">
                  {status.board_name ? (
                    <>
                      Open this page at{' '}
                      <a href={`http://${status.board_name}.local`}>
                        http://{status.board_name}.local
                      </a>
                      .{' '}
                    </>
                  ) : null}
                  Letters, digits and hyphens only; leave empty to keep the default name.
                </div>
              </div>
              <div className="form-check mb-3">
                <input
                  className="form-check-input"
                  type="checkbox"
                  id="status-local-alias"
                  checked={status.local_alias}
                  onChange={(e) => setStatus({ ...status, local_alias: e.target.checked })}
                />
                <label className="form-check-label" htmlFor="status-local-alias">
                  Also answer to scoreboard.local (only if no other board already has it)
                </label>
              </div>
              <div className="mb-3">
                <label className="form-label" htmlFor="status-port">
                  Status page port
                </label>
                <input
                  className="form-control"
                  style={{ maxWidth: '10rem' }}
                  id="status-port"
                  type="number"
                  step="1"
                  value={status.port}
                  onChange={(e) => setStatus({ ...status, port: Number(e.target.value) })}
                />
              </div>
              <div className="mb-3">
                <label className="form-label" htmlFor="status-alias-port">
                  Second port (keeps old :8080 bookmarks working; 0 = off)
                </label>
                <input
                  className="form-control"
                  style={{ maxWidth: '10rem' }}
                  id="status-alias-port"
                  type="number"
                  step="1"
                  value={status.alias_port}
                  onChange={(e) => setStatus({ ...status, alias_port: Number(e.target.value) })}
                />
              </div>
              <div className="d-flex align-items-center gap-3">
                <button
                  type="submit"
                  className="btn btn-primary"
                  disabled={statusSaveStatus === 'saving'}
                >
                  Save Status page
                </button>
                {saveFeedback(statusSaveStatus, statusSaveError)}
              </div>
            </form>
          ) : (
            <p className="text-body-secondary mb-0">waiting for server...</p>
          )}
        </div>
      </div>

      <div className="card mb-4">
        <div className="card-body">
          <h2 className="card-title h5">Wi-Fi</h2>
          <p className="text-body-secondary small">
            Network name and password are set from the board's own setup page, not here -- this
            only tunes how long a join attempt waits before deciding it failed.
          </p>
          {wifi ? (
            <form onSubmit={flushOnSubmit(wifiSave)}>
              <div className="mb-3">
                <label className="form-label" htmlFor="wifi-connect-timeout-seconds">
                  Join attempt timeout (seconds)
                </label>
                <input
                  className="form-control"
                  style={{ maxWidth: '10rem' }}
                  id="wifi-connect-timeout-seconds"
                  type="number"
                  step="any"
                  min="0"
                  value={wifi.connect_timeout_seconds}
                  onChange={(e) =>
                    numberEdit(wifiSave, e, {
                      ...wifi,
                      connect_timeout_seconds: Number(e.target.value),
                    })
                  }
                  onBlur={wifiSave.flush}
                />
              </div>
            </form>
          ) : (
            <p className="text-body-secondary mb-0">waiting for server...</p>
          )}
        </div>
      </div>

      <div className="card mb-4">
        <div className="card-body">
          <h2 className="card-title h5">Software update</h2>
          {update ? (
            <>
              <p className="mb-1">Installed: {update.installed}</p>
              <div className="mb-2">
                <label htmlFor="update-branch" className="form-label small mb-1">
                  Follow releases from
                </label>
                <select
                  id="update-branch"
                  className="form-select form-select-sm w-auto"
                  value={update.branch}
                  onChange={(e) => chooseBranch(e.target.value)}
                  disabled={updatePhase !== 'idle'}
                >
                  {update.channels.map((name) => (
                    <option key={name} value={name}>
                      {name === 'main' ? 'main (stable)' : `${name} (test builds)`}
                    </option>
                  ))}
                </select>
                {update.branch !== 'main' && (
                  <div className="text-warning small mt-1">
                    Test builds from the {update.branch} branch may be unfinished. Choose main to
                    return to stable releases.
                  </div>
                )}
              </div>
              <div className="form-check form-switch mb-2">
                <input
                  id="update-auto-apply"
                  className="form-check-input"
                  type="checkbox"
                  role="switch"
                  checked={update.auto_apply}
                  onChange={(e) => chooseAutoApply(e.target.checked)}
                  disabled={updatePhase !== 'idle'}
                />
                <label htmlFor="update-auto-apply" className="form-check-label">
                  Install updates automatically
                </label>
                <div className="text-body-secondary small">
                  Checks every hour. When a new stable release is found, it installs between 02:00
                  and 06:00 (the panel goes dark for about 20 seconds) and rolls back by itself if
                  it doesn't start. Test builds from other branches are never installed
                  automatically.
                </div>
              </div>
              {update.latest && <p className="mb-1">Latest release: {update.latest}</p>}
              {update.checked_at && (
                <p className="text-body-secondary small mb-1">Last checked: {update.checked_at}</p>
              )}
              {update.error && <p className="text-danger mb-1">{update.error}</p>}
              {!update.error && update.reason && (
                <p className="text-body-secondary small mb-1">{update.reason}</p>
              )}
              {update.available && update.image_changes?.status === 'unknown' && (
                <p className="text-warning small mb-1" data-testid="image-changes-unknown">
                  Can't tell whether this release changes image-level files (scripts, services,
                  packages): this board has no record from when it was flashed. Reflashing is
                  recommended. The app update itself still installs.
                </p>
              )}
              {update.available && update.image_changes?.status === 'differs' && (
                <div className="text-warning small mb-1" data-testid="image-changes-differs">
                  <p className="mb-1">
                    This release changes image-level files the in-app update can't install. The app
                    update still applies, but a reflash is needed for:
                  </p>
                  {update.image_changes.files.length > 0 && (
                    <ul className="mb-1">
                      {update.image_changes.files.map((name) => (
                        <li key={name}>{name}</li>
                      ))}
                    </ul>
                  )}
                  {update.image_changes.command && (
                    <p className="mb-1">
                      New packages can be installed by hand:{' '}
                      <code>{update.image_changes.command}</code>
                    </p>
                  )}
                </div>
              )}
              {update.last_apply && (
                <p className="text-body-secondary small mb-1">Last install: {update.last_apply}</p>
              )}
              <div className="d-flex align-items-center gap-3 mt-3">
                <button
                  type="button"
                  className="btn btn-outline-secondary"
                  onClick={checkForUpdate}
                  disabled={updatePhase !== 'idle'}
                >
                  Check for updates now
                </button>
                {update.available && update.applicable && (
                  <button
                    type="button"
                    className="btn btn-primary"
                    onClick={applyUpdate}
                    disabled={updatePhase !== 'idle'}
                  >
                    Install {update.latest}
                  </button>
                )}
                {updatePhase === 'checking' && (
                  <span className="text-body-secondary">Checking...</span>
                )}
                {updatePhase === 'applying' && (
                  <span className="text-body-secondary">
                    Installing. The board restarts and rolls back by itself if it doesn't come up.
                  </span>
                )}
                {updateActionError && <span className="text-danger">{updateActionError}</span>}
              </div>
            </>
          ) : (
            <p className="text-body-secondary mb-0">waiting for server...</p>
          )}
        </div>
      </div>

      <div className="card mb-4">
        <div className="card-body">
          <h2 className="card-title h5">Reboot / Shut down</h2>
          <p className="text-body-secondary small">
            Reboots the whole board to apply any "applies after restart" change. This interrupts
            whatever is on screen right now, including a live game. Shut down powers it off
            completely: it stays off until someone power-cycles it.
          </p>
          {rebooting ? (
            <p className="text-warning mb-0">Rebooting the board now...</p>
          ) : shuttingDown ? (
            <p className="text-warning mb-0">
              Shutting the board down. It stays off until it is power-cycled.
            </p>
          ) : (
            <div className="d-flex align-items-center gap-3">
              <button type="button" className="btn btn-danger" onClick={rebootBoard}>
                Reboot board
              </button>
              <button type="button" className="btn btn-outline-danger" onClick={shutdownBoard}>
                Shut down board
              </button>
              {rebootError && <span className="text-danger">{rebootError}</span>}
            </div>
          )}
        </div>
      </div>

      </div>
      </div>
        </>
      )}

      {page === 'audio' && (
        <>
      <div className="card mb-4">
        <div className="card-body">
          <h2 className="card-title h5">Audio</h2>
          {audio ? (
            <form onSubmit={flushOnSubmit(audioSave)}>
              <div className="form-check mb-3">
                <input
                  className="form-check-input"
                  type="checkbox"
                  id="audio-enabled"
                  checked={audio.enabled}
                  onChange={(e) => audioSave.edit({ ...audio, enabled: e.target.checked })}
                />
                <label className="form-check-label" htmlFor="audio-enabled">
                  Goal horn enabled
                </label>
              </div>
              <div className="form-check mb-3">
                <input
                  className="form-check-input"
                  type="checkbox"
                  id="audio-ding"
                  checked={audio.ding}
                  onChange={(e) => audioSave.edit({ ...audio, ding: e.target.checked })}
                />
                <label className="form-check-label" htmlFor="audio-ding">
                  Play the secondary sound when a team you follow scores
                </label>
              </div>
              <div className="form-check mb-3">
                <input
                  className="form-check-input"
                  type="checkbox"
                  id="audio-wah-wah"
                  checked={audio.wah_wah}
                  onChange={(e) => audioSave.edit({ ...audio, wah_wah: e.target.checked })}
                />
                <label className="form-check-label" htmlFor="audio-wah-wah">
                  Play the wah wah when the team you are playing scores
                </label>
              </div>
              <div className="mb-3">
                <label className="form-label" htmlFor="audio-device">
                  ALSA device (blank for default)
                </label>
                <input
                  className="form-control"
                  id="audio-device"
                  type="text"
                  value={audio.device}
                  onChange={(e) =>
                    audioSave.edit({ ...audio, device: e.target.value }, TYPING_DELAY_MS)
                  }
                  onBlur={audioSave.flush}
                />
              </div>
              <div className="mb-3">
                <label className="form-label" htmlFor="audio-horn-dir">
                  Horn directory override (blank for default)
                </label>
                <input
                  className="form-control"
                  id="audio-horn-dir"
                  type="text"
                  value={audio.horn_dir}
                  onChange={(e) =>
                    audioSave.edit({ ...audio, horn_dir: e.target.value }, TYPING_DELAY_MS)
                  }
                  onBlur={audioSave.flush}
                />
              </div>
              <div className="mb-3">
                <label className="form-label" htmlFor="audio-volume">
                  Volume ({audio.volume}%)
                </label>
                <input
                  className="form-range"
                  id="audio-volume"
                  type="range"
                  min="0"
                  max="100"
                  step="1"
                  value={audio.volume}
                  onChange={(e) =>
                    audioSave.edit({ ...audio, volume: Number(e.target.value) }, TYPING_DELAY_MS)
                  }
                  onBlur={audioSave.flush}
                />
              </div>
              <div className="d-flex align-items-center gap-3 mt-3">
                <button
                  type="button"
                  className="btn btn-outline-secondary"
                  onClick={testHorn}
                  disabled={hornTesting}
                >
                  Test horn
                </button>
                {hornTestMessage && (
                  <span className={hornTestMessage.ok ? 'text-success' : 'text-danger'}>
                    {hornTestMessage.text}
                  </span>
                )}
              </div>
            </form>
          ) : (
            <p className="text-body-secondary mb-0">waiting for server...</p>
          )}
        </div>
      </div>

      <div className="card mb-4">
        <div className="card-body">
          <h2 className="card-title h5">Sounds</h2>
          <p className="text-body-secondary small">
            Upload a WAV or MP3 (up to 60 seconds, max 16 MB) to replace a shipped sound. The
            primary sounds play for your top team of each sport, whoever it is, so changing your
            favourite needs no new upload. The secondary sound plays when any other team you
            follow scores, or the other team scores against your top team.
          </p>

          {hornList.length > 0 ? (
            <ul className="list-group mb-4">
              {hornList.map((horn) => (
                <li
                  key={horn.team}
                  className="list-group-item d-flex justify-content-between align-items-center flex-wrap gap-2"
                >
                  <div>
                    <strong>
                      {hornLabel(horn.team)}
                    </strong>
                    <span className="text-body-secondary small ms-2">{horn.filename}</span>
                    {hornActionMessage?.team === horn.team && (
                      <span
                        className={`small ms-2 ${hornActionMessage.ok ? 'text-success' : 'text-danger'}`}
                      >
                        {hornActionMessage.text}
                      </span>
                    )}
                  </div>
                  <div className="btn-group btn-group-sm" role="group">
                    <button
                      type="button"
                      className="btn btn-outline-secondary"
                      onClick={() => playHorn(horn.team)}
                      disabled={hornActionBusy === horn.team}
                    >
                      Play
                    </button>
                    <button
                      type="button"
                      className="btn btn-outline-secondary"
                      onClick={() => downloadHorn(horn.team)}
                      disabled={hornActionBusy === horn.team}
                    >
                      Download
                    </button>
                    <button
                      type="button"
                      className="btn btn-outline-danger"
                      onClick={() => deleteHorn(horn.team)}
                      disabled={hornActionBusy === horn.team}
                    >
                      Delete
                    </button>
                  </div>
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-body-secondary small mb-4">
              Nothing uploaded yet -- every slot plays its shipped sound.
            </p>
          )}

          <div className="row g-3 align-items-end">
            <div className="col-md-4">
              <label className="form-label" htmlFor="horn-upload-team">
                Sound for
              </label>
              <select
                className="form-select"
                id="horn-upload-team"
                value={hornUploadTeam}
                onChange={(e) => setHornUploadTeam(e.target.value)}
              >
                {HORN_SLOTS.map(([key, label]) => (
                  <option key={key} value={key}>
                    {label}
                  </option>
                ))}
              </select>
            </div>
            <div className="col-md-5">
              <label className="form-label" htmlFor="horn-upload-file">
                WAV or MP3 file
              </label>
              <input
                className="form-control"
                id="horn-upload-file"
                type="file"
                accept=".wav,.mp3,audio/wav,audio/x-wav,audio/mpeg"
                onChange={(e) => setHornUploadFile(e.target.files?.[0] ?? null)}
              />
            </div>
            <div className="col-md-3">
              <button
                type="button"
                className="btn btn-primary"
                onClick={uploadHorn}
                disabled={!hornUploadFile || hornUploading}
              >
                Upload
              </button>
            </div>
          </div>
          {hornUploadMessage && (
            <p className={`mt-3 mb-0 ${hornUploadMessage.ok ? 'text-success' : 'text-danger'}`}>
              {hornUploadMessage.text}
            </p>
          )}
        </div>
      </div>

        </>
      )}

      {page === 'holidays' && (
        <div className="card mb-4">
          <div className="card-body">
            <h2 className="card-title h5">Holiday Cheer</h2>
            <p className="text-body-secondary small">
              Seasonal decorations drawn over the normal screens, never over a goal. Each
              holiday only shows during its own dates, so leaving them all ticked is fine.
            </p>
            {holiday ? (
              <form onSubmit={flushOnSubmit(holidaySave)}>
                <div className="form-check form-switch mb-3">
                  <input
                    className="form-check-input"
                    type="checkbox"
                    role="switch"
                    id="holiday-enabled"
                    checked={holiday.enabled}
                    onChange={(e) => holidaySave.edit({ ...holiday, enabled: e.target.checked })}
                  />
                  <label className="form-check-label" htmlFor="holiday-enabled">
                    Holiday cheer on
                  </label>
                </div>

                <h3 className="h6 text-body-secondary mt-4">Holidays</h3>
                <fieldset disabled={!holiday.enabled}>
                  {holidayOptions.map((option) => (
                    <div className="form-check mb-2" key={option.name}>
                      <input
                        className="form-check-input"
                        type="checkbox"
                        id={`holiday-${option.name}`}
                        checked={holiday.themes.includes(option.name)}
                        onChange={(e) => toggleHolidayTheme(option.name, e.target.checked)}
                      />
                      <label className="form-check-label" htmlFor={`holiday-${option.name}`}>
                        {option.label}{' '}
                        <span className="text-body-secondary small">({option.window})</span>
                      </label>
                    </div>
                  ))}

                  <h3 className="h6 text-body-secondary mt-4">Fly-bys</h3>
                  <p className="text-body-secondary small mb-2">
                    How often something crosses the board (e.g. the Halloween ghost). The
                    timing is random, so it's always a surprise.
                  </p>
                  <div className="mb-3">
                    {flybyFrequencies.map((option) => (
                      <div className="form-check mb-2" key={option.name}>
                        <input
                          className="form-check-input"
                          type="radio"
                          name="holiday-flyby-frequency"
                          id={`holiday-flyby-${option.name}`}
                          checked={holiday.flyby_frequency === option.name}
                          onChange={() =>
                            holidaySave.edit({ ...holiday, flyby_frequency: option.name })
                          }
                        />
                        <label className="form-check-label" htmlFor={`holiday-flyby-${option.name}`}>
                          {option.label}{' '}
                          <span className="text-body-secondary small">
                            ({option.description})
                          </span>
                        </label>
                      </div>
                    ))}
                  </div>
                </fieldset>

              </form>
            ) : (
              <p className="text-body-secondary mb-0">waiting for server...</p>
            )}
          </div>
        </div>
      )}

      {page === 'integrations' && (
        <IntegrationsTab
          mqtt={mqttState.value}
          mqttSection={mqttSave}
          events={eventsState.value}
          eventsSection={eventsSave}
          alerts={alertsState.value}
          alertsSection={alertsSave}
          available={integrationsAvailable}
          live={integrationsLive}
          uploadedSounds={hornList
            .map((h) => h.team)
            .filter((t) => t.startsWith('alert_'))
            .map((t) => t.slice('alert_'.length))}
          soundMessage={alertSoundMessage}
          onUploadSound={uploadAlertSound}
          onPreviewSound={(sound) => playHorn(sound === 'ding' ? 'ding' : `alert_${sound}`)}
          previewBusy={hornActionBusy}
          previewMessage={hornActionMessage}
          onSendTest={sendAlertTest}
          testMessage={alertTestMessage}
          onUploadIcon={uploadAlertIcon}
          onRemoveIcon={removeAlertIcon}
          iconMessage={alertIconMessage}
          iconSaved={alertIconSaved}
        />
      )}

      {page === 'cache' && (
        <div className="card mb-4">
          <div className="card-body">
            <h2 className="card-title h5">Cached data</h2>
            <p className="text-body-secondary small">
              What the board has fetched and keeps (refreshed every few seconds while this tab is
              open). Clearing makes it fetch again; while a game of a team you follow is live, football's
              idle data waits until it ends.
            </p>
            <div className="d-flex gap-2 mb-3">
              {(['all', 'hockey', 'football'] as const).map((scope) => (
                <button
                  key={scope}
                  type="button"
                  className="btn btn-outline-danger btn-sm"
                  onClick={() => clearCache(scope)}
                >
                  Clear {scope === 'all' ? 'everything' : scope}
                </button>
              ))}
            </div>
            {cacheItems === null && <p className="text-body-secondary mb-0">waiting for server...</p>}
            {cacheItems !== null && cacheItems.length === 0 && (
              <p className="text-body-secondary mb-0">Nothing cached right now.</p>
            )}
            {(['hockey', 'football'] as const).map((sport) => {
              const rows = (cacheItems ?? []).filter((c) => c.sport === sport)
              if (!rows.length) return null
              return (
                <div key={sport} className="mb-3">
                  <h3 className="h6 text-capitalize">{sport}</h3>
                  <ul className="list-group">
                    {rows.map((c) => (
                      <li className="list-group-item" key={c.key} data-cache-key={c.key}>
                        <div className="d-flex align-items-center gap-2">
                          <span className="flex-grow-1">
                            {c.label} <span className="text-body-secondary small">{c.summary}</span>{' '}
                            <span className="badge text-bg-secondary">{ageLabel(c.age_seconds)}</span>
                          </span>
                          {c.clearable && (
                            <button
                              type="button"
                              className="btn btn-sm btn-outline-danger"
                              aria-label={`Clear ${c.label}`}
                              onClick={() => clearCache(c.key)}
                            >
                              Clear
                            </button>
                          )}
                        </div>
                        <details className="mt-1">
                          <summary className="small">data</summary>
                          <pre className="bg-body-tertiary border rounded p-2 mb-0 small" style={{ maxHeight: '16rem', overflow: 'auto' }}>
                            {c.data}
                            {c.truncated ? '\n... (cut)' : ''}
                          </pre>
                        </details>
                      </li>
                    ))}
                  </ul>
                </div>
              )
            })}
          </div>
        </div>
      )}

      {page === 'logs' && (
        <div className="card mb-4">
          <div className="card-body">
            <h2 className="card-title h5">Logs</h2>
            <p className="text-body-secondary small">
              Live output of scoreboard.service (last {LOG_MAX_LINES} lines kept).
            </p>
            {logError && <p className="text-danger">{logError}</p>}
            <pre
              ref={logBoxRef}
              className="bg-body-tertiary border rounded p-2 mb-0 small"
              style={{ height: '28rem', overflow: 'auto', whiteSpace: 'pre-wrap' }}
            >
              {logLines.length === 0 && <span className="text-body-secondary">No log lines yet.</span>}
              {[...logLines].reverse().map((line, index) => (
                <div
                  key={`${line.cursor}-${index}`}
                  className={
                    line.level <= 3 ? 'text-danger' : line.level === 4 ? 'text-warning-emphasis' : ''
                  }
                >
                  {new Date(line.t).toLocaleTimeString()} {line.msg}
                </div>
              ))}
            </pre>
          </div>
        </div>
      )}

      <AutosaveToast
        sections={[
          { label: 'Scoreboard', state: scoreboardState, onUndo: scoreboardSave.undo },
          { label: 'My teams', state: teamsState, onUndo: teamsSave.undo },
          { label: 'Important dates', state: datesState, onUndo: datesSave.undo },
          { label: 'Idle rotation', state: rotationState, onUndo: rotationSave.undo },
          { label: 'Football', state: footballRotationState, onUndo: footballRotationSave.undo },
          { label: 'Night mode', state: nightModeState, onUndo: nightModeSave.undo },
          { label: 'Wi-Fi', state: wifiState, onUndo: wifiSave.undo },
          { label: 'Audio', state: audioState, onUndo: audioSave.undo },
          { label: 'Holiday Cheer', state: holidayState, onUndo: holidaySave.undo },
        ]}
      />
    </div>
  )
}

export default App
