# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Repository contains two unrelated projects

This repo/worktree holds **two separate, unrelated codebases** that happen to share one git history:

1. **DropHunter Studio** (root-level files: `server.py`, `player.html`, `assets/`, the dozens of `apply_*.py`/`test_*.py` scripts) — a browser DJ/streaming player.
2. **`igtoyt/`** — a standalone Instagram→YouTube playlist tool, spec'd in `DESIGN.md` and planned in `docs/superpowers/plans/2026-11-14-instagram-youtube-playlist.md`.

They don't import from each other. Check which one a task belongs to before touching files.

---

## DropHunter Studio (root)

### Commands
```bash
start_pot_server.bat                   # OPTIONAL: run first if testing +18 age-restricted tracks (PO Token server, see below)
python server.py                      # backend on http://localhost:5050/player.html
python build_full_player.py            # regenerate player.html from player_template.html
node --check assets/js/player.js       # syntax check before committing
```

### Architecture
- `server.py` is a **plain stdlib `http.server`** (`ThreadingMixIn` + `SimpleHTTPRequestHandler`), not Flask. All routes are `if path == "/api/..."` branches inside `do_GET`/`do_POST` (~30 endpoints: queue, history, curation, suggestions, search, library, playlist sync, audio streaming).
- Audio resolution (`get_audio_info` in `server.py`): calls `yt_dlp.extract_info` per `video_id` (or `sc:<id>` for SoundCloud, see `SOUNDCLOUD_ID_PREFIX`), with a 1h success cache and a **10-minute negative cache** on failure (`AUDIO_CACHE`) to stop retry loops. If a lookup fails with an age-restriction message, it's tagged `error: "age_restricted"`.
- **+18 bypass**: `server.py` passes a root-level `cookies.txt` (Netscape format, merged — Instagram cookies for `igtoyt`'s fallback *and* a real logged-in YouTube/Google cookies for this) to yt-dlp as `cookiefile` whenever that file exists and isn't empty. A logged-in, age-verified Google account in `cookies.txt` alone is **not enough** — as of late 2026 YouTube also requires a PO Token plus a JS-challenge solve for age-restricted formats. Working setup, confirmed against a real age-restricted video (`J1Gyi8xo0tM`):
  1. `cookies.txt` with a real, age-verified (`myaccount.google.com` → "Status da idade" → "18 anos ou mais (verificada)") YouTube session — not just anonymous visitor cookies.
  2. **PO Token provider**: `pip install bgutil-ytdlp-pot-provider` (yt-dlp-side plugin) + the companion Node server cloned/built at `C:\Users\Mbello\tools\bgutil-ytdlp-pot-provider\server` (`npm install && npx tsc`), run with `start_pot_server.bat` (repo root) — must be running on `127.0.0.1:4416` *before* `python server.py` serves an age-restricted track. yt-dlp auto-detects it; no code/extractor-args needed.
  3. **JS challenge solver (EJS)**: `pip install yt-dlp-ejs` + a JS runtime — Deno, installed via `winget install --id DenoLand.Deno -e` (adds `deno` to PATH after a shell restart). yt-dlp auto-detects it too.
  All three are independent, separately-updated moving parts of the yt-dlp/YouTube arms race (PO Token Guide: `https://github.com/yt-dlp/yt-dlp/wiki/PO-Token-Guide`; EJS: `https://github.com/yt-dlp/yt-dlp/wiki/EJS`) — if +18 playback breaks again after a yt-dlp/YouTube change, check each piece (cookies still valid? bgutil server still running/building? Deno still on PATH?) rather than assuming the whole mechanism is gone.

  > **This isn't a +18-only dependency — it affects ordinary tracks too.** yt-dlp's `n` challenge (the signature-decryption step EJS/Deno solves) now runs for most YouTube extractions, not just age-restricted ones. Confirmed live: right after `winget install DenoLand.Deno` (which only updates the PATH that *new* processes inherit), a `python server.py` that was already running — or a new one launched from a shell opened before the install — has no `deno` on its PATH, `[jsc:deno] Solving JS challenges` never appears in its log, and `get_audio_info` fails with `Requested format is not available` for a mix of ordinary and age-restricted tracks alike. `server.py`'s except block (line ~98) only classifies "Sign in to confirm your age" as `age_restricted`; this unrelated failure falls into the generic `unavailable` bucket, and the frontend's `skipUnplayableTrack` toast ("restrição +18 ou indisponível") makes it *look* like an age-restriction wave when it's actually "Deno isn't reachable from this process." **Always open a fresh terminal (or reboot) after installing/updating Deno before trusting `python server.py`'s +18/playback behavior**, and if tracks start failing in bulk, check the server log for `[jsc:deno]` lines before assuming YouTube broke something.
- `build_full_player.py` does **not** inline CSS/JS. It only injects data: it merges `complete_library.json` + `spotify_playlists_catalog.json` into JSON blobs, substitutes `__LIBRARY_COUNT__`/`__DATA_JSON__`/`__CATEGORIES_JSON__`/etc. placeholders in `player_template.html`, and writes the result to `player.html`. `assets/css/player.css` and `assets/js/player.js` stay as external `<link>`/`<script>` refs with a manual cache-busting `?v=YYYYMMDD_NN` query string — bump that string by hand in `player_template.html` after editing either file, then rerun the build.
- `assets/js/player.js` (~12k lines) is the whole client: Web Audio DSP chain (stems crossover → 10-band ISO EQ → analyser → master gain → compressor → soft-clip waveshaper → destination), Drop Hunter silence/drop detection, BPM sync, and all UI/page-transition logic.
- Root-level `test_*.py` files are **not** part of any pytest suite — they're ad hoc Playwright scripts (`from playwright.sync_api import sync_playwright`) used for manual verification against a live server. Each expects `python server.py` already running on port 5050; run them individually, e.g. `python test_volume_strict_obedience.py`.

### Thread-safety / correctness fixes (server.py, 2026-11-23)
Found in a full-file review and fixed the same day — note for future agents so the pattern isn't reintroduced:
- **`_FILE_LOCK`** (module-level `threading.Lock()`, near `AUDIO_CACHE`) now wraps every read-modify-write sequence on a shared JSON file: `/api/queue/add|remove|clear|reorder`, `/api/library/add|remove|move|reorder`, `/api/history/add|clear|remove`, `/api/stats/play|skip`. `ThreadingMixIn` runs each request on its own thread, so this was a real race (lost writes on near-simultaneous requests) before the lock existed.
- **`write_json_atomic()`** (temp file + `os.replace`) backs every save (`save_queue`, `save_library`, `save_history`, `save_track_stats`) — a crash/kill mid-write can no longer truncate `complete_library.json` or the others.
- **`load_library()` / `save_library()`** (mtime-cached, mirrors the pre-existing `load_queue()`/`_QUEUE_CACHE` pattern) replaced every inline `if LIBRARY_FILE.exists(): ... json.load(...)` call site (discovery, curation, search, all 4 `/api/library/*` write endpoints) — `complete_library.json` (725+ tracks) is no longer re-read from disk on every request that touches it. **`load_history()`/`save_history()`** similarly consolidate every `HISTORY_FILE` access (not mtime-cached, since history is written often).
- **`/api/sync-youtube`** now calls `subprocess.run([sys.executable, ...])` instead of the literal string `"python"` (would silently no-op on a machine where only `python3`/a venv interpreter is on PATH, while still reporting success).
- Malformed POST JSON bodies now get a real `400 {"error": "Invalid JSON body"}` instead of silently becoming `{}` and letting the request fall through with missing fields.

Verified after the change: `pytest tests/` (igtoyt, unaffected) still 43/43; manual smoke test of queue/library add-move-remove, stats, history, and a malformed-JSON POST via curl; full player reload + play + search in-browser with no new console errors.

**Follow-up (2026-11-27, banca-selo-backend review — then called contrato-de-backend):**
- `_FILE_LOCK` is now an **`RLock`** (reentrant): `load_track_stats()` takes it itself — it read-modify-writes `track_stats.json` while syncing with history and is called from **GETs** (`/api/curation/*`, discover) as well as from `/api/stats/play|skip`, which already hold the lock. A plain `Lock` would deadlock there.
- `load_library()` returns a **copy** (list + each track dict). Handlers mutate in place (`insert`, `t["category"] = ...`) before `save_library()`; returning the cached object meant a failed save left memory ≠ disk. `save_library()` only updates the cache after the write succeeds.
- `write_json_atomic()` **retries `os.replace`** (10x, growing sleep, ~1 s total): on Windows it raises `PermissionError [WinError 5]` while another thread has the target open for reading (GETs read without the lock). Reproduced in `tests/test_server_persistence.py::test_atomic_write_survives_concurrent_reader`.
- `save_seen_ids()` now **merges** with what's on disk under the lock + atomic write (every caller only adds ids, sometimes after minutes of YouTube search).
- `/api/spotify/playlists` serves a **pre-serialized, mtime-cached** body (`spotify_catalog_body()`): the 1.3 MB catalog was re-parsed and re-serialized per request. Bench: 45 → ~600 req/s at concurrency 10.
- POST with valid JSON that isn't an object (`[]`, `"x"`, `1`) → `400 {"error": "JSON body must be an object"}` (was a 500 from `data.get`). `/api/history/add|clear|remove` answer **500** when the save fails instead of `"ok"`.
- `/api/sync-youtube` subprocess has `timeout=900`.
- Tests: `tests/test_server_persistence.py` (15 tests; each concurrency/atomicity one was checked to fail without the fix). Run with `pytest tests/`.
- **Logging** (2026-11-27): no `print` left. `log = logging.getLogger("drophunter")`, configured in `run_server()` as `YYYY-MM-DD HH:MM:SS LEVEL message`. The per-request access log is **DEBUG** (quiet terminal); 5xx access lines are WARNING; errors go through `MusicServerHandler.fail()` → `log.error(..., exc_info=...)` with method + path. See the access log with `LOG_LEVEL=DEBUG python server.py`.
- **500s never leak internals**: the client gets `{"error": "internal server error"}` (or `"storage file unreadable; nothing was written"` for `StoreReadError`); the stack trace only goes to the log.
- **HTTP/1.1 keep-alive** (`protocol_version = "HTTP/1.1"` on the handler). Rules that keep it safe — don't break them:
  - every response must end: `send_json*` sets `Content-Length`, `do_OPTIONS` sends `Content-Length: 0`, `send_error` closes the connection itself;
  - `/api/audio/stream`: if YouTube sends no `Content-Length`, the response says `Connection: close`; any error after headers sets `close_connection`; a network error *before* headers now answers 502 (it used to `return` silently — with keep-alive the player would hang);
  - safety net: `handle_one_request` closes the connection if a route returned without responding;
  - `IDLE_TIMEOUT = 75` s only while waiting for the next request on an idle connection (removed in `parse_request`, so long streams/paused audio are unaffected).
- **Strict reads on every write path** (`load_library/history/queue/track_stats/seen_ids(strict=True)`): a corrupt JSON raises `StoreReadError` → 500, and the file is left untouched instead of being overwritten with `[]`/`{}`. GET paths keep the lenient read (corrupt `track_stats.json` → curation runs without stats and does **not** write).
- **Cross-process lock for `pending_queue.json`**: `json_store.py` holds `write_json_atomic` and `file_lock(path)` (`<file>.lock` via `O_EXCL`, stale after 60 s). Server queue writes use `queue_lock()` (= `_FILE_LOCK` + `file_lock`). `sync_pending_queue.py` no longer rewrites the copy it read at start: at the end it re-reads the queue under the lock and removes only the ids it processed (tracks added from the player during a sync survive).
- `_FILE_LOCK` is a `_DeferringRLock`: `_FILE_LOCK.after_release(fn, ...)` runs `fn` right after the outermost `with` exits, still before the response. The 4 `/api/library/*` writers use it for `rebuild_player(...)` (player.html ~1.5 MB) so stats/queue/history/curation aren't blocked during the rebuild; `_REBUILD_LOCK` keeps one rebuild at a time.
- Idle keep-alive closes ("Request timed out") log at DEBUG, not WARNING.
- `sync_pending_queue.py`: if the final queue update fails (lock busy, unreadable file) after tracks were already inserted on YouTube, it writes their ids to `pending_queue.synced.json`; the next sync removes them from the queue first and never re-inserts them (no duplicates in the playlist).
- Bench after all of this (6 local GET routes, c=10): every route faster (queue +135%, spotify +1544%), connection reuse 0% → ~100%, 0 errors, console 0 lines/request. Not done on purpose: gzip — on localhost it costs CPU and saves nothing.
- Tests: `tests/test_server_persistence.py`, `tests/test_server_http.py`, `tests/test_json_store.py` (73 total with igtoyt). The keep-alive, lock and sync tests were checked to fail against the old code.

### yt-dlp plugin registration race (server.py, 2026-11-24)
`run_server()` now calls `yt_dlp.YoutubeDL()` once, synchronously, before `serve_forever()`. Without it: yt-dlp's plugin loader (`sys.meta_path` namespace-package scan + PO Token provider registry) lazily initializes on first real use, and is **not thread-safe**. The first page load fires several concurrent requests (`history`, `queue`, `audio/info`, ...); if two land on different `ThreadingMixIn` threads before the registry is warm, both race to register the same PO Token providers and the loser crashes the import with `AssertionError: PoTokenProvider BgUtilHTTP already registered` (and `BgUtilScriptNode`) — logged but swallowed by yt-dlp, so the request limps on in a degraded state instead of failing loudly. Forcing one `YoutubeDL()` instantiation before the server starts accepting connections does the registration single-threaded, so later concurrent calls just read the already-populated registry. Verified: burst of 6 parallel `/api/audio/info` requests against a freshly started server, no registration error in the log. (A duplicate `yt_dlp_plugins/extractor/getpot_bgutil*.py` copy under `C:\Users\Mbello\tools\bgutil-ytdlp-pot-provider\plugin\` was briefly suspected and ruled out — it isn't on `sys.path`/PYTHONPATH, so it was never the cause.)

### Known issues / optimization backlog (server.py, not yet fixed)
- **`run_music_search`/`resolve_single_track`** do an uncached, blocking `yt_dlp.extract_info()` per call — identical queries seconds apart (reopening a modal) re-hit YouTube/SoundCloud live every time; a short-TTL cache keyed by `(engine, query)` would help. Not implemented — needs a TTL value decision.
- `suggested_tracks.json` and the Spotify catalog file are still read inline per-request (lower traffic than the library, left alone to keep the 2026-11-23 fix bounded).
- **Cold-start race**: right after `python server.py` starts (or restarts), the very first one or two `/api/audio/stream` plays can fail once and get skipped (`skipUnplayableTrack`) even for a perfectly playable track — a direct `curl` to the same `/api/audio/info` a few seconds later succeeds. Looks like the first real `get_audio_info()` call (cold `AUDIO_CACHE`, cold PO Token fetch via bgutil) takes longer than the `<audio>` element's implicit load tolerance. Not reproduced on a warm server; not yet fixed (would need either a startup pre-warm call or a longer first-load grace period before `skipUnplayableTrack` gives up).

- **YouTube CDN rate-limiting (HTTP 403 "link expirado", even on retry)**: observed 2026-11-23 after a short burst of manual/automated testing (~8 different video ids hit in ~15 minutes via curl + yt-dlp + the player). Symptom: `handle_audio_stream`'s 403/410 retry (pops `AUDIO_CACHE`, gets a *brand-new* URL+PO Token) also comes back 403 — and it then spreads to video ids never touched before in the session. This is YouTube/Google throttling the **IP**, not a code bug: the fix in `get_audio_info`/`handle_audio_stream` is working as designed (it did fetch a fresh URL each time), the CDN itself is refusing it. No code fix for this — it's an external anti-abuse measure. If this starts happening: stop issuing more requests/retries (each one can prolong the block) and wait it out (minutes, sometimes longer) rather than assuming cookies/PO-Token/Deno broke again. Keep test-video-id churn low in future debugging sessions for exactly this reason.

### Rules specific to this app
- Never hardcode raw emoji in HTML/JS controls — use `window.uiIcon(...)` or `.ui-icon` SVG classes.
- Keep `AUDIO_CACHE`'s negative-cache TTL and `skipUnplayableTrack` (frontend) in sync: a lookup failure must always be cacheable, or a bad track loops the player.
- **Design tokens & UI (`contrato-de-estilo`, 2026-11-27)**:
  - All CSS color tokens live in `assets/css/tokens.css` (linked before `assets/css/player.css` in `player_template.html`), including `--primary-bright: #ff6b9d` for WCAG AA contrast on `.now-playing-pill` (`#trackNowPlayingPill`).
  - Header nav counters use unified single-line `.nav-count-badge`; `.floating-sync-btn` uses secondary surface/outline styling so `.nav-btn.active` and the Play button own primary visual hierarchy.
  - Row secondary actions (`.btn-similar-card`, `.btn-move-card`, `.btn-remove-lib-card`), `.btn-player-similar-action`, and bottom-bar `.bar-pill-btn` controls use restrained neutral surface/border styling, revealing accent color on hover/active.
  - `.video-container` is `112px` (`145px` with Drop HUD) with `72px` `.vis-art-wrapper`, giving vertical room to `.dj-deck-card` (`min-height: 64px`).
  - `out/` (screenshots, comparisons, `check.json`) is gitignored.
- **Remote Control / Spotify Connect mode (2026-12-03)**:
  - `server.py` exposes `GET /api/remote/state?after=<seq>`, `POST /api/remote/state`, `POST /api/remote/command`, and `POST /api/remote/role` (in-memory state + `activePlayerId` + command queue protected by `REMOTE_LOCK`).
  - `player.html` adds `#barRemoteModeBtn` (`Tocar aqui` vs `Controlando PC`), `assets/css/player.css` adds `@media (max-width: 768px)` mobile layout, and `assets/js/player.js` syncs role/state/commands every 400ms across devices.
- **yt-dlp HLS fallback, BPM sync race & universal silence elimination (2026-12-25)**:
  - `server.py`: replaced permanent `_YOUTUBE_USE_HLS` latch with TTL-based `_YOUTUBE_USE_HLS_UNTIL` (10 min via `_YOUTUBE_HLS_MODE_TTL`); added per-`video_id` single-flight lock (`_HLS_LOCKS`) and shared `ensure_youtube_hls_cached()` with `-nostdin`; `prewarm_audio_cache()` now also warms HLS `.m4a` files in background when HLS fallback is active.
  - `assets/js/player.js`:
    - `updateUpcomingTrackUI()` now triggers `POST /api/audio/prewarm` for the next track (`prewarmedUpcomingId`), eliminating the wait between songs when HLS caching is active.
    - `triggerCrossfade()` guards `loadAudioSourceForDeck().then()` and `toAudio.play().then()` with `currentTransitionId` and `beatmatchHandled` so late audio loads never overwrite `playbackRate` back to `beatmatchRate` after the ramp completes; `transitionWatchdogTimer` resets `playbackRate = currentPlaybackSpeed`.
    - `startTimeMonitor()` adds universal real-time silence elimination via `measureRealAudioEnergy()` across all `djPlayMode` modes (not just `drop`): skips trailing silence (`curr >= 15`, `remaining <= 20`, 2 low-energy ticks) and auto-skips/records leading intro silence in `smartSilenceMode === "auto"` (non-`drop`).
  - `player_template.html` bumped `player.js?v=20261229_03` and regenerated `player.html`.
- **Free search (`Pesquisa Livre`) & History (`Histórico`) favorite/remove/move toggle (2026-12-29)**:
  - `assets/js/player.js`: added `removeTrackFromLibraryQuick(videoId)` (`POST /api/library/remove` + updates `DATA`, counters, `renderAllActiveLists()` and `renderHistoryModalList()`).
  - Applied `Na Playlist` (clickable to remove) + `Mover` across all playlist/discovery views: `renderSearchResults`, `renderQueueList` (`loadQueue()` on `isQueueCard`), `renderSuggestionsList`, `loadTrackCurationNovidades` / `saveTrackNovidadeToLibrary`, `curationDiscoveryTrackCardHtml`, `renderHistoryModalList` / `saveHistoryTrackToLibrary`.
  - Verified live via Playwright (`test_fav_move_toggle.py`): `PESQUISA_LIVRE: PASS`, `HISTORICO: PASS`, `SUGESTOES: PASS`, `CURADORIA_DESCOBERTA: PASS`, `0 page errors`.
- **CDN streaming optimizations (2026-12-25)**:
  - `server.py`: replaced per-request `urllib.request.urlopen()` with a persistent `urllib3.PoolManager` (`_CDN_POOL`, keep-alive TCP/TLS reuse, `connect=5s`, `read=15s`, `256 KB` chunks via `_STREAM_CHUNK_SIZE`).
  - Added single-flight per-`video_id` lock (`_INFO_LOCKS`) in `get_audio_info()` (+ `noplaylist: True`, `socket_timeout: 8`) so concurrent `/api/audio/info` and `/api/audio/stream` don't call `yt-dlp` twice.
  - `handle_audio_stream()` now checks `_get_cached_hls_file(video_id)` directly on disk before calling `yt-dlp`/CDN (instant `< 5 ms` playback for previously cached tracks even after server restart), with regex validation against path traversal.
  - `prewarm_audio_cache()` warms either the HLS disk cache or direct CDN TLS + first 64 KB edge bytes through `_CDN_POOL`.
  - `bench_cdn.py`: local mock-CDN benchmark scoring 6 latency scenarios (no YouTube traffic / no 403 risk). Result (2026-12-25): overall **97.8/100**; pool keep-alive `-68.3%` TTFB (`93.8 -> 29.7 ms`, 0 new conns), 10 sequential seeks `-65.7%` (`884 -> 303 ms`), single-flight `-83%` extractions (`6 -> 1`), best chunk confirmed **256 KB** (`129.4 MB/s`), disk cache `0.29 ms`, prewarm transition `-90.5%` (`314.4 -> 29.8 ms`).
  - Follow-up server tuning (2026-12-25): added bounded LRU RAM head cache (`_CDN_HEAD_CACHE`, 32 tracks × 256 KB ≈ 8 MB, TTL 10 min) populated by `prewarm_audio_cache()` and served directly for matching `Range` probes (`< 0.5 ms`); thread-local reusable `yt_dlp.YoutubeDL` (`_get_thread_ydl()`, rebuilds on `cookies.txt` mtime change); `ThreadingMusicServer` bumped `request_queue_size = 64` and enabled `TCP_NODELAY`. (`player_skip=["webpage", "configs"]` was tried and **reverted** because YouTube flagged missing `visitor_data`/session with `"Sign in to confirm you're not a bot"`.)
  - `bench_cdn.py` (8 scenarios, 2026-12-25): overall **98.2/100** — C7 RAM head cache `29.5 -> 0.009 ms` (`-99.97%`), C8 thread-local `YoutubeDL` init `72.59 -> 0.0005 ms/track` (`-100.0%`).

---

## `igtoyt/` — Instagram → YouTube playlist tool

A one-shot, resumable CLI pipeline (`python -m igtoyt.main`): list Instagram saved posts → identify the song → find it on YouTube → add it to a playlist, skipping anything already in `processed.json`.

### Commands
```bash
pip install -r requirements.txt
python -m igtoyt.main                        # run the full pipeline
pytest tests/                                # run the igtoyt test suite — do NOT run bare `pytest`
pytest tests/test_identify_song.py -v         # single file
pytest tests/test_identify_song.py::test_cascade_stops_at_metadata -v  # single test
```
> **Important:** always scope pytest to `tests/`. A bare `pytest` from repo root will also try to collect the DropHunter Playwright scripts above (they match `test_*.py`), which need a live server and a browser.

### Architecture
Pipeline stages, each its own module under `igtoyt/` with dependency-injected, network-free functions (see `tests/` for the fakes used in place of real network/API calls):
- `instagram_auth.py` — gets an authenticated `instaloader.Instaloader` via `yt_dlp.cookies.extract_cookies_from_browser("chrome")` for the Instagram session cookie, falling back to a Netscape `cookies.txt` export.
- `instagram_saved.py` — `iter_saved_posts` walks the account's saved collection, downloading video posts and reading Instagram's music attribution when present.
- `identify_song.py` — `identify_song` cascades post metadata → `shazamio` audio fingerprint → caption/hashtag text guess, stopping at the first match.
- `youtube_search.py` — resolves a query to a video via `yt-dlp` (`ytsearch1:`), never the paid YouTube Data API search.
- `youtube_auth.py` — cached/refreshable OAuth client (`token.json` + `client_secret.json`).
- `youtube_playlist.py` — `ensure_playlist` (find-or-create) and `add_video_to_playlist` (dedupes against `ProcessedStore`).
- `processed_store.py` — `ProcessedStore`, the `processed.json`-backed dedupe/resume state, keyed by Instagram shortcode.
- `main.py` — `run_pipeline` wires all of the above; **current behavior differs from `DESIGN.md`/the plan doc: only `confidence == "exact"` matches (metadata or fingerprint) get added to the playlist — caption-guess matches are filtered out and marked `"skipped_non_music"` rather than added as a lower-confidence guess.**

Two extra, unplanned utilities operate on the resulting playlist and aren't part of the `igtoyt/main.py` pipeline run:
- `igtoyt/categorize.py` — keyword-based genre classifier (`GENRE_RULES`) for titles/artists.
- `reorganize_playlist.py` — CLI (`--preview` / `--apply` / `--set-category`) that reorders the YouTube playlist into genre blocks using `playlist_categories.json`.

### Secrets — never commit
`cookies.txt`, `client_secret.json`, `token.json`, `spotify_credentials.json`, `processed.json`, `data/` are all gitignored. Double-check before any `git add -A`.

---

## Structured Memory (`structured-memory`)
- **Rule**: `.claude/rules/memory.md` (present in both repo root and worktree) defines recall/save decision trees and typed frontmatter format (`user`, `feedback`, `project`, `reference`).
- **Memory store**: `C:\Users\Mbello\.claude\projects\C--Users-Mbello-Desktop-ig-to-youtube-playlist\memory\MEMORY.md` with initial files `user-role.md`, `feedback-testing-and-secrets.md`, `project-active-worktree.md`, and `project-runtime-dependencies.md`.
