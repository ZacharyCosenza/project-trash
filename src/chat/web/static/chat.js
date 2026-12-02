const messages = document.getElementById("messages");
const form = document.getElementById("ask");
const question = document.getElementById("question");
const send = document.getElementById("send");
const greeting = document.getElementById("empty").cloneNode(true);
const unlockForm = document.getElementById("unlock");
const pin = document.getElementById("pin");
const pinError = document.getElementById("pin-error");
let busy = false;
let unlocked = null;

function showUnlock(on) {
  unlockForm.hidden = !on;
  form.hidden = on;
  if (on) pin.focus();
}

fetch("/api/heartbeat", {method: "POST"}).then((r) => r.json()).then((d) => {
  unlocked = Boolean(d.ok);
}).catch(() => {});

unlockForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  pinError.textContent = "";
  const response = await fetch("/api/unlock", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({pin: pin.value})});
  const data = await response.json().catch(() => ({}));
  pin.value = "";
  if (response.ok) {
    unlocked = true;
    showUnlock(false);
    question.focus();
  } else if (data.attempts_left > 0) {
    pinError.textContent = `That PIN is wrong. ${data.attempts_left} ${data.attempts_left === 1 ? "try" : "tries"} left.`;
  } else {
    pinError.textContent = `Too many wrong PINs from this network. Try again in ${data.lockout_hours || 24} hours.`;
  }
});

const SAYINGS = [
  "Walkin' here, walkin' here",
  "Schleppin'",
  "Noodlin' on it",
  "Percolatin' like bodega coffee",
  "Fuhgeddaboudit... no wait, rememberin'",
  "Hailin' a cab",
  "Waitin' on the G train",
  "Double-parkin' a thought",
  "Ruminatin' on the stoop",
  "Cogitatin' over a bacon, egg and cheese",
  "Mullin' it over on the fire escape",
  "Foldin' a slice",
  "Stand clear of the closin' doors",
  "Grabbin' a bagel, one sec",
  "Jaywalkin' through the numbers",
  "Askin' the super",
  "Shooin' the pigeons",
  "Takin' the express, not the local",
  "Checkin' with the bodega cat",
  "Squeezin' onto the 6 train",
  "Chasin' Pizza Rat",
  "Movin' the car for alternate side",
];
let lastSaying = "";

function saying() {
  let next = lastSaying;
  while (next === lastSaying) next = SAYINGS[Math.floor(Math.random() * SAYINGS.length)];
  lastSaying = next;
  return next;
}

function add(kind, text) {
  document.getElementById("empty")?.remove();
  const div = document.createElement("div");
  div.className = `msg ${kind}`;
  div.textContent = text;
  if (kind === "user") {
    messages.appendChild(div);
  } else {
    const row = document.createElement("div");
    row.className = "row";
    const avatar = document.createElement("img");
    avatar.className = "avatar";
    avatar.src = "/static/dumpy.png";
    avatar.alt = "";
    row.append(avatar, div);
    messages.appendChild(row);
  }
  messages.scrollTop = messages.scrollHeight;
  return div;
}

async function ask(text) {
  busy = true;
  send.disabled = true;
  add("user", text);
  const bubble = add("bot", "");
  const row = bubble.parentElement;
  row.classList.add("thinking");
  const status = document.createElement("div");
  status.className = "status";
  status.setAttribute("aria-hidden", "true");
  status.textContent = saying();
  bubble.appendChild(status);
  let chatter = setInterval(() => { status.textContent = saying(); }, 2500);
  const quiet = () => {
    clearInterval(chatter);
    row.classList.remove("thinking");
  };
  let answer = "";
  try {
    const response = await fetch("/api/chat", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({message: text}),
    });
    if (response.status === 401) {
      unlocked = false;
      bubble.textContent = "Enter the PIN below, then ask me again.";
      showUnlock(true);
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
          clearInterval(chatter);
          chatter = setInterval(() => { status.textContent = saying(); }, 2500);
        } else if (event.type === "text") {
          quiet();
          answer += event.delta;
          bubble.textContent = answer;
        } else if (event.type === "replace") {
          answer = event.text;
          bubble.textContent = answer;
        } else if (event.type === "visual") {
          row.after(renderVisual(event.spec));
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
    quiet();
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
  if (unlocked === false) {
    showUnlock(true);
    return;
  }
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
  messages.appendChild(greeting.cloneNode(true));
  question.focus();
});

setInterval(() => {
  if (document.visibilityState === "visible") fetch("/api/heartbeat", {method: "POST"}).catch(() => {});
}, 30000);
