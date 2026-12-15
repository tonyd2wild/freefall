const WS_URL = "ws://127.0.0.1:8765/ws";

const pill = document.getElementById("pill");
const popover = document.getElementById("popover");
const moreBtn = document.getElementById("moreBtn");
const idleView = document.getElementById("idleView");
const promptLabel = document.getElementById("promptLabel");
const cmdInput = document.getElementById("cmdInput");
const micBtn = document.getElementById("micBtn");
const orb = document.getElementById("orb");
const statusLabel = document.getElementById("statusLabel");
const stopBtn = document.getElementById("stopBtn");
const telemBadge = document.getElementById("telemBadge");
const logBox = document.getElementById("logBox");
const modelSelect = document.getElementById("modelSelect");
const micSelect = document.getElementById("micSelect");
const micMeterFill = document.getElementById("micMeterFill");
const widthSelect = document.getElementById("widthSelect");
const vadToggle = document.getElementById("vadToggle");
const voiceReplyToggle = document.getElementById("voiceReplyToggle");
const streamVisibleToggle = document.getElementById("streamVisibleToggle");
const permMic = document.getElementById("permMic");
const permScreen = document.getElementById("permScreen");
const permAccess = document.getElementById("permAccess");
const shortcutHint = document.getElementById("shortcutHint");
const modeBtns = Array.from(document.querySelectorAll(".mode-btn"));

let modelPresets = {};

let ws = null;
let agentState = "idle";
let activeLabel = "";
let popoverOpen = false;
let doneFlashTimer = null;
let lastEscAt = 0;

// Audio / VAD state
let micActive = false;
let selectedMicId = localStorage.getItem("freefall_mic_device_id") || "";
let currentPlatform = navigator.userAgent.includes("Windows") ? "win32" : "darwin";
let audioCtx = null;
let micStream = null;
let processorNode = null;
let inputSampleRate = 48000;
let currentRms = 0;
let noiseFloor = 0.004;
let isSpeaking = false;
let speechStartedAt = 0;
let lastSpeechAt = 0;
let bargeInSent = false;
let agentSpeaking = false;
let selfEchoCooldownUntil = 0;
let preRollChunks = [];
let recordedChunks = [];

function appendLog(text, cls = "") {
  const div = document.createElement("div");
  div.className = `log-line ${cls}`.trim();
  div.textContent = text;
  logBox.appendChild(div);
  while (logBox.children.length > 60) {
    logBox.removeChild(logBox.firstChild);
  }
  logBox.scrollTop = logBox.scrollHeight;
}

function updateHudLayout() {
  const showCompact =
    !popoverOpen && (agentState === "thinking" || agentState === "acting" || isSpeaking || Boolean(doneFlashTimer));

  pill.classList.toggle("compact-active", showCompact);

  if (showCompact) {
    if (agentState === "thinking") {
      orb.className = "orb thinking";
      statusLabel.textContent = activeLabel || "Thinking";
      stopBtn.classList.add("visible");
    } else if (agentState === "acting") {
      orb.className = "orb working";
      statusLabel.textContent = activeLabel || "Working";
      stopBtn.classList.add("visible");
    } else if (isSpeaking) {
      orb.className = "orb listening";
      statusLabel.textContent = "Listening";
      stopBtn.classList.remove("visible");
    } else if (doneFlashTimer) {
      orb.className = "orb done";
      statusLabel.textContent = "Done";
      stopBtn.classList.remove("visible");
    }
  }

  if (window.skydiveAPI) {
    if (popoverOpen) {
      window.skydiveAPI.setHudSize(374, 452);
    } else if (showCompact) {
      window.skydiveAPI.setHudSize(212, 64);
    } else {
      window.skydiveAPI.setHudSize(310, 64);
    }
    // Click-through while physically executing clicks so Freefall never intercepts its own clicks
    window.skydiveAPI.setHudPassthrough(agentState === "acting");
  }
}

function flashDone() {
  if (doneFlashTimer) clearTimeout(doneFlashTimer);
  doneFlashTimer = setTimeout(() => {
    doneFlashTimer = null;
    updateHudLayout();
  }, 1100);
  updateHudLayout();
}

function populatePresets(presets) {
  if (!Array.isArray(presets) || presets.length === 0) return;
  modelPresets = {};
  modelSelect.innerHTML = "";
  for (const p of presets) {
    modelPresets[p.id] = p;
    const opt = document.createElement("option");
    opt.value = p.id;
    opt.textContent = p.label || p.model;
    modelSelect.appendChild(opt);
  }
}

function syncConfigUI(cfg) {
  if (!cfg) return;
  if (cfg.width) widthSelect.value = String(cfg.width);
  for (const [key, preset] of Object.entries(modelPresets)) {
    if (preset.url === cfg.url && preset.model === cfg.model) {
      modelSelect.value = key;
      break;
    }
  }
  if (cfg.mode) {
    modeBtns.forEach((b) => b.classList.toggle("active", b.dataset.mode === cfg.mode));
  }
}

function connectWS() {
  ws = new WebSocket(WS_URL);
  ws.binaryType = "arraybuffer";

  ws.onopen = () => {
    telemBadge.textContent = micActive ? "Listening" : "Ready";
    appendLog("Connected to Freefall backend.");
  };

  ws.onmessage = (ev) => {
    let msg;
    try {
      msg = JSON.parse(ev.data);
    } catch {
      return;
    }

    if (msg.type === "hello") {
      appendLog(`STT: ${msg.stt_engine}`);
      populatePresets(msg.presets);
      syncConfigUI(msg.config);
      refreshPermissions();
    } else if (msg.type === "config") {
      syncConfigUI(msg.config);
    } else if (msg.type === "state") {
      const prev = agentState;
      agentState = msg.state;
      activeLabel = msg.label || "";
      if (agentState === "idle") {
        telemBadge.textContent = micActive ? "Listening" : "Ready";
        if (prev !== "idle" && msg.reason === "completed") {
          flashDone();
          return;
        }
      }
      updateHudLayout();
    } else if (msg.type === "speaking") {
      agentSpeaking = Boolean(msg.active);
      if (agentSpeaking) {
        isSpeaking = false;
        recordedChunks = [];
        preRollChunks = [];
        updateHudLayout();
      } else {
        selfEchoCooldownUntil = performance.now() + 400;
      }
    } else if (msg.type === "transcript") {
      if (msg.text) {
        appendLog(`You (${msg.stt_ms}ms): "${msg.text}"`, "voice");
      }
    } else if (msg.type === "telemetry") {
      telemBadge.textContent = `${Math.round(msg.total_ms)}ms · ${Math.round(msg.clicks_per_min)}/m`;
    } else if (msg.type === "action") {
      appendLog(`Step ${msg.step}: ${JSON.stringify(msg.action)}`, "act");
    } else if (msg.type === "log") {
      appendLog(msg.message, msg.level === "warn" ? "warn" : "");
    } else if (msg.type === "error") {
      appendLog(`Error: ${msg.message}`, "err");
      telemBadge.textContent = "Error";
    }
  };

  ws.onclose = () => {
    telemBadge.textContent = "Reconnecting…";
    setTimeout(connectWS, 1000);
  };
}

function sendJson(obj) {
  if (ws && ws.readyState === WebSocket.OPEN) {
    ws.send(JSON.stringify(obj));
  }
}

// Inline edit on "Control computer"
promptLabel.addEventListener("click", () => {
  idleView.classList.add("editing");
  cmdInput.focus();
});

function closeInlineEdit() {
  if (!cmdInput.value.trim()) {
    idleView.classList.remove("editing");
  }
}

cmdInput.addEventListener("blur", closeInlineEdit);
cmdInput.addEventListener("keydown", (e) => {
  if (e.key === "Enter") {
    const text = cmdInput.value.trim();
    if (text) {
      cmdInput.value = "";
      idleView.classList.remove("editing");
      appendLog(`You (text): "${text}"`, "voice");
      sendJson({ type: "task", text });
    }
  } else if (e.key === "Escape") {
    cmdInput.value = "";
    idleView.classList.remove("editing");
    cmdInput.blur();
  }
});

stopBtn.addEventListener("click", () => {
  sendJson({ type: "stop" });
  appendLog("Stopped by user.", "warn");
});

window.addEventListener("keydown", (e) => {
  if (e.key === "Escape") {
    const now = performance.now();
    if (now - lastEscAt < 450) {
      sendJson({ type: "stop" });
      appendLog("Emergency stop (double Esc).", "warn");
    }
    lastEscAt = now;
  }
});

moreBtn.addEventListener("click", () => {
  popoverOpen = !popoverOpen;
  popover.classList.toggle("open", popoverOpen);
  moreBtn.classList.toggle("open", popoverOpen);
  if (popoverOpen) {
    refreshPermissions();
    refreshMicList();
  }
  updateHudLayout();
});

modeBtns.forEach((btn) => {
  btn.addEventListener("click", () => {
    modeBtns.forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    sendJson({ type: "config", config: { mode: btn.dataset.mode } });
  });
});

modelSelect.addEventListener("change", () => {
  const preset = modelPresets[modelSelect.value];
  if (!preset) return;
  sendJson({
    type: "config",
    config: { url: preset.url, model: preset.model, api_key: preset.api_key || "" },
  });
  appendLog(`Switched model -> ${preset.label}`);
});

micSelect.addEventListener("change", async () => {
  selectedMicId = micSelect.value;
  localStorage.setItem("freefall_mic_device_id", selectedMicId);
  const label = micSelect.options[micSelect.selectedIndex]?.textContent || "System Default";
  appendLog(`Selected mic -> ${label}`);
  if (micActive) {
    stopMic();
    await startMic();
  }
});

async function refreshMicList() {
  if (!navigator.mediaDevices || !navigator.mediaDevices.enumerateDevices) return;
  try {
    const devices = await navigator.mediaDevices.enumerateDevices();
    const inputs = devices.filter((d) => d.kind === "audioinput");
    const prev = selectedMicId;
    micSelect.innerHTML = "";
    const defOpt = document.createElement("option");
    defOpt.value = "";
    defOpt.textContent = "System Default";
    micSelect.appendChild(defOpt);
    let foundPrev = prev === "";
    for (const d of inputs) {
      if (d.deviceId === "default" || d.deviceId === "communications") continue;
      const opt = document.createElement("option");
      opt.value = d.deviceId;
      opt.textContent = d.label || `Microphone (${d.deviceId.slice(0, 6)})`;
      micSelect.appendChild(opt);
      if (d.deviceId === prev) foundPrev = true;
    }
    micSelect.value = foundPrev ? prev : "";
  } catch (err) {
    appendLog(`Mic list error: ${err.message}`, "warn");
  }
}

widthSelect.addEventListener("change", () => {
  sendJson({ type: "config", config: { width: Number(widthSelect.value) } });
});

voiceReplyToggle.addEventListener("change", () => {
  sendJson({ type: "config", config: { voice_reply: voiceReplyToggle.checked } });
});

function applyStreamVisibility(visible, logChange = false) {
  const show = Boolean(visible);
  if (streamVisibleToggle) streamVisibleToggle.checked = show;
  localStorage.setItem("freefall_stream_visible", show ? "true" : "false");
  if (window.skydiveAPI && window.skydiveAPI.setStreamVisible) {
    window.skydiveAPI.setStreamVisible(show);
  }
  if (logChange) {
    appendLog(show ? "Stream capture visibility: ON (visible to OBS/Streamlabs)" : "Stream capture visibility: OFF (hidden from capture)");
  }
}

if (streamVisibleToggle) {
  streamVisibleToggle.addEventListener("change", () => {
    applyStreamVisibility(streamVisibleToggle.checked, true);
  });
}

async function refreshPermissions() {
  if (!window.skydiveAPI) return;
  const p = await window.skydiveAPI.getPermissions();
  permMic.className = `perm-pill ${p.microphone === "granted" ? "ok" : "bad"}`;
  if (p.platform === "win32") {
    permScreen.style.display = "none";
    permAccess.style.display = "none";
    if (shortcutHint) shortcutHint.textContent = 'Alt+Space · Say "stop"';
  } else {
    permScreen.style.display = "";
    permAccess.style.display = "";
    permScreen.className = `perm-pill ${p.screen === "granted" ? "ok" : "bad"}`;
    permAccess.className = `perm-pill ${p.accessibility ? "ok" : "bad"}`;
  }
}

permMic.addEventListener("click", async () => {
  await window.skydiveAPI.requestPermission("microphone");
  refreshPermissions();
});
permScreen.addEventListener("click", async () => {
  await window.skydiveAPI.requestPermission("screen");
  setTimeout(refreshPermissions, 1200);
});
permAccess.addEventListener("click", async () => {
  await window.skydiveAPI.requestPermission("accessibility");
  setTimeout(refreshPermissions, 1200);
});

// Downsample float32 frames to 16 kHz PCM16 mono WAV
function encodeWav16k(floatChunks, srcRate) {
  let totalLen = 0;
  for (const c of floatChunks) totalLen += c.length;
  const merged = new Float32Array(totalLen);
  let offset = 0;
  for (const c of floatChunks) {
    merged.set(c, offset);
    offset += c.length;
  }

  const targetRate = 16000;
  const ratio = srcRate / targetRate;
  const outLen = Math.max(1, Math.floor(merged.length / ratio));
  const pcm = new Int16Array(outLen);
  for (let i = 0; i < outLen; i++) {
    const idx = Math.min(merged.length - 1, Math.floor(i * ratio));
    const s = Math.max(-1, Math.min(1, merged[idx]));
    pcm[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
  }

  const buf = new ArrayBuffer(44 + pcm.length * 2);
  const view = new DataView(buf);
  const writeStr = (pos, str) => {
    for (let i = 0; i < str.length; i++) view.setUint8(pos + i, str.charCodeAt(i));
  };
  writeStr(0, "RIFF");
  view.setUint32(4, 36 + pcm.length * 2, true);
  writeStr(8, "WAVE");
  writeStr(12, "fmt ");
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true);
  view.setUint16(22, 1, true);
  view.setUint32(24, targetRate, true);
  view.setUint32(28, targetRate * 2, true);
  view.setUint16(32, 2, true);
  view.setUint16(34, 16, true);
  writeStr(36, "data");
  view.setUint32(40, pcm.length * 2, true);
  new Uint8Array(buf, 44).set(new Uint8Array(pcm.buffer));
  return buf;
}

function flushRecordedSpeech(minDurationMs = 220) {
  if (recordedChunks.length === 0) return;
  const speechDurMs = lastSpeechAt > speechStartedAt ? lastSpeechAt - speechStartedAt : 0;
  const wavBuf = encodeWav16k(recordedChunks, inputSampleRate);
  recordedChunks = [];
  isSpeaking = false;
  bargeInSent = false;
  updateHudLayout();
  if (minDurationMs > 0 && speechDurMs < minDurationMs) {
    return;
  }
  if (ws && ws.readyState === WebSocket.OPEN && wavBuf.byteLength > 3200) {
    ws.send(wavBuf);
  }
}

async function startMic() {
  try {
    const isWin = currentPlatform === "win32";
    const audioOpts = {
      echoCancellation: !isWin,
      noiseSuppression: !isWin,
      autoGainControl: !isWin,
    };
    if (selectedMicId) {
      audioOpts.deviceId = { exact: selectedMicId };
    }
    try {
      micStream = await navigator.mediaDevices.getUserMedia({ audio: audioOpts });
    } catch (firstErr) {
      if (selectedMicId) {
        appendLog(`Selected mic unavailable (${firstErr.message}); falling back to default.`, "warn");
        selectedMicId = "";
        localStorage.removeItem("freefall_mic_device_id");
      }
      micStream = await navigator.mediaDevices.getUserMedia({ audio: true });
    }
    audioCtx = new AudioContext();
    if (audioCtx.state === "suspended") {
      await audioCtx.resume();
    }
    inputSampleRate = audioCtx.sampleRate;
    noiseFloor = 0.004;
    const source = audioCtx.createMediaStreamSource(micStream);
    processorNode = audioCtx.createScriptProcessor(2048, 1, 1);

    processorNode.onaudioprocess = (e) => {
      const input = e.inputBuffer.getChannelData(0);
      let sum = 0;
      for (let i = 0; i < input.length; i++) sum += input[i] * input[i];
      currentRms = Math.sqrt(sum / input.length);
      if (micMeterFill) {
        const pct = Math.min(100, Math.round(currentRms * 600));
        micMeterFill.style.width = `${pct}%`;
      }

      const copy = new Float32Array(input);
      const now = performance.now();

      if (!vadToggle.checked) {
        recordedChunks.push(copy);
        return;
      }

      if (agentSpeaking || now < selfEchoCooldownUntil) {
        if (isSpeaking) {
          isSpeaking = false;
          updateHudLayout();
        }
        recordedChunks = [];
        preRollChunks = [];
        return;
      }

      const speechThresh = Math.max(0.006, noiseFloor * 2.8);
      if (currentRms >= speechThresh) {
        if (!isSpeaking) {
          isSpeaking = true;
          speechStartedAt = now;
          bargeInSent = false;
          recordedChunks = [...preRollChunks];
          updateHudLayout();
        }
        lastSpeechAt = now;
        recordedChunks.push(copy);

        if (!bargeInSent && now - speechStartedAt > 350 && agentState !== "idle") {
          bargeInSent = true;
          sendJson({ type: "interrupt" });
        }
        if (now - speechStartedAt > 12000) {
          flushRecordedSpeech(220);
        }
      } else {
        if (!isSpeaking) {
          noiseFloor = noiseFloor * 0.96 + currentRms * 0.04;
        }
        preRollChunks.push(copy);
        if (preRollChunks.length > 14) preRollChunks.shift();

        if (isSpeaking) {
          recordedChunks.push(copy);
          if (now - lastSpeechAt > 950) {
            flushRecordedSpeech(220);
          }
        }
      }
    };

    source.connect(processorNode);
    processorNode.connect(audioCtx.destination);
    micActive = true;
    micBtn.classList.add("active");
    telemBadge.textContent = "Listening";
    const activeTrack = micStream.getAudioTracks()[0];
    if (activeTrack) {
      appendLog(`Mic active: ${activeTrack.label || "Default"} (${inputSampleRate}Hz)`);
    }
    refreshPermissions();
    refreshMicList();
  } catch (err) {
    appendLog(`Mic error: ${err.message}`, "err");
    micActive = false;
    micBtn.classList.remove("active");
  }
}

function stopMic() {
  if (!vadToggle.checked && recordedChunks.length > 0) {
    flushRecordedSpeech(0);
  }
  micActive = false;
  isSpeaking = false;
  currentRms = 0;
  if (micMeterFill) micMeterFill.style.width = "0%";
  recordedChunks = [];
  preRollChunks = [];
  micBtn.classList.remove("active");
  if (processorNode) {
    processorNode.disconnect();
    processorNode = null;
  }
  if (micStream) {
    micStream.getTracks().forEach((t) => t.stop());
    micStream = null;
  }
  if (audioCtx) {
    audioCtx.close();
    audioCtx = null;
  }
  if (agentState === "idle") telemBadge.textContent = "Ready";
  updateHudLayout();
}

function toggleMic() {
  if (micActive) stopMic();
  else startMic();
}

micBtn.addEventListener("click", toggleMic);

if (window.skydiveAPI) {
  window.skydiveAPI.onToggleMicShortcut(toggleMic);
  window.skydiveAPI.onEmergencyStopShortcut(() => {
    sendJson({ type: "stop" });
    appendLog("Emergency stop (Cmd+Shift+.).", "warn");
  });
}

connectWS();
refreshMicList();
applyStreamVisibility(localStorage.getItem("freefall_stream_visible") === "true", false);
updateHudLayout();
setInterval(refreshPermissions, 4000);
if (navigator.mediaDevices && navigator.mediaDevices.addEventListener) {
  navigator.mediaDevices.addEventListener("devicechange", refreshMicList);
}
