const apiKeyEl = document.getElementById("apiKey");
const modelEl = document.getElementById("model");
const taskEl = document.getElementById("task");
const runBtn = document.getElementById("runBtn");
const logEl = document.getElementById("log");
const statusBadge = document.getElementById("statusBadge");

// Persist the API key locally so you don't retype it every run.
apiKeyEl.value = localStorage.getItem("gemini_api_key") || "";
apiKeyEl.addEventListener("change", () => {
  localStorage.setItem("gemini_api_key", apiKeyEl.value);
});

function setStatus(kind, text) {
  statusBadge.style.display = "inline-block";
  statusBadge.className = "status " + kind;
  statusBadge.textContent = text;
}

function appendLog(line) {
  logEl.textContent += (logEl.textContent === "Logs will appear here once you run a task." ? "" : "\n") + line;
  logEl.scrollTop = logEl.scrollHeight;
}

const answerBtn = document.getElementById("answerBtn");
const answerInput = document.getElementById("answerInput");
const questionPanel = document.getElementById("questionPanel");
const questionText = document.getElementById("questionText");
const continuePanel = document.getElementById("continuePanel");
const continueInput = document.getElementById("continueInput");
const continueBtn = document.getElementById("continueBtn");

let currentTaskId = null;

function connectWebSocket(taskId) {
  const ws = new WebSocket(`ws://${location.host}/ws/${taskId}`);
  ws.onmessage = (event) => {
    const msg = JSON.parse(event.data);
    if (msg.type === "log") {
      appendLog(msg.line);
    } else if (msg.type === "question") {
      appendLog("\n🙋 AGENT ASKS: " + msg.question);
      questionText.textContent = msg.question;
      questionPanel.style.display = "block";
      answerInput.value = "";
      answerInput.focus();
    } else if (msg.type === "closed") {
      setStatus(msg.status, msg.status);
      questionPanel.style.display = "none";
      if (msg.status === "done") {
        appendLog("\n=== RESULT ===\n" + msg.result);
        appendLog("\n[system] Chrome window left open where the task ended.");
        continuePanel.style.display = "block";
        continueInput.value = "";
      } else if (msg.status === "error") {
        appendLog("\n=== ERROR ===\n" + msg.error);
      }
      runBtn.disabled = false;
      ws.close();
    }
  };
  ws.onerror = () => {
    appendLog("[system] websocket error");
    runBtn.disabled = false;
  };
  return ws;
}

async function runTask() {
  const task = taskEl.value.trim();
  const apiKey = apiKeyEl.value.trim();
  const model = modelEl.value;

  if (!task) {
    alert("Enter a task first.");
    return;
  }
  if (!apiKey) {
    alert("Enter your Gemini API key (or set GEMINI_API_KEY in the backend .env).");
    return;
  }

  runBtn.disabled = true;
  questionPanel.style.display = "none";
  continuePanel.style.display = "none";
  logEl.textContent = "";
  setStatus("running", "running");

  const res = await fetch("/api/run-task", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ task, gemini_api_key: apiKey, model }),
  });
  const data = await res.json();

  if (data.error) {
    setStatus("error", "error");
    appendLog("[system] " + data.error);
    runBtn.disabled = false;
    return;
  }

  currentTaskId = data.task_id;
  connectWebSocket(data.task_id);
}

async function continueTask() {
  const instruction = continueInput.value.trim();
  if (!instruction || !currentTaskId) return;

  continueBtn.disabled = true;
  continuePanel.style.display = "none";
  appendLog("\n→ Continuing: " + instruction + "\n");
  setStatus("running", "running");
  runBtn.disabled = true;

  const res = await fetch(`/api/tasks/${currentTaskId}/continue`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ instruction }),
  });
  const data = await res.json();

  if (data.error) {
    appendLog("[system] " + data.error);
    continuePanel.style.display = "block";
    continueBtn.disabled = false;
    runBtn.disabled = false;
    return;
  }

  connectWebSocket(currentTaskId);
  continueBtn.disabled = false;
}

async function sendAnswer() {
  const answer = answerInput.value.trim();
  if (!answer || !currentTaskId) return;

  appendLog("→ You answered: " + answer);
  questionPanel.style.display = "none";

  await fetch(`/api/tasks/${currentTaskId}/answer`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ answer }),
  });
}

answerBtn.addEventListener("click", sendAnswer);
answerInput.addEventListener("keydown", (e) => {
  if (e.key === "Enter") sendAnswer();
});
continueBtn.addEventListener("click", continueTask);
continueInput.addEventListener("keydown", (e) => {
  if (e.key === "Enter") continueTask();
});
runBtn.addEventListener("click", runTask);
