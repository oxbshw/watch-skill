# Configuration

Every knob in Watch Skill, in one place. There are three layers:

1. **Environment variables / `.env`** — every field of the typed settings
   object (`src/watch_skill/config.py`) is settable as an environment
   variable with the `WATCHSKILL_` prefix, or as a line in a `.env` file in
   the directory the process starts from.
2. **CLI flags** — per-invocation overrides on `watch-skill` subcommands.
3. **Defaults** — sensible for an 8 GB-RAM machine with no GPU and no API
   keys.

**Precedence (highest wins):** CLI flag > process environment > `.env` in
the current working directory > default.

Example — three ways to set the extracted frame width to 1024 px:

```bash
watch-skill watch video.mp4 --resolution 1024        # this run only
WATCHSKILL_FRAME_WIDTH=1024 watch-skill watch video.mp4
echo "WATCHSKILL_FRAME_WIDTH=1024" >> .env           # every run from this directory
```

Secrets (`SecretStr` fields) are never logged and never appear in error
payloads.

## Environment variables

### Storage

| Variable | Type | Default | Effect |
|---|---|---|---|
| `WATCHSKILL_DATA_DIR` | path | `~/.watch-skill` | Root for the cache, index, frames, loops, lessons, health log, and managed binaries. A pre-rename `~/.agentvision/` dir is migrated here automatically once (only when this is left at its default). |
| `WATCHSKILL_BIN_DIR` | path | `<data_dir>/bin` | Where managed portable binaries (ffmpeg, yt-dlp, deno) are bootstrapped. Binaries here are preferred over PATH so a self-healing update controls what actually runs. |
| `WATCHSKILL_CACHE_MAX_BYTES` | int | `21474836480` (20 GiB) | Download-cache size cap; least-recently-used entries are evicted beyond it. |

Derived paths (not directly settable — they follow `data_dir`):
`<data_dir>/cache` (downloads), `<data_dir>/index.db` (SQLite index),
`<data_dir>/frames` (kept frames), `<data_dir>/loops` (loop iterations),
`<data_dir>/lessons.db` (lessons store), `<data_dir>/evals` (exported eval
cases), `<data_dir>/health.jsonl` (incident log),
`<data_dir>/models/ocr` (per-script OCR models).

### Perception

| Variable | Type | Default | Effect |
|---|---|---|---|
| `WATCHSKILL_MAX_VIDEO_HEIGHT` | int | `720` | Ceiling for downloaded video height, 144–1080. 720p answers almost every question a video can answer; 4K costs minutes of transfer and gigabytes of disk to answer it no better. Every rung of the format selector carries this cap **and** an audio stream — a video-only fallback surfaces later as a mysteriously empty transcript. A source that yt-dlp confirms has *no* audio stream is downloaded video-only and reports `audio_status: audio_unavailable`; an unanswerable probe reports `audio_unknown` and does not authorise that path. |
| `WATCHSKILL_FRAME_WIDTH` | int | `512` | Extracted frame width in pixels. Higher = sharper OCR, more tokens per frame if sent to a vision model. |
| `WATCHSKILL_FRAME_CAP` | int | `100` | Hard cap on frames per analysis, regardless of duration. |
| `WATCHSKILL_MAX_FPS` | float | `2.0` | Universal sampling-rate ceiling; even focused mode never samples denser than this. |
| `WATCHSKILL_COVERAGE_MAX_GAP_SECONDS` | float | `20.0` | Longest stretch a scan may leave without a sampled frame. The window is cut into slices half this wide and each gets a frame, so fast-cut sections cannot spend the whole budget. Stretches the frame budget still cannot reach are listed in the report as coverage gaps, with the scene cuts inside them. `0` turns the guarantee off. |
| `WATCHSKILL_PHASH_DISTANCE` | int | `6` | Max Hamming distance between perceptual hashes for two frames to count as near-duplicates (and be deduplicated). Lower = keep more similar frames. |
| `WATCHSKILL_OCR_ENABLED` | bool | `true` | Run OCR on kept frames. Per-script recognition models (Arabic, Cyrillic, Korean, …) auto-download on first use. |

### Transcription

| Variable | Type | Default | Effect |
|---|---|---|---|
| `WATCHSKILL_SUBTITLE_LANGS` | str | `en.*` | yt-dlp `--sub-langs` pattern for platform captions. The video's original-language track is fetched and preferred over auto-translations regardless of this pattern. |
| `WATCHSKILL_LOCAL_WHISPER_ENABLED` | bool | `true` | Use local faster-whisper as the fallback when a video has no captions. |
| `WATCHSKILL_WHISPER_MODEL` | str | `auto` | faster-whisper model size (`tiny` … `large-v3`). `auto` picks by available RAM/VRAM. |
| `WATCHSKILL_CLOUD_STT_ENABLED` | bool | `false` | **Opt-in** cloud speech-to-text. Only extracted mono-16kHz audio may be sent, never the video file (enforced by tests). |
| `WATCHSKILL_DIARIZATION_ENABLED` | bool | `false` | Label transcript segments by speaker. Needs the `diarize` extra (pyannote, torch) plus a Hugging Face token. |
| `WATCHSKILL_HUGGINGFACE_TOKEN` | secret | unset | Hugging Face token for the gated pyannote diarization models. Accept the model terms on hf.co first. |

### API keys and vision providers

All keys are optional. With none set, Watch Skill runs local-only: captions,
local Whisper, local OCR, local embeddings. Vision-dependent features (scene
descriptions, the answer verify pass, THE LOOP's critic) need at least one
provider — cloud or a local Ollama.

When the configured provider has no key, answers and critiques use a vision
model already pulled into a local Ollama, if one is there, without any setup.
Index-time scene descriptions do not: they stay on the configured provider,
so a watch never slows down onto a CPU model unasked.

| Variable | Type | Default | Effect |
|---|---|---|---|
| `WATCHSKILL_VISION_LOCAL_FALLBACK` | bool | `true` | Use a local Ollama vision model when the configured provider has no key. Nothing is downloaded, installed or started: the server must already be answering and the model already pulled. A model must report the `vision` capability (or, on an Ollama too old to report capabilities, belong to a known vision family) — text-only models are never picked. Asks the policy first, so `allow_local_models=false` turns it off too. `execution_plan` and `doctor` name the model that will answer. |

The agent client and model provider are independent. Configure the provider
whose key you already use; all skills, MCP clients, framework adapters, and
REST callers share the same engine settings:

```bash
watch-skill setup-vision --provider anthropic --api-key <KEY>
watch-skill setup-vision --provider openai --api-key <KEY>
watch-skill setup-vision --provider gemini --api-key <KEY>
watch-skill setup-vision --provider openrouter --api-key <KEY>
watch-skill setup-vision --provider ollama
```

### Every supported provider

Anthropic, Gemini, and Ollama each have their own wire format. The rest speak
OpenAI's `/chat/completions`, so they are registry entries rather than code and
all accept `--base-url` to reach a regional endpoint or a proxy.

| Provider | `--provider` | Key variable | Default host |
|---|---|---|---|
| Anthropic | `anthropic` | `WATCHSKILL_ANTHROPIC_API_KEY` | api.anthropic.com |
| OpenAI | `openai` | `WATCHSKILL_OPENAI_API_KEY` | api.openai.com |
| Google Gemini | `gemini` | `WATCHSKILL_GEMINI_API_KEY` | generativelanguage.googleapis.com |
| OpenRouter | `openrouter` | `WATCHSKILL_OPENROUTER_API_KEY` | openrouter.ai |
| Groq | `groq` | `WATCHSKILL_GROQ_API_KEY` | api.groq.com |
| Together AI | `together` | `WATCHSKILL_TOGETHER_API_KEY` | api.together.xyz |
| Fireworks | `fireworks` | `WATCHSKILL_FIREWORKS_API_KEY` | api.fireworks.ai |
| DeepSeek | `deepseek` | `WATCHSKILL_DEEPSEEK_API_KEY` | api.deepseek.com |
| xAI | `xai` | `WATCHSKILL_XAI_API_KEY` | api.x.ai |
| Mistral | `mistral` | `WATCHSKILL_MISTRAL_API_KEY` | api.mistral.ai |
| MiniMax | `minimax` | `WATCHSKILL_MINIMAX_API_KEY` | api.minimax.io |
| Moonshot | `moonshot` | `WATCHSKILL_MOONSHOT_API_KEY` | api.moonshot.ai |
| Z.ai | `zai` | `WATCHSKILL_ZAI_API_KEY` | api.z.ai |
| Qwen (DashScope) | `qwen` | `WATCHSKILL_QWEN_API_KEY` | dashscope-intl.aliyuncs.com |
| Ollama (local) | `ollama` | none | 127.0.0.1:11434 |
| Anything else | `custom` | `WATCHSKILL_CUSTOM_API_KEY` | set `--base-url` |

`custom` covers any server speaking the OpenAI format — vLLM, LM Studio,
llama.cpp, LiteLLM, Azure OpenAI, or a company gateway:

```bash
watch-skill setup-vision --provider custom \
  --base-url http://127.0.0.1:8000/v1 \
  --api-key none --model my-vision-model
```

Every OpenAI-compatible entry also has a `WATCHSKILL_<PROVIDER>_BASE_URL`
variable. Leave it empty to use the default host above.

Use `--model` for one model at both tiers, or `--cheap-model` and
`--strong-model` for separate routing. Add `--verify` to run a live probe.
Keys are written to the local `.env`, whose previous version is backed up.

Model names in the table's defaults move fast. If a vendor renames a model,
pass `--cheap-model` / `--strong-model` rather than waiting for a release.

| Variable | Type | Default | Effect |
|---|---|---|---|
| `WATCHSKILL_ANTHROPIC_API_KEY` | secret | unset | Anthropic API key (vision tiers). |
| `WATCHSKILL_OPENAI_API_KEY` | secret | unset | OpenAI API key (vision tiers; also a cloud-STT backend). |
| `WATCHSKILL_GEMINI_API_KEY` | secret | unset | Google Gemini API key (vision tiers). |
| `WATCHSKILL_GROQ_API_KEY` | secret | unset | Groq API key (preferred cloud-STT backend when cloud STT is opted in). |
| `WATCHSKILL_OPENROUTER_API_KEY` | secret | unset | OpenRouter API key — one key routes to many vision models, including `:free` variants. |
| `WATCHSKILL_OLLAMA_BASE_URL` | str | `http://127.0.0.1:11434` | Base URL of a local (or remote) Ollama server. Keyless. |
| `WATCHSKILL_VISION_CHEAP_PROVIDER` | str | `anthropic` | Provider for bulk work: scene descriptions, first verify pass. Any name from the provider table above. |
| `WATCHSKILL_VISION_CHEAP_MODEL` | str | `claude-haiku-4-5-20251001` | Model for the cheap tier. |
| `WATCHSKILL_VISION_STRONG_PROVIDER` | str | `anthropic` | Provider for final answers, low-confidence verification, and the loop critic. |
| `WATCHSKILL_VISION_STRONG_MODEL` | str | `claude-sonnet-5` | Model for the strong tier. |
| `WATCHSKILL_COST_CEILING_USD` | float | `1.0` | Pre-call cost guard: a single cloud vision call whose estimated cost exceeds this raises `vision.cost_ceiling` instead of running. |
| `WATCHSKILL_COST_POLICY` | str | `cheapest` | Which model tiers may be used: `cheapest` (cheapest path that clears confidence), `quality_first` (straight to the strong tier), `offline_only` (local providers only). `offline_only` is now enforced **everywhere**, not just in the answer ladder: no frame, audio payload, or transcript reaches a cloud provider, including at indexing time. See [cost.md](cost.md). |
| `WATCHSKILL_OFFLINE` | bool | `false` | Hard offline mode: **zero** outbound network calls, source acquisition included. A remote URL returns `acquire.offline_denied` unless it is already cached locally. Separate from `COST_POLICY`, which governs money rather than data leaving the machine. |
| `WATCHSKILL_SCENE_DESCRIPTIONS` | str | `auto` | Where indexing-time scene descriptions run: `off`, `local`, `cloud`, `auto`. `auto` picks local and **never upgrades itself to cloud** — a configured API key is not consent to upload every frame of every video. |
| `WATCHSKILL_PROVIDER_ALLOWLIST` | str | unset | Comma-separated providers that may be called at all. Empty means any configured provider. A provider off the list is refused with `policy.*_denied` before its key is read. |
| `WATCHSKILL_COST_CEILING_RUN_USD` | float | `5.0` | Ceiling for everything **one run** spends together — indexing descriptions, answers, loop critics, library synthesis, extraction, verification — not just follow-up questions. Passing it raises `policy.run_cost_ceiling`. |
| `WATCHSKILL_OCR_BACKEND` | str | `auto` | `auto` = RapidOCR, with tesseract auto-routed ONLY for scripts RapidOCR cannot read (Lao/Khmer/Myanmar/Tibetan). Force `rapidocr`/`tesseract`/`surya` to override; surya is opt-in only — its models want more RAM than an 8 GB box has. |
| `WATCHSKILL_EMBEDDING_MODEL` | str | unset | Opt-in retrieval upgrade for NEW indexes: any fastembed model, e.g. `BAAI/bge-m3` or `intfloat/multilingual-e5-large`. Existing indexes keep the model pinned in their meta (vectors from two models never mix). The big models cost ~2 GB+ RAM at query time — skip this on 8 GB machines. |
| `WATCHSKILL_WEBHOOK_URL` | str | unset | POST every monitor event here as JSON (n8n/Zapier/your endpoint). At-least-once, 3 attempts with backoff; `events.jsonl` is written regardless. Schema in [docs/packs/monitoring-ops.md](packs/monitoring-ops.md). |
| `WATCHSKILL_WEBHOOK_SECRET` | secret | unset | When set, events carry `X-WatchSkill-Signature: sha256=<HMAC-SHA256 of the body>` for receiver-side verification. |
| `WATCHSKILL_VISION_BATCH_SIZE` | int | `8` | Frames per `describe_frames` call. Use 2–4 for small local models — large image batches overflow their context. |
| `WATCHSKILL_VISION_TIMEOUT_SECONDS` | float | `180.0` | HTTP timeout for cloud vision calls. |
| `WATCHSKILL_VISION_LOCAL_TIMEOUT_SECONDS` | float | `900.0` | Timeout for local (Ollama) vision calls — CPU model loads can take minutes. |
| `WATCHSKILL_CRITIC_FRAME_CAP` | int | `10` | Max frames sent to the loop critic in one call. Use 4 for local models. |

### Self-healing answers

| Variable | Type | Default | Effect |
|---|---|---|---|
| `WATCHSKILL_RETRIEVAL_OCR_DEDUP_ENABLED` | bool | `true` | Collapse runs of near-identical OCR from one persistent on-screen text into a single representative before evidence is selected. Off, a static caption read on a dozen adjacent frames competes for a dozen top-K slots and crowds out transcript. |
| `WATCHSKILL_RETRIEVAL_OCR_DEDUP_WINDOW_SECONDS` | float | `10.0` | Gap tolerance when chaining OCR readings into one occurrence. Consecutive readings closer than this continue the same run, so a caption held for a minute is one cluster while the same text recurring later stays separate. |
| `WATCHSKILL_RETRIEVAL_OCR_DEDUP_SIMILARITY` | float | `0.88` | How alike two normalized OCR reads must be to count as the same text. Below 1.0 so recognition noise (`decislon` for `decision`) clusters; high enough that different nearby captions stay distinct. |
| `WATCHSKILL_ANSWER_CONFIDENCE_FLOOR` | float | `0.35` | Below this after the full escalation ladder, the answer states plainly that the video does not clearly show it (the honest floor). |
| `WATCHSKILL_ANSWER_CONFIDENCE_TARGET` | float | `0.6` | Escalation stops as soon as confidence clears this bar. |
| `WATCHSKILL_ANSWER_VERIFY_ENABLED` | bool | `true` | When a vision provider is configured, show the model the exact frames it is about to cite and require confirmation before answering. Degrades gracefully (model-free answers) when no provider is reachable. |
| `WATCHSKILL_ANSWER_TOKEN_BUDGET` | int | `8000` | Per-question token ceiling; the escalation ladder stops (and the answer says `budget_stopped`) rather than exceed it. |
| `WATCHSKILL_ANSWER_DEADLINE_SECONDS` | float | `25.0` | Per-question wall-clock ceiling. The model-free escalation rungs cost 0 tokens, so the token budget cannot bound them — this does. A rung is skipped or shortened (and the answer says `deadline_stopped`) rather than overrun an interactive MCP client's timeout. Set `0` to opt out for batch/offline runs where latency does not matter. |
| `WATCHSKILL_ANSWER_STEP_RESERVE_SECONDS` | float | `6.0` | Headroom one escalation rung must have left before it may start, so a rung cannot begin a unit of work it has no time to finish. |
| `WATCHSKILL_ANSWER_RESAMPLE_SECONDS_PER_FRAME` | float | `2.5` | Starting estimate for one dense-resample frame (ffmpeg extract + OCR + indexing); refined per process from what windows actually cost on this machine. |
| `WATCHSKILL_ANSWER_ESCALATION_WARMUP_SECONDS` | float | `40.0` | One-off cost of the first escalation in a process — the OCR engine is a per-process singleton, so window one pays a model load later windows do not. Counted against the deadline, which is why a fresh server's first ask answers from the index alone. |
| `WATCHSKILL_ANSWER_RESAMPLE_WIDTH` | float | `8.0` | Window in seconds around a candidate timestamp for the dense re-sampling escalation step. |
| `WATCHSKILL_ANSWER_RESAMPLE_RESOLUTION` | int | `1024` | Frame width in px for escalation re-sampling — higher than the indexing default so zoom crops have pixels to work with. |
| `WATCHSKILL_ANSWER_CACHE_ENABLED` | bool | `true` | Semantic answer cache, per video. Repeat questions return the cached answer at zero model cost. |
| `WATCHSKILL_ANSWER_CACHE_SIMILARITY` | float | `0.92` | Cosine similarity above which a cached question counts as a repeat. |
| `WATCHSKILL_LESSONS_ENABLED` | bool | `true` | Local lessons store: learn from reported mistakes and inject relevant guidance into future asks. Never uploaded anywhere. |
| `WATCHSKILL_LESSONS_INJECTION_TOKEN_CAP` | int | `300` | Max prompt tokens the injected "learned corrections" section may consume. |
| `WATCHSKILL_LESSONS_MAX_COUNT` | int | `500` | Global cap on stored lessons; least-recently-used are pruned. |

### Surfaces

| Variable | Type | Default | Effect |
|---|---|---|---|
| `WATCHSKILL_RESPONSE_FRAME_CAP` | int | `12` | Max image blocks per MCP or REST response (frames beyond the cap are evenly sampled, first and last kept). |
| `WATCHSKILL_MCP_INLINE_UI` | bool | `false` | Attach the viewer page to MCP results as a `ui://` resource. Clients that render it (Goose, LibreChat, mcp-ui inspectors) show a scrubbable timeline inline; the rest ignore the block. Off by default — it is a large payload most clients cannot use yet. Text stays the first block, so turning it on never changes what a non-rendering client sees. |
| `WATCHSKILL_API_BEARER_TOKEN` | secret | unset | Bearer token for the REST API. Unset = local only: the API refuses to bind to a non-loopback host without it (`config.public_bind_no_token`). |
| `WATCHSKILL_SELF_REPAIR` | bool | `true` | Let `doctor` install or update ffmpeg, yt-dlp, and deno, and let a download that hits yt-dlp extractor breakage update yt-dlp and retry. Off, every surface only checks and reports, and breakage fails with `acquire.ytdlp_breakage` telling you to update by hand — for machines where nothing may install itself. An explicit `--fix`, `fix=true`, still wins. |
| `WATCHSKILL_MCP_FOREGROUND_WAIT_SECONDS` | float | `900.0` | How long a foreground `watch_video` call waits before handing back `{"status": "still_running", "job_id": ...}` for the agent to poll with `get_status`. A client's tool-call timeout otherwise killed long videos mid-run. `0` waits forever. |
| `WATCHSKILL_WARMUP_BUDGET_SECONDS` | float | `20.0` | Time the servers spend importing the native perception stack (OpenCV, RapidOCR, faster-whisper) on the main thread at start-up. On Windows, the first import of these on a worker thread could deadlock. `0` skips the warm-up. |
| `WATCHSKILL_EMBEDDING_IDLE_SECONDS` | float | `300.0` | Release the embedding model after this long without a search or index write and load it again on the next one; it is most of a server's memory (~100 MB idle instead of ~680 MB). `0` keeps it loaded. |

### Read outside the settings object

| Variable | Type | Default | Effect |
|---|---|---|---|
| `WATCHSKILL_COBALT_API_URL` | str | unset | URL of a **self-hosted** cobalt instance to use as an acquisition fallback between yt-dlp and direct ffmpeg. The public api.cobalt.tools requires auth and is never used; without this variable the cobalt step is skipped entirely. Read from the process environment only (not `.env`). |
| `WATCHSKILL_HOME` | path | `~/watch-skill` | **Installer-only** (`scripts/install.sh`): where the macOS/Linux one-liner clones the repo. Not read by the engine. |

Boolean variables accept the usual pydantic forms: `1/0`, `true/false`,
`yes/no` (case-insensitive).

## CLI flags

Global shape: `watch-skill [COMMAND] [ARGS] [OPTIONS]`. Progress goes to
stderr and results to stdout, so output pipes cleanly. Verified against
`uv run watch-skill <command> --help` for every command below.

### `watch-skill watch SOURCE [QUESTION]`

Watch a video: acquire → scenes → frames → OCR → transcript → report.
`SOURCE` is a URL (any of yt-dlp's 1800+ sites), a direct media URL, an
HLS/DASH manifest, or a local path. `QUESTION` is optional and echoed into
the output for the calling agent.

| Flag | Type | Default | Effect |
|---|---|---|---|
| `--start` | time (`SS`, `MM:SS`, `HH:MM:SS`) | none | Range start; with `--end`, switches to the denser focused-mode frame budget. |
| `--end` | time | none | Range end. |
| `--max-frames` | int | config `frame_cap` (100) | Override the frame cap for this run. |
| `--resolution` | int | config `frame_width` (512) | Frame width in px. |
| `--timestamps` | comma-separated times | none | Pin frames at exact absolute times, in addition to scene sampling. |
| `--transcript-only` | flag | off | Skip frame extraction entirely; captions-first fast path. |
| `--no-ocr` | flag | off | Skip the OCR pass. |
| `--no-whisper` | flag | off | Disable the local Whisper fallback (captions only). |
| `--cloud-stt` | flag | off | Opt in to cloud STT for extracted audio, this run only. |
| `--whisper-model` | str | config `whisper_model` (`auto`) | faster-whisper size (`tiny` … `large-v3`). |
| `--diarize` | flag | off | Label transcript by speaker (needs the `diarize` extra + HF token). |
| `--duration` | float | none | Bound live-stream capture to N seconds. |
| `--out-dir` | path | temp dir | Working directory for intermediate files. |
| `--no-cache` | flag | off | Bypass the download cache. |
| `--index/--no-index` | flag | `--index` | Persist the result to the searchable index (enables `ask`/`search` later). |
| `--quiet`, `-q` | flag | off | No progress lines. Progress goes to stderr, one line per phase, so stdout is the report alone either way. |

### `watch-skill ask VIDEO QUESTION`

Ask an already-indexed video a question (self-healing answer engine).
`VIDEO` is a video_id or the original source URL/path.

| Flag | Type | Default | Effect |
|---|---|---|---|
| `--max-frames` | int | `6` | Max evidence frame paths listed. |
| `--frames` | flag | off | Always list evidence frame paths (default: only when the engine is uncertain). |
| `--no-verify` | flag | off | Skip the model verify pass. |
| `--no-cache` | flag | off | Bypass the semantic answer cache. |

### `watch-skill serve`

Run the MCP server.

| Flag | Type | Default | Effect |
|---|---|---|---|
| `--http` | flag | off | Streamable HTTP transport instead of stdio (endpoint `/mcp`). |
| `--host` | str | `127.0.0.1` | Bind host (HTTP mode). |
| `--port` | int | `8747` | Bind port (HTTP mode). |

### `watch-skill api`

Run the REST API (FastAPI; OpenAPI spec at `/openapi.json`).

| Flag | Type | Default | Effect |
|---|---|---|---|
| `--host` | str | `127.0.0.1` | Bind host. Non-loopback binds require `WATCHSKILL_API_BEARER_TOKEN`. |
| `--port` | int | `8748` | Bind port. |

### `watch-skill contact-sheet VIDEO`

Time-labelled frame grids of an indexed video, one JPEG per sheet, written
under `<data_dir>/frames/<video_id>/sheets/`.

| Flag | Type | Default | Effect |
|---|---|---|---|
| `--start` | time | none | Range start. |
| `--end` | time | none | Range end. |
| `--columns` | int | `4` | Cells per row, 1–8. |
| `--rows` | int | `4` | Rows per sheet, 1–8. |
| `--json` | flag | off | Emit the sheet list (paths and timestamps) as JSON. |

### `watch-skill doctor`

Check (and self-heal) dependencies: ffmpeg, yt-dlp, deno, disk, GPU, API keys.

| Flag | Type | Default | Effect |
|---|---|---|---|
| `--fix/--no-fix` | flag | `WATCHSKILL_SELF_REPAIR` (on) | Auto-remediate fixable issues (install ffmpeg/yt-dlp/deno, self-update stale yt-dlp). |
| `--json` | flag | off | Emit machine-readable JSON to stdout. Exit code 1 when any check fails. |

### `watch-skill writeup VIDEO`

A how-to, SOP, PR description or notes document built from the index, every
line timestamped.

| Flag | Type | Default | Effect |
|---|---|---|---|
| `--kind` | str | `how-to` | `how-to`, `sop`, `pr-description` or `notes`. |
| `--write` | path | none | Write the Markdown to this file instead of printing it. |

### `watch-skill export-arec VIDEO`

Write an AREC 1.4 bundle (`recording.arec`, frames, `manifest.json`,
`transcript.json`) for an indexed video and print where it went.

| Flag | Type | Default | Effect |
|---|---|---|---|
| `--out` | path | `<data_dir>/arec/<video_id>` | Bundle directory. |

### `watch-skill import-arec PATH`

Index a local `.arec` file, or a bundle directory holding `recording.arec`,
so `ask`, `search` and the MCP tools work on it. Reads from disk only.

### `watch-skill forget VIDEO`

Remove one video from the index: its rows, cached answers, and frames
directory. `VIDEO` is a video_id or the original source. No flags.

### `watch-skill stats`

Print lifetime answer count and estimated tokens saved vs raw-frame
injection. No flags.

### `watch-skill list`

List indexed videos (`id  duration  title`). No flags.

### `watch-skill search QUERY`

Hybrid keyword + semantic search across every indexed video; prints
timestamped hits grouped by video. No flags.

### `watch-skill capture TARGET`

Record a URL session (headless browser), the screen (`screen:`), a window
(`window:<exact title>`), or adopt an existing video file.

| Flag | Type | Default | Effect |
|---|---|---|---|
| `--duration` | float | `10.0` | Recording length in seconds. |
| `--script` | JSON string | none | Interaction script: a JSON list of steps (`goto`/`click`/`fill`/`scroll`/`wait`) executed in the browser session. |
| `--out-dir` | path | temp dir | Where the recording lands. |

### `watch-skill loop start TARGET PASS_CRITERIA`

Capture + critique the first loop iteration; prints `loop_id` and
structured issues. Requires a vision provider (the critic is a model call).

| Flag | Type | Default | Effect |
|---|---|---|---|
| `--script` | JSON string | none | Same interaction-script format as `capture`. |
| `--max-iterations` | int | `5` | Stop condition. |
| `--duration` | float | `8.0` | Recording length per iteration in seconds. |

### `watch-skill loop iterate LOOP_ID`

Re-capture + re-critique after you applied fixes; diffs against the previous
iteration. No flags.

### `watch-skill loop status LOOP_ID`

Show a loop's persisted state and score history. No flags.

### `watch-skill setup`

Detect installed AI agents (Claude Code, Claude Desktop, Cursor, Codex CLI,
Windsurf, Gemini CLI, …) and write the MCP config into each one, backing up
any existing file first.

| Flag | Type | Default | Effect |
|---|---|---|---|
| `--yes`, `-y` | flag | off | Configure all detected agents without prompting. |
| `--only` | str | all detected | Comma list of agent keys to restrict to (e.g. `cursor,codex`). |

### `watch-skill clean`

Reclaim disk: bounded cache, bounded loop archives, orphaned frames.

| Flag | Type | Default | Effect |
|---|---|---|---|
| `--cache` | flag | off | Evict the download cache down to its size cap. |
| `--all-cache` | flag | off | Empty the download cache entirely. |
| `--loops` | flag | off | Keep only the most recent loops. |
| `--keep-loops` | int | `10` | How many recent loops `--loops` keeps. |
| `--orphans` | flag | off | Remove frame dirs for videos no longer in the index. |
| `--cache-answers` | flag | off | Clear the semantic answer cache. |
| `--all` | flag | off | Shorthand for `--cache --loops --orphans`. |
| `--dry-run` | flag | off | Report what would be freed; delete nothing. |

### `watch-skill lessons add VIDEO QUESTION WRONG CORRECTION`

Report a wrong answer + its correction; the system classifies it, stores a
lesson, and (for mechanical error classes) immediately re-asks the question
to validate that the lesson works.

| Flag | Type | Default | Effect |
|---|---|---|---|
| `--session` | str | none | Session id to group the lesson under (bulk-removable later). |
| `--no-reask` | flag | off | Skip the immediate re-ask validation. |

### `watch-skill lessons list`

List stored lessons, newest first (`[✓]` marks validated ones).

| Flag | Type | Default | Effect |
|---|---|---|---|
| `--session` | str | none | Filter to one session. |
| `--limit` | int | `20` | Max rows. |

### `watch-skill lessons rm [IDS]...`

Remove lessons by id, or a whole session.

| Flag | Type | Default | Effect |
|---|---|---|---|
| `--session` | str | none | Remove every lesson in this session. |

### `watch-skill lessons export-evals`

Convert every lesson into a replayable eval case under `<data_dir>/evals`.
No flags.

### `watch-skill evals run`

Replay the lesson-derived eval suite against the current system and print
the pass rate. No flags.

### `watch-skill profiles show`

Show the active adaptive per-content-type profiles (data aggregated from
lesson statistics, not code). No flags.

### `watch-skill profiles reset`

Drop all adaptive profiles (the lessons themselves stay). No flags.

### `watch-skill version`

Print the Watch Skill version. No flags.

## MCP tool parameters

The MCP tools accept per-call parameters (`budget`, `max_frames`,
`include_frames`, `verify`, `window`, …) that override the same settings for
one call. They are documented per tool in [tools/README.md](tools/README.md).

### Durable background jobs

Durable background work. A job id survives a restart, so an agent that
reconnects after a crash can still collect its result.

```bash
watch-skill jobs list [--state queued|running|succeeded|failed|cancelled]
watch-skill jobs status <job_id> [--events]   # --events prints the append-only log
watch-skill jobs cancel <job_id>
watch-skill jobs worker [--kind watch] [--max-jobs N] [--idle-exit]
watch-skill jobs recover                      # re-queue jobs whose worker died
```

`cancel` on a queued job stops it immediately; on a running job it is
acknowledged at the next stage checkpoint, and the partial work is discarded
rather than half-committed. Any number of workers may run at once — a job is
claimed under a lease, so exactly one gets each job.
