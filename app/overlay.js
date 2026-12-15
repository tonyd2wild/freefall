const WS_URL = "ws://127.0.0.1:8765/ws";

const edgeGlow = document.getElementById("edgeGlow");
const aiCursor = document.getElementById("aiCursor");
const callout = document.getElementById("callout");

let hideTimer = null;

function spawnRipple(px, py) {
  const ring = document.createElement("div");
  ring.className = "ripple";
  ring.style.left = `${px}px`;
  ring.style.top = `${py}px`;
  document.body.appendChild(ring);
  setTimeout(() => ring.remove(), 700);
}

function showOverlay(msg) {
  edgeGlow.classList.toggle("active", Boolean(msg.active));

  if (msg.kind === "clear") {
    edgeGlow.classList.remove("active");
    if (hideTimer) clearTimeout(hideTimer);
    hideTimer = setTimeout(() => {
      aiCursor.classList.remove("visible");
      callout.style.display = "none";
    }, 900);
    return;
  }

  if (typeof msg.x === "number" && typeof msg.y === "number") {
    const px = (msg.x / 1000) * window.innerWidth;
    const py = (msg.y / 1000) * window.innerHeight;
    aiCursor.style.transform = `translate(${px}px, ${py}px)`;
    aiCursor.classList.add("visible");

    if (msg.label) {
      callout.textContent = msg.label;
      callout.style.display = "inline-block";
    } else {
      callout.style.display = "none";
    }
    spawnRipple(px, py);

    if (hideTimer) clearTimeout(hideTimer);
    hideTimer = setTimeout(() => {
      aiCursor.classList.remove("visible");
      callout.style.display = "none";
    }, 3500);
  }
}

function connect() {
  const ws = new WebSocket(WS_URL);
  ws.onmessage = (ev) => {
    try {
      const msg = JSON.parse(ev.data);
      if (msg.type === "overlay") {
        showOverlay(msg);
      } else if (msg.type === "state") {
        if (msg.state === "idle") edgeGlow.classList.remove("active");
        else if (msg.state === "acting") edgeGlow.classList.add("active");
      }
    } catch {
      // ignore malformed frames
    }
  };
  ws.onclose = () => setTimeout(connect, 1000);
}

connect();
