# Claude Code Desktop UI — Design Spec

**Date:** 2026-06-07
**Status:** Approved

## Overview

A desktop chat UI for Claude Code CLI, featuring liquid glass visual effects and transparent frosted glass panels. Wraps the `claude` CLI as a backend, providing a ChatGPT-like multi-session chat experience on the Windows desktop.

## Visual Style

- **Liquid glass background** — animated metaball fluid with blue-purple gradient (reused from liquid-glass)
- **Transparent frosted panels** — sidebar, chat bubbles, and input area use semi-transparent glass with backdrop blur
- **Dark base** — #0d1117 background with ambient glow

## Interaction

| Action | Behavior |
|--------|----------|
| Type message + Enter | Send to Claude, stream response in real-time |
| Ctrl+N | New conversation |
| Click sidebar item | Switch conversation |
| Right-click / hover delete | Delete conversation |
| Esc | Exit application |

## Architecture

### Files

```
claude-ui/
├── server.py           # Python backend — HTTP + WebSocket + CLI bridge
├── index.html          # Frontend — liquid glass chat UI
├── run.bat             # Windows double-click launcher
├── requirements.txt    # Python deps
└── sessions/           # Conversation history (JSON files)
```

### Communication Flow

```
Browser (index.html)
    │  WebSocket (ws://127.0.0.1:<port>/ws)
    ▼
Python Server (server.py)
    │  subprocess: claude --print "message" --output-format stream-json
    ▼
Claude Code CLI
    │  stdout (streaming JSON lines)
    ▼
Python Server → WebSocket → Browser renders tokens in real-time
```

### Modules

| Module | File | Responsibility |
|--------|------|---------------|
| HTTP + WS Server | server.py | Serve index.html, WebSocket endpoint, session CRUD |
| CLI Bridge | server.py | Spawn `claude --print`, stream JSON output via WebSocket |
| Session Store | server.py | Read/write JSON files in `sessions/` |
| Launcher | server.py | Find port, start server, open Edge app-mode fullscreen |
| Chat UI | index.html | Render messages, handle input, WebSocket client |
| Session Sidebar | index.html | List, create, switch, delete sessions |
| Liquid Glass BG | index.html | Canvas animation — fluid metaballs + particles |

### Frontend Layout

```
┌──────────┬──────────────────────────────┐
│  Sidebar  │         Chat Area             │
│  200px    │                               │
│           │  Claude message bubbles       │
│ + New     │  (frosted glass, left-align)  │
│ ────────  │                               │
│ Chat 1    │  User message bubbles         │
│ Chat 2    │  (frosted glass, right-align) │
│ Chat 3    │                               │
│           │                               │
├───────────┤  ┌───────────────────────┐    │
│ Settings  │  │ Input              Send │    │
└───────────┘  └───────────────────────┘    │
```

### Rendering Layers (bottom to top)

1. **Background Canvas** — dark base + ambient gradient + fluid metaballs + particles
2. **Sidebar** — frosted glass panel, `backdrop-filter: blur(12px)`, semi-transparent bg
3. **Chat Area** — message bubbles with frosted glass effect
4. **Input Bar** — bottom-fixed, frosted glass

### CLI Bridge

- Each user message spawns: `claude --print "<message>" --output-format stream-json`
- Server reads JSON lines from stdout, forwards via WebSocket
- JSON event types: `assistant` (text delta), `tool_use`, `tool_result`, `final`
- Server concatenates text deltas into complete response, saves to session JSON

### Session Storage

- `sessions/<uuid>.json` — one file per conversation
- Format: `{ "id": "...", "title": "...", "created": "ISO8601", "messages": [...] }`
- Messages array: `[{ "role": "user" | "assistant", "content": "...", "time": "ISO8601" }]`
- Sidebar lists sessions sorted by last-modified

## Technical Constraints

- **Platform:** Windows 10/11
- **Browser:** Edge or Chrome (for `--app` mode and backdrop-filter support)
- **Python:** 3.8+
- **Dependencies:** websockets (or stdlib asyncio for WebSocket)
- **Claude Code:** Must be installed and available as `claude` command

## Out of Scope

- API key management (uses existing Claude Code auth)
- Tool use visualization (shows tool calls as system messages)
- Image/file upload
- Markdown rendering beyond basic code blocks
- Streaming cancel/interrupt
