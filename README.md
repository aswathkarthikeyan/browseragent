# Browser Agent

A self-hosted, full-stack AI browser automation agent. It drives a real Chromium
browser to complete natural-language tasks — searching, comparing, filling
forms, fetching bills — the same way a human would, powered by Google
Gemini's free API tier and the open-source [browser-use](https://github.com/browser-use/browser-use)
framework.

Think of it as a personal, self-hosted alternative to a paid "browsing agent"
subscription: same category of capability, running entirely on your own
machine with your own free API key.

<p>
  <img alt="Python" src="https://img.shields.io/badge/python-3.9%2B-blue">
  <img alt="FastAPI" src="https://img.shields.io/badge/backend-FastAPI-009688">
  <img alt="License" src="https://img.shields.io/badge/license-MIT-lightgrey">
</p>

---

## Contents

- [How it works](#how-it-works)
- [Features](#features)
- [Tech stack](#tech-stack)
- [Prerequisites](#prerequisites)
- [Setup](#setup)
- [Usage](#usage)
- [Project structure](#project-structure)
- [Architecture notes](#architecture-notes)
- [Security & deployment status](#security--deployment-status)
- [Known limitations](#known-limitations)
- [Troubleshooting](#troubleshooting)
- [Roadmap ideas](#roadmap-ideas)
- [License](#license)

---

## How it works

```
┌─────────────┐      task text       ┌──────────────┐     accessibility tree     ┌───────────────┐
│   Browser    │ ───────────────────▶│   FastAPI     │ ─────────────────────────▶│  Gemini API    │
│   (you, at   │                      │   backend     │                            │ (Flash-Lite)   │
│ localhost:8000)│◀──── live log ─────│  + browser-use│◀──── next action ──────────│                │
└─────────────┘   stream (WebSocket)  └──────┬────────┘                            └───────────────┘
                                              │
                                              │ drives via Playwright / CDP
                                              ▼
                                     ┌───────────────────┐
                                     │  Real Chromium     │
                                     │  browser window     │
                                     └───────────────────┘
```

1. You submit a task in plain English through the web UI.
2. The backend hands the task to a `browser-use` `Agent`, backed by Gemini.
3. Each step, the agent reads the page's **accessibility tree** (labeled
   elements — buttons, inputs, links — not pixels/screenshots), decides the
   next action (click, type, navigate, extract data, switch tabs, ask a
   question), and executes it via Playwright against a real Chromium
   instance.
4. Every step is streamed back to the browser UI live over a WebSocket, so
   you watch its reasoning and actions in real time — not just a final
   answer.
5. If the agent gets genuinely stuck (needs a password/OTP only you have, or
   a decision only you can make), it **pauses and asks you directly** in the
   UI instead of guessing.
6. When the task ends, the Chromium window **stays open** exactly where it
   left off — you can inspect the result, or type a follow-up instruction to
   continue in the same session (same tab, same login state).

## Features

- **Real reasoning, not scripted automation** — Gemini decides each action
  dynamically based on what's actually on the page; no brittle CSS/XPath
  selectors to maintain.
- **Multi-tab aware** — tracks tabs opened mid-task (e.g. a product opening
  in a new tab) instead of losing context.
- **Interactive clarification** — the agent can pause and ask you a
  question through the UI when it's genuinely blocked, instead of
  hallucinating an answer.
- **One persistent browser window** — every task reuses the same Chromium
  window/tab rather than spawning a new one per request.
- **Resumable sessions** — continue a finished task with a follow-up
  instruction in the exact same browser state (e.g. "fetch the bill" →
  "now scroll down and pay it").
- **Live step-by-step log streaming** over WebSocket — full visibility into
  what the agent is doing and why, not a black box.
- **Free to run** — Gemini's free API tier + your own machine's Chromium.
  No paid browsing-agent subscription required.

## Tech stack

| Layer | Choice | Why |
|---|---|---|
| Automation engine | [browser-use](https://github.com/browser-use/browser-use) `0.11.13` | Open-source agent loop on top of Playwright; reads accessibility trees rather than screenshots — faster and cheaper than vision-based agents, and structurally more reliable at finding the right element. |
| Browser driver | Playwright (Chromium) | Bundled dependency of browser-use. |
| LLM | Google Gemini (`ChatGoogle` client, via browser-use) | Free API tier; model is configurable, defaults to Gemini Flash-Lite variants for low latency/cost. |
| Backend | FastAPI + Uvicorn | Minimal, async-native — a good fit for streaming logs over WebSocket while an agent runs in the background. |
| Realtime channel | Native WebSocket (`/ws/{task_id}`) | Push step-by-step logs and pause-for-question events to the UI as they happen. |
| Frontend | Vanilla HTML/CSS/JS | No build step, no framework — one static bundle FastAPI serves directly. Easy to read, easy to fork. |

No LangChain, no vector DB, no message queue — deliberately minimal so the
whole flow is easy to trace end to end.

## Prerequisites

- **Python 3.9+**
- **A free Gemini API key** — get one at
  [aistudio.google.com/apikey](https://aistudio.google.com/apikey)
- ~150 MB free disk space for Playwright's bundled Chromium

This runs entirely locally — it opens a real, visible browser window on your
machine, so it cannot run in a hosted/sandboxed environment or CI runner
without a display.

## Setup

```bash
git clone https://github.com/aswathkarthikeyan/browseragent.git
cd browser-agent-app/backend

python3 -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate

pip install --no-cache-dir -r requirements.txt
playwright install chromium
```

Copy the example environment file and add your key (optional — you can also
paste the key directly into the UI each session instead):

```bash
cp .env.example .env
# then edit .env and set GEMINI_API_KEY=your_key_here
```

Run it:

```bash
uvicorn main:app --reload --port 8000
```

Open **http://localhost:8000**. FastAPI serves the frontend from the same
process, so this is the only thing you need running.

## Usage

1. Paste your Gemini API key (persisted in the browser's `localStorage` so
   you don't retype it — see [Security](#security--deployment-status)
   before deploying anywhere beyond localhost).
2. Choose a model — `gemini-3.5-flash-lite` or `gemini-3.1-flash-lite` by
   default (fast, free-tier friendly; see [Known limitations](#known-limitations)
   for the quality trade-off on long-form generation tasks).
3. Type a task in plain language, e.g.:
   - *"Go to reddit.com, search for 'browser-use', and summarize the top post"*
   - *"Search Amazon for wireless earbuds under ₹2000 and list the top 3 with specs"*
   - *"Write a 500-word essay on renewable energy and paste it into [site]"*
4. Hit **Run task**. A Chromium window opens and the log panel streams every
   step live.
5. If the agent pauses with a question, answer it in the panel that appears
   — it resumes automatically.
6. When it finishes, the browser stays open. Use the **Continue task** box
   to give a follow-up instruction in the same session.

## Project structure

```
browser-agent-app/
├── backend/
│   ├── main.py            # FastAPI app: task lifecycle, WebSocket streaming,
│   │                          browser-use wiring, ask_human tool, shared browser
│   ├── requirements.txt
│   └── .env.example
├── frontend/
│   ├── index.html          # Single-page UI: task input, live log, Q&A + continue panels
│   └── app.js               # Fetch/WebSocket glue, no framework
├── .gitignore
└── README.md
```

## Architecture notes

A few deliberate design decisions worth understanding if you're extending
this:

- **State is in-memory only** (`TASKS: Dict[str, TaskState]` in `main.py`).
  There's no database. Restarting the server loses all task history and
  disconnects from the running browser. This keeps the project simple for
  personal/local use — swap in Redis or a lightweight DB if you need
  durability across restarts.
- **One shared browser, module-level global** (`SHARED_BROWSER`). Every
  task reuses the same Chromium window rather than opening a new one, and
  the browser is never auto-closed (`keep_alive=True`). This means the app
  is built around **a single concurrent user** — it does not isolate
  sessions between different people hitting the server at once. Don't
  deploy this multi-tenant without adding per-user browser isolation.
- **No system-prompt scaffolding on top of your task.** The agent receives
  your task text as-is — no injected "be confident" or "don't search"
  instructions. Earlier iterations of this project added such nudges and
  they measurably hurt performance (more hedging, more unnecessary
  clarifying questions, slower runs) rather than helping. The lesson: trust
  the model's default behavior over hand-tuned prompt scaffolding unless
  you've actually measured an improvement.
- **`ask_human` is an available tool, not a forced behavior.** It's
  described to the model as a last resort, so the agent only pauses when
  genuinely blocked (e.g. needs a password) rather than treating any
  uncertainty as a reason to stop.

## Security & deployment status

**This project is built and tested for `localhost` only. It is not
production-hardened.** If you plan to deploy it anywhere reachable beyond
your own machine, address the following first:

| Issue | Detail |
|---|---|
| No authentication | Every API endpoint (`/api/run-task`, `/api/tasks/{id}/continue`, `/api/tasks/{id}/answer`) is open to anyone who can reach the port. |
| Wide-open CORS | `allow_origins=["*"]` in `main.py` — fine for local development, unsafe for any public deployment. |
| API key exposure | Your Gemini key is sent from the browser to the backend in plaintext over the request body and cached in `localStorage`. Acceptable on localhost; not acceptable over an unencrypted or public connection. |
| Single shared browser session | No per-user isolation — see [Architecture notes](#architecture-notes). Multiple simultaneous users would collide in the same browser window and task registry. |
| No rate limiting | Nothing stops rapid repeated requests from exhausting your Gemini free-tier quota. |

If you fork this for anything beyond personal local use, add: an auth layer
(API key or session-based), a locked-down CORS origin list, HTTPS, and
per-session browser isolation, at minimum.

## Known limitations

- **CAPTCHAs**: no built-in solver. The agent attempts simple CAPTCHAs
  (checkbox-style) itself and will ask you for help only if genuinely stuck
  — it can't solve hard image/audio challenges.
- **SMS-OTP logins**: the agent can fill username/password, but OTP codes
  sent to your phone require you to type them in manually when it pauses.
- **Model quality trade-off**: defaults to Gemini's Flash-Lite tier for
  speed and free-tier friendliness. This is strong for navigation and
  reasoning about page structure, but a step below full Flash/Pro models on
  long-form generation quality (e.g. essay writing). Swap the model string
  in `main.py` / the frontend dropdown if quality matters more than speed
  for your use case.
- **URL recall on niche sites**: for well-known domains (Reddit, Amazon),
  the model reliably navigates directly. For obscure or regional sites (a
  state utility board, a small local portal) without a well-known domain,
  it may search first rather than confidently guessing a URL — this is
  intentional (guessing wrong is worse), but you can shortcut it by
  including the URL directly in your task text.
- **Rate limits**: Gemini's free tier is roughly 15 requests/minute; each
  agent step is ~1 request, so long or complex tasks can hit this. You'll
  see it surface as a pause or error in the log stream.
- **Government form-filling at scale**: browser-use is a strong generalist
  but isn't purpose-built for complex multi-step government forms with
  heavy CAPTCHA/2FA gating. For that specific use case,
  [Skyvern](https://github.com/Skyvern-AI/skyvern) (planner-validator
  architecture, native CAPTCHA/2FA handling) is a better fit — worth
  swapping in for that workflow specifically rather than forcing this one
  to do it.

## Troubleshooting

**`ERROR: Cannot install ... conflicting dependencies`**
Usually a pinned sub-dependency clashing with what `browser-use` itself
requires. Loosen or remove the offending pin in `requirements.txt` and
reinstall with `pip install --no-cache-dir -r requirements.txt`.

**`Action 'extract_structured_data' parameter conflicts with special
argument injected by controller`**
An internal `browser-use` version-consistency bug seen on some newer
releases. Fixed by pinning to `browser-use==0.11.13` as this repo already
does — if you bump the version, watch for a recurrence.

**`command not found: uvicorn` / `pip` / `playwright` right after
`source venv/bin/activate`**
Your virtual environment folder doesn't actually exist yet at that path
(often because it was deleted along with the rest of the project folder on
a re-clone/re-extract). Run `python3 -m venv venv` again before activating.

**Agent searches instead of navigating directly**
Expected behavior when it doesn't confidently know a URL — see
[Known limitations](#known-limitations). Include the URL in your task text
to skip the search step.

## Roadmap ideas

Not implemented, but natural next steps if you extend this:

- Persistent task history (swap the in-memory dict for SQLite/Redis)
- Per-user browser session isolation for multi-user deployment
- Auth layer + locked CORS for anything beyond localhost
- Scheduled/recurring tasks (e.g. auto-fetch a bill monthly)
- Structured output extraction (Pydantic schemas) surfaced in the UI as a
  table instead of raw text, using browser-use's `output_model_schema`

## License

MIT — do what you like with it, no warranty. Attribution appreciated but not
required. See the [browser-use license](https://github.com/browser-use/browser-use/blob/main/LICENSE)
separately for the underlying automation engine.
