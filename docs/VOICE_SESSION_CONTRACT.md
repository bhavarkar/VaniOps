# VaniOps Voice Session & Cost-Protection Contract (Milestone M1)

## 1. Enforced Session & Protocol Limits

| Parameter | Default Value | Config Env Var | Status in M1 |
| --- | --- | --- | --- |
| Max session duration | `180` seconds | `VANIOPS_MAX_SESSION_DURATION_SECONDS` | **Implemented & Tested** |
| Max concurrent sessions (per instance) | `2` | `VANIOPS_MAX_CONCURRENT_SESSIONS` | **Implemented & Tested** |
| Max concurrent sessions per operator | `1` | `VANIOPS_MAX_SESSIONS_PER_OPERATOR` | **Implemented & Tested** |
| Max incoming WebSocket frame size | `65536` bytes (64 KiB) | `VANIOPS_MAX_WS_MESSAGE_BYTES` | **Implemented & Tested** |
| Max decoded PCM audio chunk size | `16384` bytes (16 KiB) | `VANIOPS_MAX_AUDIO_CHUNK_BYTES` | **Implemented & Tested** |
| Max automatic provider retries | `1` | `VANIOPS_MAX_PROVIDER_RETRIES` | **Configured (M2+ live)** |

## 2. Audio Protocol Compatibility Analysis

- **Audio Format:** 16 kHz, 16-bit signed little-endian mono PCM (`audio/pcm;rate=16000`), which equals `32,000` bytes/second.
- **16 KiB Decoded Chunk Limit:** Holds up to `512 ms` of 16 kHz mono PCM audio, which is compatible with standard 100–250 ms real-time voice streaming chunks.
- **64 KiB Message Frame Limit:** A 16 KiB binary chunk base64-encodes to `~21.85 KiB`, leaving `>42 KiB` of headroom for JSON framing. All defaults are technically compatible with the existing audio protocol.

## 3. Cost-Protection Disclaimer

> **Important:** Per-instance session, concurrency, and payload limits are **application-level abuse and runaway-cost guards** only. They do **not** constitute a global Google Cloud billing cap across multiple Cloud Run instances. Global budget protection must be configured via Google Cloud Billing Budgets & Alerts on project `vaniops-hackathon`.

## 4. Client-to-Server WebSocket Schema

- `{"type": "pcm_audio", "data": "<base64>"}` — Base64-encoded PCM audio (decoded size `1..16384` bytes).
- `{"type": "text_prompt", "text": "<string>"}` — Text prompt (`1..1000` characters).
- `{"type": "user_turn_end"}` — Signals end of user turn.
- `{"type": "cancel"}` — Requests interruption/cancellation of the current response.
