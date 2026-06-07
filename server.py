"""
Claude Code Desktop UI Server

HTTP + WebSocket server that bridges the chat UI to Claude Code CLI.
"""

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
    if session["messages"] and (not session.get("title") or session.get("title") == "New Chat"):
        first = next((m["content"][:40] for m in session["messages"] if m["role"] == "user"), "New Chat")
        session["title"] = first
    path.write_text(json.dumps(session, ensure_ascii=False, indent=2), encoding="utf-8")


def delete_session(sid):
    path = SESSIONS_DIR / f"{sid}.json"
    if path.exists():
        path.unlink()


# ===== CLI Bridge =====

def find_claude():
    """Find the claude CLI binary. Returns full path or 'claude' as fallback."""
    home = os.path.expanduser("~")
    # Workbuddy / node versioned install — prefer .exe directly
    for d in sorted(Path(home, ".workbuddy/binaries/node/versions").glob("*"), reverse=True):
        exe = d / "node_modules" / "@anthropic-ai" / "claude-code" / "bin" / "claude.exe"
        if exe.is_file():
            return str(exe)
    # Fallback: .cmd wrapper
    for d in sorted(Path(home, ".workbuddy/binaries/node/versions").glob("*"), reverse=True):
        cmd = d / "claude.cmd"
        if cmd.is_file():
            return str(cmd)
    # Check PATH
    found = shutil.which("claude")
    if found:
        return found
    return "claude"


CLAUDE_BIN = find_claude()


def run_claude(message, on_line):
    """Spawn claude --print and call on_line for each JSON line."""
    cmd = [CLAUDE_BIN, "--print", "-", "--output-format", "stream-json", "--verbose", "--permission-mode", "bypassPermissions"]
    proc = subprocess.Popen(
        cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding="utf-8", errors="replace",
        cwd=os.path.expanduser("~"),
    )
    proc.stdin.write(message)
    proc.stdin.close()

    # Drain stderr in a thread to prevent pipe buffer deadlock
    def drain_stderr():
        for _ in proc.stderr:
            pass
    threading.Thread(target=drain_stderr, daemon=True).start()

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


INDEX_HTML = (ROOT / "index.html").read_text(encoding="utf-8") if (ROOT / "index.html").exists() else "<html><body>Loading...</body></html>"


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

                    full_response = ""

                    def on_line(line):
                        nonlocal full_response
                        try:
                            event = json.loads(line)
                            event_type = event.get("type", "")
                            if event_type == "assistant":
                                for block in event.get("message", {}).get("content", []):
                                    if block.get("type") == "text":
                                        text = block.get("text", "")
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
                    ws_send(conn, json.dumps({"type": "messages", "messages": session["messages"]}))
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
