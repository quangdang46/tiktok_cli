# tiktok-cli — Detailed plan

> TikTok video → transcript CLI. No TikTok login, no LLM integration,
> transcription runs locally.
> An agent (Claude Code / Codex / Devin) calls this CLI, then reads the
> output files itself.

---

## 1. Goals & scope

### MVP (required)

| # | Feature | Notes |
|---|---------|-------|
| F1 | `tiktok transcript <url>` | URL → audio/subtitles → `transcript.txt/.srt/.vtt/.json/.md` |
| F2 | Subtitle-first | Use TikTok's existing caption tracks when present — skip Whisper entirely |
| F3 | Whisper fallback | No captions → faster-whisper (cross-platform) / mlx-whisper (Apple Silicon) |
| F4 | `tiktok transcript <url1> <url2> ...` | Multiple URLs, one directory per video |
| F5 | `tiktok batch <file>` | Read URL list from a file, `#` comments, skip videos that already have a transcript |
| F6 | No login, no cookies by default | `--cookies-from-browser` / `--cookies` are optional flags only |

### Phase 2 (after MVP, optional)

| # | Feature | Source |
|---|---------|--------|
| F7 | `tiktok info <url>` | Metadata: views/likes/comments/uploader/upload_date — yt-dlp `--dump-single-json` + `--list-subs` |
| F8 | `tiktok list <@user>` | Videos from a channel — yt-dlp flat-playlist or `tt posts` |
| F9 | `tiktok search <keyword>` | Discovery — call the `tt` binary (tamnd/tiktok-cli) or yt-dlp fallback |
| F10 | `tiktok discover` | Graph walk — `tt discover` |
| F11 | `tiktok tag <hashtag>` | Videos by hashtag — `tt hashtag --videos` |
| F12 | `tiktok trending` | `tt trending` |
| F13 | `tiktok doctor` | Check yt-dlp, ffmpeg, whisper models, `tt` binary |

### Out of scope (explicitly)

- No LLM integration inside the CLI (the agent lives outside and reads the files).
- No dashboard/web UI.
- No database — filesystem artifacts are the source of truth.
- No TikTok login flow or session management (optional cookie passthrough only).
- No OCR/frames (Phase 3+, see `tiktok-extractor`).

---

## 2. Tech stack

| Layer | Choice | Why |
|-------|--------|-----|
| Language | **Python 3.11+** | Every reference repo is Python; agent-friendly; yt-dlp/whisper prefer Python |
| CLI framework | **Typer + Rich** | Used by `omni-transcriber`, `gerardnico/transcribe`, `tiktok-extractor`; nice progress bars |
| Package manager | **uv** (PEP 723 optional) | `uv run` zero-install pattern (jadenmaciel/transcript); `uv tool install` for global installs |
| Download/subtitles | **yt-dlp** (Python API `yt_dlp.YoutubeDL`, subprocess only when needed) | All reference repos use it; Python API gives structured errors instead of parsing CLI text |
| Audio extraction | **ffmpeg** subprocess (only when needed; faster-whisper decodes directly via PyAV) | faster-whisper's bundled PyAV handles mp4/mkv/mp3 — **ffmpeg may not be needed at all** |
| STT engine | **faster-whisper** default; **mlx-whisper** auto-detected on Apple Silicon | douyin-teardown's dual-backend pattern; faster-whisper installs via pip, no compile; mlx is ~15x realtime on M-series |
| Discovery (Phase 2) | **`tt`** binary (tamnd/tiktok-cli, Go) via subprocess, optional dep | Works without login; already has X-Bogus signing + SSR parsing; not ported to Python |

**Key decision: faster-whisper instead of whisper.cpp.**
Reasons: (1) `pip install`, no cmake/compile; (2) PyAV decodes containers directly → no ffmpeg extract step; (3) int8 CPU is fast enough for short TikTok videos; (4) whisper.cpp only wins on Apple Silicon with CoreML — mlx-whisper covers that better.

---

## 3. Architecture

```
┌─────────────────────────────────────────────────────────────┐
│  tiktok CLI (Typer app)                                     │
│                                                             │
│  commands/                                                  │
│   transcript.py   batch.py   info.py   (phase2: search.py)  │
│                                                             │
│  core/                                                      │
│   url.py          resolve URL → canonical, video_id, kind   │
│   downloader.py   yt-dlp wrapper: info, subs, audio         │
│   captions.py     VTT parse → cues, txt/md render           │
│   stt.py          faster/mlx-whisper wrapper, model cache   │
│   artifacts.py    output dir layout, idempotency, metadata  │
│   errors.py       UserError/DownloadError + translation     │
│   discovery.py    tt binary wrapper (phase 2)               │
│                                                             │
│  external: yt-dlp · ffmpeg(optional) · faster-whisper · tt  │
└─────────────────────────────────────────────────────────────┘
```

### Design principles (from research)

1. **Subtitles first, Whisper as fallback** — from `dedene/skills` + `gerardnico/transcribe`. Most TikToks have auto-captions → saves ~90% compute.
2. **Known yt-dlp gotchas** (important — keep as code comments):
   - Subtitle info does **not** appear in yt-dlp's `extract_info` JSON for TikTok → must call `--list-subs` or download subs separately (noted in dedene/skills).
   - `--write-subs --write-auto-subs --sub-format vtt --sub-langs "vi.*,en.*,all"`.
   - Format select: `bestaudio/best` for audio-only; if video is needed (phase-3 OCR) use `best[vcodec=h264]` — bytevc1/h265 is often video-only without audio (noted in tiktok-extractor, tiktok-transcript).
   - Shortlinks `vm./vt.tiktok.com` → yt-dlp resolves them; take video_id from `info["id"]`, never parse the URL.
3. **stdout carries transcript/plain output only; all logs → stderr** (hard constraint in omni-transcriber style) → safe for agent piping.
4. **Idempotent**: `transcript.json` already exists + no `--refresh` → skip (tiktok-extractor pattern).
5. **Lazy import**: faster-whisper/model only loads when actually transcribing — `tiktok --help` < 100ms (omni-transcriber).
6. **Anti-hallucination STT settings** (douyin-teardown): `condition_on_previous_text=False`, `vad_filter=True`, `beam_size=1`, `temperature=0`.

---

## 4. Output layout

```
tiktok-transcripts/                  # --output-dir, default ./tiktok-transcripts
├── VIDEO_ID/                        # yt-dlp info["id"], sanitized [A-Za-z0-9_-]
│   ├── source.info.json             # raw yt-dlp info (written once)
│   ├── metadata.json                # compact: title, uploader, duration, counts, url
│   ├── subs/                        # raw subtitle files from yt-dlp
│   │   └── VIDEO_ID.vie.vtt ...
│   ├── audio.wav                    # whisper path only (16k mono via ffmpeg; raw via PyAV)
│   ├── transcript.vtt               # canonical timestamped (captions or whisper)
│   ├── transcript.srt
│   ├── transcript.txt               # plain text, no timestamps — what the agent reads
│   ├── transcript.json              # [{start,end,text,confidence?}]
│   ├── transcript.md                # # title + metadata + cue [mm:ss]
│   └── whisper.log                  # debug on the fallback path
├── batch-2026-11-24/                # optional: group one batch run into a directory
└── index.jsonl                      # append-only log of every processed video
```

`index.jsonl` record: `{video_id, url, status: caption|whisper|no-captions|failed, language, cue_count, duration, processed_at, artifact_dir}` — enables `tiktok list`/digests later without a DB.

---

## 5. Command spec (detailed)

### `tiktok transcript <urls...>`

```
tiktok transcript https://www.tiktok.com/@user/video/123

tiktok transcript url1 url2 url3          # sequential

Options:
  -o, --output-dir DIR        default ./tiktok-transcripts
  -m, --model NAME            whisper model: tiny|base|small|turbo|large-v3-turbo
                              default: small (faster) / mlx-community/whisper-large-v3-turbo (mlx)
  -l, --language LANG         whisper language hint; default auto-detect
  --whisper auto|always|never auto = whisper only when no captions (DEFAULT)
                              always = skip captions, force whisper
                              never = captions only; captionless video -> status no-captions
  --engine auto|faster|mlx    auto = mlx on Apple Silicon, faster elsewhere
  --format FMT                txt|srt|vtt|json|md|all   default all
  --keep-audio                keep audio.wav (default: delete after transcribe)
  --refresh                   bypass cache, re-download subs/audio + re-transcribe
  --cookies-from-browser B    firefox|chrome|safari... (optional)
  --cookies FILE              Netscape cookies.txt (optional)
  -v, --verbose               debug to stderr
```

Per-URL flow:

```
1. normalise url → yt_dlp extract_info(download=False) → video_id, metadata
2. check cache: transcript.json exists & !refresh → print path, done
3. CAPTION PATH:
   yt_dlp downloads subs only:
     --skip-download --write-subs --write-auto-subs --sub-format vtt
     --sub-langs "vi.*,en.*,vi,en,all" -o subs/%(id)s.%(ext)s
   → pick .vtt preferring: vie > vie-* > en > auto-generated > any
   → parse VTT → cues[{start,end,text}]
   → render all formats → transcript_source="tiktok-captions:<lang>"
4. WHISPER PATH (if no captions and --whisper != never):
   yt_dlp downloads bestaudio → temp file
   faster-whisper transcribe (or mlx_whisper.transcribe)
   → segments → cues → render formats → transcript_source="whisper:<model>:<lang>"
   → delete audio unless --keep-audio
5. write metadata.json + append index.jsonl + print compact summary to stdout
```

Edge cases to handle in code:
- Video with no audio track → `status: no-audio`, still emit metadata.
- Photo/slideshow post (`imagePost`) → `status: photo-post`, skip early.
- Private/deleted/age-restricted → yt-dlp raises → `status: failed`, reason into index.
- WAF/rate-limit → retry once after 5s, then fail with a `--cookies-from-browser` hint.
- Subtitle file with consecutive duplicate cues (TikTok auto-caption repeats) → dedupe when parsing VTT.
- Shortlinks `vm./vt.` → yt-dlp resolves; never parse the ID manually.

### `tiktok batch <file>`

```
tiktok batch urls.txt [-o DIR] [--whisper auto] [same flags as transcript]

urls.txt format:
  # comment line
  https://www.tiktok.com/@a/video/111
  https://vm.tiktok.com/XYZ

→ sequential (MVP); parallel --jobs N in phase 2+ if needed
→ try/except per video — one bad URL doesn't kill the batch
→ summary table at the end: ok / caption / whisper / failed counts
```

### `tiktok info <url>` (phase 2)

Metadata only via `--dump-single-json` + `--list-subs`; JSON to stdout. Fast, no download.

### `tiktok search|discover|list|tag|trending` (phase 2)

Wrapper calling the `tt` binary (optional dep, `tiktok doctor` checks it). `tt` emits JSONL → parse → print table. No `tt` → clear "install tt" error; transcript/batch unaffected.

### `tiktok doctor`

Checks: yt-dlp version, ffmpeg (warning only — not required), faster-whisper import, mlx-whisper (if arm64), cached models?, `tt` binary (phase 2), network to tiktok.com, output dir writable. PASS/WARN/FAIL table + fix hints.

---

## 6. Module spec

### `core/url.py`
- `classify_url(url) -> Video|Photo|Profile|Feed|Short|Other` — regex path `/@user/video/(\d+)`, `/photo/`, hosts `vm./vt.` (from `tiktok-transcript/lib/tiktok.js`).
- Never parse video_id from shortlinks — let yt-dlp resolve.

### `core/downloader.py`
- `YtdlpClient` wrapping `yt_dlp.YoutubeDL`:
  - `extract_info(url, download=False)`
  - `list_subtitles(url) -> {lang: [formats]}` — subtitle gotcha workaround: run the equivalent of `--list-subs` or download subs into a temp dir; don't trust `info["subtitles"]` alone with TikTok.
  - `download_subtitles(url, out_dir, langs)` → list[Path] .vtt
  - `download_audio(url, tmp_dir)` → Path
  - `download_video_h264(url, out_dir)` (phase 3)
- Shared YDL opts: `quiet`, `no_warnings`, `noplaylist`, `socket_timeout=30`, `retries=3`, `js_runtimes` enabling deno/node if present (omni-transcriber `_enabled_js_runtimes` — needed for YouTube, harmless for TikTok).
- Cookies: `cookiesfrombrowser`/`cookiefile` opts only when the flag is passed.

### `core/captions.py`
- `parse_vtt(path) -> list[Cue{start,end,start_time,end_time,text}]` — port `parse_vtt` + `strip_vtt_markup` from dedene/skills (handles `<c>`, `<00:00:00.000>`, `\h`, HTML entities).
- `pick_caption(candidates, preference=["vie","vi","en","en-US"])` — manual subs > auto subs; vie > en > first.
- `dedupe_cues(cues)` — drop consecutive duplicate text (auto-caption repeats).
- `cues_to_paragraphs(cues, gap_threshold=2.0)` — merge cues → paragraphs for txt/md.

### `core/stt.py`
- Protocol `TranscribeEngine`: `transcribe(audio_path, language) -> list[Cue]`.
- `FasterWhisperEngine`: `WhisperModel(model, device="auto", compute_type="auto")`, cache by (model,device). Settings: `vad_filter=True`, `condition_on_previous_text=False`, `beam_size=1`, `temperature=0`.
- `MlxEngine` (darwin/arm64 only): `mlx_whisper.transcribe(path_or_hf_repo=..., language=...)`.
- `resolve_engine(auto)` → mlx if `platform.machine()=="arm64"` and importable, else faster.
- Model table: `small` → faster `small`; mlx `small` → `mlx-community/whisper-small-mlx` (from douyin-teardown's `_MLX_MODEL_MAP`).

### `core/artifacts.py`
- `VideoDir(video_id)` path builder, `is_processed()`, `write_outputs(cues, meta, source)`, `append_index(record)`.
- Sanitize filenames: `[^\nA-Za-z0-9_-]` → strip; still validate `^[\w-]{6,}$`.

### `core/errors.py`
- `UserError(msg, hint, exit_code)` → print `error: msg\nhint: ...` to stderr, exit code.
- `_translate_yt_dlp_error(exc)` — port `_ERROR_RULES` from omni-transcriber downloader.py: map "private video", "members-only", "sign in", "rate-limit", "geo-blocked", "unsupported url" → message + hint (English per tooling convention), hint suggests `--cookies-from-browser`.

### `commands/`
- `transcript.py`: per-URL loop, rich `Progress` bar per video (download / transcribe %), summary table at the end.
- `batch.py`: read file, filter comments/blank lines, reuse the transcript pipeline.
- `info.py`, `doctor.py` in phase 2+.

---

## 7. Repo layout

```
tiktok_cli/
├── PLAN.md                  # this file
├── README.md
├── pyproject.toml           # uv/pip, `tiktok` entry point
├── src/tiktok_cli/
│   ├── __init__.py          # __version__
│   ├── cli.py               # Typer app root, subcommand registration
│   ├── core/
│   │   ├── url.py
│   │   ├── downloader.py
│   │   ├── captions.py
│   │   ├── stt.py
│   │   ├── artifacts.py
│   │   ├── errors.py
│   │   └── discovery.py     # phase 2
│   └── commands/
│       ├── transcript.py
│       ├── batch.py
│       ├── info.py          # phase 2
│       ├── search.py        # phase 2
│       └── doctor.py
├── tests/
│   ├── conftest.py          # fixtures: sample .vtt, fake yt-dlp info json
│   ├── test_captions.py     # parse_vtt, dedupe, pick_caption — pure, no network
│   ├── test_url.py          # classify_url
│   ├── test_artifacts.py    # layout, idempotency
│   ├── test_stt.py          # engine selection logic (mocked)
│   └── fixtures/
│       ├── sample.vtt
│       ├── tiktok_info.json
│       └── urls.txt
└── .github/workflows/ci.yml # lint (ruff) + pytest (network-free tests only)
```

Deps in `pyproject.toml`:
```toml
dependencies = [
  "typer>=0.12", "rich>=13.7",
  "yt-dlp>=2025.1",           # floor pin, no floating latest
  "faster-whisper>=1.1",      # ctranslate2>=4.6.3 floor for new GPUs (omni-transcriber lesson)
]
[project.optional-dependencies]
mlx = ["mlx-whisper>=0.4"]    # Apple Silicon only
```

No torch, no openai-whisper, no pydub — lean like omni-transcriber.

---

## 8. Implementation roadmap (phases)

### Phase 0 — scaffold (small)
- pyproject, cli.py with a `transcript` stub, `doctor` checking yt-dlp/ffmpeg.
- `uv sync` works, `tiktok --help` < 100ms.

### Phase 1 — caption path (no Whisper)
- downloader.list_subtitles + download_subs
- captions.parse_vtt/pick/dedupe/render
- artifacts layout + index.jsonl
- `tiktok transcript <url>` end-to-end on a captioned video → verify on 1 real Vietnamese + 1 English video.
- Tests: parse_vtt fixture, classify url, artifacts.

### Phase 2 — Whisper fallback
- stt.py faster + mlx engines
- audio download path
- `--whisper/--engine/--model` flags
- Test on a captionless video; benchmark `small` vs `turbo`.

### Phase 3 — batch + hardening
- `tiktok batch`, multi-URL, summary table
- full error translation, retry/WAF hints
- `--cookies-from-browser` path
- README: install (uv tool install), usage, limitations (private/WAF/no-caption coverage), model benchmark table.

### Phase 4 — discovery (optional, depends on `tt`)
- `tiktok info`, `list`, `search`, `tag`, `trending`, `discover`
- `core/discovery.py` wrapping `tt` subprocess → parse JSONL
- doctor checks `tt`
- **Gate**: only after MVP is stable; search depends on WAF — mark "best effort".

### Phase 5 — nice-to-have (consider, not committed)
- Keyframe OCR `--screen` (tiktok-extractor direction: ffmpeg scene detect + tesseract).
- `--llm` markdown output (omni-transcriber `_llm_body`: ~150-word timestamped paragraphs).
- Parallel `--jobs N` (omni-transcriber pipeline: fetch queue + transcribe queue, memory-aware).
- `tiktok digest` — read index.jsonl → summarize processed videos.

---

## 9. Test plan

**Unit (no network, CI-safe):**
- `parse_vtt`: cue parsing, `<c>` tags, dedupe, timestamp format.
- `classify_url`: every TikTok URL kind.
- `pick_caption`: preference order vie > en > auto.
- `render_*`: golden txt/srt/vtt/json/md files.
- `is_processed` / append index.
- `_translate_yt_dlp_error`: mock exception → message.

**Integration (manual, needs network + TikTok):**
- 1 Vietnamese video with captions → caption path.
- 1 English video with captions.
- 1 captionless video → whisper path, compare `small` vs `turbo` quality.
- 1 vm.tiktok.com shortlink.
- 1 private video → graceful failure.
- Batch of 10 URLs → correct summary.

**MVP acceptance criteria:** `tiktok transcript <any public TikTok URL>` → artifact dir with all 5 formats + metadata.json + index.jsonl entry, ≤2 minutes for a <3-minute video on Apple Silicon.

---

## 10. Risks & mitigations

| Risk | Mitigation |
|------|-----------|
| yt-dlp's TikTok extractor breaks (TikTok changes APIs often) | Floor-pin `yt-dlp`, `tiktok doctor` reports version, docs `uv tool install --force`; caption path dies with it — accepted, that's scraping reality |
| Whisper hallucination on music/noise | `condition_on_previous_text=False` + VAD + no_speech_prob filtering (douyin-teardown recipe); document `--whisper never` for caption-only users |
| Vietnamese quality of `small` insufficient | Benchmark on real videos; default may switch to `turbo` (1.6GB, ~large-v3 quality, fast) — decide after testing |
| faster-whisper vs mlx-whisper picks wrong | `--engine` override flag; auto is only the default |
| `tt` binary WAF-blocked during search | Phase-4 gate; mark "best effort"; SSR plane is sturdier than API — `tt video` is less risky than `tt search` |
| User machine lacks ffmpeg | faster-whisper/PyAV decode directly → ffmpeg **not required**; doctor warns only |

---

## 11. Locked decisions

1. **Default model**: `small` (~466MB) for faster-whisper; mlx → `mlx-community/whisper-small-mlx`. README documents upgrading to `turbo`/`large-v3-turbo`.
2. **Audio**: deleted after transcribe; `--keep-audio` opt-in.
3. **Output dir**: `./tiktok-transcripts` relative to cwd; override with `-o`.
4. **Discovery**: build **everything** — `info`, `list`, `search`, `tag`, `trending`, `discover` via the `tt` binary in v1 (still an optional dep, degrades gracefully when `tt` is missing).

---

## 12. No-login research update (2026-11-25, verified live)

Real probe results on the dev machine — the TikTok **no-login** feature matrix:

| Feature | Path | Status |
|---------|------|--------|
| transcript / batch / doctor | yt-dlp + captions/Whisper | ✅ works |
| `info <url>` | SSR `itemStruct` (statsV2, music, challenges) → yt-dlp fallback | ✅ PR #14 |
| `list @user` | yt-dlp `TikTokUserIE` flat-playlist | ✅ PR #14 |
| `user @handle` | SSR `webapp.user-detail.userInfo` (follower/following/heart/video) | ✅ PR #13 |
| `download <url>` | yt-dlp mp4; photo post → `imagePost.images` via SSR | ✅ PR #15 |
| oEmbed `tiktok.com/oembed` | public, no login | available (not needed yet) |
| `tt video <id>` | tt's SSR plane | ⚠️ flaky WAF |
| `tt search/user/posts/hashtag/sound/trending/comments` | signed API plane | ❌ WAF challenge |
| `/api/challenge/detail` (hashtag meta) | unsigned, WAF cookies only | ✅ `tag_info` |
| other `/api/*` (item/user/comment/search) | empty body without `X-Gnarly` | ❌ needs JS signature |
| yt-dlp `TikTokTagIE`/`TikTokSoundIE` | needs app-info | ❌ "No working app info" |
| tag page SSR (`/tag/x`) | `__DEFAULT_SCOPE__` empty | ❌ no data |
| profile `itemList` SSR | empty (client-side fetch) | ❌ |

**Conclusion:** every remaining public read surface goes through 2 planes —
(1) the SSR hydration blob on post/profile pages (JS challenge already solved
with curl_cffi in `post_page.py`), (2) yt-dlp extractors. `/api/challenge/detail`
answers unsigned once the session has WAF cookies → `tiktok tag` gets hashtag
metadata (can't list videos). Graph discovery (search/trending/discover/comments,
listing videos by tag) needs the signed API (`X-Gnarly` computed by web JS) →
requires login/residential cookies or a headless browser → out of no-login
scope, kept suspended.

**Addendum (2026-11-29):** re-probed live — the post-page SSR blob contains
**no comments** (only `commentCount` in stats), and unsigned
`/api/comment/list/` still returns an empty body (200, 0 bytes) even after
the session has WAF cookies. `tt comments`/`tt replies` sign X-Bogus +
msToken but are still WAF-blocked on this IP (exit 4). Implemented
`tiktok comments <url> [-n] [--replies] [--tree] [--json]` and
`tiktok replies <url> <comment-id>` as thin `tt` wrappers — they work on
residential sessions where `tt` isn't gated; records carry `parent_id` so
the tree can be rebuilt (the API exposes only one reply level).
