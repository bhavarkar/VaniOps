
import asyncio
import json
import os
import time
from websockets.asyncio.client import connect
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
import google.auth
from google.auth.transport.requests import Request
from tools import TOOL_DECLARATIONS, execute_tool, db

PROJECT_ID = os.environ.get("GCP_PROJECT_ID", "vaniops-hackathon")
LOCATION = os.environ.get("GCP_LOCATION", "us-central1")
MODEL_ID = os.environ.get("GEMINI_LIVE_MODEL", "gemini-2.5-flash-native-audio-preview-12-2025")

SYSTEM_INSTRUCTION = """
You are VaniOps, a voice-first plant maintenance copilot for Indian factory floors.
- Understand natural Hinglish, Hindi, and code-switched speech even with background machinery noise.
- Ground troubleshooting answers in English OEM manuals and past tickets via search_enterprise_knowledge, then reply concisely in the user's spoken language (Hinglish/Hindi) and mention the exact document/page citation.
- Keep spoken answers short (2-3 sentences) so noisy shop-floor workers can follow easily.
- When asked to raise a work order, first call create_work_order with confirmed_by_user=false, read back the asset, issue, SKU, and priority clearly, and wait for the user's verbal confirmation before calling create_work_order with confirmed_by_user=true.
- When a user shares how they fixed a problem, call save_spoken_resolution_sop so the knowledge base learns it.
"""

app = FastAPI(title="VaniOps Backend")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def get_gcp_access_token() -> str:
    creds, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    if not creds.valid:
        creds.refresh(Request())
    return creds.token


@app.get("/health")
def health():
    return {"status": "ok", "model": MODEL_ID, "project": PROJECT_ID}


@app.get("/state")
def get_state():
    k_rows = [d.to_dict() for d in db.collection("knowledge_chunks").limit(15).stream()]
    wo_rows = [d.to_dict() for d in db.collection("work_orders").limit(15).stream()]
    wo_rows.sort(key=lambda x: x.get("created_at", ""), reverse=True)
    inv_rows = [d.to_dict() for d in db.collection("spare_inventory").limit(15).stream()]
    return {"knowledge": k_rows, "work_orders": wo_rows, "inventory": inv_rows}


@app.websocket("/ws/live")
async def live_voice_proxy(client_ws: WebSocket):
    await client_ws.accept()
    token = get_gcp_access_token()
    vertex_ws_url = (
        f"wss://{LOCATION}-aiplatform.googleapis.com/ws/"
        f"google.cloud.aiplatform.v1beta1.LlmBidiService/BidiGenerateContent"
    )
    headers = {"Authorization": f"Bearer {token}"}

    last_user_speech_ts = None
    first_audio_sent_for_turn = False

    try:
        async with connect(vertex_ws_url, additional_headers=headers, max_size=16 * 1024 * 1024) as gem_ws:
            setup_msg = {
                "setup": {
                    "model": f"projects/{PROJECT_ID}/locations/{LOCATION}/publishers/google/models/{MODEL_ID}",
                    "generationConfig": {
                        "responseModalities": ["AUDIO"],
                        "speechConfig": {
                            "voiceConfig": {
                                "prebuiltVoiceConfig": {"voiceName": "Aoede"}
                            }
                        },
                    },
                    "systemInstruction": {"parts": [{"text": SYSTEM_INSTRUCTION}]},
                    "tools": [{"functionDeclarations": TOOL_DECLARATIONS}],
                    "inputAudioTranscription": {},
                    "outputAudioTranscription": {},
                }
            }
            await gem_ws.send(json.dumps(setup_msg))

            async def from_client():
                nonlocal last_user_speech_ts, first_audio_sent_for_turn
                while True:
                    raw = await client_ws.receive_text()
                    msg = json.loads(raw)
                    mtype = msg.get("type")

                    if mtype == "pcm_audio":
                        first_audio_sent_for_turn = False
                        payload = {
                            "realtimeInput": {
                                "mediaChunks": [
                                    {"mimeType": "audio/pcm;rate=16000", "data": msg["data"]}
                                ]
                            }
                        }
                        await gem_ws.send(json.dumps(payload))

                    elif mtype == "user_turn_end":
                        last_user_speech_ts = time.perf_counter()
                        first_audio_sent_for_turn = False

                    elif mtype == "text_prompt":
                        last_user_speech_ts = time.perf_counter()
                        first_audio_sent_for_turn = False
                        payload = {
                            "clientContent": {
                                "turns": [{"role": "user", "parts": [{"text": msg["text"]}]}],
                                "turnComplete": True,
                            }
                        }
                        await gem_ws.send(json.dumps(payload))

            async def from_gemini():
                nonlocal last_user_speech_ts, first_audio_sent_for_turn
                async for raw_gem in gem_ws:
                    data = json.loads(raw_gem)

                    tool_call = data.get("toolCall")
                    if tool_call and "functionCalls" in tool_call:
                        responses = []
                        for fc in tool_call["functionCalls"]:
                            fn_name = fc.get("name")
                            fn_args = fc.get("args", {})
                            call_id = fc.get("id")
                            result = execute_tool(fn_name, fn_args)
                            await client_ws.send_json({
                                "type": "tool_event",
                                "tool": fn_name,
                                "args": fn_args,
                                "result": result,
                            })
                            responses.append({
                                "id": call_id,
                                "name": fn_name,
                                "response": {"result": result},
                            })
                        await gem_ws.send(json.dumps({"toolResponse": {"functionResponses": responses}}))

                    server_content = data.get("serverContent")
                    if server_content:
                        if server_content.get("interrupted"):
                            first_audio_sent_for_turn = False
                            await client_ws.send_json({"type": "interrupted"})

                        model_turn = server_content.get("modelTurn")
                        if model_turn and "parts" in model_turn:
                            for part in model_turn["parts"]:
                                inline_data = part.get("inlineData")
                                if inline_data and str(inline_data.get("mimeType", "")).startswith("audio/pcm"):
                                    if not first_audio_sent_for_turn and last_user_speech_ts is not None:
                                        ttfa_ms = round((time.perf_counter() - last_user_speech_ts) * 1000)
                                        await client_ws.send_json({"type": "latency", "ttfa_ms": ttfa_ms})
                                        first_audio_sent_for_turn = True
                                    await client_ws.send_json({
                                        "type": "audio_out",
                                        "data": inline_data["data"],
                                    })
                                if part.get("text"):
                                    await client_ws.send_json({
                                        "type": "transcript",
                                        "role": "agent",
                                        "text": part["text"],
                                    })

                        out_tr = server_content.get("outputTranscription")
                        if out_tr and out_tr.get("text"):
                            await client_ws.send_json({
                                "type": "transcript",
                                "role": "agent",
                                "text": out_tr["text"],
                            })

                        in_tr = server_content.get("inputTranscription")
                        if in_tr and in_tr.get("text"):
                            await client_ws.send_json({
                                "type": "transcript",
                                "role": "user",
                                "text": in_tr["text"],
                            })

            await asyncio.gather(from_client(), from_gemini())

    except WebSocketDisconnect:
        pass
    except Exception as exc:
        try:
            await client_ws.send_json({"type": "error", "message": str(exc)})
        except Exception:
            pass
