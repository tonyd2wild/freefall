<p align="center">
  <img src="app/assets/icon.png" width="112" alt="Freefall icon" />
</p>

# Freefall

**Freefall** is an open-source, real-time, hands-free voice-controlled desktop agent for **macOS** and **Windows**, built with Electron + FastAPI + local Speech-to-Text + OpenAI-compatible vision models (vLLM, Ollama, LM Studio, or any remote GPU box).

- **Minimalist Floating Pill (`Control computer`):** Idle frosted-glass pill with inline typing + hands-free mic. Morphs into a compact glowing orb (`Listening` / `Thinking` / `Working` / `Done`) while acting, and automatically goes click-through during mouse execution.
- **Click-Through Overlay:** Fullscreen transparent overlay showing a glowing AI cursor, click ripples, and callout labels while staying invisible to screen capture (`setContentProtection(true)`).
- **100% Local Voice Pipeline:**
  - **macOS (Apple Silicon):** `parakeet-mlx` (`mlx-community/parakeet-tdt-0.6b-v2`) with fixed graph buckets (~95–130 ms per utterance)
  - **Windows / Linux:** `faster-whisper` (`base.en` default, auto-detecting CUDA `float16` or CPU `int8`)
- **Visual Grounding Aids:** Stamped `0..1000` coordinate rulers + last-click red crosshair on the model's copy of the frame so VLMs self-correct misses immediately.
- **Safety Built-In:** Hard-coded voice kill words (`"stop"`, `"cancel"`, `"freeze"`, `"abort"`), physical mouse-override abort (`>30 px`), duplicate-typing & identical-click loop breakers, `Cmd/Ctrl + Shift + .`, and double-`Esc`.

---

## Quickstart

### Prerequisites
- **Node.js 20+**
- **[`uv`](https://docs.astral.sh/uv/)** (manages Python 3.11+ & dependencies automatically)
- An OpenAI-compatible multimodal VLM endpoint (e.g., `vLLM`, `Ollama`, `LM Studio`, or OpenRouter)

### 1. Configure Your Model Endpoints
Copy the example config and edit it with your local or LAN endpoints:
```bash
cp freefall.config.example.json freefall.config.json
```
*(Or on Windows PowerShell: `Copy-Item freefall.config.example.json freefall.config.json`)*

`freefall.config.json` is gitignored so your LAN IPs and optional API keys stay private:
```json
{
  "stt_model": "base.en",
  "presets": [
    {
      "id": "local-vllm",
      "label": "Local vLLM (8000)",
      "url": "http://localhost:8000/v1",
      "model": "qwen4-35b-a3b",
      "api_key": ""
    }
  ]
}
```

### 2. Install & Run on macOS
```bash
uv sync
cd app && npm install && cd ..
./launch.sh
```
On first launch, click `•••` on the pill and grant **Mic**, **Screen Recording**, and **Accessibility** permissions.

### 3. Install & Run on Windows
```powershell
uv sync
cd app; npm install; cd ..
.\launch.bat
```
*(Or `.\launch.ps1`)*
- Uses Win32 `SendInput` (DPI-aware, Unicode + emoji support), `mss` screen capture, PowerShell `System.Speech` voice replies, and `faster-whisper` (CUDA if available, otherwise CPU `int8`).

### 4. Packaging Installers (Optional)
```bash
cd app
npm run build:mac   # macOS .dmg
npm run build:win   # Windows NSIS installer + portable .exe
```

---

## Controls & Shortcuts
- **`Option + Space` (macOS) / `Alt + Space` (Windows):** Toggle hands-free microphone (with adaptive VAD + live barge-in).
- **Click `"Control computer"`:** Type a command inline and press `Enter`.
- **Hover `•••`:** Switch models, flip **Act / Guide / Dry**, change capture width (`960px` / `1280px` / `1440px`), and view live action logs.
- **Stop Anytime:** Say **"stop"**, **"cancel"**, or **"freeze"**, click **`×`**, press **`Cmd/Ctrl + Shift + .`**, double-tap **`Esc`**, or move your mouse **`>30 px`** between steps.

## Benchmarks
Run the built-in latency and grounding-accuracy sweep against any OpenAI-compatible vision endpoint:
```bash
uv run python bench.py --url http://localhost:8000/v1 --model qwen4-35b-a3b
```

## License
[MIT](LICENSE)
