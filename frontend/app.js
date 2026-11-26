(() => {
  const els = {
    appShell: document.getElementById("app-shell"),
    backdropArt: document.getElementById("backdrop-art"),
    ambientBackdrop: document.getElementById("ambient-backdrop"),
    blePill: document.getElementById("ble-pill"),
    bleText: document.getElementById("ble-text"),
    zenToggleBtn: document.getElementById("zen-toggle-btn"),
    zenToggleLabel: document.getElementById("zen-toggle-label"),
    playerBadge: document.getElementById("player-badge"),
    playerBadgeText: document.getElementById("player-badge-text"),
    artworkImg: document.getElementById("artwork-img"),
    artworkPlaceholder: document.getElementById("artwork-placeholder"),
    trackTitle: document.getElementById("track-title"),
    trackArtist: document.getElementById("track-artist"),
    trackAlbum: document.getElementById("track-album"),
    progressFill: document.getElementById("progress-fill"),
    timeElapsed: document.getElementById("time-elapsed"),
    timeDuration: document.getElementById("time-duration"),
    activeHexPill: document.getElementById("active-hex-pill"),
    swatchGrid: document.getElementById("swatch-grid"),
    dockToggleBtn: document.getElementById("dock-toggle-btn"),
    dockBody: document.getElementById("dock-body"),
    dockSummary: document.getElementById("dock-summary"),
    outputOrb: document.getElementById("output-orb"),
    outputRgb: document.getElementById("output-rgb"),
    powerBtn: document.getElementById("power-btn"),
    powerLabel: document.getElementById("power-label"),
    autoSyncBtn: document.getElementById("auto-sync-btn"),
    brightnessSlider: document.getElementById("brightness-slider"),
    brightnessValue: document.getElementById("brightness-value"),
    saturationSlider: document.getElementById("saturation-slider"),
    saturationValue: document.getElementById("saturation-value"),
    customColorInput: document.getElementById("custom-color-input"),
    customColorHex: document.getElementById("custom-color-hex"),
    errorBanner: document.getElementById("error-banner"),
    lyricsScroller: document.getElementById("lyrics-scroller"),
    lyricsContainer: document.getElementById("lyrics-container"),
  };

  let currentState = null;
  let lastPaletteKey = "";
  let lastLyricsKey = "";
  let currentLyricsMeta = { synced: false, status: "not_found", lines: [] };
  let lyricLineNodes = [];
  let activeLineIndex = -1;
  let lastProgressSec = -1;

  const dragging = {
    brightness: false,
    saturation: false,
    color: false,
  };

  function debounce(fn, delayMs) {
    let timerId = null;
    return (...args) => {
      if (timerId !== null) {
        clearTimeout(timerId);
      }
      timerId = setTimeout(() => {
        timerId = null;
        fn(...args);
      }, delayMs);
    };
  }

  function hexToRgb(hex) {
    if (typeof hex !== "string") return [255, 160, 80];
    const clean = hex.replace("#", "").trim();
    if (!/^[0-9a-fA-F]{6}$/.test(clean)) return [255, 160, 80];
    return [
      parseInt(clean.slice(0, 2), 16),
      parseInt(clean.slice(2, 4), 16),
      parseInt(clean.slice(4, 6), 16),
    ];
  }

  function formatMs(ms) {
    if (typeof ms !== "number" || !Number.isFinite(ms) || ms < 0) return "0:00";
    const totalSec = Math.floor(ms / 1000);
    const min = Math.floor(totalSec / 60);
    const sec = totalSec % 60;
    return `${min}:${String(sec).padStart(2, "0")}`;
  }

  function showError(message) {
    if (!message) {
      els.errorBanner.classList.remove("is-visible");
      els.errorBanner.textContent = "";
      return;
    }
    els.errorBanner.textContent = message;
    els.errorBanner.classList.add("is-visible");
  }

  async function sendControl(payload) {
    try {
      const res = await fetch("/api/control", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      if (!res.ok) {
        throw new Error(`Control request failed (${res.status})`);
      }
      showError("");
    } catch (err) {
      showError(err.message || "Failed to reach controller backend.");
    }
  }

  const debouncedBrightness = debounce((val) => {
    sendControl({ brightness: val });
  }, 120);

  const debouncedSaturation = debounce((val) => {
    sendControl({ saturation_boost: Number((val / 100).toFixed(2)) });
  }, 120);

  const debouncedColor = debounce((hex) => {
    sendControl({ color: hex.toUpperCase() });
  }, 120);

  function renderAmbient(hex, rgb, power) {
    const safeHex = /^#[0-9a-fA-F]{6}$/.test(hex || "") ? hex.toUpperCase() : "#FFA050";
    const [r, g, b] = Array.isArray(rgb) && rgb.length === 3 ? rgb : hexToRgb(safeHex);

    document.documentElement.style.setProperty("--accent", safeHex);
    document.documentElement.style.setProperty("--accent-rgb", `${r}, ${g}, ${b}`);

    els.ambientBackdrop.style.background = [
      `radial-gradient(circle at 22% 24%, rgba(${r}, ${g}, ${b}, 0.34) 0%, rgba(${r}, ${g}, ${b}, 0.08) 38%, transparent 68%)`,
      `radial-gradient(circle at 78% 76%, rgba(${r}, ${g}, ${b}, 0.22) 0%, transparent 55%)`,
    ].join(", ");
    els.ambientBackdrop.classList.toggle("is-off", !power);

    els.outputOrb.style.backgroundColor = safeHex;
    els.outputOrb.style.boxShadow = power
      ? `0 0 14px rgba(${r}, ${g}, ${b}, 0.65)`
      : "none";
    els.outputOrb.classList.toggle("is-off", !power);

    els.activeHexPill.textContent = safeHex;
    els.outputRgb.textContent = `RGB(${r}, ${g}, ${b})`;
  }

  function renderBleStatus(status) {
    const normalized = status || "disconnected";
    els.blePill.dataset.status = normalized;
    if (normalized === "connected") {
      els.bleText.textContent = "MELK-OA10 42 · Connected";
    } else if (normalized === "reconnecting") {
      els.bleText.textContent = "MELK-OA10 42 · Reconnecting";
    } else {
      els.bleText.textContent = "MELK-OA10 42 · Disconnected";
    }
  }

  function renderTrack(track) {
    const t = track || {};
    const playerState = t.player_state || "stopped";
    els.playerBadge.dataset.state = playerState;

    if (playerState === "playing") {
      els.playerBadgeText.textContent = "Playing";
    } else if (playerState === "paused") {
      els.playerBadgeText.textContent = "Paused";
    } else {
      els.playerBadgeText.textContent = "Spotify Idle";
    }

    const hasTrack = Boolean(t.name) && playerState !== "stopped";
    els.trackTitle.textContent = hasTrack ? t.name : "Nothing playing on Spotify";
    els.trackArtist.textContent = hasTrack
      ? t.artist || "Unknown Artist"
      : "Start playback to sync ambient light & lyrics";
    els.trackAlbum.textContent = hasTrack ? t.album || "" : "";

    if (hasTrack && t.artwork_url) {
      if (els.artworkImg.getAttribute("src") !== t.artwork_url) {
        els.artworkImg.src = t.artwork_url;
        els.backdropArt.src = t.artwork_url;
      }
      els.artworkImg.hidden = false;
      els.artworkPlaceholder.hidden = true;
      els.backdropArt.hidden = false;
    } else {
      els.artworkImg.hidden = true;
      els.artworkImg.removeAttribute("src");
      els.artworkPlaceholder.hidden = false;
      els.backdropArt.hidden = true;
      els.backdropArt.removeAttribute("src");
    }

    const durationMs = typeof t.duration_ms === "number" ? t.duration_ms : 0;
    els.timeDuration.textContent = hasTrack && durationMs > 0 ? formatMs(durationMs) : "0:00";
  }

  function renderPalette(palette, selectedIndex) {
    const items = Array.isArray(palette) && palette.length > 0 ? palette.slice(0, 4) : [];
    const paletteKey = JSON.stringify({
      hexes: items.map((s) => (s.hex || "").toUpperCase()),
      selectedIndex,
    });
    if (paletteKey === lastPaletteKey) return;
    lastPaletteKey = paletteKey;

    els.swatchGrid.innerHTML = "";

    if (items.length === 0) {
      for (let i = 0; i < 4; i += 1) {
        const placeholder = document.createElement("div");
        placeholder.className = "swatch-pill is-placeholder mono";
        placeholder.innerHTML = `<span class="swatch-dot" style="background: rgba(255,255,255,0.12);"></span><span>#${i + 1}</span>`;
        els.swatchGrid.appendChild(placeholder);
      }
      return;
    }

    items.forEach((swatch, index) => {
      const hex = (swatch.hex || "#000000").toUpperCase();
      const isSelected = selectedIndex === index;

      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `swatch-pill mono${isSelected ? " is-selected" : ""}`;
      btn.setAttribute("aria-pressed", String(isSelected));
      btn.setAttribute("aria-label", `Select palette color ${hex}`);

      const dot = document.createElement("span");
      dot.className = "swatch-dot";
      dot.style.backgroundColor = hex;

      const label = document.createElement("span");
      label.textContent = hex;

      btn.appendChild(dot);
      btn.appendChild(label);

      btn.addEventListener("click", () => {
        if (currentState) {
          currentState.selected_swatch_index = index;
          currentState.active_hex = hex;
          currentState.active_rgb = swatch.rgb || hexToRgb(hex);
          currentState.auto_sync = false;
          renderState(currentState);
        }
        sendControl({ swatch_index: index });
      });

      els.swatchGrid.appendChild(btn);
    });
  }

  function renderLyrics(lyrics, track) {
    const t = track || {};
    const playerState = t.player_state || "stopped";
    const hasTrack = Boolean(t.name) && playerState !== "stopped";
    const l = lyrics || {};
    const status = hasTrack ? l.status || "not_found" : "idle";
    const synced = Boolean(l.synced) && status === "synced";
    const lines = Array.isArray(l.lines) ? l.lines : [];

    const lyricsKey = JSON.stringify({
      trackId: t.id || "",
      status,
      synced,
      count: lines.length,
      first: lines[0] ? lines[0].text : "",
      last: lines[lines.length - 1] ? lines[lines.length - 1].text : "",
    });

    if (lyricsKey === lastLyricsKey) return;
    lastLyricsKey = lyricsKey;
    currentLyricsMeta = { synced, status, lines };
    activeLineIndex = -1;
    lyricLineNodes = [];
    els.lyricsContainer.innerHTML = "";

    if (!hasTrack) {
      els.lyricsContainer.innerHTML = `
        <div class="lyrics-empty-state">
          <p class="lyrics-empty-title">Waiting for Spotify playback</p>
          <p class="lyrics-empty-sub">Play any track to illuminate the room and stream synced lyrics.</p>
        </div>
      `;
      return;
    }

    if (status === "instrumental") {
      els.lyricsContainer.innerHTML = `
        <div class="lyrics-empty-state">
          <p class="lyrics-empty-title">Instrumental</p>
          <p class="lyrics-empty-sub">Sit back and enjoy the ambient glow.</p>
        </div>
      `;
      return;
    }

    if (status === "not_found" || lines.length === 0) {
      els.lyricsContainer.innerHTML = `
        <div class="lyrics-empty-state">
          <p class="lyrics-empty-title">No lyrics available</p>
          <p class="lyrics-empty-sub">Ambient color sync remains active for this track.</p>
        </div>
      `;
      return;
    }

    const fragment = document.createDocumentFragment();
    lines.forEach((line, idx) => {
      const p = document.createElement("p");
      p.className = synced ? "lyric-line" : "lyric-line is-unsynced";
      p.textContent = line.text && line.text.trim() ? line.text : "•••";
      p.dataset.index = String(idx);

      if (synced) {
        p.addEventListener("click", () => {
          p.scrollIntoView({ behavior: "smooth", block: "center" });
        });
      }

      lyricLineNodes.push(p);
      fragment.appendChild(p);
    });

    els.lyricsContainer.appendChild(fragment);
    els.lyricsScroller.scrollTop = 0;
  }

  function renderState(state) {
    if (!state) return;
    currentState = state;

    renderBleStatus(state.ble_status);
    renderAmbient(state.active_hex, state.active_rgb, state.power);
    renderTrack(state.track);
    renderPalette(state.palette, state.selected_swatch_index);
    renderLyrics(state.lyrics, state.track);

    const powerOn = Boolean(state.power);
    els.powerBtn.setAttribute("aria-pressed", String(powerOn));
    els.powerLabel.textContent = powerOn ? "Power On" : "Power Off";

    const brightnessPct =
      typeof state.brightness === "number"
        ? Math.max(0, Math.min(100, Math.round(state.brightness)))
        : 100;
    els.dockSummary.textContent = `${powerOn ? "ON" : "OFF"} · ${brightnessPct}%`;

    const autoSync = Boolean(state.auto_sync);
    els.autoSyncBtn.setAttribute("aria-checked", String(autoSync));

    if (!dragging.brightness && typeof state.brightness === "number") {
      els.brightnessSlider.value = String(brightnessPct);
      els.brightnessValue.textContent = `${brightnessPct}%`;
    }

    if (!dragging.saturation && typeof state.saturation_boost === "number") {
      const satPct = Math.max(0, Math.min(100, Math.round(state.saturation_boost * 100)));
      els.saturationSlider.value = String(satPct);
      els.saturationValue.textContent = `${satPct}%`;
    }

    if (!dragging.color && typeof state.active_hex === "string") {
      const safeHex = /^#[0-9a-fA-F]{6}$/.test(state.active_hex)
        ? state.active_hex.toLowerCase()
        : "#ffa050";
      els.customColorInput.value = safeHex;
      els.customColorHex.textContent = safeHex.toUpperCase();
    }
  }

  // 60fps Clock: Progress Bar + Synced Lyrics Highlight & Auto-Center
  function tickPlaybackClock() {
    if (currentState && currentState.track) {
      const t = currentState.track;
      const playerState = t.player_state || "stopped";
      const hasTrack = Boolean(t.name) && playerState !== "stopped";
      const durationMs = typeof t.duration_ms === "number" && t.duration_ms > 0 ? t.duration_ms : 0;
      const basePos = typeof t.position_ms === "number" ? t.position_ms : 0;
      const rawUpdatedAt = typeof t.updated_at === "number" ? t.updated_at : Date.now();
      const updatedAtMs = rawUpdatedAt < 1e12 ? rawUpdatedAt * 1000 : rawUpdatedAt;

      let nowPos = basePos + (playerState === "playing" ? Math.max(0, Date.now() - updatedAtMs) : 0);
      if (durationMs > 0) {
        nowPos = Math.min(durationMs, Math.max(0, nowPos));
      } else {
        nowPos = Math.max(0, nowPos);
      }

      if (hasTrack && durationMs > 0) {
        const pct = (nowPos / durationMs) * 100;
        els.progressFill.style.width = `${pct.toFixed(2)}%`;
        const sec = Math.floor(nowPos / 1000);
        if (sec !== lastProgressSec) {
          lastProgressSec = sec;
          els.timeElapsed.textContent = formatMs(nowPos);
        }
      } else {
        els.progressFill.style.width = "0%";
        if (lastProgressSec !== 0) {
          lastProgressSec = 0;
          els.timeElapsed.textContent = "0:00";
        }
      }

      if (hasTrack && currentLyricsMeta.synced && lyricLineNodes.length > 0) {
        const lines = currentLyricsMeta.lines;
        let nextIdx = -1;
        for (let i = 0; i < lines.length; i += 1) {
          const lineTime = lines[i].time_ms;
          if (typeof lineTime === "number" && lineTime <= nowPos) {
            nextIdx = i;
          } else if (typeof lineTime === "number" && lineTime > nowPos) {
            break;
          }
        }

        if (nextIdx !== activeLineIndex) {
          activeLineIndex = nextIdx;
          for (let i = 0; i < lyricLineNodes.length; i += 1) {
            const node = lyricLineNodes[i];
            node.classList.toggle("is-active", i === activeLineIndex);
            node.classList.toggle("is-past", activeLineIndex >= 0 && i < activeLineIndex);
          }
          if (activeLineIndex >= 0 && lyricLineNodes[activeLineIndex]) {
            lyricLineNodes[activeLineIndex].scrollIntoView({
              behavior: "smooth",
              block: "center",
            });
          }
        }
      }
    }

    requestAnimationFrame(tickPlaybackClock);
  }

  // Zen Mode Toggle
  function toggleZenMode(forceState) {
    const current = els.appShell.dataset.zen === "true";
    const next = typeof forceState === "boolean" ? forceState : !current;
    els.appShell.dataset.zen = String(next);
    els.zenToggleBtn.setAttribute("aria-pressed", String(next));
    els.zenToggleLabel.textContent = next ? "Exit Zen" : "Zen Lyrics";

    if (activeLineIndex >= 0 && lyricLineNodes[activeLineIndex]) {
      requestAnimationFrame(() => {
        lyricLineNodes[activeLineIndex].scrollIntoView({
          behavior: "smooth",
          block: "center",
        });
      });
    }
  }

  els.zenToggleBtn.addEventListener("click", () => toggleZenMode());

  document.addEventListener("keydown", (e) => {
    const tag = e.target && e.target.tagName;
    if (tag === "INPUT" || tag === "TEXTAREA") return;
    if (e.key === "z" || e.key === "Z") {
      toggleZenMode();
    } else if (e.key === "Escape" && els.appShell.dataset.zen === "true") {
      toggleZenMode(false);
    }
  });

  // Collapsible Hardware Dock Toggle
  els.dockToggleBtn.addEventListener("click", () => {
    const expanded = els.dockToggleBtn.getAttribute("aria-expanded") === "true";
    const next = !expanded;
    els.dockToggleBtn.setAttribute("aria-expanded", String(next));
    els.dockBody.hidden = !next;
  });

  // Hardware Control Event Bindings
  els.powerBtn.addEventListener("click", () => {
    const nextPower = !(currentState && currentState.power);
    if (currentState) {
      currentState.power = nextPower;
      renderState(currentState);
    }
    sendControl({ power: nextPower });
  });

  els.autoSyncBtn.addEventListener("click", () => {
    const nextSync = !(currentState && currentState.auto_sync);
    if (currentState) {
      currentState.auto_sync = nextSync;
      renderState(currentState);
    }
    sendControl({ auto_sync: nextSync });
  });

  els.brightnessSlider.addEventListener("pointerdown", () => {
    dragging.brightness = true;
  });
  els.brightnessSlider.addEventListener("pointerup", () => {
    dragging.brightness = false;
  });
  els.brightnessSlider.addEventListener("input", (e) => {
    dragging.brightness = true;
    const val = Number(e.target.value);
    els.brightnessValue.textContent = `${val}%`;
    debouncedBrightness(val);
  });
  els.brightnessSlider.addEventListener("change", (e) => {
    dragging.brightness = false;
    const val = Number(e.target.value);
    els.brightnessValue.textContent = `${val}%`;
    debouncedBrightness(val);
  });

  els.saturationSlider.addEventListener("pointerdown", () => {
    dragging.saturation = true;
  });
  els.saturationSlider.addEventListener("pointerup", () => {
    dragging.saturation = false;
  });
  els.saturationSlider.addEventListener("input", (e) => {
    dragging.saturation = true;
    const val = Number(e.target.value);
    els.saturationValue.textContent = `${val}%`;
    debouncedSaturation(val);
  });
  els.saturationSlider.addEventListener("change", (e) => {
    dragging.saturation = false;
    const val = Number(e.target.value);
    els.saturationValue.textContent = `${val}%`;
    debouncedSaturation(val);
  });

  els.customColorInput.addEventListener("input", (e) => {
    dragging.color = true;
    const hex = e.target.value.toUpperCase();
    els.customColorHex.textContent = hex;
    renderAmbient(hex, hexToRgb(hex), currentState ? currentState.power : true);
    debouncedColor(hex);
  });
  els.customColorInput.addEventListener("change", (e) => {
    dragging.color = false;
    const hex = e.target.value.toUpperCase();
    els.customColorHex.textContent = hex;
    debouncedColor(hex);
  });

  // Initial status fetch + SSE stream
  async function fetchInitialStatus() {
    try {
      const res = await fetch("/api/status");
      if (!res.ok) throw new Error(`Status HTTP ${res.status}`);
      const data = await res.json();
      renderState(data);
      showError("");
    } catch (_) {
      showError("Waiting for backend connection...");
    }
  }

  function connectStream() {
    const source = new EventSource("/api/stream");
    source.onmessage = (event) => {
      try {
        const snapshot = JSON.parse(event.data);
        renderState(snapshot);
        showError("");
      } catch (_) {
        // Ignore malformed frames
      }
    };
    source.onerror = () => {
      // EventSource reconnects automatically; keep UI responsive
    };
  }

  fetchInitialStatus();
  connectStream();
  requestAnimationFrame(tickPlaybackClock);
})();
