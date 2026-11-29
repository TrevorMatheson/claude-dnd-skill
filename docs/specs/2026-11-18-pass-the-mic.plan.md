---
spec: 2026-11-18-pass-the-mic.md
status: approved      # proposed → approved
approved: 2026-11-28 (plan approval delegated by the user to the orchestrating session on 2026-11-20; the plan stays within the approved spec)
---

# Build plan: Pass the mic (hold to talk on `/phone`, auto-send with undo, queue, TV ducking)

## Answers to open questions

The spec lists none. These are the questions the build raises that the code answers:

- **60 s or 75 s for auto-release?** The spec wins: D5 says 60 s. The code has `_MIC_HOLD_MAX = 75.0` (`dnd-display-app.py:3733`). S2 sets it to 60. Today the phone caps a clip at 45 s (`static/phone/talk.js:15`, `MAX_MS = 45000`) and `stt.MAX_SECONDS = 60` (`stt.py:28`). The new phone cap is 55 s, so stopping, uploading and the server's holder check all fit inside the 60 s hold. The old page keeps its own 45 s cap (`templates/index.html:8736`).
- **Does the old page use `/mic/claim` and `/stt`?** Yes: `index.html:8777` (release), `:8792` (claim), `:8845` (stt), `:9204` (reads `payload.mic`). It handles 200, 409, 202 and other codes, reads only `holder`, `on` and `reason` from the payload, and reads `text` from `/stt`. So every server change here is additive:
  - The queue only applies when a claim sends `queue: true`. The old page doesn't, so it still just gets 409 `{holder}`.
  - New payload keys (`talking`, `queue`) are ignored by the old page.
  - On a slow clip, `/stt` still answers 200 with `text`, so the old page puts the partial text in its box, which is the D10 behaviour anyway.
  - Status 202 keeps its one meaning, "device waiting for approval" (`dnd-display-app.py:3765`).
- **How is JS tested here?** Under node, with `subprocess.run([NODE, "-e", …])` on the pure helpers each file exports through `module.exports`. A class is skipped when `node` is missing (`tests/test_phone_play.py:37`, `:294-303`; `tests/test_tv_voice.py:59`, `:143-154`). DOM wiring is checked by reading the source text, plus the browser checks. The runner is `python -m unittest discover`.
- **Is faster-whisper installed by a plain install?** No. `skills/dnd/display/requirements.txt` is flask, flask-cors, pygame, numpy and pyyaml. `stt.py:11` documents `pip install faster-whisper` as the opt-in step, and without it the mic is off with that hint (`stt.py:52`). D11's "already the requirement" holds for the feature, and nothing new is installed. Without it, `/phone` is typing only, and S7 shows that in one line (D10).
- **Can a transcription be cut at about 8 s and keep partial text?** Yes. `WhisperModel.transcribe` returns a lazy generator of segments (`stt.py:116-128`), so a worker can collect segments while the request waits up to the budget, then return what it has.
- **Is there confidence data?** Yes. faster-whisper segments carry `avg_logprob`, `no_speech_prob` and `compression_ratio`. Today `stt.py:124-129` throws them away and returns a plain string. Test fakes have only `.text`/`.start` (`tests/test_pass_the_mic.py:34-45`), so the rule must treat missing fields as fine.
- **How do we know whether Kokoro uses the GPU?** `_kokoro_info["provider"]` is `"cuda"` or `"cpu"`, set by `_kokoro_set` from Kokoro's `/health` (`dnd-display-app.py:2480-2485`, `kokoro_server.py:61`, `:104`). It is only known once Kokoro answers, which can take a while after the display starts (`_kokoro_supervise`, `:2488`). STT loads at the same moment (`:4239`).
- **Does anything broadcast the mic expiring today?** No. Expiry is lazy (`_mic_expire_locked`, `:3736`): a mic that times out keeps showing as held on every screen until some request reads the payload. AC6's "within 1 s" and the queue handing over need a small ticker (S2).
- **Where does the TV set the volume?** `makeWebAudio().play` sets `gain.gain.value` once per clip from `settings.volume` (`static/tv/voice.js:241-243`, fed from `:112` and `:175`). A tested rule says a volume change applies from the next clip (`tests/test_tv_voice.py:448-455`). Ducking needs to act mid-clip, so it goes on a second gain node in `makeWebAudio` and `makeVoice` stays as it is (S9).
- **Rate limit.** `/mic/claim` uses the shared per-IP bucket of 20 writes a minute (`:190-198`, `:3788`). With hold to talk, every press is a claim, so S2 gives the mic its own key `mic:<ip>`, the same way the sheet routes got `sheet:<ip>`.

## Shape

**Server: one mic, a line, and a turn (D5, D6, D7).** In `dnd-display-app.py`, Pass the mic section (`:3726-3868`).

- `_mic` gains `talking` (bool), `queue` (a list of `{name, device, since}`) and `offered` (time the turn was offered).
- One function, `_mic_advance_locked(now)`, does every timed move:
  - A held mic is released 60 s after its claim.
  - A turn offered and not taken within `_MIC_TURN_WAIT = 10 s` passes to the next in line.
  - Whenever the mic frees with people waiting, the head of the line becomes the holder with `talking=False`. That state is the "your turn" grant.
- `POST /mic/claim`, body `{character, queue?}`:
  - The holder claiming (a grant being taken, or a repeat) → 200, `talking=True`, `since=now`.
  - Mic free with nobody waiting → 200.
  - Taken, with `queue:true` → 409 `{holder, queue, position}` and the caller joins the line (no duplicates).
  - Taken, without `queue` → 409 `{holder}`, as today.
- `POST /mic/release` frees the mic if the caller holds it (then the next in line gets it) and removes the caller from the line.
- `_mic_payload()` returns `{holder, on, reason, talking, queue:[names]}`.
- Broadcasting: `_mic_broadcast()` remembers the last payload it sent; a daemon thread `mic-tick` (every 0.5 s) calls `_mic_advance` and broadcasts only when the payload changed. It starts in `__main__` next to `stt-load` (`:4239`). `/stream` (`:4151`) and `/health` (`:1704`) already send the payload.

**Server: `/stt` (D4, D9, D10).**
- The route checks the holder, reads the clip, and **frees the mic before transcribing**, so the TV comes back to full volume when the player lets go (D6) and the next player isn't kept waiting on Whisper.
- It then calls `stt.transcribe_full(audio, hints, budget=8.0)` and answers 200 `{text, confident, fallback, message}`:
  - `fallback: ""` on success.
  - `fallback: "slow"` when the budget ran out: partial text, `confident:false`, message "Couldn't hear that — type it instead".
  - Off → 503 `{error, fallback:"off", message}`.
  - A bad clip → 422 `{error, fallback:"failed", message}`.
- `_stt_said` records any non-empty text, partial included, so D9 still holds (`:418-444`).
- A stand-in `_stt` without `transcribe_full` (as in `tests/test_pc_voices.py:292-297`) falls back to `transcribe()` with `confident = bool(text)`.

**`stt.py` (D4, D10, D11).**
- `confident(text, segments) -> bool`, a pure function. False for: empty text or no letters; no segments; duration-weighted mean `avg_logprob < -0.8`; any segment with `no_speech_prob > 0.6`; `compression_ratio > 2.4`; the whole text is a known Whisper filler ("thank you", "thanks for watching", "you", "bye"). Thresholds are named constants; missing fields count as fine.
- `transcribe_full(audio, hints, budget)` returns `{text, confident, timed_out, seconds, audio_seconds}`. Segments are collected on a worker thread with a cancel flag checked between segments. Waiting for `_lock` counts against the same budget.
- `transcribe()` stays as a wrapper that returns the text.
- Timings of the last 20 clips are kept for `/health` and the slow-model rule.
- `pick_device(env, kokoro_provider)`: `DND_STT_DEVICE=cpu` → cpu; `cuda` → cuda; unset or `auto` → cuda when Kokoro reports cuda, else cpu.
- The model loads on CPU at startup. When Kokoro later reports cuda, `upgrade("cuda")` loads a GPU model in the background and runs a 1 s warm-up transcription; it replaces the CPU model, under `_lock`, only if the warm-up passes (catches missing cuDNN DLLs).
- `too_slow(timings)`: true after 3+ clips when the median time scaled to a 5 s sentence is over 3.0 s, or after 2 budget timeouts. Switches `small.en` → `base.en` once, in the background, only when `DND_STT_MODEL` is unset.

**Phone: `static/phone/talk.js`, rewritten, still the only phone file touching `/mic/*` or `/stt` (D2, D3, D4, D5, D10, D12).**

Pure, node-tested helpers:
- `makeGesture({lockPx:60, minMs:300})` → `down(y,t)`, `move(y,t)`, `up(y,t)`, `cancel()`, emitting `start`, `lock`, `stop`, `tooShort`. A tap while locked emits `stop`.
- `buttonView(mic, me, local)` → `{label, cls, disabled, note}` for each state: off, loading, insecure, blocked, idle, waiting-for-mic, recording, locked, sending, someone else talking ("Mira is talking"), queued ("Mira is talking · you're 2nd"), your turn ("Your turn — hold to talk").
- `makeUndo({ms:3000, send, setTimeout, clearTimeout})` → `show(text)`, `edit()`, `cancel()`.
- `outcome(status, body)` → `{kind: 'undo'|'box'|'fallback', text, message}`.
- `micProblem(err, secure)` → the fix text for not https, permission denied, or no mic found.

Mount: `PH.talk.mount(el, {character, headers, onText, onSend})`.
- Pointer events with `setPointerCapture`, `touch-action:none`, no long-press callout.
- **Press:** claim with `queue:true` and open `getUserMedia` at the same time; the button turns to "Listening" only when both are ready.
- **409:** the phone stays in line; the button follows the server payload.
- **Grant** (payload holder is me and `talking` is false): `navigator.vibrate([200,100,200])`, switch to the Play tab; if the finger is still down, start at once.
- **Release:** stop the recording and upload. A press shorter than 300 ms releases the mic and sends nothing.
- **Result:** confident → undo card with the text, Edit, Cancel and a 3 s countdown, then `onSend(text)`; unsure or empty → into the box via `onText` with "Check it and press Send"; fallback → the one-line message, partial text in the box (focused).
- Permission first: when `navigator.permissions` reports `prompt`, the first press only asks for permission and records nothing ("Mic allowed — now hold to talk").

`play.js` passes `onSend: (t) => act(t)`, so spoken text goes through `PH.net` and the same stage path as typing (D6). A failed send becomes a Not sent item with Retry. `play.js` also moves `#talk-slot` directly under the Send form. The text box is never disabled by `talk.js`.

**TV (D6, D7).**
- New `static/tv/mic.js`: `micView(mic)` → `{show, name, talking, queue}`; `duckLevel(mic)` → 0.3 when `talking`, else 1; `mount(el)` draws the "🎙 Mira" badge with the line under it, in a new `#tv-mic` in `tv.html`.
- `voice.js` `makeWebAudio` gains a second `GainNode` (`duck`) between the volume gain and the speakers, plus `duck(level)` (short `setTargetAtTime` ramp) and `level()` (volume × duck). `makeVoice` and its timing are untouched, so typing never pauses.
- `tv.js` on `p.mic`: `micBadge.apply(p.mic); audio.duck(TV.mic.duckLevel(p.mic))`; exposes `TV.audioLevel = () => audio.level()`.

**Claude (D8).** One paragraph in `skills/dnd/SKILL.md`: player input, typed or spoken, may be a question to the DM rather than an action. Answer it out of the story, without moving the scene on or spending the character's turn.

**Timing script (AC9).** New `skills/dnd/display/stt_timing.py`: transcribes a 5 s sentence 3 times with the server's model and device rule, prints seconds against the 2 s target. Clip is `--clip PATH`, or by default a sentence synthesised through the local Kokoro helper, wrapped as WAV with stdlib `wave`. If a display is running, it also prints real clip timings from its `/health` `stt` block.

## Steps

One commit per step, ordered server → phone → TV → docs. Each step leaves the game playable: the old Talk button keeps working until S7 replaces it.

### S1: Confidence rule and an 8 s budget in `stt.py`
- **Covers:** AC3 (rule), AC7 (slowness), D4, D10
- **Files:** `skills/dnd/display/stt.py`; new `tests/test_stt_confidence.py`
- **Change:** add `confident()`, `transcribe_full()`, the timings list and constants (`BUDGET_S = 8.0`, thresholds); `transcribe()` becomes a wrapper; the worker stops at the next segment once cancelled.
- **Done when (QA first):** `confident` True for normal segments and for fakes with no logprob fields; False for empty, letters-free, low `avg_logprob`, high `no_speech_prob`, repetition, and "Thank you." alone. A fake model whose generator sleeps (with `BUDGET_S` patched to 0.2) returns the first segment's text with `timed_out: True, confident: False`. A second call while the first holds `_lock` times out rather than hanging. `tests/test_pass_the_mic.py` passes unchanged.

### S2: Queue, turn offer, 60 s release and the mic ticker
- **Covers:** AC4 (server), AC6 (server), D5, D7
- **Files:** `dnd-display-app.py` (Pass the mic section; `__main__` thread list); new `tests/test_mic_queue.py`
- **Change:** `_MIC_HOLD_MAX = 60.0`, `_MIC_TURN_WAIT = 10.0`, `_mic_advance_locked`, queue and `talking`, `queue:true` on claim, release leaving the line, `_mic_broadcast` with last-sent compare, the `mic-tick` thread; claims use rate key `mic:<ip>`.
- **Done when (QA first):** Havoc claims, Anony claims with `queue:true` → 409 `position:1`, payload `queue:["Anony"]`; Anony again → no duplicate; Havoc releases → `holder:"Anony", talking:false`; Anony claims → 200 `talking:true`; `since` moved back 61 s → `_mic_advance` frees and offers to the next; the ticker broadcasts exactly once per change; an offer not taken within 10 s passes on, the last one frees the mic; a queued player's release leaves the line; a claim without `queue` → 409 `{holder}` and no line; 30 claims don't 429 `/player-input/stage`; `test_pass_the_mic.py` passes.

### S3: `/stt` frees the mic on arrival and answers with confidence and fallback
- **Covers:** AC3 (server), AC7 (server), D4, D9, D10
- **Files:** `dnd-display-app.py` (`stt_transcribe`); new `tests/test_stt_route.py`
- **Change:** holder check, read clip, release, broadcast, then `transcribe_full` with the 8 s budget; response fields as in Shape; fallback to `transcribe()` when the module has no `transcribe_full`; `_stt_said` records partial text.
- **Done when (QA first):** mic payload free before the fake model is called; response carries `confident`; sleepy fake → 200 partial `text`, `fallback:"slow"` and message; off → 503 `fallback:"off"`; raising model → 422 `fallback:"failed"`, mic free; partial text in `_stt_said`; `tests/test_pc_voices.py` passes.

### S4: Device choice and the `base.en` fallback
- **Covers:** AC9 (server side), D11
- **Files:** `stt.py` (`pick_device`, `load(device=)`, `upgrade()`, warm-up, `too_slow`, `info()`); `dnd-display-app.py` (`_kokoro_set` triggers one `upgrade("cuda")` when the provider becomes cuda and `pick_device` allows; `/health` gains `stt: stt.info()` = `{model, device, timings}`); new `tests/test_stt_device.py`
- **Done when (QA first, fake `faster_whisper.WhisperModel`):** `pick_device` table (env cpu/cuda/auto/unset × Kokoro cuda/cpu/unknown); a cuda model whose warm-up raises leaves the CPU model and state on; a good warm-up swaps in; `too_slow` False for 2 clips, True for 3 slow clips or 2 timeouts; switch to `base.en` once, never with `DND_STT_MODEL` set; `/health` has `stt.model`; no new import at module load.

### S5: Timing script for AC9
- **Covers:** AC9 (needs the user to run it)
- **Files:** new `skills/dnd/display/stt_timing.py`; new `tests/test_stt_timing.py`
- **Done when (QA first):** with a fake `stt`, `--clip` on a generated WAV prints 3 timings and a pass/fail line; the PCM-to-WAV wrapper makes a valid 24 kHz mono WAV; no `http(s)://` outside localhost; `requirements.txt` unchanged; exits 0 with a clear line when faster-whisper or Kokoro is missing.
- **User:** run `python stt_timing.py` on the game PC; target about 2 s.

### S6: Phone talk helpers (pure, no wiring change)
- **Covers:** AC1, AC2, AC3, AC4, AC7, AC8 (logic)
- **Files:** `static/phone/talk.js` (add `makeGesture`, `buttonView`, `makeUndo`, `outcome`, `micProblem`, exported; mount unchanged); new `tests/test_phone_talk_js.py` (node)
- **Done when (QA first):** gesture: down/up after 1 s → start, stop; up after 200 ms → tooShort; 70 px upward move → lock, then up → nothing, then a tap → stop; cancel while not locked → stop; cancel while locked → nothing. `buttonView`: "Mira is talking"; "you're 2nd" when queued; "Your turn — hold to talk" when offered; off state with the reason; insecure and blocked give the fix text; no field disables the text box. `makeUndo` with fake timers: sends once at 3000 ms; Edit → `onText`, no send; Cancel → neither. `outcome`: confident 200 → undo; unsure/empty 200 → box; `slow` → fallback with partial text; 503/422 → fallback with empty box.

### S7: Hold to talk on `/phone`
- **Covers:** AC1, AC2, AC3, AC4 (buzz), AC7, AC8 (browser), D12
- **Files:** `static/phone/talk.js` (new mount; `MAX_MS = 55000`); `static/phone/play.js` (pass `onSend`; move `#talk-slot` under `#send-form`); `static/phone/phone.css`; extend `tests/test_phone_talk_js.py` and `tests/test_phone_play.py`
- **Done when (QA first, source checks):** `talk.js` is the only file under `static/phone/` mentioning `/mic/` or `/stt`; it never references `send-btn` or disables `send-text`; claim body has `queue: true`; `play.js` passes `onSend` and sends through `act`; `navigator.vibrate` guarded; `test_phone_page.py` and the old page's `MicPageTests` pass.
- **Browser (375×812, touch emulation, two windows as Mira and Havoc):** hold, speak, let go → undo card → sent after ~3 s; Edit fills the box, sends nothing; Cancel drops it; swipe up locks, a tap ends; Havoc's button reads "Mira is talking", holding queues him, he gets the mic when she lets go; the box works in every state, including STT off and blocked.
- **User:** real-phone playtest (AC2), Android buzz and iOS behaviour.

### S8: TV talking badge and line
- **Covers:** AC6, D7
- **Files:** new `static/tv/mic.js`, `tests/test_tv_mic.py` (node); `templates/tv.html` (`#tv-mic`, script before `tv.js`); `static/tv/tv.css`; `static/tv/tv.js`
- **Done when (QA first):** `micView` hidden with no holder; shows the name; line lists names in order without the holder; an offered turn styled as waiting; `tv.html` loads `mic.js` before `tv.js`.
- **Browser:** `/tv` and two phones; badge and line change within 1 s of a press, release and a 60 s timeout.

### S9: Narration ducks to 30% while someone talks
- **Covers:** AC5, D6
- **Files:** `static/tv/voice.js` (`makeWebAudio`: duck node, `duck()`, `level()`); `static/tv/mic.js` (`duckLevel`); `static/tv/tv.js`; extend `tests/test_tv_mic.py`, `tests/test_tv_voice.py`
- **Done when (QA first):** `duckLevel` 0.3 while talking, 1 when offered or free or no mic data; `makeWebAudio` with a fake `AudioContext`: `level()` 0.3 after `duck(0.3)` at volume 1, 0.21 at 0.7; a clip already playing is affected; existing `test_tv_voice.py` unchanged.
- **Browser:** during narration, hold on a phone; `TV.audioLevel()` ≈ 0.3, typing continues, back to 1 on release.

### S10: Claude's note, docs and the table check
- **Covers:** D8, AC10 (needs the user), D12
- **Files:** `skills/dnd/SKILL.md` (D8 paragraph); `skills/dnd/display/README.md` (`talk.js` row; a "Pass the mic" section: `pip install faster-whisper`, https for phone mics, `DND_STT_DEVICE`/`DND_STT_MODEL`, `stt_timing.py`); `docs/ROADMAP.md`; `CHANGELOG.md`
- **Done when:** docs tests pass; full suite passes.
- **User:** a game night where players mostly speak (AC10), plus the AC9 script run.

## AC coverage

| AC | Steps |
|---|---|
| AC1 | S6, S7 |
| AC2 | S6, S7 (real phone: user) |
| AC3 | S1, S3, S6, S7 |
| AC4 | S2, S6, S7 |
| AC5 | S9 |
| AC6 | S2, S8 |
| AC7 | S1, S3, S6, S7 |
| AC8 | S6, S7 |
| AC9 | S4, S5 (user runs it) |
| AC10 | S10 (user) |

## Risks

- **The phone mic needs https, and the Windows launcher can't start it.** Browsers only give `getUserMedia` to secure pages. `start_display.py` has no `--tls` (`start_display.py:17`); `setup_tls.py` needs `cryptography` or openssl. On a plain Windows `--lan` setup every phone sees the "mic blocked" message (AC8 holds; the feature doesn't work). The existing Talk button has the same limit today. See Blockers.
- **iOS doesn't vibrate.** The guarded call does nothing there; the "Your turn" label and the switch to Play still show.
- **The first press asks for permission.** S7 makes that press only ask.
- **Stuck mic.** 60 s release, 10 s offer, `pagehide` release, ticker broadcasts; a server restart clears the in-memory mic.
- **Sent by mistake.** Only a confident result auto-sends, after 3 s with Cancel; presses under 300 ms send nothing; partial text never auto-sends.
- **Slow transcription blocking the next speaker.** The mic frees on arrival; waiting for Whisper counts against the next clip's 8 s; two timeouts switch to `base.en`.
- **GPU loads, then the first clip fails** (missing cuDNN): warm-up catches it; CPU model stays. AC9 may rest on CPU `small.en`; the S5 script shows whether that is fast enough.
- **D9 and edits.** An edited spoken action may be read back with "read actions aloud" on.
- **The old page on the TV.** Ducking and badge are on `/tv` only; `/` unchanged (D12).
- **Saved campaigns.** Nothing persisted changes. `DND_STT_DEVICE` unset now follows Kokoro; explicit `cpu` respected.
- **Merge conflicts with the other branches.** Likely `templates/tv.html`, `static/tv/tv.js` (`onPayload`), `static/tv/tv.css`, `templates/phone.html`, `dnd-display-app.py` (`__main__` threads, `/health`), `CHANGELOG.md`, `README.md`, `docs/ROADMAP.md`, `SKILL.md`. Keep both sides. This plan doesn't touch `send.py` or `panels.js`.

## Blockers

None of the decisions is a code blocker. One gap at the table needs the user (not a spec change — D10/AC8 already cover "not on HTTPS"):

- **https on Windows.** On a plain Windows install started with `python start_display.py --lan`, phones load `/phone` over plain http and browsers block the mic, so AC2, AC4 and AC10 can't pass at the user's table without https. Getting https on Windows (a `--tls` flag plus a cert, a per-phone browser flag, or another route) changes setup and is a separate decision for the user. Until then the insecure message says: "The mic needs the secure (https) link to this page. Typing works; ask the DM about https."

Also needs the user, not blocking: the AC9 timing run (S5), the real-phone half of AC2 (S7), AC10 (S10).
