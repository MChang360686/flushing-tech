const DEFAULTS = { wpm: 300, fontSize: 42, orpColor: "#e63946", theme: "dark" };

const body       = document.body;
const themeToggle= document.getElementById("theme-toggle");
const wpmEl      = document.getElementById("wpm");
const wpmValEl   = document.getElementById("wpm-val");
const sizeEl     = document.getElementById("size");
const sizeValEl  = document.getElementById("size-val");
const colorEl    = document.getElementById("orp-color");
const colorValEl = document.getElementById("orp-color-val");

function applyTheme(t) {
  body.className = t;
  themeToggle.textContent = t === "dark" ? "☀️" : "🌙";
}

chrome.storage.sync.get(DEFAULTS, (s) => {
  applyTheme(s.theme || "dark");

  wpmEl.value = s.wpm;
  wpmValEl.textContent = s.wpm + " wpm";

  sizeEl.value = s.fontSize;
  sizeValEl.textContent = s.fontSize + "px";

  colorEl.value = s.orpColor;
  colorValEl.textContent = s.orpColor;
  colorValEl.style.color = s.orpColor;
});

themeToggle.addEventListener("click", () => {
  const next = body.classList.contains("dark") ? "light" : "dark";
  applyTheme(next);
  chrome.storage.sync.set({ theme: next });

  // Play sound when switching TO light mode
  if (next === "light") {
    const audio = new Audio(chrome.runtime.getURL("aargh0.ogg"));
    audio.play().catch(err => console.error("Audio play failed:", err));
  }
});

wpmEl.addEventListener("input", () => {
  wpmValEl.textContent = wpmEl.value + " wpm";
  chrome.storage.sync.set({ wpm: parseInt(wpmEl.value) });
});

sizeEl.addEventListener("input", () => {
  sizeValEl.textContent = sizeEl.value + "px";
  chrome.storage.sync.set({ fontSize: parseInt(sizeEl.value) });
});

colorEl.addEventListener("input", () => {
  colorValEl.textContent = colorEl.value;
  colorValEl.style.color = colorEl.value;
  chrome.storage.sync.set({ orpColor: colorEl.value });
});

document.getElementById("launch-btn").addEventListener("click", () => {
  const text = document.getElementById("manual-text").value.trim();
  if (!text) return;

  // Send the text to the active tab's content script
  chrome.tabs.query({ active: true, currentWindow: true }, (tabs) => {
    chrome.tabs.sendMessage(tabs[0].id, {
      action: "openReader",
      text: text
    });
    window.close(); // close the popup so the reader is visible
  });
});