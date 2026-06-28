(() => {
  // ── helpers ──────────────────────────────────────────────────────────────
  function getORP(word) {
    const clean = word.replace(/[^a-zA-Z0-9]/g, "");
    const len = clean.length;
    if (len <= 1) return 0;
    if (len <= 5) return 1;
    if (len <= 9) return 2;
    if (len <= 13) return 3;
    return 4;
  }

  function buildWordHTML(word, orpColor) {
    if (!word) return "";
    const orpIndex = getORP(word);
    const before  = word.slice(0, orpIndex);
    const orpChar = word.slice(orpIndex, orpIndex + 1);
    const after   = word.slice(orpIndex + 1);
    return (
      `<span class="sr-before">${escHtml(before)}</span>` +
      `<span class="sr-orp" style="color:${orpColor}">${escHtml(orpChar)}</span>` +
      `<span class="sr-after">${escHtml(after)}</span>`
    );
  }

  function escHtml(str) {
    return str.replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;");
  }

  // ── storage defaults ──────────────────────────────────────────────────────
  const DEFAULTS = { wpm: 300, fontSize: 42, orpColor: "#e63946", theme: "dark" };

  // ── themes ────────────────────────────────────────────────────────────────
  const THEMES = {
    dark: {
      overlay:   "rgba(0,0,0,.72)",
      modal:     "#1a1a2e",
      stage:     "#16213e",
      progTrack: "#0d1b2a",
      btn:       "#2d3748",
      btnText:   "#cbd5e0",
      label:     "#a0aec0",
      val:       "#e2e8f0",
      title:     "#a0aec0",
      counter:   "#4a5568",
      helpBg:    "#16213e",
      helpText:  "#a0aec0",
      helpStrong:"#e2e8f0",
      iconBtn:   "#718096",
      color:     "#eee",
    },
    light: {
      overlay:   "rgba(0,0,0,.45)",
      modal:     "#ffffff",
      stage:     "#f0f4f8",
      progTrack: "#e2e8f0",
      btn:       "#e2e8f0",
      btnText:   "#2d3748",
      label:     "#4a5568",
      val:       "#1a202c",
      title:     "#4a5568",
      counter:   "#a0aec0",
      helpBg:    "#f7fafc",
      helpText:  "#4a5568",
      helpStrong:"#1a202c",
      iconBtn:   "#718096",
      color:     "#1a202c",
    }
  };

  // ── main listener ─────────────────────────────────────────────────────────
  chrome.runtime.onMessage.addListener((msg) => {
    if (msg.action === "openReader") {
      chrome.storage.sync.get(DEFAULTS, (settings) => {
        openReader(msg.text, settings);
      });
    }
  });

  function openReader(fullText, settings) {
    if (document.getElementById("sr-overlay")) return;

    const words = fullText.split(/\s+/).filter(Boolean);
    let currentIndex = 0;
    let playing  = false;
    let timer    = null;
    let wpm      = settings.wpm;
    let fontSize = settings.fontSize;
    let orpColor = settings.orpColor;
    let theme    = settings.theme || "dark";

    // ── build overlay ─────────────────────────────────────────────────────
    const overlay = document.createElement("div");
    overlay.id = "sr-overlay";

    overlay.innerHTML = `
      <style>
        #sr-overlay {
          all: initial;
          position: fixed; inset: 0; z-index: 2147483647;
          display: flex; align-items: center; justify-content: center;
          font-family: 'Segoe UI', system-ui, sans-serif;
        }
        #sr-modal {
          border-radius: 16px; padding: 28px 32px 24px;
          min-width: 520px; max-width: 680px; width: 90vw;
          box-shadow: 0 24px 80px rgba(0,0,0,.5);
          display: flex; flex-direction: column; gap: 18px;
          position: relative;
        }
        #sr-header { display:flex; align-items:center; justify-content:space-between; }
        #sr-header-right { display:flex; gap:4px; align-items:center; }
        #sr-title { font-size:15px; font-weight:700; letter-spacing:.08em; text-transform:uppercase; }

        .sr-icon-btn {
          background:none; border:none; cursor:pointer;
          font-size:17px; padding:4px 8px; border-radius:6px;
          transition: color .2s, background .2s;
        }
        #sr-close:hover     { color:#e63946 !important; background:rgba(230,57,70,.12); }
        #sr-help-btn:hover  { color:#63b3ed !important; background:rgba(99,179,237,.12); }
        #sr-theme-btn:hover { color:#f6e05e !important; background:rgba(246,224,94,.12); }

        /* stage */
        #sr-stage {
          border-radius:12px; height:130px;
          display:flex; align-items:center; justify-content:center;
          position:relative; overflow:hidden;
        }
        #sr-stage::before {
          content:''; position:absolute; top:0; left:50%; transform:translateX(-50%);
          width:3px; height:12px; background:#e63946; border-radius:0 0 3px 3px; opacity:.7;
        }
        #sr-stage::after {
          content:''; position:absolute; bottom:0; left:50%; transform:translateX(-50%);
          width:3px; height:12px; background:#e63946; border-radius:3px 3px 0 0; opacity:.7;
        }
        #sr-word { font-weight:700; letter-spacing:.02em; display:flex; align-items:center; transition:opacity .08s; }
        #sr-word.flash { opacity:0; }
        .sr-orp { font-weight:900; }

        /* progress */
        #sr-prog-wrap { border-radius:99px; height:5px; }
        #sr-prog-bar  { height:5px; border-radius:99px; background:#e63946; width:0%; transition:width .15s; }

        /* controls */
        #sr-controls { display:flex; gap:10px; justify-content:center; flex-wrap:wrap; }
        .sr-btn {
          padding:9px 18px; border-radius:8px; border:none; cursor:pointer;
          font-size:14px; font-weight:600; transition:all .18s;
        }
        #sr-btn-play { background:#e63946; color:#fff; min-width:90px; }
        #sr-btn-play:hover { background:#c1121f; }
        .sr-btn-sec:hover { filter:brightness(1.15); }

        /* settings */
        #sr-settings { display:flex; flex-direction:column; gap:14px; }
        .sr-setting-row { display:flex; align-items:center; gap:12px; }
        .sr-label  { font-size:13px; min-width:90px; }
        .sr-slider { flex:1; accent-color:#e63946; cursor:pointer; }
        .sr-val    { font-size:13px; min-width:44px; text-align:right; }
        #sr-orp-color { width:36px; height:28px; border:none; border-radius:6px; cursor:pointer; background:none; padding:0; }

        /* help panel */
        #sr-help {
          display:none; border-radius:10px;
          padding:14px 16px; font-size:13px; line-height:1.7;
          position:relative;
        }
        #sr-help.visible { display:block; }
        #sr-help-close {
          position:absolute; top:8px; right:10px;
          background:none; border:none; cursor:pointer;
          font-size:15px; opacity:.5; transition:opacity .2s;
        }
        #sr-help-close:hover { opacity:1; }

        /* counter */
        #sr-progress-label { text-align:center; font-size:12px; }

        /* shortcuts hint */
        #sr-shortcuts {
          font-size:11px; text-align:center; opacity:.45; line-height:1.7;
        }
      </style>

      <div id="sr-modal">
        <div id="sr-header">
          <span id="sr-title">⚡ Speed Reader</span>
          <div id="sr-header-right">
            <button class="sr-icon-btn" id="sr-theme-btn" title="Toggle light/dark">☀️</button>
            <button class="sr-icon-btn" id="sr-help-btn"  title="Help">?</button>
            <button class="sr-icon-btn" id="sr-close"     title="Close (Esc)">✕</button>
          </div>
        </div>

        <div id="sr-help">
          <button id="sr-help-close" title="Close help">✕</button>
          <strong>RSVP – Rapid Serial Visual Presentation</strong><br>
          Words are shown one at a time so your eyes stay fixed, dramatically increasing reading speed.<br><br>
          <strong>ORP – Optimal Recognition Point</strong><br>
          The <span id="sr-help-orp-sample" style="font-weight:700;">highlighted letter</span> anchors where your brain recognises each word fastest. Keep it centred on the markers.<br><br>
          <strong>Tips:</strong> Start at 250–300 WPM and increase gradually.
        </div>

        <div id="sr-stage">
          <div id="sr-word">Ready</div>
        </div>

        <div id="sr-prog-wrap"><div id="sr-prog-bar"></div></div>

        <div id="sr-controls">
          <button class="sr-btn sr-btn-sec" id="sr-btn-restart">↺ Restart</button>
          <button class="sr-btn" id="sr-btn-play">▶ Play</button>
        </div>

        <div id="sr-settings">
          <div class="sr-setting-row">
            <span class="sr-label">Speed</span>
            <input type="range" class="sr-slider" id="sr-wpm" min="50" max="1000" step="10" value="${wpm}">
            <span class="sr-val" id="sr-wpm-val">${wpm} wpm</span>
          </div>
          <div class="sr-setting-row">
            <span class="sr-label">Text Size</span>
            <input type="range" class="sr-slider" id="sr-size" min="18" max="80" step="2" value="${fontSize}">
            <span class="sr-val" id="sr-size-val">${fontSize}px</span>
          </div>
          <div class="sr-setting-row">
            <span class="sr-label">ORP Color</span>
            <input type="color" id="sr-orp-color" value="${orpColor}" title="ORP highlight colour">
            <span class="sr-val" id="sr-orp-color-val">${orpColor}</span>
          </div>
        </div>

        <div id="sr-progress-label">
          Word <span id="sr-cur">0</span> of ${words.length}
        </div>

        <div id="sr-shortcuts">
          Space = play/pause &nbsp;·&nbsp; Esc = close &nbsp;·&nbsp;
          A/S = font − /+ &nbsp;·&nbsp; D/F = ←10 / →10 words
        </div>
      </div>
    `;

    document.body.appendChild(overlay);

    // ── element refs ──────────────────────────────────────────────────────
    const modal       = overlay.querySelector("#sr-modal");
    const wordEl      = overlay.querySelector("#sr-word");
    const playBtn     = overlay.querySelector("#sr-btn-play");
    const restartBtn  = overlay.querySelector("#sr-btn-restart");
    const closeBtn    = overlay.querySelector("#sr-close");
    const helpBtn     = overlay.querySelector("#sr-help-btn");
    const helpPanel   = overlay.querySelector("#sr-help");
    const helpCloseBtn= overlay.querySelector("#sr-help-close");
    const themeBtn    = overlay.querySelector("#sr-theme-btn");
    const progBar     = overlay.querySelector("#sr-prog-bar");
    const progTrack   = overlay.querySelector("#sr-prog-wrap");
    const curEl       = overlay.querySelector("#sr-cur");
    const wpmSlider   = overlay.querySelector("#sr-wpm");
    const wpmVal      = overlay.querySelector("#sr-wpm-val");
    const sizeSlider  = overlay.querySelector("#sr-size");
    const sizeVal     = overlay.querySelector("#sr-size-val");
    const colorPick   = overlay.querySelector("#sr-orp-color");
    const colorVal    = overlay.querySelector("#sr-orp-color-val");
    const helpOrpSamp = overlay.querySelector("#sr-help-orp-sample");
    const shortcutEl  = overlay.querySelector("#sr-shortcuts");
    const settingLabels = overlay.querySelectorAll(".sr-label");
    const settingVals   = overlay.querySelectorAll(".sr-val");
    const secBtns       = overlay.querySelectorAll(".sr-btn-sec");
    const titleEl       = overlay.querySelector("#sr-title");
    const counterEl     = overlay.querySelector("#sr-progress-label");
    const iconBtns      = overlay.querySelectorAll(".sr-icon-btn");

    // ── apply theme ───────────────────────────────────────────────────────
    function applyTheme(t) {
      const T = THEMES[t];
      overlay.style.background         = T.overlay;
      modal.style.background           = T.modal;
      modal.style.color                = T.color;
      overlay.querySelector("#sr-stage").style.background = T.stage;
      progTrack.style.background       = T.progTrack;
      titleEl.style.color              = T.title;
      counterEl.style.color            = T.counter;
      shortcutEl.style.color           = T.label;
      helpPanel.style.background       = T.helpBg;
      helpPanel.style.color            = T.helpText;
      helpPanel.querySelectorAll("strong").forEach(s => s.style.color = T.helpStrong);
      settingLabels.forEach(l => l.style.color = T.label);
      settingVals.forEach(v  => v.style.color  = T.val);
      secBtns.forEach(b => {
        b.style.background = T.btn;
        b.style.color      = T.btnText;
      });
      iconBtns.forEach(b => b.style.color = T.iconBtn);
      themeBtn.textContent = t === "dark" ? "☀️" : "🌙";
      helpOrpSamp.style.color = orpColor;
    }

    applyTheme(theme);

    // ── render word ───────────────────────────────────────────────────────
    function showWord(idx) {
      if (idx >= words.length) {
        stopPlayback();
        wordEl.innerHTML = `<span style="color:#68d391;font-size:${fontSize * .6}px">✓ Done!</span>`;
        curEl.textContent = words.length;
        progBar.style.width = "100%";
        return;
      }
      wordEl.style.fontSize = fontSize + "px";
      wordEl.innerHTML = buildWordHTML(words[idx], orpColor);
      curEl.textContent = idx + 1;
      progBar.style.width = ((idx + 1) / words.length * 100) + "%";
    }

    function flashWord(idx) {
      wordEl.classList.add("flash");
      requestAnimationFrame(() => requestAnimationFrame(() => {
        wordEl.classList.remove("flash");
        showWord(idx);
      }));
    }

    // ── playback ──────────────────────────────────────────────────────────
    function startPlayback() {
      if (currentIndex >= words.length) currentIndex = 0;
      playing = true;
      playBtn.textContent = "⏸ Pause";
      tick();
    }

    function tick() {
      if (!playing) return;
      flashWord(currentIndex);
      currentIndex++;
      timer = setTimeout(tick, 60000 / wpm);
    }

    function stopPlayback() {
      playing = false;
      clearTimeout(timer);
      playBtn.textContent = "▶ Play";
    }

    function togglePlay() { playing ? stopPlayback() : startPlayback(); }

    function restart() { stopPlayback(); currentIndex = 0; showWord(0); }

    function close() { stopPlayback(); overlay.remove(); }

    // ── font size helpers ─────────────────────────────────────────────────
    function changeFontSize(delta) {
      fontSize = Math.min(80, Math.max(18, fontSize + delta));
      sizeSlider.value = fontSize;
      sizeVal.textContent = fontSize + "px";
      wordEl.style.fontSize = fontSize + "px";
      // re-render current word at new size (without advancing)
      const displayIdx = Math.max(0, currentIndex - (playing ? 1 : 0));
      showWord(displayIdx);
      chrome.storage.sync.set({ fontSize });
    }

    // ── skip helpers ──────────────────────────────────────────────────────
    function skipWords(delta) {
      const wasPlaying = playing;
      stopPlayback();
      currentIndex = Math.min(words.length - 1, Math.max(0, currentIndex + delta));
      showWord(currentIndex);
      if (wasPlaying) startPlayback();
    }

    // ── init ──────────────────────────────────────────────────────────────
    showWord(0);

    // ── event listeners ───────────────────────────────────────────────────
    playBtn.addEventListener("click", togglePlay);
    restartBtn.addEventListener("click", restart);
    closeBtn.addEventListener("click", close);

    helpBtn.addEventListener("click", () => helpPanel.classList.toggle("visible"));
    helpCloseBtn.addEventListener("click", () => helpPanel.classList.remove("visible"));

    themeBtn.addEventListener("click", () => {
      theme = theme === "dark" ? "light" : "dark";
      applyTheme(theme);
      chrome.storage.sync.set({ theme });

      if (theme === "light") {
        const audio = new Audio(chrome.runtime.getURL("aargh0.ogg"));
        audio.play().catch(err => console.error("Audio error:", err));
      }
    });

    overlay.addEventListener("click", (e) => { if (e.target === overlay) close(); });

    // Keyboard shortcuts
    document.addEventListener("keydown", onKey);
    function onKey(e) {
      if (!document.getElementById("sr-overlay")) {
        document.removeEventListener("keydown", onKey);
        return;
      }
      // Don't intercept when user is typing in an input
      if (e.target.tagName === "INPUT") return;

      switch (e.key) {
        case "Escape": close(); break;
        case " ":      e.preventDefault(); togglePlay(); break;
        case "a": case "A": changeFontSize(-8); break;
        case "s": case "S": changeFontSize(+8); break;
        case "d": case "D": skipWords(-10); break;
        case "f": case "F": skipWords(+10); break;
      }
    }

    // WPM slider
    wpmSlider.addEventListener("input", () => {
      wpm = parseInt(wpmSlider.value, 10);
      wpmVal.textContent = wpm + " wpm";
      chrome.storage.sync.set({ wpm });
    });

    // Font size slider
    sizeSlider.addEventListener("input", () => {
      fontSize = parseInt(sizeSlider.value, 10);
      sizeVal.textContent = fontSize + "px";
      wordEl.style.fontSize = fontSize + "px";
      chrome.storage.sync.set({ fontSize });
    });

    // ORP color picker
    colorPick.addEventListener("input", () => {
      orpColor = colorPick.value;
      colorVal.textContent = orpColor;
      colorVal.style.color = orpColor;
      helpOrpSamp.style.color = orpColor;
      const displayIdx = Math.max(0, currentIndex - (playing ? 1 : 0));
      showWord(displayIdx);
      chrome.storage.sync.set({ orpColor });
    });
  }
})();
