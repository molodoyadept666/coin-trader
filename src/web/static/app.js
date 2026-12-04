const statusEl = document.getElementById("status");
const logEl = document.getElementById("log");
const buyBtn = document.getElementById("buy");
const sellBtn = document.getElementById("sell");

function log(text, cls = "") {
  const li = document.createElement("li");
  li.textContent = `${new Date().toLocaleTimeString()} ${text}`;
  if (cls) li.className = cls;
  logEl.prepend(li);
}

async function checkStatus() {
  try {
    const res = await fetch("/api/status");
    statusEl.textContent = res.ok ? "работает" : "ошибка";
    statusEl.className = res.ok ? "ok" : "err";
  } catch {
    statusEl.textContent = "нет связи";
    statusEl.className = "err";
  }
}

async function trade(action, button) {
  button.disabled = true;
  try {
    const res = await fetch(`/api/${action}`, { method: "POST" });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    log(`${action}: ${data.signature}`, "ok");
  } catch (err) {
    log(`${action}: ${err.message}`, "err");
  } finally {
    button.disabled = false;
  }
}

buyBtn.addEventListener("click", () => trade("buy", buyBtn));
sellBtn.addEventListener("click", () => trade("sell", sellBtn));

checkStatus();
