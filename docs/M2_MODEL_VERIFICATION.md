# VaniOps — M2 Model & SDK Verification

## 1. Selected Model & SDK

- **Primary Model:** `gemini-3.8-live`
- **Supported Fallback:** `gemini-live-2.5-flash-native-audio` (retained as an explicit config choice; **no** automatic model fallback after a billable session starts)
- **Selected Python SDK:** `google-genai==1.75.0` (`google-genai>=1.75.0,<2.0.0`)
- **Target API Surface:** Vertex AI (`vertexai=True`, `project="vaniops-hackathon"`, `location="us-central1"`, `http_options=types.HttpOptions(api_version="v1beta1")`)

> **Important:** Public documentation availability of `gemini-3.8-live` does **not** guarantee project-level entitlement or quota in `vaniops-hackathon`. Project access must be verified during the first owner-authorized live smoke test.

## 2. Official Documentation References

- Gemini 3.8 Live Model Overview: https://docs.cloud.google.com/gemini-enterprise-agent-platform/models/gemini/3-8-live
- Gemini 3.8 Live Guide: https://docs.cloud.google.com/gemini-enterprise-agent-platform/models/guides/gemini-3-8-live
- Live API SDK Quickstart: https://docs.cloud.google.com/gemini-enterprise-agent-platform/models/live-api/get-started-sdk
- Migrate from Gemini 2.5 to Gemini 3.8 Live: https://docs.cloud.google.com/gemini-enterprise-agent-platform/models/live-api/migrate-from-gemini-2-5-to-gemini-3-8-live
- Send Audio & Video Streams: https://docs.cloud.google.com/gemini-enterprise-agent-platform/models/live-api/send-audio-video-streams

## 3. SDK Compatibility Evidence (Verified Locally)

- `client.aio.live.connect(model=..., config=LiveConnectConfig(...))` returns an async context manager yielding `google.genai.live.AsyncSession`.
- `AsyncSession` exposes `send_realtime_input`, `send_tool_response`, `receive`, and `close`.
- `VertexGeminiLiveSession` uses `send_realtime_input(audio=types.Blob(...))` and `send_realtime_input(text=...)` rather than `send_client_content`.
- `LiveConnectConfig` configures `response_modalities=["AUDIO"]`, `speech_config`, `system_instruction`, `tools`, `input_audio_transcription`, and `output_audio_transcription`.
