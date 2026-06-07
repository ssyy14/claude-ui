# Claude Code Desktop UI — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Build a desktop chat UI for Claude Code CLI with liquid glass effects and multi-session support.

**Architecture:** Python backend (HTTP + WebSocket + CLI bridge) serves an HTML frontend with Canvas liquid glass background, frosted glass panels, sidebar session management, and real-time streaming via `claude --print`.

**Tech Stack:** Python 3.8+ stdlib, HTML5 Canvas 2D, vanilla JavaScript, WebSocket

---

### Task 1: Project Skeleton

**Files:**
- Create: `claude-ui/requirements.txt`
- Create: `claude-ui/run.bat`

- [ ] **Step 1: Write requirements.txt**

```txt
# No extra deps needed — uses Python stdlib only
```

- [ ] **Step 2: Write run.bat**

```bat
@echo off
title Claude UI
cd /d "%~dp0"
echo Starting Claude UI...
echo.
python server.py %*
echo.
echo Claude UI shut down. Press any key to close.
pause >nul
```

- [ ] **Step 3: Commit**

```bash
git add requirements.txt run.bat
git commit -m "feat: project skeleton — run.bat and requirements

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

### Task 2: Python Backend — HTTP + WebSocket + Launcher

**Files:**
- Create: `claude-ui/server.py`

- [ ] **Step 1: Write server.py**

Complete backend that: serves index.html, handles WebSocket connections, spawns `claude --print` per message, manages sessions as JSON files, finds a free port, and opens Edge in app-mode.

```python
"""
Claude Code Desktop UI Server

HTTP + WebSocket server that bridges the chat UI to Claude Code CLI.
"""

import asyncio
import hashlib
import http.server
import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).parent.resolve()
SESSIONS_DIR = ROOT / "sessions"
SESSIONS_DIR.mkdir(exist_ok=True)


# ===== WebSocket Implementation (stdlib, no deps) =====

def ws_accept(conn):
    """Perform WebSocket handshake on a raw socket."""
    data = conn.recv(4096).decode("utf-8", errors="replace")
    key = None
    for line in data.split("\r\n"):
        if line.lower().startswith("sec-websocket-key:"):
            key = line.split(":", 1)[1].strip()
            break
    if not key:
        return False
    accept = hashlib.sha1(
        (key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()
    ).digest()
    import base64
    accept_key = base64.b64encode(accept).decode()
    conn.send(
        "HTTP/1.1 101 Switching Protocols\r\n"
        "Upgrade: websocket\r\n"
        "Connection: Upgrade\r\n"
        f"Sec-WebSocket-Accept: {accept_key}\r\n\r\n"
        .encode()
    )
    return True


def ws_recv(conn):
    """Read one WebSocket frame, return (opcode, payload)."""
    head = conn.recv(2)
    if len(head) < 2:
        return None, None
    opcode = head[0] & 0x0F
    masked = head[1] & 0x80
    length = head[1] & 0x7F
    if length == 126:
        length = struct.unpack(">H", conn.recv(2))[0]
    elif length == 127:
        length = struct.unpack(">Q", conn.recv(8))[0]
    mask = conn.recv(4) if masked else None
    payload = bytearray()
    while len(payload) < length:
        chunk = conn.recv(min(length - len(payload), 4096))
        if not chunk:
            break
        payload.extend(chunk)
    if mask:
        for i in range(len(payload)):
            payload[i] ^= mask[i % 4]
    return opcode, bytes(payload)


def ws_send(conn, message, opcode=1):
    """Send a WebSocket text frame."""
    if isinstance(message, str):
        message = message.encode("utf-8")
    length = len(message)
    header = bytearray([0x80 | opcode])
    if length < 126:
        header.append(length)
    elif length < 65536:
        header.append(126)
        header.extend(struct.pack(">H", length))
    else:
        header.append(127)
        header.extend(struct.pack(">Q", length))
    conn.send(bytes(header) + message)


# ===== Session Store =====

def list_sessions():
    sessions = []
    for f in sorted(SESSIONS_DIR.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
            sessions.append({"id": data["id"], "title": data.get("title", "Untitled"), "created": data.get("created", "")})
        except Exception:
            pass
    return sessions


def load_session(sid):
    path = SESSIONS_DIR / f"{sid}.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return {"id": sid, "title": "New Chat", "created": time.strftime("%Y-%m-%dT%H:%M:%S"), "messages": []}


def save_session(session):
    path = SESSIONS_DIR / f"{session['id']}.json"
    if session["messages"] and not session.get("title") or session.get("title") == "New Chat":
        first = next((m["content"][:40] for m in session["messages"] if m["role"] == "user"), "New Chat")
        session["title"] = first
    path.write_text(json.dumps(session, ensure_ascii=False, indent=2), encoding="utf-8")


def delete_session(sid):
    path = SESSIONS_DIR / f"{sid}.json"
    if path.exists():
        path.unlink()


# ===== CLI Bridge =====

def run_claude(message, on_line):
    """Spawn claude --print and call on_line for each JSON line."""
    cmd = ["claude", "--print", message, "--output-format", "stream-json"]
    proc = subprocess.Popen(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding="utf-8", errors="replace",
    )
    for line in proc.stdout:
        line = line.strip()
        if line:
            on_line(line)
    proc.wait()
    return proc.returncode


# ===== HTTP Server =====

def find_free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def find_browser():
    drive = os.environ.get("SystemDrive", "C:")
    paths = [
        drive + r"\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        drive + r"\Program Files\Microsoft\Edge\Application\msedge.exe",
        drive + r"\Program Files\Google\Chrome\Application\chrome.exe",
        drive + r"\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ]
    for name in ["msedge", "chrome"]:
        found = shutil.which(name)
        if found:
            paths.insert(0, found)
    for p in paths:
        if p and os.path.isfile(p):
            return p
    return None


INDEX_HTML = (ROOT / "index.html").read_text(encoding="utf-8")


def make_handler(ws_port):
    class Handler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(ROOT), **kwargs)

        def do_GET(self):
            if self.path == "/" or self.path == "/index.html":
                html = INDEX_HTML.replace("WS_PORT_PLACEHOLDER", str(ws_port))
                data = html.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", len(data))
                self.end_headers()
                self.wfile.write(data)
            else:
                super().do_GET()

        def log_message(self, format, *args):
            pass

    return Handler


# ===== Main =====

def main():
    ws_port = find_free_port()
    http_port = find_free_port()

    # Start WebSocket server in a thread
    def ws_server():
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", ws_port))
        sock.listen(5)
        sock.settimeout(1)
        print(f"[claude-ui] WebSocket on port {ws_port}")
        while True:
            try:
                conn, _ = sock.accept()
            except socket.timeout:
                continue
            except Exception:
                break
            threading.Thread(target=handle_ws, args=(conn,), daemon=True).start()

    def handle_ws(conn):
        if not ws_accept(conn):
            conn.close()
            return
        current_session_id = str(uuid.uuid4())
        session = load_session(current_session_id)
        try:
            while True:
                opcode, payload = ws_recv(conn)
                if opcode is None or opcode == 8:  # close
                    break
                msg = json.loads(payload.decode("utf-8"))
                cmd = msg.get("type", "")

                if cmd == "new_session":
                    save_session(session)
                    current_session_id = str(uuid.uuid4())
                    session = load_session(current_session_id)
                    ws_send(conn, json.dumps({"type": "session_loaded", "session": session, "sessions": list_sessions()}))

                elif cmd == "switch_session":
                    save_session(session)
                    current_session_id = msg["id"]
                    session = load_session(current_session_id)
                    ws_send(conn, json.dumps({"type": "session_loaded", "session": session, "sessions": list_sessions()}))

                elif cmd == "delete_session":
                    delete_session(msg["id"])
                    ws_send(conn, json.dumps({"type": "sessions_updated", "sessions": list_sessions()}))

                elif cmd == "list_sessions":
                    ws_send(conn, json.dumps({"type": "sessions_updated", "sessions": list_sessions()}))

                elif cmd == "send":
                    user_msg = msg["message"]
                    session["messages"].append({"role": "user", "content": user_msg, "time": time.strftime("%Y-%m-%dT%H:%M:%S")})
                    ws_send(conn, json.dumps({"type": "messages", "messages": session["messages"]}))

                    # Build context from recent messages for --resume-like behavior
                    context = "\n".join(
                        f"{'User' if m['role'] == 'user' else 'Assistant'}: {m['content']}"
                        for m in session["messages"]
                    )
                    full_response = ""

                    def on_line(line):
                        nonlocal full_response
                        try:
                            event = json.loads(line)
                            event_type = event.get("type", "")
                            if event_type == "assistant":
                                text = event.get("message", {}).get("content", [{}])[0].get("text", "")
                                full_response += text
                                ws_send(conn, json.dumps({"type": "token", "text": text}))
                            elif event_type == "result":
                                ws_send(conn, json.dumps({"type": "done"}))
                        except Exception:
                            pass

                    t = threading.Thread(target=run_claude, args=(user_msg, on_line), daemon=True)
                    t.start()
                    t.join(timeout=120)

                    if full_response:
                        session["messages"].append({"role": "assistant", "content": full_response, "time": time.strftime("%Y-%m-%dT%H:%M:%S")})
                    save_session(session)
                    ws_send(conn, json.dumps({"type": "sessions_updated", "sessions": list_sessions()}))

        except Exception:
            pass
        finally:
            save_session(session)
            conn.close()

    threading.Thread(target=ws_server, daemon=True).start()

    # Start HTTP server
    handler = make_handler(ws_port)
    httpd = http.server.HTTPServer(("127.0.0.1", http_port), handler)
    url = f"http://127.0.0.1:{http_port}"
    print(f"[claude-ui] UI ready: {url}")

    # Open browser
    browser = find_browser()
    if browser:
        print(f"[claude-ui] Launching via: {os.path.basename(browser)}")
        subprocess.Popen(
            [browser, f"--app={url}", "--window-size=1100,750"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    else:
        import webbrowser
        webbrowser.open(url)

    print("[claude-ui] Running. Close the window or Ctrl+C to quit.")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    httpd.shutdown()
    print("[claude-ui] Done.")


if __name__ == "__main__":
    main()
```

- [ ] **Step 2: Verify syntax**

```bash
python -c "import ast; ast.parse(open('server.py').read()); print('OK')"
```

- [ ] **Step 3: Commit**

```bash
git add server.py
git commit -m "feat: Python backend — HTTP + WebSocket + CLI bridge + session store

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

### Task 3: HTML Shell — Layout Structure

**Files:**
- Create: `claude-ui/index.html`

- [ ] **Step 1: Write index.html with full layout**

Create a full HTML document with the sidebar + chat area + input bar layout, frosted glass CSS, and placeholder content. The WebSocket port is injected by the server as `WS_PORT_PLACEHOLDER`.

```html
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Claude UI</title>
<style>
  :root {
    --bg: #0d1117;
    --glass-bg: rgba(22, 27, 34, 0.65);
    --glass-border: rgba(255, 255, 255, 0.08);
    --fg: #e6edf3;
    --fg2: #8b949e;
    --accent: #58a6ff;
    --accent2: #3fb950;
    --radius: 10px;
    --font: system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
    --mono: ui-monospace, "SF Mono", "Cascadia Mono", Menlo, Consolas, monospace;
  }
  * { margin: 0; padding: 0; box-sizing: border-box; }
  html, body { height: 100%; overflow: hidden; font-family: var(--font); background: var(--bg); color: var(--fg); }
  #app { display: flex; width: 100%; height: 100vh; position: relative; z-index: 10; }

  /* Sidebar */
  #sidebar {
    width: 220px; min-width: 220px;
    background: var(--glass-bg);
    border-right: 1px solid var(--glass-border);
    backdrop-filter: blur(12px); -webkit-backdrop-filter: blur(12px);
    display: flex; flex-direction: column;
    z-index: 11;
  }
  #sidebar .header {
    padding: 14px 12px; border-bottom: 1px solid var(--glass-border);
  }
  #sidebar .header button {
    width: 100%; padding: 8px; border-radius: 6px;
    border: 1px solid var(--glass-border);
    background: rgba(255,255,255,0.05); color: var(--fg);
    cursor: pointer; font-size: 13px;
  }
  #sidebar .header button:hover { background: rgba(255,255,255,0.1); }
  #session-list { flex: 1; overflow-y: auto; padding: 6px; }
  .session-item {
    padding: 8px 10px; border-radius: 6px; cursor: pointer;
    margin-bottom: 2px; font-size: 13px; color: var(--fg2);
    display: flex; justify-content: space-between; align-items: center;
  }
  .session-item:hover, .session-item.active { background: rgba(255,255,255,0.06); color: var(--fg); }
  .session-item .del-btn { opacity: 0; background: none; border: none; color: #f85149; cursor: pointer; font-size: 14px; }
  .session-item:hover .del-btn { opacity: 1; }

  /* Chat */
  #chat-area {
    flex: 1; display: flex; flex-direction: column;
    background: transparent;
  }
  #messages {
    flex: 1; overflow-y: auto; padding: 20px;
    display: flex; flex-direction: column; gap: 12px;
  }
  .msg {
    max-width: 75%; padding: 12px 16px; border-radius: var(--radius);
    background: var(--glass-bg);
    backdrop-filter: blur(8px); -webkit-backdrop-filter: blur(8px);
    border: 1px solid var(--glass-border);
    line-height: 1.5; font-size: 14px;
    white-space: pre-wrap; word-break: break-word;
  }
  .msg.user { align-self: flex-end; background: rgba(88, 166, 255, 0.12); border-color: rgba(88, 166, 255, 0.2); }
  .msg.assistant { align-self: flex-start; }
  .msg.system { align-self: center; font-size: 12px; color: var(--fg2); background: transparent; border: none; backdrop-filter: none; }
  .msg code { font-family: var(--mono); font-size: 13px; background: rgba(0,0,0,0.3); padding: 2px 6px; border-radius: 4px; }
  .msg pre { background: rgba(0,0,0,0.4); padding: 12px; border-radius: 6px; overflow-x: auto; margin: 6px 0; }
  .msg pre code { background: none; padding: 0; }

  /* Input */
  #input-bar {
    padding: 12px 20px; display: flex; gap: 10px;
    background: var(--glass-bg);
    backdrop-filter: blur(12px); -webkit-backdrop-filter: blur(12px);
    border-top: 1px solid var(--glass-border);
  }
  #input-bar textarea {
    flex: 1; padding: 10px 14px; border-radius: 8px;
    border: 1px solid var(--glass-border);
    background: rgba(0,0,0,0.3); color: var(--fg);
    font-family: var(--font); font-size: 14px; resize: none;
    outline: none; min-height: 40px; max-height: 120px;
  }
  #input-bar textarea:focus { border-color: var(--accent); }
  #input-bar button {
    padding: 10px 20px; border-radius: 8px; border: none;
    background: var(--accent); color: #fff; cursor: pointer;
    font-weight: 600; font-size: 14px;
  }
  #input-bar button:hover { opacity: 0.9; }
  #input-bar button:disabled { opacity: 0.4; cursor: default; }

  /* Canvas BG */
  #bg-canvas { position: fixed; top: 0; left: 0; z-index: 1; }
  #particle-canvas { position: fixed; top: 0; left: 0; z-index: 2; }
</style>
</head>
<body>

<canvas id="bg-canvas"></canvas>
<canvas id="particle-canvas"></canvas>

<div id="app">
  <div id="sidebar">
    <div class="header"><button onclick="newSession()">+ New Chat</button></div>
    <div id="session-list"></div>
  </div>
  <div id="chat-area">
    <div id="messages"></div>
    <div id="input-bar">
      <textarea id="input" placeholder="Message Claude..." rows="1"></textarea>
      <button id="send-btn" onclick="sendMessage()">Send</button>
    </div>
  </div>
</div>

<script>
const WS_PORT = WS_PORT_PLACEHOLDER;
</script>
</body>
</html>
```

- [ ] **Step 2: Commit**

```bash
git add index.html
git commit -m "feat: HTML shell — frosted glass layout with sidebar, chat area, input bar

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

### Task 4: Liquid Glass Background Animation

**Files:**
- Modify: `claude-ui/index.html` — add background Canvas animation script before `</body>`

- [ ] **Step 1: Add liquid glass Canvas animation**

Insert before the closing `</body>` tag. Reuses the metaball fluid + particle system from the liquid-glass project, adapted as a passive background (no user interaction on the canvas itself).

```html
<script>
// ===== Liquid Glass Background =====
const bgC = document.getElementById('bg-canvas');
const bgX = bgC.getContext('2d');
const ptC = document.getElementById('particle-canvas');
const ptX = ptC.getContext('2d');

let W, H;
function resizeBG() {
  W = window.innerWidth; H = window.innerHeight;
  bgC.width = W; bgC.height = H;
  ptC.width = W; ptC.height = H;
}
window.addEventListener('resize', resizeBG);
resizeBG();

let bgMouse = { x: W/2, y: H/2 };
document.addEventListener('mousemove', e => { bgMouse.x = e.clientX; bgMouse.y = e.clientY; });

class BGBlob {
  constructor() {
    this.x = Math.random() * W; this.y = Math.random() * H;
    this.vx = (Math.random()-0.5)*0.3; this.vy = (Math.random()-0.5)*0.3;
    this.r = 80 + Math.random()*120; this.phase = Math.random()*Math.PI*2;
  }
  update() {
    const t = performance.now()*0.001;
    this.vx += Math.sin(t*0.3+this.phase)*0.02; this.vy += Math.cos(t*0.25+this.phase)*0.02;
    const dx = bgMouse.x - this.x, dy = bgMouse.y - this.y, d = Math.sqrt(dx*dx+dy*dy)+1;
    this.vx += (dx/d)*0.5/d*100; this.vy += (dy/d)*0.5/d*100;
    this.vx *= 0.995; this.vy *= 0.995;
    this.x += this.vx; this.y += this.vy;
    if (this.x<-this.r) this.x=W+this.r; if (this.x>W+this.r) this.x=-this.r;
    if (this.y<-this.r) this.y=H+this.r; if (this.y>H+this.r) this.y=-this.r;
  }
}
const bgBlobs = Array.from({length:8}, () => new BGBlob());

class BGParticle {
  constructor() {
    this.x = Math.random()*W; this.y = Math.random()*H;
    this.vx = (Math.random()-0.5)*0.2; this.vy = (Math.random()-0.5)*0.2;
    this.size = 1+Math.random()*2; this.life = 1; this.decay = 0.002+Math.random()*0.003;
    const c = [[160,180,255],[140,140,240],[180,160,255],[200,200,255]][Math.floor(Math.random()*4)];
    this.color = `rgba(${c[0]},${c[1]},${c[2]},`;
  }
  update() {
    this.vx += (Math.random()-0.5)*0.05; this.vy += (Math.random()-0.5)*0.05;
    this.vx *= 0.998; this.vy *= 0.998;
    this.x += this.vx; this.y += this.vy;
    if (this.x<0) this.x=W; if (this.x>W) this.x=0;
    if (this.y<0) this.y=H; if (this.y>H) this.y=0;
    this.life -= this.decay;
  }
  get alpha() { return Math.max(0, this.life*0.5); }
  get alive() { return this.life>0; }
}
let bgParticles = [];

function drawBG() {
  bgX.clearRect(0,0,W,H);
  bgX.fillStyle='#0d1117'; bgX.fillRect(0,0,W,H);
  const gx = bgMouse.x+(W*0.5-bgMouse.x)*0.3, gy = bgMouse.y+(H*0.5-bgMouse.y)*0.3;
  const grad = bgX.createRadialGradient(gx,gy,0,gx,gy,Math.max(W,H)*0.5);
  grad.addColorStop(0,'rgba(88,80,220,0.08)'); grad.addColorStop(1,'rgba(0,0,0,0)');
  bgX.fillStyle=grad; bgX.fillRect(0,0,W,H);

  const off = new OffscreenCanvas(W,H), offC = off.getContext('2d');
  for (const b of bgBlobs) {
    const g = offC.createRadialGradient(b.x,b.y,0,b.x,b.y,b.r);
    g.addColorStop(0,'rgba(100,120,220,0.35)'); g.addColorStop(0.5,'rgba(70,80,180,0.15)');
    g.addColorStop(0.8,'rgba(50,40,120,0.04)'); g.addColorStop(1,'rgba(0,0,0,0)');
    offC.fillStyle=g; offC.beginPath(); offC.arc(b.x,b.y,b.r,0,Math.PI*2); offC.fill();
  }
  const img = offC.getImageData(0,0,W,H), d=img.data;
  for (let i=3;i<d.length;i+=4) d[i]=d[i]>50?Math.min(255,d[i]*1.3):0;
  offC.putImageData(img,0,0);
  bgX.drawImage(off,0,0);
}

function drawParticles() {
  ptX.clearRect(0,0,W,H);
  for (const p of bgParticles) {
    const g = ptX.createRadialGradient(p.x,p.y,0,p.x,p.y,p.size*3);
    g.addColorStop(0,p.color+(p.alpha*0.4)+')'); g.addColorStop(1,'rgba(0,0,0,0)');
    ptX.fillStyle=g; ptX.beginPath(); ptX.arc(p.x,p.y,p.size*3,0,Math.PI*2); ptX.fill();
    ptX.fillStyle=p.color+p.alpha+')'; ptX.beginPath(); ptX.arc(p.x,p.y,p.size,0,Math.PI*2); ptX.fill();
  }
}

function bgLoop() {
  if (bgParticles.length<60) bgParticles.push(new BGParticle());
  for (let i=bgParticles.length-1;i>=0;i--) { bgParticles[i].update(); if(!bgParticles[i].alive) bgParticles.splice(i,1); }
  for (const b of bgBlobs) b.update();
  drawBG(); drawParticles();
  requestAnimationFrame(bgLoop);
}
requestAnimationFrame(bgLoop);
</script>
```

- [ ] **Step 2: Commit**

```bash
git add index.html
git commit -m "feat: liquid glass background — metaball fluid + particles Canvas animation

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

### Task 5: Chat UI Logic — WebSocket + Messages + Input

**Files:**
- Modify: `claude-ui/index.html` — add chat logic script after background script

- [ ] **Step 1: Add chat logic**

Insert after the background animation script, before `</body>`:

```html
<script>
// ===== Chat Logic =====
let ws;
let currentSession = null;
let sessions = [];
let waiting = false;

function connect() {
  ws = new WebSocket(`ws://127.0.0.1:${WS_PORT}`);
  ws.onopen = () => { ws.send(JSON.stringify({type:"list_sessions"})); };
  ws.onmessage = (e) => {
    const msg = JSON.parse(e.data);
    if (msg.type === "sessions_updated") { sessions = msg.sessions; renderSessions(); }
    else if (msg.type === "session_loaded") { currentSession = msg.session; sessions = msg.sessions; renderSessions(); renderMessages(); }
    else if (msg.type === "messages") { renderMessages(); }
    else if (msg.type === "token") { appendToken(msg.text); }
    else if (msg.type === "done") { waiting = false; updateSendButton(); }
  };
  ws.onclose = () => { setTimeout(connect, 2000); };
}
connect();

function renderSessions() {
  const list = document.getElementById('session-list');
  list.innerHTML = sessions.map(s =>
    `<div class="session-item${currentSession&&s.id===currentSession.id?' active':''}" onclick="switchSession('${s.id}')">
      <span>${escHtml(s.title||'New Chat')}</span>
      <button class="del-btn" onclick="event.stopPropagation();deleteSession('${s.id}')">×</button>
    </div>`
  ).join('');
}

function renderMessages() {
  const el = document.getElementById('messages');
  if (!currentSession) { el.innerHTML = '<div class="msg system">Start a new chat</div>'; return; }
  el.innerHTML = currentSession.messages.map(m =>
    `<div class="msg ${m.role}">${formatContent(m.content)}</div>`
  ).join('');
  el.scrollTop = el.scrollHeight;
}

let lastAssistantEl = null;
function appendToken(text) {
  const el = document.getElementById('messages');
  if (!lastAssistantEl || lastAssistantEl.dataset.done) {
    lastAssistantEl = document.createElement('div');
    lastAssistantEl.className = 'msg assistant';
    lastAssistantEl.textContent = '';
    el.appendChild(lastAssistantEl);
  }
  lastAssistantEl.textContent += text;
  lastAssistantEl.dataset.done = '0';
  el.scrollTop = el.scrollHeight;
}

function sendMessage() {
  if (waiting || !ws || ws.readyState!==1) return;
  const input = document.getElementById('input');
  const text = input.value.trim();
  if (!text) return;
  input.value = '';
  waiting = true;
  lastAssistantEl = null;
  updateSendButton();
  ws.send(JSON.stringify({type:"send", message:text}));
}

function newSession() {
  if (!ws||ws.readyState!==1) return;
  lastAssistantEl = null;
  ws.send(JSON.stringify({type:"new_session"}));
}

function switchSession(id) {
  if (!ws||ws.readyState!==1) return;
  lastAssistantEl = null;
  ws.send(JSON.stringify({type:"switch_session", id}));
}

function deleteSession(id) {
  if (!ws||ws.readyState!==1) return;
  ws.send(JSON.stringify({type:"delete_session", id}));
}

function updateSendButton() {
  document.getElementById('send-btn').disabled = waiting;
}

function escHtml(s) { return s.replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;'); }
function formatContent(c) {
  return escHtml(c).replace(/```(\w*)\n?([\s\S]*?)```/g, '<pre><code>$2</code></pre>')
    .replace(/`([^`]+)`/g, '<code>$1</code>');
}

// Input keyboard
document.getElementById('input').addEventListener('keydown', e => {
  if (e.key==='Enter' && !e.shiftKey) { e.preventDefault(); sendMessage(); }
  if (e.key==='n' && e.ctrlKey) { e.preventDefault(); newSession(); }
});
document.addEventListener('keydown', e => {
  if (e.key==='Escape') window.close();
});
</script>
```

- [ ] **Step 2: Commit**

```bash
git add index.html
git commit -m "feat: chat UI logic — WebSocket client, message rendering, session CRUD

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

### Task 6: README

**Files:**
- Create: `claude-ui/README.md`

- [ ] **Step 1: Write README**

```markdown
# Claude Code Desktop UI

A desktop chat interface for Claude Code CLI with liquid glass visual effects.

## Features

- **Chat UI** — ChatGPT-style conversation with streaming responses
- **Multi-session** — Create, switch, and delete conversations
- **Liquid glass background** — Animated metaball fluid with particles
- **Frosted glass panels** — Transparent sidebar, chat bubbles, and input bar
- **Desktop window** — Borderless app-mode via Edge/Chrome

## Quick Start

```bash
python server.py
```

Or double-click `run.bat`.

Press **Esc** to exit, **Ctrl+N** for new chat.

## Requirements

- Python 3.8+
- Claude Code CLI (`claude` command available)
- Windows 10/11 + Edge or Chrome
```

- [ ] **Step 2: Commit**

```bash
git add README.md
git commit -m "docs: add README with usage instructions

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```
