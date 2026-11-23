const messages = document.getElementById("messages");
const form = document.getElementById("ask");
const question = document.getElementById("question");
const send = document.getElementById("send");
let busy = false;

function add(kind, text) {
  document.getElementById("empty")?.remove();
  const div = document.createElement("div");
  div.className = `msg ${kind}`;
  div.textContent = text;
  messages.appendChild(div);
  messages.scrollTop = messages.scrollHeight;
  return div;
}

async function ask(text) {
  busy = true;
  send.disabled = true;
  add("user", text);
  const bubble = add("bot", "");
  const status = document.createElement("div");
  status.className = "status";
  status.textContent = "Thinking";
  bubble.appendChild(status);
  let answer = "";
  try {
    const response = await fetch("/api/chat", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({message: text}),
    });
    if (response.status === 401) {
      window.location.reload();
      return;
    }
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    while (true) {
      const {value, done} = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, {stream: true});
      const lines = buffer.split("\n");
      buffer = lines.pop();
      for (const line of lines) {
        if (!line.trim()) continue;
        const event = JSON.parse(line);
        if (event.type === "status") {
          status.textContent = event.text;
        } else if (event.type === "text") {
          answer += event.delta;
          bubble.textContent = answer;
        } else if (event.type === "replace") {
          answer = event.text;
          bubble.textContent = answer;
        } else if (event.type === "error") {
          bubble.textContent = event.text;
          bubble.classList.add("error");
        }
        messages.scrollTop = messages.scrollHeight;
      }
    }
  } catch (err) {
    bubble.textContent = "The connection dropped. Please try again.";
    bubble.classList.add("error");
  } finally {
    status.remove();
    busy = false;
    send.disabled = false;
    question.focus();
  }
}

form.addEventListener("submit", (event) => {
  event.preventDefault();
  const text = question.value.trim();
  if (!text || busy) return;
  question.value = "";
  ask(text);
});

question.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey) {
    event.preventDefault();
    form.requestSubmit();
  }
});

document.getElementById("reset").addEventListener("click", async () => {
  if (busy) return;
  await fetch("/api/reset", {method: "POST"});
  messages.innerHTML = "";
  const empty = document.createElement("div");
  empty.className = "empty";
  empty.id = "empty";
  empty.textContent = "New conversation. Ask a question below.";
  messages.appendChild(empty);
  question.focus();
});

setInterval(() => {
  if (document.visibilityState === "visible") fetch("/api/heartbeat", {method: "POST"}).catch(() => {});
}, 30000);
