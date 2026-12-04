# VaniOps — M2 Audio Protocol & Backpressure

## 1. Audio Format Specification

- **Input (Microphone -> Backend -> Gemini Live):**
  - Format: Mono PCM16, little-endian, `16,000 Hz` (`audio/pcm;rate=16000`).
  - Browser `AudioWorklet` (`backend/static/pcm-processor.js`) resamples to `16,000 Hz` and emits `40 ms` chunks (`640` samples = `1,280` bytes).
  - Server enforces `VANIOPS_MAX_AUDIO_CHUNK_BYTES=16384` (16 KiB decoded) and `VANIOPS_MAX_WS_MESSAGE_BYTES=65536` (64 KiB frame).
- **Output (Gemini Live -> Backend -> Browser):**
  - Format: Mono PCM16, little-endian, `24,000 Hz`.
  - Browser playback (`backend/static/app.js`) schedules buffers on a `24,000 Hz` `AudioContext`.

## 2. Bounded Queues, Backpressure & Interruption

- `VertexGeminiLiveSession` and `OfflineMockVoiceSession` use a bounded `asyncio.Queue(maxsize=32)` (`max_outbound_audio_queue`).
- When full, `_enqueue_bounded()` drops the oldest non-sentinel event to prevent unbounded memory growth.
- On `server_content.interrupted` or client `cancel`, `_clear_queue()` immediately drains queued outbound audio on the server, and `flushPlaybackQueue()` stops active `AudioBufferSourceNode`s in the browser to prevent stale audio playback.

## 3. Audio Mode Distinction & Diagnostics

- **Local Speaker Test (`Test Speaker (Local Tone)`):** Plays a local `440 Hz` sine wave via Web Audio (`0.35s`, `0.12` peak gain) to verify browser audio output without any Gemini, TTS, or external API calls.
- **Offline Mock Audio (`OfflineMockVoiceSession`):** Emits `64` bytes of zeroed silent PCM16 (`b"\x00" * 64`) at `24,000 Hz` labeled `simulated=True` and `synthetic=True`. Silence is expected in offline mock mode and verifies protocol framing rather than audible speech.
- **Future Live Gemini Audio (`VertexGeminiLiveSession`):** Streams `24,000 Hz` spoken PCM16 audio labeled `simulated=False`.
- **Diagnostics Panel:** Tracks live WebSocket state, connection count, provider mode, mic permission/active state, input RMS level, input & resampled rates, transmitted PCM frames/bytes, received audio frames/bytes, playback `AudioContext` state/queue depth, and sanitized errors.
