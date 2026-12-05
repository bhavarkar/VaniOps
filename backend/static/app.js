const connStatus = document.getElementById("connStatus");
const durationVal = document.getElementById("durationVal");
const latencyVal = document.getElementById("latencyVal");
const providerBadge = document.getElementById("providerBadge");
const interruptBadge = document.getElementById("interruptBadge");
const errorBox = document.getElementById("errorBox");
const transcriptLog = document.getElementById("transcriptLog");
const toolLog = document.getElementById("toolLog");

const diagWsState = document.getElementById("diagWsState");
const diagConnectCount = document.getElementById("diagConnectCount");
const diagProviderMode = document.getElementById("diagProviderMode");
const diagMicPerm = document.getElementById("diagMicPerm");
const diagMicActive = document.getElementById("diagMicActive");
const diagMicLevel = document.getElementById("diagMicLevel");
const diagInputRate = document.getElementById("diagInputRate");
const diagResampledRate = document.getElementById("diagResampledRate");
const diagPcmFramesOut = document.getElementById("diagPcmFramesOut");
const diagPcmBytesOut = document.getElementById("diagPcmBytesOut");
const diagAudioFramesIn = document.getElementById("diagAudioFramesIn");
const diagAudioBytesIn = document.getElementById("diagAudioBytesIn");
const diagPlaybackState = document.getElementById("diagPlaybackState");
const diagPlaybackDepth = document.getElementById("diagPlaybackDepth");
const diagLastError = document.getElementById("diagLastError");

const btnConnect = document.getElementById("btnConnect");
const demoPasscodeInput = document.getElementById("demoPasscodeInput");
const btnDisconnect = document.getElementById("btnDisconnect");
const btnMicStart = document.getElementById("btnMicStart");
const btnMicStop = document.getElementById("btnMicStop");
const btnCancel = document.getElementById("btnCancel");
const btnTestSpeaker = document.getElementById("btnTestSpeaker");
const btnNoiseSim = document.getElementById("btnNoiseSim");
const btnRefreshState = document.getElementById("btnRefreshState");
const btnSendText = document.getElementById("btnSendText");
const textInput = document.getElementById("textInput");
const noiseBadge = document.getElementById("noiseBadge");
const waveformBar = document.getElementById("waveformBar");
const waveformText = document.getElementById("waveformText");
const citationBody = document.getElementById("citationBody");
const cmmsBoard = document.getElementById("cmmsBoard");
const cmmsCount = document.getElementById("cmmsCount");

let ws = null;
let durationTimer = null;
let sessionStartMs = 0;

let captureCtx = null;
let micStream = null;
let micSource = null;
let workletNode = null;

let playbackCtx = null;
let nextPlayTime = 0;
let activeSources = [];

let connectCount = 0;
let pcmFramesSent = 0;
let pcmBytesSent = 0;
let audioFramesRecv = 0;
let audioBytesRecv = 0;
let currentAuthMode = "dev_local";
let currentAccessToken = null;
let lastTurnSentMs = 0;
let noiseSimActive = false;
let noiseCtx = null;
let noiseSource = null;
let noiseHumOsc = null;

function sanitizeErrorText(msg) {
  return String(msg || "Unknown error")
    .replace(/Bearer\s+\S+/gi, "Bearer [REDACTED]")
    .replace(/vaniops-ticket\.\S+/gi, "vaniops-ticket.[REDACTED]")
    .slice(0, 160);
}

function showError(msg) {
  const safe = sanitizeErrorText(msg);
  errorBox.textContent = safe;
  errorBox.style.display = "block";
  diagLastError.textContent = safe;
}

function clearError() {
  errorBox.textContent = "";
  errorBox.style.display = "none";
}

function appendLog(el, line) {
  el.textContent += `${line}\n`;
  el.scrollTop = el.scrollHeight;
}

function updatePlaybackDiag() {
  diagPlaybackState.textContent = playbackCtx ? playbackCtx.state : "uninitialized";
  diagPlaybackDepth.textContent = String(activeSources.length);
}

function ensurePlaybackContext(sampleRate = 24000) {
  if (!playbackCtx || playbackCtx.state === "closed") {
    playbackCtx = new AudioContext({ sampleRate });
    playbackCtx.onstatechange = updatePlaybackDiag;
    nextPlayTime = playbackCtx.currentTime;
  }
  if (playbackCtx.state === "suspended") {
    playbackCtx.resume().catch(() => {});
  }
  updatePlaybackDiag();
}

function arrayBufferToBase64(buffer) {
  const bytes = new Uint8Array(buffer);
  let binary = "";
  for (let i = 0; i < bytes.byteLength; i += 1) {
    binary += String.fromCharCode(bytes[i]);
  }
  return btoa(binary);
}

function base64ToInt16(b64) {
  const binary = atob(b64);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i += 1) {
    bytes[i] = binary.charCodeAt(i);
  }
  const view = new DataView(bytes.buffer);
  const sampleCount = Math.floor(bytes.byteLength / 2);
  const out = new Int16Array(sampleCount);
  for (let i = 0; i < sampleCount; i += 1) {
    out[i] = view.getInt16(i * 2, true);
  }
  return out;
}

function flushPlaybackQueue() {
  for (const src of activeSources) {
    try {
      src.stop();
    } catch (_) {
      // Ignore already-stopped nodes.
    }
  }
  activeSources = [];
  if (playbackCtx) {
    nextPlayTime = playbackCtx.currentTime;
  }
  updatePlaybackDiag();
}

function playPcm24k(b64, sampleRate = 24000) {
  ensurePlaybackContext(sampleRate);
  const int16 = base64ToInt16(b64);
  audioFramesRecv += 1;
  audioBytesRecv += int16.byteLength;
  diagAudioFramesIn.textContent = String(audioFramesRecv);
  diagAudioBytesIn.textContent = String(audioBytesRecv);

  const float32 = new Float32Array(int16.length);
  for (let i = 0; i < int16.length; i += 1) {
    float32[i] = int16[i] / 32768;
  }
  const buf = playbackCtx.createBuffer(1, float32.length, sampleRate);
  buf.getChannelData(0).set(float32);

  const src = playbackCtx.createBufferSource();
  src.buffer = buf;
  src.connect(playbackCtx.destination);
  const startAt = Math.max(playbackCtx.currentTime, nextPlayTime);
  src.start(startAt);
  nextPlayTime = startAt + buf.duration;
  activeSources.push(src);
  updatePlaybackDiag();
  src.onended = () => {
    activeSources = activeSources.filter((s) => s !== src);
    updatePlaybackDiag();
  };
}

function playLocalTestTone() {
  clearError();
  try {
    ensurePlaybackContext(24000);
    const now = playbackCtx.currentTime;
    const osc = playbackCtx.createOscillator();
    const gain = playbackCtx.createGain();
    osc.type = "sine";
    osc.frequency.setValueAtTime(440, now);
    gain.gain.setValueAtTime(0.001, now);
    gain.gain.exponentialRampToValueAtTime(0.12, now + 0.03);
    gain.gain.exponentialRampToValueAtTime(0.001, now + 0.35);

    osc.connect(gain);
    gain.connect(playbackCtx.destination);
    osc.start(now);
    osc.stop(now + 0.36);

    activeSources.push(osc);
    updatePlaybackDiag();
    osc.onended = () => {
      activeSources = activeSources.filter((s) => s !== osc);
      updatePlaybackDiag();
    };
    appendLog(transcriptLog, "[local-speaker-test] Played 440 Hz local Web Audio tone (0.35s)");
  } catch (err) {
    showError(`Local speaker test failed: ${err.message}`);
  }
}

function toggleShopNoiseSimulator() {
  if (noiseSimActive) {
    if (noiseSource) {
      try { noiseSource.stop(); } catch (_) {}
      noiseSource.disconnect();
      noiseSource = null;
    }
    if (noiseHumOsc) {
      try { noiseHumOsc.stop(); } catch (_) {}
      noiseHumOsc.disconnect();
      noiseHumOsc = null;
    }
    if (noiseCtx) {
      noiseCtx.close().catch(() => {});
      noiseCtx = null;
    }
    noiseSimActive = false;
    btnNoiseSim.textContent = "Simulate Shop Noise (80dB)";
    btnNoiseSim.classList.remove("active-noise");
    noiseBadge.textContent = "NOISE SIM: OFF";
    noiseBadge.className = "badge";
    return;
  }

  try {
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    noiseCtx = new AudioCtx();
    const bufferSize = noiseCtx.sampleRate * 2;
    const buffer = noiseCtx.createBuffer(1, bufferSize, noiseCtx.sampleRate);
    const output = buffer.getChannelData(0);
    for (let i = 0; i < bufferSize; i++) {
      output[i] = (Math.random() * 2 - 1) * 0.45;
    }
    noiseSource = noiseCtx.createBufferSource();
    noiseSource.buffer = buffer;
    noiseSource.loop = true;

    const noiseGain = noiseCtx.createGain();
    noiseGain.gain.value = 0.06;
    noiseSource.connect(noiseGain);
    noiseGain.connect(noiseCtx.destination);
    noiseSource.start();

    noiseHumOsc = noiseCtx.createOscillator();
    noiseHumOsc.type = "sawtooth";
    noiseHumOsc.frequency.value = 110;
    const humGain = noiseCtx.createGain();
    humGain.gain.value = 0.03;
    noiseHumOsc.connect(humGain);
    humGain.connect(noiseCtx.destination);
    noiseHumOsc.start();

    noiseSimActive = true;
    btnNoiseSim.textContent = "Stop Shop Noise (80dB)";
    btnNoiseSim.classList.add("active-noise");
    noiseBadge.textContent = "NOISE SIM: 80dB ON";
    noiseBadge.className = "badge noise-on";
  } catch (err) {
    showError(`Shop noise simulator failed: ${err.message}`);
  }
}

async function refreshEnterpriseState() {
  if (!currentAccessToken) return;
  try {
    const res = await fetch("/state", {
      headers: { Authorization: `Bearer ${currentAccessToken}` },
    });
    if (!res.ok) return;
    const data = await res.json();
    const wos = data.work_orders || [];
    const inv = data.inventory || data.spare_inventory || [];
    cmmsCount.textContent = `${wos.length} Work Orders | ${inv.length} SKUs`;
    cmmsBoard.innerHTML = "";

    wos.slice(0, 4).forEach((wo) => {
      const div = document.createElement("div");
      div.className = "cmms-row";
      div.textContent = `WO #${wo.wo_id} | ${wo.asset_id} | ${wo.status} | SKU: ${wo.reserved_sku || "None"} | ${wo.priority}`;
      cmmsBoard.appendChild(div);
    });
    inv.slice(0, 3).forEach((item) => {
      const div = document.createElement("div");
      div.className = "cmms-row";
      div.style.color = "#93c5fd";
      div.textContent = `STOCK ${item.sku}: ${item.stock_qty} units @ ${item.bay_location} (${item.part_name})`;
      cmmsBoard.appendChild(div);
    });
  } catch (_) {
    // Non-fatal dashboard refresh error.
  }
}

function updateCitationFromToolEvent(msg) {
  if (msg.tool !== "search_enterprise_knowledge" || !msg.result) return;
  const matches = msg.result.matches || [];
  if (matches.length === 0) {
    citationBody.textContent = "No matching OEM manual or incident ticket found.";
    return;
  }
  const top = matches[0];
  citationBody.innerHTML = "";
  const docLine = document.createElement("div");
  docLine.style.fontWeight = "600";
  docLine.textContent = `Doc: ${top.source_doc} (${top.page_ref}, ${top.section_ref})`;
  const textLine = document.createElement("div");
  textLine.style.marginTop = "4px";
  textLine.style.color = "#fde68a";
  textLine.textContent = top.content_en || "";
  citationBody.appendChild(docLine);
  citationBody.appendChild(textLine);
}

async function refreshMicPermission() {
  if (!navigator.permissions || !navigator.permissions.query) {
    return;
  }
  try {
    const status = await navigator.permissions.query({ name: "microphone" });
    diagMicPerm.textContent = status.state;
    status.onchange = () => {
      diagMicPerm.textContent = status.state;
    };
  } catch (_) {
    // Permissions API for microphone is optional across browsers.
  }
}

async function refreshHealth() {
  try {
    const res = await fetch("/health");
    const data = await res.json();
    currentAuthMode = data.auth_mode || "dev_local";
    if (demoPasscodeInput) {
      demoPasscodeInput.style.display = currentAuthMode === "cloud_passcode" ? "inline-block" : "none";
    }
    const isLive = data.voice_provider_mode === "gemini_live" && data.allow_live_model_calls;
    diagProviderMode.textContent = data.voice_provider_mode || "offline_mock";
    providerBadge.textContent = isLive
      ? `LIVE: ${data.model}`
      : "OFFLINE MOCK (SIMULATED)";
    providerBadge.className = `badge ${isLive ? "live" : "mock"}`;
  } catch (err) {
    showError(`Failed to check /health: ${err.message}`);
  }
}

async function connectSession() {
  if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) {
    return;
  }
  clearError();
  connStatus.textContent = "Authenticating...";
  diagWsState.textContent = "Connecting";
  try {
    let tokenRes;
    if (currentAuthMode === "cloud_passcode") {
      const passcode = (demoPasscodeInput && demoPasscodeInput.value ? demoPasscodeInput.value : "").trim();
      if (!passcode) {
        throw new Error("Enter Demo Passcode before connecting.");
      }
      tokenRes = await fetch("/auth/demo-login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ subject: "playground-op", role: "operator", passcode }),
      });
    } else {
      tokenRes = await fetch("/auth/dev-token", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ subject: "playground-op", role: "operator" }),
      });
    }
    if (!tokenRes.ok) {
      throw new Error(`Auth request failed (${tokenRes.status})`);
    }
    const tokenData = await tokenRes.json();
    currentAccessToken = tokenData.access_token;

    const ticketRes = await fetch("/ws/ticket", {
      method: "POST",
      headers: { Authorization: `Bearer ${currentAccessToken}` },
    });
    if (!ticketRes.ok) {
      throw new Error(`WebSocket ticket request failed (${ticketRes.status})`);
    }
    const ticketData = await ticketRes.json();

    const proto = location.protocol === "https:" ? "wss:" : "ws:";
    const wsUrl = `${proto}//${location.host}/ws/live`;
    ws = new WebSocket(wsUrl, [ticketData.subprotocol, `vaniops-ticket.${ticketData.ticket}`]);

    ws.onopen = () => {
      connectCount += 1;
      diagConnectCount.textContent = String(connectCount);
      connStatus.textContent = "Connected";
      diagWsState.textContent = "Connected";
      sessionStartMs = Date.now();
      durationTimer = setInterval(() => {
        durationVal.textContent = `${Math.floor((Date.now() - sessionStartMs) / 1000)}s`;
      }, 500);
      btnConnect.disabled = true;
      btnDisconnect.disabled = false;
      btnMicStart.disabled = false;
      btnCancel.disabled = false;
      btnSendText.disabled = false;
      btnRefreshState.disabled = false;
      waveformBar.classList.add("listening");
      waveformText.textContent = "Connected — Ready for Hinglish / English voice";
      refreshEnterpriseState();
    };

    ws.onmessage = (event) => {
      const msg = JSON.parse(event.data);
      if (msg.type === "transcript" && msg.role === "user") {
        lastTurnSentMs = Date.now();
      } else if (lastTurnSentMs > 0 && (msg.type === "audio_out" || (msg.type === "transcript" && msg.role === "agent"))) {
        const ttfa = Math.max(1, Date.now() - lastTurnSentMs);
        latencyVal.textContent = `${ttfa} ms`;
        latencyVal.style.color = ttfa <= 800 ? "#22c55e" : "#f59e0b";
        lastTurnSentMs = 0;
      }
      if (msg.type === "transcript") {
        const tag = msg.simulated ? " [SIMULATED]" : "";
        appendLog(transcriptLog, `[${msg.role}]${tag} ${msg.text}`);
      } else if (msg.type === "audio_out") {
        interruptBadge.style.display = "none";
        playPcm24k(msg.data, msg.sample_rate || 24000);
      } else if (msg.type === "interrupted") {
        flushPlaybackQueue();
        interruptBadge.style.display = "inline-block";
        interruptBadge.className = "badge interrupted";
        appendLog(transcriptLog, "[system] Interrupted — playback queue cleared");
      } else if (msg.type === "tool_event") {
        appendLog(toolLog, `${msg.tool} -> ${JSON.stringify(msg.result)}`);
        updateCitationFromToolEvent(msg);
        refreshEnterpriseState();
      } else if (msg.type === "tool_cancelled") {
        appendLog(toolLog, `CANCELLED IDs: ${JSON.stringify(msg.ids)}`);
      } else if (msg.type === "latency") {
        latencyVal.textContent = `${msg.ttfa_ms} ms`;
        latencyVal.style.color = msg.ttfa_ms <= 800 ? "#22c55e" : "#f59e0b";
      } else if (msg.type === "error") {
        showError(`${msg.code || "ERROR"}: ${msg.message}`);
      }
    };

    ws.onclose = (ev) => {
      stopMic();
      flushPlaybackQueue();
      if (durationTimer) clearInterval(durationTimer);
      connStatus.textContent = `Disconnected (${ev.code})`;
      diagWsState.textContent = `Closed (${ev.code})`;
      btnConnect.disabled = false;
      btnDisconnect.disabled = true;
      btnMicStart.disabled = true;
      btnMicStop.disabled = true;
      btnCancel.disabled = true;
      btnSendText.disabled = true;
      btnRefreshState.disabled = true;
      waveformBar.classList.remove("listening");
      waveformText.textContent = "Disconnected";
      ws = null;
    };

    ws.onerror = () => {
      showError("WebSocket connection error.");
    };
  } catch (err) {
    connStatus.textContent = "Disconnected";
    diagWsState.textContent = "Disconnected";
    showError(err.message);
  }
}

async function startMic() {
  clearError();
  if (!ws || ws.readyState !== WebSocket.OPEN) return;
  if (micStream) {
    stopMic();
  }
  try {
    micStream = await navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true },
    });
    diagMicPerm.textContent = "granted";
    captureCtx = new AudioContext();
    diagInputRate.textContent = `${captureCtx.sampleRate} Hz`;
    diagResampledRate.textContent = "16000 Hz";
    await captureCtx.audioWorklet.addModule("/static/pcm-processor.js");
    micSource = captureCtx.createMediaStreamSource(micStream);
    workletNode = new AudioWorkletNode(captureCtx, "pcm16-capture-processor");
    workletNode.port.onmessage = (e) => {
      const { pcmBuffer, rms } = e.data;
      diagMicLevel.textContent = `${Math.min(100, rms * 100).toFixed(1)}%`;
      if (ws && ws.readyState === WebSocket.OPEN && ws.bufferedAmount <= 65536) {
        ws.send(JSON.stringify({ type: "pcm_audio", data: arrayBufferToBase64(pcmBuffer) }));
        pcmFramesSent += 1;
        pcmBytesSent += pcmBuffer.byteLength;
        diagPcmFramesOut.textContent = String(pcmFramesSent);
        diagPcmBytesOut.textContent = String(pcmBytesSent);
      }
    };
    micSource.connect(workletNode);
    diagMicActive.textContent = "Active";
    btnMicStart.disabled = true;
    btnMicStop.disabled = false;
  } catch (err) {
    diagMicPerm.textContent = "denied";
    diagMicActive.textContent = "Inactive";
    showError(`Microphone permission/capture error: ${err.message}`);
  }
}

function stopMic() {
  if (workletNode) {
    workletNode.port.onmessage = null;
    workletNode.disconnect();
    workletNode = null;
  }
  if (micSource) {
    micSource.disconnect();
    micSource = null;
  }
  if (captureCtx) {
    captureCtx.close().catch(() => {});
    captureCtx = null;
  }
  if (micStream) {
    micStream.getTracks().forEach((t) => t.stop());
    micStream = null;
  }
  diagMicActive.textContent = "Inactive";
  diagMicLevel.textContent = "0.0%";
  diagInputRate.textContent = "--";
  if (ws && ws.readyState === WebSocket.OPEN) {
    lastTurnSentMs = Date.now();
    ws.send(JSON.stringify({ type: "user_turn_end" }));
    btnMicStart.disabled = false;
  }
  btnMicStop.disabled = true;
}

btnConnect.addEventListener("click", connectSession);
btnDisconnect.addEventListener("click", () => ws && ws.close(1000, "User disconnect"));
btnMicStart.addEventListener("click", startMic);
btnMicStop.addEventListener("click", stopMic);
btnTestSpeaker.addEventListener("click", playLocalTestTone);
btnNoiseSim.addEventListener("click", toggleShopNoiseSimulator);
btnRefreshState.addEventListener("click", refreshEnterpriseState);
btnCancel.addEventListener("click", () => {
  flushPlaybackQueue();
  if (ws && ws.readyState === WebSocket.OPEN) {
    ws.send(JSON.stringify({ type: "cancel" }));
  }
});
btnSendText.addEventListener("click", () => {
  const txt = textInput.value.trim();
  if (!txt || !ws || ws.readyState !== WebSocket.OPEN) return;
  lastTurnSentMs = Date.now();
  appendLog(transcriptLog, `[user] ${txt}`);
  ws.send(JSON.stringify({ type: "text_prompt", text: txt }));
  textInput.value = "";
});

refreshMicPermission();
refreshHealth();
