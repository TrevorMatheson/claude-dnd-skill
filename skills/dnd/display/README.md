# DnD DM Display — Cinematic Spectator Screen

Renders your DM session as a cinematic full-screen display on a browser tab.
View it on a TV, iPad, tablet, phone, or second monitor — any device on your network.
You continue typing in the terminal as normal.

```
Terminal (you type here — claude runs directly, no wrapper needed)
    ↓ send.py calls (narration, dice, NPC dialogue, stat changes)
 Flask on http://localhost:5001
    ↓ SSE stream
 Browser tab (any device on your network)
    TV — Cast tab or screen mirror
    iPad / tablet — open in Safari or Chrome via LAN
    Second monitor — open http://localhost:5001 in a local window
```

---

## Setup

### 1. Install dependencies

```bash
cd ${CLAUDE_SKILL_DIR}/display
pip3 install -r requirements.txt
```

### 2. Start the Flask server

```bash
# Localhost only (default) — HTTP, auto-kills any previous instance
bash ${CLAUDE_SKILL_DIR}/display/start-display.sh

# LAN mode — HTTP, accessible from phones, tablets, other devices on your network
bash ${CLAUDE_SKILL_DIR}/display/start-display.sh --lan

# LAN mode with TLS — HTTPS, for public or untrusted networks
bash ${CLAUDE_SKILL_DIR}/display/start-display.sh --lan --tls
```

**HTTP is the default.** No certificate warnings — guests and new devices connect instantly
with no setup required. This is the recommended mode for home and trusted networks.

**`--tls` is an explicit opt-in** for public or untrusted networks. When `--tls` is used:
- A self-signed certificate is auto-generated (10-year validity, LAN IP in SAN)
- A plain HTTP server starts on `:8080` so devices can download `cert.pem`
- Full per-platform install instructions are printed to the CLI (iOS, Android, Mac)

In LAN mode a token is generated and stored at `.token`. The `send.py` and `push_stats.py`
scripts read this file automatically.

### 3. Open the browser tab

```
http://localhost:5001
# or from another device (LAN mode):
http://<your-machine-ip>:5001
# with --tls:
https://<your-machine-ip>:5001
```

**To display on a TV or other device:**
- **Cast tab** — Chrome → three-dot menu → Cast → Cast tab → select your Chromecast or smart TV
- **Screen mirror** — macOS Control Centre → Screen Mirroring → Apple TV / AirPlay receiver
- **iPad / tablet** — start with `--lan`, open `http://<your-ip>:5001` in Safari or Chrome
- **Second monitor** — drag the browser window to the second display

### 4. Start your Claude session

Run `claude` directly in your terminal — no wrapper needed. The DM skill sends each narration
block, dice result, and stat update to the display via `send.py` calls automatically.

To load a campaign with the display already running:

```
/dnd load <campaign-name>
```

The skill will detect the running display and push party stats, world time, and factions
to the sidebar on load.

---

## The new TV page (`/tv`, on trial)

The display overhaul's new TV page runs beside the old one while it is on
trial. Nothing about the old page (`/`) changes until one real game night
has run on `/tv` with no fallback; then `/` switches and the old page stays
at `/old` (phones keep it via `?char=`).

| Page | Open it on | What it is |
|---|---|---|
| `/tv` | the TV | Story feed with narration typed in step with its voice, two side panels (party, turn order, battle map, quests, world clock), combat layouts with the map and a turn bar, reconnect catch-up |
| `/phone?char=<name>` | each player's phone or laptop | The new player page: **Play** (Send, hold-to-talk mic, the "Waiting on …" banner, the DM's roll requests, dice), **Sheet** (the character sheet, kept up to date from the character file; tap a skill, save or attack to roll; Cast and Use go to the DM; a small pencil edits HP, slots, hit dice, items, gold, conditions and notes) and, in combat, **Map**. A narrow touch screen gets tabs, a wider one gets Play and Sheet side by side; the "Desktop / Phone version" switch overrides it per device. A write that can't reach the server shows **Not sent** with Retry and is never sent later on its own. |
| `/layout` | this laptop (localhost only) | Layout presets and panels, the combat/story override, and **Voices**: narrator, NPC engine (Kokoro only, or Gemini falling back to Kokoro), volume, speed, "Read player actions aloud", the Gemini quota note, and the cast list |

Settings are saved per campaign in `<campaign>/display.json`. Voices live
with the characters: `- **Voice:**` in each NPC's `npcs.md` section and under
`## Identity` in each character file. Every NPC gets its own Kokoro voice
(the display assigns a free one if an NPC speaks without one, and blends two
once the ~28 voices run out); no NPC ever shares the narrator's or a player
character's voice. From the terminal:

```bash
python $DISPLAY/cast.py voices --free -c <campaign>           # free voices by accent and sex
python $DISPLAY/cast.py set -c <campaign> --npc "Name" bf_emma
python $DISPLAY/cast.py set -c <campaign> --pc  "Name" am_liam
```

## Sessions, seats and room codes (Talecast site)

`python start_talecast.py` (repo root) starts this server on :5001 beside the
Talecast site on :5000. The site drives a code session here; with no session
the display behaves exactly as before.

- **Session** (`seats.py`): the site's **Start a session** sends a signed
  `/session/start` with the room code, campaign folder, site URL, host and
  response rule. `GET /session` says whether one is running; `/session/end`
  closes the code and drops every seat. It is kept in the runtime folder's
  `session.json`, so a restart keeps it. Site-to-game commands are signed with
  the shared secret (`.mydm_secret`, or `MYDM_SHARED_SECRET`) and last 30 s
  (`seat_ticket.py`).
- **Seats**: a player who joins on the site gets a 60-second, single-use
  ticket in `/phone?ticket=…`. Redeeming it seats them as that character with
  a `mydm_seat` cookie: the same seat after a reload, no Approve/Deny card on
  the TV, and nobody else can act as that character. A removed player stays
  out until the next session.
- **Host notes** (`host_notes.py`): a mid-session joiner, a rating change
  (`/session/note`) or a host correction becomes a private line,
  `[Host — private, don't narrate this]: …`, printed by `check_input.py` and
  `autorun_wait.py` in front of the next player input. Never broadcast.
- **Host routes**: `/host` (the laptop's host controls, loopback only), and
  `/host/replay`, `/host/pause`, `/host/correction`,
  `/host/seats/<id>/remove`, `/host/end`. They answer 403 unless the caller is
  the host's seat or the laptop. The owner's phone shows them as a **Host**
  tab; rewind uses the existing `/rewind`.
- **Response rule**: outside combat, the DM carries on once everyone (or at
  least N players) has sent. With a time limit (30–300 s), the first ready
  action starts a countdown shown in the "Waiting on …" banner, and only ready
  actions go when it runs out. In combat, the current player's Send alone
  ends the turn and there is no countdown.
- **Room card on the TV**: while a session runs, `/tv` shows "Join the game"
  with the code, a QR code and the short join link in the bottom-right
  corner. It hides when the session ends, and moves no panel.

## The battle map on `/tv`

In a fight with a map, `/tv` shows it in the combat column (or a Tactical
side panel). Claude keeps positions in `<campaign>/battlemap.json` through
`combat.py map/place/move/hide/reveal/fog`; the TV draws:

- **Tiles from the text layout** (`#` wall, `.` floor, `~` rough ground,
  `T` obstacle, `D` door) — stone floor, walls, plank doors, crates — or
  translucent over an image from the campaign's `maps/` folder. The whole
  map always fits its area (at most 30×20 squares, never panned or zoomed).
- **Tokens** with an HP ring, initials or a portrait (`place … --portrait
  maps/tokens/x.png`), condition icons and the current turn's halo. PCs show
  exact HP; monsters only healthy, bloodied or near death.
- **Fog from the PCs' line of sight**: dark where no PC can see, dim where
  one saw earlier, clear where one sees now. A monster appears only once a
  PC could see it; a hidden token (`hide`) is never sent to any screen.
  Claude can `fog reveal|hide|auto` a rectangle by hand.
- **Moves and spell areas timed to the story**: in a `send.py --turn`, a
  block's `moves` slide when that block starts playing, and its `area`
  outlines the squares for 3 s. A reloaded or backgrounded TV jumps to the
  current state and replays nothing.

The shared map code lives in `static/map/` (`board.js`, `los.js`, `fx.js`,
`map.css`), so the phone's Map tab can reuse it later.

### Scene backgrounds on `/tv`

The TV background has two layers. The **mood layer** is always there: each
scene type (inn, crypt, forest, town, …) has its own animated mix of fog,
embers, rain, light shafts and so on, and it crossfades when the scene
changes. Under it sits a **picture of the place** the party is in, darkened
and softened behind the narration so the text stays readable (the page
measures it and dims more if needed). In combat the map's area stays plain
and the picture shows only behind the narration column.

- **Where pictures come from.** When a turn names a place (`"location"` in
  `send.py --turn`, see SKILL.md), the display looks in
  `<campaign>/scenes/` for a picture named after it: `The Flooded Crypt.jpg`,
  `the-flooded-crypt.png` and so on (png, jpg, jpeg or webp). A picture you
  drop there always wins. If there is none, Gemini makes one in the
  background on the voice's key (one image request per new place, made once
  and kept as `scenes/<place>.png`), and it fades in when ready; the
  narration never waits. `"renew": true` in the location remakes a picture
  the display made (never yours).
- **Settings.** `/layout` → *Scene pictures*: turn picture-making on or off
  for the campaign (on by default when a key exists) and the art style.
- **When pictures can't be made** (turned off, no key, Gemini's image quota
  used up, or an error), the TV just shows the mood layer, and only the
  laptop page says why.
- **Older campaigns** with no `scenes/` folder show the mood layer until a
  picture is made or dropped in.
- **Trying image generation on your key** (dry run by default; `--send`
  spends one image request per picture):

```bash
python $DISPLAY/scene_trial.py                 # print the requests, make none
python $DISPLAY/scene_trial.py --send          # make the six sample places
python $DISPLAY/scene_trial.py list-models     # image models the key can use (no quota)
```

## Pass the mic (speaking from a phone)

On `/phone`, the button under the Send box is the mic. **Hold it and talk, let
go to send.** Swipe up while holding to lock it on for a long speech, then tap
to end. What you said shows for about 3 seconds with **Edit** and **Cancel**,
then goes to Claude like a typed action; if the speech model wasn't sure (or
heard nothing), the words wait in the box for you to check and press Send.
One person talks at a time: while Mira has the mic, everyone else's button says
"Mira is talking", holding it anyway puts you next in line, and your phone
buzzes when it's your turn (Android; iPhones don't buzz from a web page). A
mic held over 60 seconds is released. On `/tv` a "🎙 Mira" badge shows who's
talking and who's next, and the narration drops to about 30% volume until she
lets go. Typing works in every state.

- **Install:** `pip install faster-whisper` (once). Without it the phones say
  speech is off and everyone types. The first start downloads the model
  (small.en, about 480 MB).
- **Phones need https for the mic.** Browsers only let a page use the
  microphone over a secure link. On plain `http://<LAN IP>` the button says
  so and typing still works. Start the display with `--tls`
  (`start-display.sh`; see `setup_tls.py`) to use the mic from phones.
- **Speed:** a 5-second sentence should come back in about 2 seconds. With
  `DND_STT_DEVICE` unset it starts on the CPU and moves to the GPU once Kokoro
  shows CUDA works; if clips stay slow it drops from small.en to base.en once.
  `DND_STT_DEVICE=cpu|cuda` and `DND_STT_MODEL=base.en|small.en|…` override it;
  `auto` now means the same as unset (no GPU unless Kokoro runs on CUDA).
  A clip that takes over 8 seconds falls back to typing with what was heard.
- **Check the speed on your PC:** `python stt_timing.py` (reads a sentence with
  the local Kokoro voice) or `python stt_timing.py --clip my-sentence.m4a`.
  A running display also reports its last clips in `/health` under `stt`.

## How it works

| Component | Role |
|---|---|
| `dnd-display-app.py` | Flask server — receives `send.py` POSTs, strips ANSI/TUI chrome, detects scene from keywords, pushes via SSE |
| `autorun_wait.py` | Blocking wait for autorun mode — pure-python (TCC-safe), drives the turn loop between responses |
| `send.py` | Single pipeline for all display updates — narration, dice, NPC dialogue, stat changes, timed effects |
| `push_stats.py` | Bulk stat pushes (party load, turn order, world time, factions) |
| `check_input.py` | Drains the player input queue (autorun mode) — called at turn start |
| `dm_help.py` | One-shot hint fired by the ◈ DM Help button on the display |
| `audio.py` | Scans narration for SFX triggers; serves synthesized WAV files to browsers |
| `index.html` | Typewriter rendering, sky canvas, particle system, CSS gradient crossfades |
| `templates/tv.html`, `static/tv/` | The new TV page (`/tv`) |
| `templates/phone.html`, `static/phone/` | The new player page (`/phone`); `talk.js` is Pass the mic (hold to talk) alone; `stt.py` is speech-to-text, `stt_timing.py` times it |
| `sheet.py` | Reads a character file into sections for `/phone`, and applies resource changes to it as differences |
| `sheet_notes.py` | Players' hand edits, read to the DM before the next input (`[Sheet] Havoc: −7 HP (12→5)`) |
| `templates/layout.html`, `static/layout/` | The laptop's layout and voices page (`/layout`) |
| `cast.py` | Who speaks in which voice (NPCs, player characters, narrator) |
| `display_config.py` | Per-campaign `display.json` (layout and voice settings) |

### Scene detection

The Flask server scans each text chunk for keywords and derives a scene:

| Scene | Keywords (sample) | Particles |
|---|---|---|
| Tavern / Inn | tavern, inn, hearth, ale, candle | Embers |
| Mine | mine, seam, shaft, ore | Dust |
| Forest | forest, wood, tree, hollow wood | Leaves |
| Dungeon | dungeon, corridor, torch | Dust |
| Temple | temple, shrine, altar, lantern | Smoke |
| Crypt | crypt, tomb, bones, undead | Smoke |
| Night | night, midnight, moon, star | Stars |
| Arcane | arcane, spell, rune, sigil | Sparks |
| Mountain | mountain, snow, blizzard | Snow |
| Ocean / Docks | ocean, sea, ship, wave, dock | Ripples |
| Desert | desert, sand, dune | Sand |
| City / Town | city, street, market | Rain |
| Cave | cave, grotto, stalactite | Mist |
| Swamp | swamp, bog, marsh | Mist |

Background gradient and particle type transition smoothly over ~2.5 seconds when the scene changes.

### Dynamic sky canvas

A canvas layer above the scene background renders a live sky driven by `world_time` data:

- **Time of day** — sun arcs from dawn through midday to dusk; crescent moon + twinkling stars at night; orange horizon at twilight
- **Weather** — calm (sparse clouds) → overcast → rainy → stormy (near-black); all affect cloud density, color, and opacity
- **Clouds** — 5 cloud objects drifting left, each rendered as 8 overlapping circles; wrap to opposite edge

Push world_time updates via `push_stats.py`:

```bash
python3 push_stats.py --world-time \
  '{"date":"19 Ashveil 1312 AR","day_name":"Moonday","time":"morning","season":"Long Hollow","weather":"calm"}'
```

Valid `time`: `dawn`, `morning`, `midday`, `afternoon`, `evening`, `dusk`, `night`
Valid `weather`: `calm`, `clear`, `overcast`, `rainy`, `stormy`

### Stat sidebar

The right sidebar tracks each party member in real time:

- **HP bar** — current / max, temp HP shown separately
- **XP bar** — progress to next level
- **AC** — armour class
- **Spell slots** — filled pips per level; drain on use, refill on restore
- **Conditions** — coloured pills (red = danger, amber = warn, blue = info, green = buff)
- **Concentration** — purple italic label when active
- **Timed effects** — green pills with live duration: `⧗ Web · 7 rnd` (rounds), `⧗ Disguise Self 1:45` (live countdown), `⧗ Hunter's Mark ∞` (indefinite)
- **Combat turn order** — initiative tracker with current actor highlighted
- **Factions** — party standings (Allied → Hostile)

Click any character's name to open the **full character sheet modal**: attacks, spells, features, inventory, with SRD lookup links on every spell and feature name.

### Timed effects

Effects are started and ended via `send.py` flags, bundled with narration:

```bash
# Start a round-based concentration spell
python3 send.py --effect-start "Aldric:Web:10r:conc" --stat-slot-use "Aldric:2" << 'DNDEND'
Aldric raises his hand and a thick curtain of webbing erupts across the corridor...
DNDEND

# Start a time-based effect (minutes — live countdown in sidebar)
python3 send.py --effect-start "Mira:Disguise Self:1h" << 'DNDEND'
Mira's features shift and blur, settling into an unfamiliar face.
DNDEND

# Narrative end (broken, dispelled, dropped)
python3 send.py --effect-end "Aldric:Web" << 'DNDEND'
The webs shred and fall as Aldric's concentration shatters under the blow.
DNDEND
```

**Duration formats:** `10r` (rounds, decremented server-side on turn advance), `60m` / `8h` (live browser countdown, auto-expires), `indef` (indefinite, cleared by `--effect-end` only).

Append `:conc` to mark as concentration — sets the concentration field and clears any previous concentration spell.

When a round-based effect expires naturally (reaches 0 on turn advance), the display shows an amber expiry block in the feed. Time-based effects expire when the browser countdown hits zero and call `POST /effects/expire` automatically.

**Headless fallback:** if the display is not running, use `tracker.py effect start/end/tick` — effects persist in `tracker.json` and expiry warnings print to terminal.

### Player input panel (autorun mode)

When autorun is enabled, a collapsible input panel appears at the bottom of the display. Players on any device can submit their action before their turn with a **one-tap send** (no separate stage/ready step), and a status strip tracks the turn — *Your move → Sending… → Sent → ✓ The DM has your move → narrating*. The `✓ The DM has your move` toast fires when `check_input.py` actually drains the action off the queue (POST `/queue/consumed`), not just when it's staged. A pie-clock countdown shows the remaining wait window; the queued action is picked up automatically by `check_input.py` at turn start.

Device approval defaults to trusting any LAN device; set `DND_REQUIRE_APPROVAL=1` to restore the approve/deny gate.

Enable autorun:
```
/dnd autorun on
```

**Player Settings (phone):** each device has a Settings view with a **Text Size** stepper (per-browser font scaling, anti-FOUC), a **Narration** length slider (250–2500 words → `POST /narration-pref`, surfaced to the DM as a `[[Narration length…]]` directive), and — when the device is bound to a PC — a **Rolls** toggle that flips that character between players-roll and DM-auto-roll (`POST /roll-pref`, surfaced as a `[[<Char> roll mode: …]]` directive). See the main README's [Dice & Roll Handling](../../../README.md#dice--roll-handling).

### DM Help button

The ◈ button in the top-right corner fires a one-shot hint from `dm_help.py` — a single `--tutor` block appears in the feed with a tactical suggestion for the current situation. This is separate from tutor mode (`/dnd tutor on`) which appends hints to every response.

### Sound effects

`audio.py` scans narration text server-side via compiled regex patterns. On a match it broadcasts `{"sfx": name}` to all connected browsers via SSE. The browser fetches the WAV file from `/audio/sfx/<name>` (synthesized on demand, cached after first request) and plays it via Web Audio API.

**12 effect types:** impact · sword · arrow · shout · thud · magic · coins · door · low_hum · fire · breath

Requires `numpy`. If numpy is not installed the module degrades silently — WAV endpoints return 404 and the Sound Effects toggle in the browser has no effect.

The Sound Effects toggle in the top-right corner of the display enables/disables SFX. The first click also satisfies the browser's autoplay policy for Web Audio.

### Text rendering

- DM output is sent chunk by chunk via `send.py` after each narration block
- ANSI escape codes and TUI chrome (borders, cost bars) are stripped server-side
- Characters render one at a time at ~18ms/char (typewriter effect)
- Gaps of >1.8 seconds between chunks start a new text block
- All previous responses remain visible and scroll naturally
- NPC dialogue renders with an amber border; dice results render in gold inline style; tutor hints render as collapsible parchment blocks

---

## Troubleshooting

**Nothing appears on screen**
- Confirm Flask is running: `curl -s http://localhost:5001/ping` should return `ok` (use `https://` if started with `--tls`)
- Confirm you're running the DM skill (`/dnd load`) rather than bare `claude`
- Check the browser console for SSE connection errors

**Browser shows certificate warning**
- Only expected when started with `--tls`. Click "Advanced → Proceed" once; the browser will remember it.
- In HTTP mode (default) there are no certificate warnings.

**Scene never changes**
- Scene detection requires keywords in the DM narration
- The buffer window is 20 chunks — it may take a few paragraphs to trigger

**Timed effect pills not appearing**
- Confirm `--effect-start` was sent in the `send.py` call that delivered the narration
- Check `stats.json` in the display directory — effects should appear under the player's `effects` array
- If the 2-minute Disguise Self pill isn't counting down, check that `started_at` is a Unix timestamp (not zero)

**Sound effects not playing**
- Click the Sound Effects toggle once to enable; this also unlocks the Web Audio context
- Confirm numpy is installed: `python3 -c "import numpy; print(numpy.__version__)"`
- Check browser console for fetch errors to `/audio/sfx/<name>`

**Particles are slow / choppy**
- Reduce particle count in `index.html` → `PARTICLE_COUNT` object
- Mist and ripples use canvas ellipses; leaves use `save()/restore()` — reduce these first

**LAN mode — browsers on other devices can't connect**
- Confirm the server started with `--lan` (look for `LAN mode (0.0.0.0:5001)` in output)
- Check your machine's firewall allows port 5001 inbound TCP

**TLS cert install — iOS**
- In Safari, open `http://<your-ip>:8080/cert.pem` → tap Allow to download
- Go to Settings → General → VPN & Device Management → install the downloaded profile
- Go to Settings → General → About → Certificate Trust Settings → enable full trust for the cert

---

## Quick reference

```bash
DISPLAY=${CLAUDE_SKILL_DIR}/display

# Start the display (force-kills any previous instance)
bash $DISPLAY/start-display.sh
# or for LAN access (HTTP, no cert required):
bash $DISPLAY/start-display.sh --lan
# or for LAN with TLS (public/untrusted networks):
bash $DISPLAY/start-display.sh --lan --tls

# Open the display BEFORE starting your session
open http://localhost:5001   # same machine
# or: open http://<your-ip>:5001  (LAN device)
# with --tls: open https://<your-ip>:5001

# Start a session — no wrapper needed
claude   # then: /dnd load <campaign>

# Send narration manually
python3 $DISPLAY/send.py << 'DNDEND'
The door groans open onto darkness.
DNDEND

# Send with stat changes bundled
python3 $DISPLAY/send.py --stat-hp "Mira:8:17" --stat-condition-add "Mira:Poisoned" << 'DNDEND'
The dart catches Mira in the neck. She staggers.
DNDEND

# Start a timed effect
python3 $DISPLAY/send.py --effect-start "Mira:Bless:10r:conc" << 'DNDEND'
Mira's prayer takes hold — a faint golden shimmer surrounds the party.
DNDEND
```
