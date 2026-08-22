"""
Browser Agent backend.

Wraps the `browser_use` library (Playwright + Gemini) behind a small
FastAPI app so a frontend can:
  1. POST a task -> get back a task_id and the agent starts running
  2. open a WebSocket on /ws/{task_id} to watch live step-by-step logs,
     and answer the agent back if it pauses with a clarifying question
  3. GET /api/tasks/{task_id} to poll final status/result

Run with:
    uvicorn main:app --reload --port 8000
"""

import asyncio
import logging
import os
import uuid
from typing import Dict, Optional

from dotenv import load_dotenv
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from browser_use import Agent, ActionResult, Browser, BrowserSession, ChatGoogle, Tools

load_dotenv()

# ---------------------------------------------------------------------------
# In-memory task registry (fine for personal/local use; swap for a DB/Redis
# if you ever need this to survive a restart or run multi-process).
# ---------------------------------------------------------------------------


class TaskState:
    def __init__(self, task_id: str, prompt: str, gemini_api_key: str, model: str):
        self.task_id = task_id
        self.prompt = prompt
        self.gemini_api_key = gemini_api_key
        self.model = model
        self.status = "running"  # running | done | error
        self.result: Optional[str] = None
        self.error: Optional[str] = None
        self.queue: "asyncio.Queue[dict]" = asyncio.Queue()

        # The live browser instance is kept here (keep_alive=True) so a
        # follow-up "continue" instruction can reuse the same window, tabs,
        # login state and scroll position instead of starting fresh.
        self.browser: Optional[Browser] = None

        # Used to pause the agent mid-task while it waits for the human's
        # answer to a clarifying question (see ask_human tool below).
        self.answer_event: Optional[asyncio.Event] = None
        self.answer_value: Optional[str] = None

    async def emit_log(self, line: str):
        await self.queue.put({"type": "log", "line": line})

    async def emit_question(self, question: str) -> str:
        """Push a question to the frontend and block until it answers."""
        self.answer_event = asyncio.Event()
        self.answer_value = None
        await self.queue.put({"type": "question", "question": question})
        await self.answer_event.wait()
        return self.answer_value or ""


TASKS: Dict[str, TaskState] = {}

# One shared browser window reused across every request (not per-task) so
# a fresh "Run task" doesn't pop open a brand new Chrome window each time —
# it stays in the same window, using a new tab if the task needs one.
SHARED_BROWSER: Optional[Browser] = None


# ---------------------------------------------------------------------------
# Logging bridge: browser_use logs its own step-by-step reasoning via the
# standard `logging` module. We attach a handler that forwards each line
# into the right task's queue so the frontend gets a live feed instead of
# just a final answer.
# ---------------------------------------------------------------------------


class QueueLogHandler(logging.Handler):
    def __init__(self, task: TaskState, loop: asyncio.AbstractEventLoop):
        super().__init__()
        self.task = task
        self.loop = loop

    def emit(self, record: logging.LogRecord):
        try:
            msg = self.format(record)
        except Exception:
            msg = record.getMessage()
        asyncio.run_coroutine_threadsafe(self.task.emit_log(msg), self.loop)


def make_tools(task: TaskState) -> Tools:
    """Per-task tool set: an ask_human action wired to this task's WebSocket."""
    tools = Tools()

    @tools.action(
        "Ask the human a question, ONLY as a last resort — after you've actually "
        "tried to solve it yourself and are genuinely blocked. Use this for things "
        "only a human can provide: a password/OTP you don't have, or a real choice "
        "between materially different options where guessing would be wrong. Do NOT "
        "use this for CAPTCHAs — attempt those yourself first (most are a simple "
        "checkbox or click); only ask if you've tried and it's truly not solvable "
        "by clicking/typing. Do NOT ask about things you can just look at and decide."
    )
    async def ask_human(question: str, browser_session: BrowserSession) -> ActionResult:
        answer = await task.emit_question(question)
        return ActionResult(extracted_content=f"The human responded: {answer}")

    return tools


async def run_agent_task(task: TaskState, prompt: str):
    loop = asyncio.get_running_loop()

    handler = QueueLogHandler(task, loop)
    handler.setFormatter(logging.Formatter("%(message)s"))
    bu_logger = logging.getLogger("browser_use")
    bu_logger.addHandler(handler)
    bu_logger.setLevel(logging.INFO)

    try:
        llm = ChatGoogle(model=task.model, api_key=task.gemini_api_key)

        # Reuse the one shared browser window across every task/request —
        # same window every time, new tab if the task needs one — instead
        # of opening a fresh Chrome window each run. keep_alive=True means
        # it's never auto-closed.
        global SHARED_BROWSER
        if task.browser is None:
            if SHARED_BROWSER is None:
                SHARED_BROWSER = Browser(headless=False, keep_alive=True)
            task.browser = SHARED_BROWSER

        tools = make_tools(task)
        # No extra instructions layered onto the task — just the raw prompt,
        # exactly like the first working version. Only addition is the
        # ask_human tool (available if it wants it, not pushed on it).
        agent = Agent(task=prompt, llm=llm, browser=task.browser, tools=tools)

        await task.emit_log(f"[system] starting task with model={task.model}")
        history = await agent.run()

        try:
            final = history.final_result()
        except Exception:
            final = str(history)

        task.result = final or "(agent finished, no explicit final result returned)"
        task.status = "done"
        await task.emit_log(f"[system] DONE: {task.result}")
    except Exception as exc:  # noqa: BLE001 - surface any failure to the client
        task.status = "error"
        task.error = str(exc)
        await task.emit_log(f"[system] ERROR: {exc}")
    finally:
        bu_logger.removeHandler(handler)
        await task.queue.put(
            {"type": "closed", "status": task.status, "result": task.result, "error": task.error}
        )


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------


class RunTaskRequest(BaseModel):
    task: str
    gemini_api_key: Optional[str] = None
    model: str = "gemini-3.5-flash-lite"


class ContinueTaskRequest(BaseModel):
    instruction: str


class AnswerRequest(BaseModel):
    answer: str


app = FastAPI(title="Browser Agent")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.post("/api/run-task")
async def run_task(req: RunTaskRequest):
    api_key = req.gemini_api_key or os.getenv("GEMINI_API_KEY")
    if not api_key:
        return {"error": "No Gemini API key provided (pass one or set GEMINI_API_KEY in .env)"}

    task_id = str(uuid.uuid4())
    state = TaskState(task_id, req.task, api_key, req.model)
    TASKS[task_id] = state

    asyncio.create_task(run_agent_task(state, req.task))

    return {"task_id": task_id}


@app.post("/api/tasks/{task_id}/continue")
async def continue_task(task_id: str, req: ContinueTaskRequest):
    state = TASKS.get(task_id)
    if not state:
        return {"error": "unknown task_id"}
    if state.status == "running":
        return {"error": "task is still running"}

    # Reset for a new leg of the same session — same browser (task.browser
    # is left as-is so run_agent_task reuses it), fresh status/result.
    state.status = "running"
    state.result = None
    state.error = None
    state.prompt = req.instruction

    asyncio.create_task(run_agent_task(state, req.instruction))

    return {"ok": True}


@app.post("/api/tasks/{task_id}/answer")
async def answer_task(task_id: str, req: AnswerRequest):
    state = TASKS.get(task_id)
    if not state or not state.answer_event:
        return {"error": "no pending question for this task"}
    state.answer_value = req.answer
    state.answer_event.set()
    return {"ok": True}


@app.get("/api/tasks/{task_id}")
async def get_task(task_id: str):
    state = TASKS.get(task_id)
    if not state:
        return {"error": "unknown task_id"}
    return {
        "task_id": task_id,
        "status": state.status,
        "result": state.result,
        "error": state.error,
    }


@app.websocket("/ws/{task_id}")
async def ws_task(websocket: WebSocket, task_id: str):
    await websocket.accept()
    state = TASKS.get(task_id)
    if not state:
        await websocket.send_json({"type": "log", "line": "[system] ERROR: unknown task_id"})
        await websocket.close()
        return

    try:
        while True:
            msg = await state.queue.get()
            await websocket.send_json(msg)
            if msg.get("type") == "closed":
                break
    except WebSocketDisconnect:
        pass


# Serve the static frontend (index.html, app.js) from the same server so you
# only need to run one process locally.
FRONTEND_DIR = os.path.join(os.path.dirname(__file__), "..", "frontend")
if os.path.isdir(FRONTEND_DIR):
    app.mount("/", StaticFiles(directory=FRONTEND_DIR, html=True), name="frontend")

