(() => {
  const VALID_STYLES = new Set(["kinetic", "codestyle", "constellation", "messages"]);
  const VALID_FONTS = new Set(["sans", "serif", "mono"]);
  const VALID_AESTHETICS = new Set(["album", "white"]);
  const VALID_MOTIONS = new Set(["static", "gradient_drift", "beat_sync"]);
  const VALID_SWATCH_TARGETS = new Set(["primary", "secondary"]);

  const els = {
    appShell: document.getElementById("app-shell"),
    backdropArt: document.getElementById("backdrop-art"),
    ambientBackdrop: document.getElementById("ambient-backdrop"),
    blePill: document.getElementById("ble-pill"),
    bleText: document.getElementById("ble-text"),
    zenToggleBtn: document.getElementById("zen-toggle-btn"),
    zenToggleLabel: document.getElementById("zen-toggle-label"),
    minimalToggleBtn: document.getElementById("minimal-toggle-btn"),
    minimalExitPill: document.getElementById("minimal-exit-pill"),
    playerBadge: document.getElementById("player-badge"),
    playerBadgeText: document.getElementById("player-badge-text"),
    artworkFrame: document.getElementById("artwork-frame"),
    artworkImg: document.getElementById("artwork-img"),
    artworkPlaceholder: document.getElementById("artwork-placeholder"),
    trackTitle: document.getElementById("track-title"),
    trackArtist: document.getElementById("track-artist"),
    trackAlbum: document.getElementById("track-album"),
    progressFill: document.getElementById("progress-fill"),
    timeElapsed: document.getElementById("time-elapsed"),
    timeDuration: document.getElementById("time-duration"),
    prevTrackBtn: document.getElementById("prev-track-btn"),
    playPauseBtn: document.getElementById("play-pause-btn"),
    playIcon: document.getElementById("play-icon"),
    pauseIcon: document.getElementById("pause-icon"),
    nextTrackBtn: document.getElementById("next-track-btn"),
    activeHexPill: document.getElementById("active-hex-pill"),
    swatchGrid: document.getElementById("swatch-grid"),
    swatchTargetBtns: Array.from(document.querySelectorAll("[data-swatch-target]")),
    dockToggleBtn: document.getElementById("dock-toggle-btn"),
    dockBody: document.getElementById("dock-body"),
    dockSummary: document.getElementById("dock-summary"),
    outputOrb: document.getElementById("output-orb"),
    outputRgb: document.getElementById("output-rgb"),
    powerBtn: document.getElementById("power-btn"),
    powerLabel: document.getElementById("power-label"),
    scanBleBtn: document.getElementById("scan-ble-btn"),
    bleDeviceSelect: document.getElementById("ble-device-select"),
    wledHostInput: document.getElementById("wled-host-input"),
    wledConnectBtn: document.getElementById("wled-connect-btn"),
    wledStatusBadge: document.getElementById("wled-status-badge"),
    sourceModeBtns: Array.from(document.querySelectorAll("[data-source-mode]")),
    sckSourceSelect: document.getElementById("sck-source-select"),
    sckRefreshBtn: document.getElementById("sck-refresh-btn"),
    sckPermissionHint: document.getElementById("sck-permission-hint"),
    effectModeSelect: document.getElementById("effect-mode-select"),
    effectSpeedSlider: document.getElementById("effect-speed-slider"),
    effectSpeedValue: document.getElementById("effect-speed-value"),
    bleRawInput: document.getElementById("ble-raw-input"),
    bleRawSend: document.getElementById("ble-raw-send"),
    bleRawStatus: document.getElementById("ble-raw-status"),
    edgeGlowBtn: document.getElementById("edge-glow-btn"),
    edgeGlowStateLabel: document.getElementById("edge-glow-state-label"),
    edgeStyleBtns: Array.from(document.querySelectorAll("[data-edge-style]")),
    edgeThicknessSlider: document.getElementById("edge-thickness-slider"),
    edgeThicknessValue: document.getElementById("edge-thickness-value"),
    edgeOpacitySlider: document.getElementById("edge-opacity-slider"),
    edgeOpacityValue: document.getElementById("edge-opacity-value"),
    reconnectBtn: document.getElementById("reconnect-btn"),
    autoSyncBtn: document.getElementById("auto-sync-btn"),
    brightnessSlider: document.getElementById("brightness-slider"),
    brightnessValue: document.getElementById("brightness-value"),
    saturationSlider: document.getElementById("saturation-slider"),
    saturationValue: document.getElementById("saturation-value"),
    motionBtns: Array.from(document.querySelectorAll("[data-motion-choice]")),
    motionQuickPill: document.getElementById("motion-quick-pill"),
    driftSpeedSlider: document.getElementById("drift-speed-slider"),
    driftSpeedValue: document.getElementById("drift-speed-value"),
    customColorInput: document.getElementById("custom-color-input"),
    customColorHex: document.getElementById("custom-color-hex"),
    errorBanner: document.getElementById("error-banner"),
    lyricsScroller: document.getElementById("lyrics-scroller"),
    lyricsContainer: document.getElementById("lyrics-container"),
    // Verci toolbar controls
    styleBtns: Array.from(document.querySelectorAll("[data-style-choice]")),
    fontBtns: Array.from(document.querySelectorAll("[data-font-choice]")),
    aestheticBtns: Array.from(document.querySelectorAll("[data-aesthetic-choice]")),
    sizeDecBtn: document.getElementById("size-dec-btn"),
    sizeIncBtn: document.getElementById("size-inc-btn"),
    sizeValue: document.getElementById("size-value"),
    nudgeBackBtn: document.getElementById("nudge-back-btn"),
    nudgeResetBtn: document.getElementById("nudge-reset-btn"),
    nudgeFwdBtn: document.getElementById("nudge-fwd-btn"),
    // Zen hardware pill controls
    zenHwPill: document.getElementById("zen-hardware-pill"),
    zenHwToggle: document.getElementById("zen-hw-toggle"),
    zenHwPopover: document.getElementById("zen-hw-popover"),
    zenOutputOrb: document.getElementById("zen-output-orb"),
    zenHwSummary: document.getElementById("zen-hw-summary"),
    zenPowerBtn: document.getElementById("zen-power-btn"),
    zenPowerLabel: document.getElementById("zen-power-label"),
    zenAutoSyncBtn: document.getElementById("zen-auto-sync-btn"),
    zenBrightnessSlider: document.getElementById("zen-brightness-slider"),
    zenBrightnessValue: document.getElementById("zen-brightness-value"),
  };

  let currentState = null;
  let lastPaletteKey = "";
  let lastLyricsKey = "";
  let currentLyricsMeta = { synced: false, status: "not_found", lines: [] };
  let lyricLineEntries = [];
  let activeLineIndex = -1;
  let lastProgressSec = -1;

  let lyricStyle = "kinetic";
  let lyricOffsetMs = 0;
  let lyricScalePct = loadSavedScale();
  let lyricFont = loadSavedChoice("melk_lyric_font", VALID_FONTS, "sans");
  let aestheticMode = loadSavedChoice("melk_aesthetic", VALID_AESTHETICS, "album");
  let swatchTarget = "primary";

  const dragging = {
    brightness: false,
    saturation: false,
    driftSpeed: false,
    color: false,
  };

  function loadSavedScale() {
    try {
      const raw = Number(localStorage.getItem("melk_lyric_scale"));
      if (Number.isFinite(raw) && raw >= 80 && raw <= 140) {
        return Math.round(raw / 10) * 10;
      }
    } catch (_) {
      // Ignore storage errors
    }
    return 100;
  }

  function loadSavedChoice(key, validSet, fallback) {
    try {
      const val = localStorage.getItem(key);
      if (val && validSet.has(val)) return val;
    } catch (_) {
      // Ignore storage errors
    }
    return fallback;
  }

  function saveChoice(key, val) {
    try {
      localStorage.setItem(key, String(val));
    } catch (_) {
      // Ignore storage errors
    }
  }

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

  function formatOffsetMs(ms) {
    const sec = (typeof ms === "number" && Number.isFinite(ms) ? ms : 0) / 1000;
    if (Math.abs(sec) < 0.05) return "0.0s";
    const sign = sec > 0 ? "+" : "";
    return `${sign}${sec.toFixed(1)}s`;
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

  const debouncedDriftSpeed = debounce((val) => {
    sendControl({ drift_speed_ms: val });
  }, 120);

  const debouncedColor = debounce((hex) => {
    sendControl({ color: hex.toUpperCase() });
  }, 120);

  function clampDriftSpeedMs(ms) {
    const raw = typeof ms === "number" && Number.isFinite(ms) ? ms : 6000;
    return Math.max(2000, Math.min(12000, Math.round(raw / 250) * 250));
  }

  function formatDriftSpeedMs(ms) {
    return `${(clampDriftSpeedMs(ms) / 1000).toFixed(1)}s`;
  }

  function applySwatchTarget(target) {
    const next = VALID_SWATCH_TARGETS.has(target) ? target : "primary";
    swatchTarget = next;
    els.swatchTargetBtns.forEach((btn) => {
      const active = btn.dataset.swatchTarget === next;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-pressed", String(active));
    });
  }

  const MOTION_LABELS = {
    static: "Static",
    gradient_drift: "2-Color Drift",
    beat_sync: "Beat Sync",
  };
  const MOTION_CYCLE = ["gradient_drift", "beat_sync", "static"];

  function applyLightMotion(motion) {
    const next = VALID_MOTIONS.has(motion) ? motion : "static";
    if (els.motionQuickPill) {
    els.motionQuickPill.addEventListener("click", () => {
      const cur = (currentState && currentState.light_motion) || "static";
      const idx = MOTION_CYCLE.indexOf(cur);
      const next = MOTION_CYCLE[(idx + 1) % MOTION_CYCLE.length];
      applyLightMotion(next);
      if (currentState) {
        currentState.light_motion = next;
      }
      sendControl({ light_motion: next });
    });
  }

  els.motionBtns.forEach((btn) => {
      const active = btn.dataset.motionChoice === next;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-pressed", String(active));
    });
    if (els.motionQuickPill) {
      els.motionQuickPill.textContent = MOTION_LABELS[next] || "Static";
    }
  }

  // ==========================================================================
  // Verci Stage Controls (Style, Font, Size, Aesthetic, Timing Offset)
  // ==========================================================================
  function applyFont(font) {
    const next = VALID_FONTS.has(font) ? font : "sans";
    lyricFont = next;
    els.appShell.dataset.lyricFont = next;
    saveChoice("melk_lyric_font", next);
    els.fontBtns.forEach((btn) => {
      const active = btn.dataset.fontChoice === next;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-pressed", String(active));
    });
    if (lyricStyle === "constellation") {
      requestAnimationFrame(measureAllConstellations);
    }
  }

  function applyScale(pct) {
    const clamped = Math.max(80, Math.min(140, Math.round(pct / 10) * 10));
    lyricScalePct = clamped;
    document.documentElement.style.setProperty("--lyric-scale", String(clamped / 100));
    els.sizeValue.textContent = `${clamped}%`;
    saveChoice("melk_lyric_scale", clamped);
    if (lyricStyle === "constellation") {
      requestAnimationFrame(measureAllConstellations);
    }
  }

  function applyAesthetic(mode) {
    const next = VALID_AESTHETICS.has(mode) ? mode : "album";
    aestheticMode = next;
    els.appShell.dataset.aesthetic = next;
    saveChoice("melk_aesthetic", next);
    els.aestheticBtns.forEach((btn) => {
      const active = btn.dataset.aestheticChoice === next;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-pressed", String(active));
    });
  }

  function applyOffsetReadout(offsetMs) {
    lyricOffsetMs = typeof offsetMs === "number" && Number.isFinite(offsetMs) ? Math.round(offsetMs) : 0;
    els.nudgeResetBtn.textContent = formatOffsetMs(lyricOffsetMs);
    els.nudgeResetBtn.classList.toggle("is-offset", lyricOffsetMs !== 0);
  }

  function applyLyricStyle(style) {
    const next = VALID_STYLES.has(style) ? style : "kinetic";
    const changed = next !== lyricStyle;
    lyricStyle = next;
    els.appShell.dataset.lyricStyle = next;
    els.styleBtns.forEach((btn) => {
      const active = btn.dataset.styleChoice === next;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-pressed", String(active));
    });
    if (changed) {
      lastLyricsKey = "";
      if (currentState) {
        renderLyrics(currentState.lyrics, currentState.track);
      }
    }
  }

  // ==========================================================================
  // Hardware & Track Renderers
  // ==========================================================================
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

    const orbShadow = power ? `0 0 14px rgba(${r}, ${g}, ${b}, 0.65)` : "none";
    [els.outputOrb, els.zenOutputOrb].forEach((orb) => {
      if (!orb) return;
      orb.style.backgroundColor = safeHex;
      orb.style.boxShadow = orbShadow;
      orb.classList.toggle("is-off", !power);
    });

    els.activeHexPill.textContent = safeHex;
    els.outputRgb.textContent = `RGB(${r}, ${g}, ${b})`;
  }

  let discoveredBleDevices = [];

  function renderBleDeviceSelect(bleEnabled, selectedDevice) {
    if (!els.bleDeviceSelect) return;
    const byUuid = new Map();
    discoveredBleDevices.forEach((d) => {
      if (d && d.uuid) byUuid.set(d.uuid, d);
    });
    if (selectedDevice && selectedDevice.uuid && !byUuid.has(selectedDevice.uuid)) {
      byUuid.set(selectedDevice.uuid, {
        uuid: selectedDevice.uuid,
        name: selectedDevice.name || "Saved BLE Light",
      });
    }

    const activeUuid = bleEnabled && selectedDevice && selectedDevice.uuid ? selectedDevice.uuid : "";
    const options = [{ uuid: "", label: "Disconnect / Visualizer Only" }];
    byUuid.forEach((d) => {
      const rssiSuffix = typeof d.rssi === "number" ? ` (${d.rssi} dBm)` : "";
      options.push({ uuid: d.uuid, label: `${d.name || d.uuid}${rssiSuffix}` });
    });

    const sig = options.map((o) => `${o.uuid}:${o.label}`).join("|");
    if (els.bleDeviceSelect.dataset.sig !== sig) {
      els.bleDeviceSelect.innerHTML = "";
      options.forEach((o) => {
        const opt = document.createElement("option");
        opt.value = o.uuid;
        opt.textContent = o.label;
        els.bleDeviceSelect.appendChild(opt);
      });
      els.bleDeviceSelect.dataset.sig = sig;
    }
    if (els.bleDeviceSelect.value !== activeUuid) {
      els.bleDeviceSelect.value = activeUuid;
    }
  }

  function renderBleStatus(status, detail, bleEnabled, selectedDevice, wledState) {
    const enabled = Boolean(bleEnabled && selectedDevice && selectedDevice.uuid);
    renderBleDeviceSelect(enabled, selectedDevice);
    if (els.reconnectBtn) {
      els.reconnectBtn.disabled = !enabled;
    }

    const wledEnabled = Boolean(wledState && wledState.enabled && wledState.host);
    if (els.wledHostInput && document.activeElement !== els.wledHostInput && wledState && wledState.host) {
      els.wledHostInput.value = wledState.host;
    }
    if (els.wledStatusBadge) {
      els.wledStatusBadge.textContent = wledEnabled
        ? (wledState.status === "connected" ? "Connected" : wledState.status === "error" ? "Unreachable" : "Connecting")
        : "Off";
    }
    if (els.wledConnectBtn) {
      els.wledConnectBtn.textContent = wledEnabled ? "Disconnect" : "Connect";
    }

    if (!enabled) {
      if (wledEnabled && wledState.status === "connected") {
        els.blePill.dataset.status = "connected";
        els.bleText.textContent = wledState.detail || `WLED · ${wledState.host}`;
        return;
      }
      if (wledEnabled && wledState.status === "error") {
        els.blePill.dataset.status = "disconnected";
        els.bleText.textContent = wledState.detail || `WLED Unreachable`;
        return;
      }
      els.blePill.dataset.status = "visualizer_only";
      els.bleText.textContent = "Visualizer Only";
      return;
    }

    const devName = selectedDevice.name || "BLE Light";
    const normalized = status || "disconnected";
    els.blePill.dataset.status = normalized;
    if (normalized === "connected") {
      els.bleText.textContent = detail || `${devName} · Connected`;
    } else if (normalized === "scanning") {
      els.bleText.textContent = detail || `${devName} · Scanning…`;
    } else if (normalized === "bt_off") {
      els.bleText.textContent = detail || "Bluetooth Off";
    } else if (normalized === "reconnecting") {
      els.bleText.textContent = detail || `${devName} · Reconnecting`;
    } else {
      els.bleText.textContent = detail || `${devName} · Disconnected`;
    }
  }

  function renderTrack(track) {
    const t = track || {};
    const playerState = t.player_state || "stopped";
    const appName = t.app_name ? String(t.app_name).trim() : "";
    els.playerBadge.dataset.state = playerState;

    if (playerState === "playing") {
      els.playerBadgeText.textContent = appName ? `Playing · ${appName}` : "Playing";
    } else if (playerState === "paused") {
      els.playerBadgeText.textContent = appName ? `Paused · ${appName}` : "Paused";
    } else {
      els.playerBadgeText.textContent = "Media Idle";
    }

    const hasTrack = Boolean(t.name) && playerState !== "stopped";
    els.trackTitle.textContent = hasTrack ? t.name : "Nothing playing";
    els.trackArtist.textContent = hasTrack
      ? t.artist || "Unknown Artist"
      : "Play music in Spotify, Apple Music, or browser to sync";
    els.trackAlbum.textContent = hasTrack ? t.album || "" : "";

    if (els.artworkFrame) {
      els.artworkFrame.hidden = !hasTrack;
    }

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

    const isPlaying = playerState === "playing";
    if (els.playIcon && els.pauseIcon && els.playPauseBtn) {
      els.playIcon.hidden = isPlaying;
      els.pauseIcon.hidden = !isPlaying;
      els.playPauseBtn.setAttribute("aria-label", isPlaying ? "Pause" : "Play");
    }
  }

  function renderPalette(palette, selectedIndex, secondaryIndex) {
    const items = Array.isArray(palette) && palette.length > 0 ? palette.slice(0, 4) : [];
    const paletteKey = JSON.stringify({
      hexes: items.map((s) => (s.hex || "").toUpperCase()),
      selectedIndex,
      secondaryIndex,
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
      const isPrimary = selectedIndex === index;
      const isSecondary = secondaryIndex === index;

      const btn = document.createElement("button");
      btn.type = "button";
      const classes = ["swatch-pill", "mono"];
      if (isPrimary) classes.push("is-selected", "is-primary");
      if (isSecondary) classes.push("is-secondary");
      btn.className = classes.join(" ");
      btn.setAttribute("aria-pressed", String(isPrimary || isSecondary));

      const roleParts = [];
      if (isPrimary) roleParts.push("Primary");
      if (isSecondary) roleParts.push("Secondary");
      const roleSuffix = roleParts.length > 0 ? ` (${roleParts.join(" & ")})` : "";
      btn.setAttribute("aria-label", `Select palette color ${hex}${roleSuffix}`);

      const dot = document.createElement("span");
      dot.className = "swatch-dot";
      dot.style.backgroundColor = hex;

      const label = document.createElement("span");
      label.textContent = hex;

      btn.appendChild(dot);
      btn.appendChild(label);

      if (isPrimary || isSecondary) {
        const badge = document.createElement("span");
        badge.className = `swatch-badge mono ${isPrimary ? "is-primary" : "is-secondary"}`;
        badge.textContent = isPrimary && isSecondary ? "1°·2°" : isPrimary ? "1°" : "2°";
        badge.setAttribute("aria-hidden", "true");
        btn.appendChild(badge);
      }

      btn.addEventListener("click", (e) => {
        const useSecondary = e.shiftKey || swatchTarget === "secondary";
        if (useSecondary) {
          if (currentState) {
            currentState.secondary_swatch_index = index;
            currentState.secondary_hex = hex;
            renderState(currentState);
          }
          sendControl({ secondary_swatch_index: index });
          return;
        }

        if (currentState) {
          currentState.selected_swatch_index = index;
          currentState.primary_hex = hex;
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

  // ==========================================================================
  // Lyrics Stage Builders (4 Visual Modes)
  // ==========================================================================
  function normalizeLineWords(line, nextLineTimeMs) {
    const rawText = typeof line.text === "string" && line.text.trim() ? line.text.trim() : "•••";
    const startMs = typeof line.time_ms === "number" ? line.time_ms : 0;
    const endMs =
      typeof line.end_ms === "number" && line.end_ms > startMs
        ? line.end_ms
        : typeof nextLineTimeMs === "number" && nextLineTimeMs > startMs
          ? nextLineTimeMs
          : startMs + 3000;

    if (Array.isArray(line.words) && line.words.length > 0) {
      return {
        text: rawText,
        startMs,
        endMs,
        words: line.words.map((w, idx) => {
          const wStart = typeof w.start_ms === "number" ? w.start_ms : startMs;
          const wEnd = typeof w.end_ms === "number" ? w.end_ms : endMs;
          return {
            word: typeof w.word === "string" ? w.word : "",
            startMs: wStart,
            endMs: wEnd,
            idx,
          };
        }),
      };
    }

    // Fallback: synthesize even word timings if backend hasn't provided words
    const tokens = rawText.split(/\s+/).filter(Boolean);
    const span = Math.max(200, endMs - startMs);
    const step = span / Math.max(1, tokens.length);
    return {
      text: rawText,
      startMs,
      endMs,
      words: tokens.map((word, idx) => ({
        word,
        startMs: Math.round(startMs + idx * step),
        endMs: Math.round(startMs + (idx + 1) * step),
        idx,
      })),
    };
  }

  function buildWordSpans(parent, words) {
    const wordNodes = [];
    words.forEach((w, idx) => {
      if (idx > 0) {
        parent.appendChild(document.createTextNode(" "));
      }
      const span = document.createElement("span");
      span.className = "lyric-word";
      span.textContent = w.word;
      parent.appendChild(span);
      wordNodes.push({ node: span, startMs: w.startMs, endMs: w.endMs });
    });
    return wordNodes;
  }

  function measureConstellationEntry(entry) {
    if (!entry || !entry.svg || !entry.trackEl || !entry.wordNodes.length) return;
    const trackRect = entry.trackEl.getBoundingClientRect();
    if (trackRect.width <= 0 || trackRect.height <= 0) return;

    const points = [];
    entry.wordNodes.forEach((wn) => {
      if (!wn.starEl) return;
      const r = wn.starEl.getBoundingClientRect();
      points.push({
        x: r.left - trackRect.left + r.width / 2,
        y: r.top - trackRect.top + r.height / 2,
      });
    });

    if (points.length < 2) {
      entry.pathBg.setAttribute("d", "");
      entry.pathActive.setAttribute("d", "");
      entry.totalLength = 0;
      entry.cumLengths = [0];
      return;
    }

    const dParts = [`M ${points[0].x.toFixed(1)} ${points[0].y.toFixed(1)}`];
    const cumLengths = [0];
    let total = 0;
    for (let i = 1; i < points.length; i += 1) {
      const dx = points[i].x - points[i - 1].x;
      const dy = points[i].y - points[i - 1].y;
      total += Math.hypot(dx, dy);
      cumLengths.push(total);
      dParts.push(`L ${points[i].x.toFixed(1)} ${points[i].y.toFixed(1)}`);
    }

    const d = dParts.join(" ");
    entry.pathBg.setAttribute("d", d);
    entry.pathActive.setAttribute("d", d);
    entry.totalLength = total;
    entry.cumLengths = cumLengths;
    entry.pathActive.style.strokeDasharray = `${total.toFixed(1)}`;
    if (!entry.node.classList.contains("is-active")) {
      entry.pathActive.style.strokeDashoffset = `${total.toFixed(1)}`;
    }
  }

  function measureAllConstellations() {
    if (lyricStyle !== "constellation") return;
    for (let i = 0; i < lyricLineEntries.length; i += 1) {
      measureConstellationEntry(lyricLineEntries[i]);
    }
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
      style: lyricStyle,
      count: lines.length,
      first: lines[0] ? lines[0].text : "",
      last: lines[lines.length - 1] ? lines[lines.length - 1].text : "",
    });

    if (lyricsKey === lastLyricsKey) return;
    lastLyricsKey = lyricsKey;
    currentLyricsMeta = { synced, status, lines };
    activeLineIndex = -1;
    lyricLineEntries = [];
    els.lyricsContainer.innerHTML = "";

    if (!hasTrack) {
      els.lyricsContainer.innerHTML = `
        <div class="lyrics-empty-state">
          <p class="lyrics-empty-title">Waiting for media playback</p>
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
      const nextTime = idx + 1 < lines.length ? lines[idx + 1].time_ms : undefined;
      const meta = normalizeLineWords(line, nextTime);
      const lineEl = document.createElement("div");
      lineEl.className = synced ? "lyric-line" : "lyric-line is-unsynced";
      lineEl.dataset.index = String(idx);
      if (synced && typeof meta.startMs === "number" && Number.isFinite(meta.startMs)) {
        lineEl.dataset.timeMs = String(meta.startMs);
        lineEl.title = `Jump to ${formatMs(meta.startMs)}`;
        lineEl.setAttribute("role", "button");
        lineEl.tabIndex = 0;
      }

      const entry = {
        node: lineEl,
        startMs: meta.startMs,
        endMs: meta.endMs,
        text: meta.text,
        wordNodes: [],
        lastCharCount: -1,
        lastLitMask: "",
      };

      if (!synced) {
        lineEl.textContent = meta.text;
      } else if (lyricStyle === "codestyle") {
        const prefix = document.createElement("span");
        prefix.className = "code-prefix";
        prefix.textContent = `${String(idx + 1).padStart(2, "0")} >`;

        const body = document.createElement("span");
        body.className = "code-body";

        const typed = document.createElement("span");
        typed.className = "code-typed";
        typed.textContent = meta.text;

        const cursor = document.createElement("span");
        cursor.className = "code-cursor";
        cursor.setAttribute("aria-hidden", "true");

        const ghost = document.createElement("span");
        ghost.className = "code-ghost";

        body.appendChild(typed);
        body.appendChild(cursor);
        body.appendChild(ghost);
        lineEl.appendChild(prefix);
        lineEl.appendChild(body);

        entry.typedEl = typed;
        entry.ghostEl = ghost;
      } else if (lyricStyle === "constellation") {
        const trackEl = document.createElement("div");
        trackEl.className = "constellation-track";

        const svgNs = "http://www.w3.org/2000/svg";
        const svg = document.createElementNS(svgNs, "svg");
        svg.setAttribute("class", "constellation-svg");
        svg.setAttribute("aria-hidden", "true");

        const pathBg = document.createElementNS(svgNs, "path");
        pathBg.setAttribute("class", "constellation-path-bg");

        const pathActive = document.createElementNS(svgNs, "path");
        pathActive.setAttribute("class", "constellation-path-active");

        svg.appendChild(pathBg);
        svg.appendChild(pathActive);

        const nodesWrap = document.createElement("div");
        nodesWrap.className = "constellation-nodes";

        const yOffsets = [-6, 5, -3, 7, -5, 3];
        meta.words.forEach((w, wIdx) => {
          const nodeWrap = document.createElement("span");
          nodeWrap.className = "constellation-node";
          nodeWrap.style.setProperty("--node-y", `${yOffsets[(idx + wIdx) % yOffsets.length]}px`);

          const starEl = document.createElement("span");
          starEl.className = "constellation-star";
          starEl.setAttribute("aria-hidden", "true");

          const wordEl = document.createElement("span");
          wordEl.className = "constellation-word";
          wordEl.textContent = w.word;

          nodeWrap.appendChild(starEl);
          nodeWrap.appendChild(wordEl);
          nodesWrap.appendChild(nodeWrap);

          entry.wordNodes.push({
            node: nodeWrap,
            starEl,
            startMs: w.startMs,
            endMs: w.endMs,
          });
        });

        trackEl.appendChild(svg);
        trackEl.appendChild(nodesWrap);
        lineEl.appendChild(trackEl);

        entry.trackEl = trackEl;
        entry.svg = svg;
        entry.pathBg = pathBg;
        entry.pathActive = pathActive;
        entry.totalLength = 0;
        entry.cumLengths = [0];
      } else if (lyricStyle === "messages") {
        if (idx % 3 === 1) {
          lineEl.classList.add("is-sent");
        }
        const bubble = document.createElement("div");
        bubble.className = "msg-bubble";
        entry.wordNodes = buildWordSpans(bubble, meta.words);
        lineEl.appendChild(bubble);
      } else {
        // Default: kinetic
        entry.wordNodes = buildWordSpans(lineEl, meta.words);
      }

      if (synced) {
        lineEl.addEventListener("click", () => {
          lineEl.scrollIntoView({ behavior: "smooth", block: "center" });
        });
      }

      lyricLineEntries.push(entry);
      fragment.appendChild(lineEl);
    });

    els.lyricsContainer.appendChild(fragment);
    els.lyricsScroller.scrollTop = 0;

    if (synced && lyricStyle === "constellation") {
      requestAnimationFrame(measureAllConstellations);
    }
  }

  function renderState(state) {
    if (!state) return;
    currentState = state;

    if (typeof state.lyric_style === "string" && VALID_STYLES.has(state.lyric_style)) {
      if (state.lyric_style !== lyricStyle) {
        applyLyricStyle(state.lyric_style);
      }
    }
    if (typeof state.lyric_offset_ms === "number") {
      applyOffsetReadout(state.lyric_offset_ms);
    }
    if (typeof state.zen_mode === "boolean") {
      const currentlyZen = els.appShell.dataset.zen === "true";
      if (state.zen_mode !== currentlyZen && typeof toggleZenMode === "function") {
        toggleZenMode(state.zen_mode);
      }
    }
    if (typeof state.minimal_mode === "boolean") {
      const currentlyMinimal = els.appShell.classList.contains("is-minimal");
      if (state.minimal_mode !== currentlyMinimal) {
        applyMinimalMode(state.minimal_mode);
      }
    }
    if (state.edge_light && typeof state.edge_light === "object") {
      const edge = state.edge_light;
      const edgeOn = Boolean(edge.enabled);
      if (els.edgeGlowBtn) {
        els.edgeGlowBtn.setAttribute("aria-checked", String(edgeOn));
      }
      if (els.edgeGlowStateLabel) {
        els.edgeGlowStateLabel.textContent = edgeOn ? "ON" : "OFF";
      }
      const activeStyle = edge.style || "reactive";
      els.edgeStyleBtns.forEach((btn) => {
        const isMatch = btn.dataset.edgeStyle === activeStyle;
        btn.classList.toggle("is-active", isMatch);
        btn.setAttribute("aria-pressed", String(isMatch));
      });
      const sizePx = typeof edge.sizePx === "number" ? edge.sizePx : edge.thickness;
      if (typeof sizePx === "number" && els.edgeThicknessSlider && els.edgeThicknessValue) {
        els.edgeThicknessSlider.value = String(sizePx);
        els.edgeThicknessValue.textContent = `${sizePx}px`;
      }
      if (typeof edge.opacity === "number" && els.edgeOpacitySlider && els.edgeOpacityValue) {
        const pct = edge.opacity > 1 ? Math.round(edge.opacity) : Math.round(edge.opacity * 100);
        els.edgeOpacitySlider.value = String(pct);
        els.edgeOpacityValue.textContent = `${pct}%`;
      }
    }

    if (typeof state.source_mode === "string") {
      els.sourceModeBtns.forEach((btn) => {
        const isMatch = btn.dataset.sourceMode === state.source_mode;
        btn.classList.toggle("is-active", isMatch);
        btn.setAttribute("aria-pressed", String(isMatch));
      });
    }

    if (els.sckPermissionHint) {
      const sckStatus = state.sck_status;
      const needsPerm =
        sckStatus === "permission_needed" ||
        (sckStatus && typeof sckStatus === "object" && Boolean(sckStatus.permission_needed));
      els.sckPermissionHint.hidden = !needsPerm;
    }

    if (typeof state.effect_mode === "string" && els.effectModeSelect) {
      els.effectModeSelect.value = state.effect_mode;
    }

    if (typeof state.effect_speed === "number" && els.effectSpeedSlider && els.effectSpeedValue) {
      const speedPct = Math.max(0, Math.min(100, Math.round(state.effect_speed)));
      els.effectSpeedSlider.value = String(speedPct);
      els.effectSpeedValue.textContent = `${speedPct}%`;
    }

    renderBleStatus(state.ble_status, state.ble_detail, state.ble_enabled, state.selected_device, {
      enabled: state.wled_enabled,
      host: state.wled_host,
      status: state.wled_status,
      detail: state.wled_detail,
    });
    renderAmbient(state.active_hex, state.active_rgb, state.power);
    renderTrack(state.track);
    renderPalette(state.palette, state.selected_swatch_index, state.secondary_swatch_index);
    renderLyrics(state.lyrics, state.track);

    const powerOn = Boolean(state.power);
    els.powerBtn.setAttribute("aria-pressed", String(powerOn));
    els.powerLabel.textContent = powerOn ? "Power On" : "Power Off";
    els.zenPowerBtn.setAttribute("aria-pressed", String(powerOn));
    els.zenPowerLabel.textContent = powerOn ? "Power On" : "Power Off";

    const brightnessPct =
      typeof state.brightness === "number"
        ? Math.max(0, Math.min(100, Math.round(state.brightness)))
        : 100;
    const summaryText = `${powerOn ? "ON" : "OFF"} · ${brightnessPct}%`;
    els.dockSummary.textContent = summaryText;
    els.zenHwSummary.textContent = summaryText;

    const autoSync = Boolean(state.auto_sync);
    els.autoSyncBtn.setAttribute("aria-checked", String(autoSync));
    els.zenAutoSyncBtn.setAttribute("aria-checked", String(autoSync));

    if (!dragging.brightness && typeof state.brightness === "number") {
      els.brightnessSlider.value = String(brightnessPct);
      els.brightnessValue.textContent = `${brightnessPct}%`;
      els.zenBrightnessSlider.value = String(brightnessPct);
      els.zenBrightnessValue.textContent = `${brightnessPct}%`;
    }

    if (!dragging.saturation && typeof state.saturation_boost === "number") {
      const satPct = Math.max(0, Math.min(100, Math.round(state.saturation_boost * 100)));
      els.saturationSlider.value = String(satPct);
      els.saturationValue.textContent = `${satPct}%`;
    }

    if (typeof state.light_motion === "string") {
      applyLightMotion(state.light_motion);
    }

    if (!dragging.driftSpeed && typeof state.drift_speed_ms === "number") {
      const driftMs = clampDriftSpeedMs(state.drift_speed_ms);
      els.driftSpeedSlider.value = String(driftMs);
      els.driftSpeedValue.textContent = formatDriftSpeedMs(driftMs);
    }

    if (!dragging.color && typeof state.active_hex === "string") {
      const safeHex = /^#[0-9a-fA-F]{6}$/.test(state.active_hex)
        ? state.active_hex.toLowerCase()
        : "#ffa050";
      els.customColorInput.value = safeHex;
      els.customColorHex.textContent = safeHex.toUpperCase();
    }
  }

  // ==========================================================================
  // 60fps Clock: Progress Bar + Word-by-Word / Mode-Specific Animation
  // ==========================================================================
  function updateActiveLineFrame(entry, nowPos) {
    if (!entry) return;

    if (lyricStyle === "codestyle") {
      const span = Math.max(150, entry.endMs - entry.startMs);
      const progress = Math.max(0, Math.min(1, (nowPos - entry.startMs) / span));
      const charCount = Math.min(entry.text.length, Math.max(0, Math.floor(progress * entry.text.length)));
      if (charCount !== entry.lastCharCount) {
        entry.lastCharCount = charCount;
        entry.typedEl.textContent = entry.text.slice(0, charCount);
        entry.ghostEl.textContent = entry.text.slice(charCount);
      }
      return;
    }

    // Word-level illumination for kinetic, constellation, and messages
    const wNodes = entry.wordNodes;
    let litCount = 0;
    for (let i = 0; i < wNodes.length; i += 1) {
      const w = wNodes[i];
      const isLit = nowPos >= w.startMs;
      const isCurrent = isLit && nowPos < w.endMs;
      w.node.classList.toggle("is-lit", isLit);
      w.node.classList.toggle("is-current", isCurrent);
      if (isLit) litCount += 1;
    }

    if (lyricStyle === "constellation" && entry.totalLength > 0) {
      const lastLitIdx = Math.max(0, litCount - 1);
      let targetLen = entry.cumLengths[lastLitIdx] || 0;

      // Smoothly interpolate stroke toward the next star node while current word is active
      if (lastLitIdx < wNodes.length - 1) {
        const curW = wNodes[lastLitIdx];
        const nextW = wNodes[lastLitIdx + 1];
        const segLen = (entry.cumLengths[lastLitIdx + 1] || targetLen) - targetLen;
        const segSpan = Math.max(80, nextW.startMs - curW.startMs);
        const segProgress = Math.max(0, Math.min(1, (nowPos - curW.startMs) / segSpan));
        targetLen += segLen * segProgress;
      } else if (litCount >= wNodes.length) {
        targetLen = entry.totalLength;
      }

      const dashOffset = Math.max(0, entry.totalLength - targetLen);
      entry.pathActive.style.strokeDashoffset = `${dashOffset.toFixed(1)}`;
    }
  }

  function resetLineFrame(entry) {
    if (!entry) return;
    if (lyricStyle === "codestyle") {
      if (entry.lastCharCount !== -1) {
        entry.lastCharCount = -1;
        entry.typedEl.textContent = entry.text;
        entry.ghostEl.textContent = "";
      }
      return;
    }
    for (let i = 0; i < entry.wordNodes.length; i += 1) {
      entry.wordNodes[i].node.classList.remove("is-lit", "is-current");
    }
    if (lyricStyle === "constellation" && entry.pathActive && entry.totalLength > 0) {
      entry.pathActive.style.strokeDashoffset = `${entry.totalLength.toFixed(1)}`;
    }
  }

  function tickPlaybackClock() {
    if (currentState && currentState.track) {
      const t = currentState.track;
      const playerState = t.player_state || "stopped";
      const hasTrack = Boolean(t.name) && playerState !== "stopped";
      const durationMs = typeof t.duration_ms === "number" && t.duration_ms > 0 ? t.duration_ms : 0;
      const basePos = typeof t.position_ms === "number" ? t.position_ms : 0;
      const rawUpdatedAt = typeof t.updated_at === "number" ? t.updated_at : Date.now();
      const updatedAtMs = rawUpdatedAt < 1e12 ? rawUpdatedAt * 1000 : rawUpdatedAt;

      const rawPos = basePos + (playerState === "playing" ? Math.max(0, Date.now() - updatedAtMs) : 0);
      const clampedTrackPos = durationMs > 0 ? Math.min(durationMs, Math.max(0, rawPos)) : Math.max(0, rawPos);

      if (hasTrack && durationMs > 0) {
        const pct = (clampedTrackPos / durationMs) * 100;
        els.progressFill.style.width = `${pct.toFixed(2)}%`;
        const sec = Math.floor(clampedTrackPos / 1000);
        if (sec !== lastProgressSec) {
          lastProgressSec = sec;
          els.timeElapsed.textContent = formatMs(clampedTrackPos);
        }
      } else {
        els.progressFill.style.width = "0%";
        if (lastProgressSec !== 0) {
          lastProgressSec = 0;
          els.timeElapsed.textContent = "0:00";
        }
      }

      if (hasTrack && currentLyricsMeta.synced && lyricLineEntries.length > 0) {
        const nowPos = Math.max(0, rawPos + lyricOffsetMs);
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
          const prevIdx = activeLineIndex;
          activeLineIndex = nextIdx;
          if (prevIdx >= 0 && lyricLineEntries[prevIdx]) {
            resetLineFrame(lyricLineEntries[prevIdx]);
          }
          for (let i = 0; i < lyricLineEntries.length; i += 1) {
            const node = lyricLineEntries[i].node;
            node.classList.toggle("is-active", i === activeLineIndex);
            node.classList.toggle("is-past", activeLineIndex >= 0 && i < activeLineIndex);
          }
          if (activeLineIndex >= 0 && lyricLineEntries[activeLineIndex]) {
            if (lyricStyle === "constellation") {
              measureConstellationEntry(lyricLineEntries[activeLineIndex]);
            }
            lyricLineEntries[activeLineIndex].node.scrollIntoView({
              behavior: "smooth",
              block: "center",
            });
          }
        }

        if (activeLineIndex >= 0 && lyricLineEntries[activeLineIndex]) {
          updateActiveLineFrame(lyricLineEntries[activeLineIndex], nowPos);
        }
      }
    }

    requestAnimationFrame(tickPlaybackClock);
  }

  // ==========================================================================
  // Zen Mode, Minimalist Mode & Zen Hardware Pill
  // ==========================================================================
  const MINIMAL_MODE_STORAGE_KEY = "melk_minimal_mode";
  let minimalUiTimerId = null;

  function clearMinimalUiTimer() {
    if (minimalUiTimerId !== null) {
      clearTimeout(minimalUiTimerId);
      minimalUiTimerId = null;
    }
  }

  function showMinimalExitUiTemporarily() {
    if (!els.appShell.classList.contains("is-minimal")) return;
    els.appShell.classList.add("is-minimal-ui-visible");
    clearMinimalUiTimer();
    minimalUiTimerId = setTimeout(() => {
      minimalUiTimerId = null;
      els.appShell.classList.remove("is-minimal-ui-visible");
    }, 2000);
  }

  function applyMinimalMode(enabled) {
    const isEnabled = Boolean(enabled);
    if (isEnabled && els.appShell.dataset.zen === "true") {
      toggleZenMode(false);
    }

    els.appShell.classList.toggle("is-minimal", isEnabled);
    if (els.minimalToggleBtn) {
      els.minimalToggleBtn.setAttribute("aria-pressed", String(isEnabled));
    }
    saveChoice(MINIMAL_MODE_STORAGE_KEY, String(isEnabled));

    if (!isEnabled) {
      clearMinimalUiTimer();
      els.appShell.classList.remove("is-minimal-ui-visible");
    }

    requestAnimationFrame(() => {
      if (lyricStyle === "constellation") {
        measureAllConstellations();
      }
      if (activeLineIndex >= 0 && lyricLineEntries[activeLineIndex]) {
        lyricLineEntries[activeLineIndex].node.scrollIntoView({
          behavior: "smooth",
          block: "center",
        });
      }
    });
  }

  function toggleMinimalMode(forceState) {
    const current = els.appShell.classList.contains("is-minimal");
    const next = typeof forceState === "boolean" ? forceState : !current;
    applyMinimalMode(next);
  }

  function toggleZenMode(forceState) {
    const current = els.appShell.dataset.zen === "true";
    const next = typeof forceState === "boolean" ? forceState : !current;
    if (next && els.appShell.classList.contains("is-minimal")) {
      applyMinimalMode(false);
    }
    els.appShell.dataset.zen = String(next);
    els.zenToggleBtn.setAttribute("aria-pressed", String(next));
    els.zenToggleLabel.textContent = next ? "Exit Zen" : "Zen Lyrics";

    if (!next) {
      els.zenHwPopover.hidden = true;
      els.zenHwToggle.setAttribute("aria-expanded", "false");
      els.zenHwPill.dataset.open = "false";
    }

    requestAnimationFrame(() => {
      if (lyricStyle === "constellation") {
        measureAllConstellations();
      }
      if (activeLineIndex >= 0 && lyricLineEntries[activeLineIndex]) {
        lyricLineEntries[activeLineIndex].node.scrollIntoView({
          behavior: "smooth",
          block: "center",
        });
      }
    });
  }

  els.zenToggleBtn.addEventListener("click", () => toggleZenMode());
  els.minimalToggleBtn?.addEventListener("click", () => toggleMinimalMode());
  els.minimalExitPill?.addEventListener("click", () => applyMinimalMode(false));

  if (loadSavedChoice(MINIMAL_MODE_STORAGE_KEY, new Set(["true", "false"]), "false") === "true") {
    applyMinimalMode(true);
  }

  document.addEventListener("mousemove", () => {
    if (els.appShell.classList.contains("is-minimal")) {
      showMinimalExitUiTemporarily();
    }
  });

  if (window.chromaDesktop && window.chromaDesktop.isElectron) {
    els.appShell.classList.add("is-electron");
    window.chromaDesktop.onToggleZen?.(() => toggleZenMode());
    window.chromaDesktop.onToggleMinimal?.(() => toggleMinimalMode());
  }

  els.zenHwToggle.addEventListener("click", () => {
    const expanded = els.zenHwToggle.getAttribute("aria-expanded") === "true";
    const next = !expanded;
    els.zenHwToggle.setAttribute("aria-expanded", String(next));
    els.zenHwPopover.hidden = !next;
    els.zenHwPill.dataset.open = String(next);
  });

  document.addEventListener("keydown", (e) => {
    const tag = e.target && e.target.tagName;
    if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || e.target?.isContentEditable) return;
    if (e.metaKey || e.ctrlKey || e.altKey) return;

    if (e.key === "z" || e.key === "Z") {
      toggleZenMode();
    } else if (e.key === "m" || e.key === "M") {
      toggleMinimalMode();
    } else if (e.key === "Escape") {
      if (els.appShell.classList.contains("is-minimal")) {
        applyMinimalMode(false);
      } else if (els.appShell.dataset.zen === "true") {
        toggleZenMode(false);
      }
    }
  });

  window.addEventListener("resize", debounce(() => {
    if (lyricStyle === "constellation") {
      measureAllConstellations();
    }
  }, 150));

  // ==========================================================================
  // Verci Toolbar Event Bindings
  // ==========================================================================
  els.styleBtns.forEach((btn) => {
    btn.addEventListener("click", () => {
      const style = btn.dataset.styleChoice;
      if (!VALID_STYLES.has(style)) return;
      applyLyricStyle(style);
      if (currentState) {
        currentState.lyric_style = style;
      }
      sendControl({ lyric_style: style });
    });
  });

  els.fontBtns.forEach((btn) => {
    btn.addEventListener("click", () => applyFont(btn.dataset.fontChoice));
  });

  els.aestheticBtns.forEach((btn) => {
    btn.addEventListener("click", () => applyAesthetic(btn.dataset.aestheticChoice));
  });

  els.sizeDecBtn.addEventListener("click", () => applyScale(lyricScalePct - 10));
  els.sizeIncBtn.addEventListener("click", () => applyScale(lyricScalePct + 10));

  els.nudgeBackBtn.addEventListener("click", () => {
    applyOffsetReadout(lyricOffsetMs - 100);
    if (currentState) currentState.lyric_offset_ms = lyricOffsetMs;
    sendControl({ lyric_offset_delta_ms: -100 });
  });

  els.nudgeResetBtn.addEventListener("click", () => {
    applyOffsetReadout(0);
    if (currentState) currentState.lyric_offset_ms = 0;
    sendControl({ lyric_offset_ms: 0 });
  });

  els.nudgeFwdBtn.addEventListener("click", () => {
    applyOffsetReadout(lyricOffsetMs + 100);
    if (currentState) currentState.lyric_offset_ms = lyricOffsetMs;
    sendControl({ lyric_offset_delta_ms: 100 });
  });

  if (els.artworkImg) {
    els.artworkImg.addEventListener("load", () => {
      els.artworkImg.hidden = false;
      if (els.artworkPlaceholder) {
        els.artworkPlaceholder.hidden = true;
      }
    });
    els.artworkImg.addEventListener("error", () => {
      els.artworkImg.hidden = true;
      els.artworkImg.removeAttribute("src");
      if (els.artworkPlaceholder) {
        els.artworkPlaceholder.hidden = false;
      }
    });
  }
  if (els.backdropArt) {
    els.backdropArt.addEventListener("error", () => {
      els.backdropArt.hidden = true;
      els.backdropArt.removeAttribute("src");
    });
  }

  // ==========================================================================
  // Spotify Playback Transport Controls
  // ==========================================================================
  async function sendPlaybackAction(action, btn) {
    if (btn) btn.disabled = true;
    try {
      const res = await fetch("/api/spotify/playback", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action }),
      });
      if (!res.ok) {
        throw new Error(`Playback action failed (${res.status})`);
      }
      const data = await res.json();
      showError("");
      renderState(data && data.state ? data.state : data);
    } catch (err) {
      showError(err.message || "Failed to control Spotify playback.");
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  if (els.prevTrackBtn) {
    els.prevTrackBtn.addEventListener("click", () => sendPlaybackAction("previous", els.prevTrackBtn));
  }
  if (els.playPauseBtn) {
    els.playPauseBtn.addEventListener("click", () => sendPlaybackAction("playpause", els.playPauseBtn));
  }
  if (els.nextTrackBtn) {
    els.nextTrackBtn.addEventListener("click", () => sendPlaybackAction("next", els.nextTrackBtn));
  }

  async function seekToMs(timeMs) {
    if (!Number.isFinite(timeMs) || timeMs < 0) return;
    playbackClock.positionMs = timeMs;
    playbackClock.updatedAt = performance.now();
    try {
      const res = await fetch("/api/media/playback", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action: "seek", position_ms: Math.round(timeMs) }),
      });
      if (!res.ok) {
        throw new Error(`Seek failed (${res.status})`);
      }
      const data = await res.json();
      renderState(data && data.state ? data.state : data);
    } catch (err) {
      showError(err.message || "Failed to seek track.");
    }
  }

  if (els.lyricsContainer) {
    els.lyricsContainer.addEventListener("click", (e) => {
      const lineEl = e.target.closest(".lyric-line[data-time-ms]");
      if (!lineEl) return;
      const timeMs = Number(lineEl.dataset.timeMs);
      if (Number.isFinite(timeMs)) {
        seekToMs(timeMs);
      }
    });
    els.lyricsContainer.addEventListener("keydown", (e) => {
      if (e.key !== "Enter" && e.key !== " ") return;
      const lineEl = e.target.closest(".lyric-line[data-time-ms]");
      if (!lineEl) return;
      e.preventDefault();
      const timeMs = Number(lineEl.dataset.timeMs);
      if (Number.isFinite(timeMs)) {
        seekToMs(timeMs);
      }
    });
  }

  // ==========================================================================
  // Collapsible Hardware Dock & BLE Controls
  // ==========================================================================
  els.dockToggleBtn.addEventListener("click", () => {
    const expanded = els.dockToggleBtn.getAttribute("aria-expanded") === "true";
    const next = !expanded;
    els.dockToggleBtn.setAttribute("aria-expanded", String(next));
    els.dockBody.hidden = !next;
    if (next) {
      requestAnimationFrame(() => {
        els.dockBody.scrollIntoView({ behavior: "smooth", block: "nearest" });
      });
    }
  });

  function handlePowerToggle() {
    const nextPower = !(currentState && currentState.power);
    if (currentState) {
      currentState.power = nextPower;
      renderState(currentState);
    }
    sendControl({ power: nextPower });
  }

  function handleAutoSyncToggle() {
    const nextSync = !(currentState && currentState.auto_sync);
    if (currentState) {
      currentState.auto_sync = nextSync;
      renderState(currentState);
    }
    sendControl({ auto_sync: nextSync });
  }

  els.powerBtn.addEventListener("click", handlePowerToggle);
  els.zenPowerBtn.addEventListener("click", handlePowerToggle);

  if (els.scanBleBtn) {
    els.scanBleBtn.addEventListener("click", async () => {
      els.scanBleBtn.disabled = true;
      const originalLabel = els.scanBleBtn.textContent;
      els.scanBleBtn.textContent = "Scanning…";
      try {
        const res = await fetch("/api/ble/scan");
        if (!res.ok) {
          throw new Error(`BLE scan failed (${res.status})`);
        }
        const data = await res.json();
        discoveredBleDevices = Array.isArray(data.devices) ? data.devices : [];
        showError("");
        renderBleDeviceSelect(
          Boolean(currentState && currentState.ble_enabled),
          currentState ? currentState.selected_device : null
        );
      } catch (err) {
        showError(err.message || "Failed to scan for Bluetooth lights.");
      } finally {
        els.scanBleBtn.disabled = false;
        els.scanBleBtn.textContent = originalLabel;
      }
    });
  }

  if (els.bleDeviceSelect) {
    els.bleDeviceSelect.addEventListener("change", async () => {
      const uuid = els.bleDeviceSelect.value;
      const found = discoveredBleDevices.find((d) => d.uuid === uuid);
      const selectedName =
        found?.name ||
        (currentState && currentState.selected_device && currentState.selected_device.uuid === uuid
          ? currentState.selected_device.name
          : "BLE Light");
      try {
        const res = await fetch("/api/ble/device", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(
            uuid
              ? { uuid, name: selectedName, ble_enabled: true }
              : { uuid: null, name: null, ble_enabled: false }
          ),
        });
        if (!res.ok) {
          throw new Error(`Failed to update BLE device (${res.status})`);
        }
        const data = await res.json();
        showError("");
        renderState(data && data.state ? data.state : data);
      } catch (err) {
        showError(err.message || "Failed to update BLE light device.");
      }
    });
  }

  async function sendEdgeLight(payload) {
    try {
      const res = await fetch("/api/edge-light", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      if (!res.ok) throw new Error(`Edge light update failed (${res.status})`);
      const data = await res.json();
      showError("");
      renderState(data && data.state ? data.state : data);
    } catch (err) {
      showError(err.message || "Failed to update Screen Edge Glow.");
    }
  }

  if (els.edgeGlowBtn) {
    els.edgeGlowBtn.addEventListener("click", () => {
      const currentlyOn = Boolean(currentState && currentState.edge_light && currentState.edge_light.enabled);
      sendEdgeLight({ enabled: !currentlyOn });
    });
  }

  els.edgeStyleBtns.forEach((btn) => {
    btn.addEventListener("click", () => {
      const style = btn.dataset.edgeStyle;
      if (style) sendEdgeLight({ enabled: true, style });
    });
  });

  if (els.edgeThicknessSlider) {
    els.edgeThicknessSlider.addEventListener("input", (e) => {
      const val = Number(e.target.value);
      if (els.edgeThicknessValue) els.edgeThicknessValue.textContent = `${val}px`;
      sendEdgeLight({ sizePx: val });
    });
  }

  if (els.edgeOpacitySlider) {
    els.edgeOpacitySlider.addEventListener("input", (e) => {
      const pct = Number(e.target.value);
      if (els.edgeOpacityValue) els.edgeOpacityValue.textContent = `${pct}%`;
      sendEdgeLight({ opacity: pct });
    });
  }

  if (els.wledConnectBtn && els.wledHostInput) {
    els.wledConnectBtn.addEventListener("click", async () => {
      const currentlyEnabled = Boolean(currentState && currentState.wled_enabled);
      const host = els.wledHostInput.value.trim();
      if (!currentlyEnabled && !host) {
        showError("Enter a WLED hostname or IP address (e.g. wled.local or 192.168.1.50).");
        els.wledHostInput.focus();
        return;
      }
      els.wledConnectBtn.disabled = true;
      try {
        const res = await fetch("/api/wled/config", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            enabled: !currentlyEnabled,
            host: host || (currentState && currentState.wled_host) || null,
          }),
        });
        if (!res.ok) {
          throw new Error(`WLED update failed (${res.status})`);
        }
        const data = await res.json();
        showError("");
        renderState(data && data.state ? data.state : data);
      } catch (err) {
        showError(err.message || "Failed to configure WLED controller.");
      } finally {
        els.wledConnectBtn.disabled = false;
      }
    });
  }

  if (els.reconnectBtn) {
    els.reconnectBtn.addEventListener("click", async () => {
      els.reconnectBtn.disabled = true;
      const originalLabel = els.reconnectBtn.textContent;
      els.reconnectBtn.textContent = "Reconnecting…";
      try {
        const res = await fetch("/api/ble/reconnect", { method: "POST" });
        if (!res.ok) {
          throw new Error(`Reconnect failed (${res.status})`);
        }
        const data = await res.json();
        showError("");
        renderState(data && data.state ? data.state : data);
      } catch (err) {
        showError(err.message || "Failed to reconnect Bluetooth light.");
      } finally {
        els.reconnectBtn.disabled = false;
        els.reconnectBtn.textContent = originalLabel;
      }
    });
  }

  els.autoSyncBtn.addEventListener("click", handleAutoSyncToggle);
  els.zenAutoSyncBtn.addEventListener("click", handleAutoSyncToggle);

  function bindBrightnessSlider(slider) {
    slider.addEventListener("pointerdown", () => {
      dragging.brightness = true;
    });
    slider.addEventListener("pointerup", () => {
      dragging.brightness = false;
    });
    slider.addEventListener("input", (e) => {
      dragging.brightness = true;
      const val = Number(e.target.value);
      els.brightnessValue.textContent = `${val}%`;
      els.zenBrightnessValue.textContent = `${val}%`;
      els.brightnessSlider.value = String(val);
      els.zenBrightnessSlider.value = String(val);
      debouncedBrightness(val);
    });
    slider.addEventListener("change", (e) => {
      dragging.brightness = false;
      const val = Number(e.target.value);
      els.brightnessValue.textContent = `${val}%`;
      els.zenBrightnessValue.textContent = `${val}%`;
      debouncedBrightness(val);
    });
  }

  bindBrightnessSlider(els.brightnessSlider);
  bindBrightnessSlider(els.zenBrightnessSlider);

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

  els.swatchTargetBtns.forEach((btn) => {
    btn.addEventListener("click", () => {
      applySwatchTarget(btn.dataset.swatchTarget);
    });
  });

  if (els.motionQuickPill) {
    els.motionQuickPill.addEventListener("click", () => {
      const cur = (currentState && currentState.light_motion) || "static";
      const idx = MOTION_CYCLE.indexOf(cur);
      const next = MOTION_CYCLE[(idx + 1) % MOTION_CYCLE.length];
      applyLightMotion(next);
      if (currentState) {
        currentState.light_motion = next;
      }
      sendControl({ light_motion: next });
    });
  }

  els.motionBtns.forEach((btn) => {
    btn.addEventListener("click", () => {
      const motion = btn.dataset.motionChoice;
      if (!VALID_MOTIONS.has(motion)) return;
      applyLightMotion(motion);
      if (currentState) {
        currentState.light_motion = motion;
      }
      sendControl({ light_motion: motion });
    });
  });

  els.driftSpeedSlider.addEventListener("pointerdown", () => {
    dragging.driftSpeed = true;
  });
  els.driftSpeedSlider.addEventListener("pointerup", () => {
    dragging.driftSpeed = false;
  });
  els.driftSpeedSlider.addEventListener("input", (e) => {
    dragging.driftSpeed = true;
    const val = clampDriftSpeedMs(Number(e.target.value));
    els.driftSpeedValue.textContent = formatDriftSpeedMs(val);
    debouncedDriftSpeed(val);
  });
  els.driftSpeedSlider.addEventListener("change", (e) => {
    dragging.driftSpeed = false;
    const val = clampDriftSpeedMs(Number(e.target.value));
    els.driftSpeedValue.textContent = formatDriftSpeedMs(val);
    debouncedDriftSpeed(val);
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

  async function refreshSckSources() {
    if (!els.sckRefreshBtn || !els.sckSourceSelect) return;
    els.sckRefreshBtn.disabled = true;
    try {
      const res = await fetch("/api/sck/sources");
      if (!res.ok) throw new Error(`SCK sources HTTP ${res.status}`);
      const data = await res.json();
      const sources = Array.isArray(data) ? data : (data.sources || []);
      const prev = els.sckSourceSelect.value;
      els.sckSourceSelect.innerHTML = '<option value="">Default Display</option>';
      sources.forEach((src) => {
        const opt = document.createElement("option");
        opt.value = String(src.id ?? src.source_id ?? src.name ?? "");
        opt.textContent = src.name || src.label || opt.value || "Display";
        els.sckSourceSelect.appendChild(opt);
      });
      if (prev) els.sckSourceSelect.value = prev;
      if (els.sckPermissionHint && data && typeof data.permission_needed === "boolean") {
        els.sckPermissionHint.hidden = !data.permission_needed;
      }
      showError("");
    } catch (err) {
      showError(err.message || "Failed to refresh ScreenCaptureKit sources.");
    } finally {
      els.sckRefreshBtn.disabled = false;
    }
  }

  async function postSckConfig(payload) {
    try {
      const res = await fetch("/api/sck/config", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      if (!res.ok) throw new Error(`SCK config failed (${res.status})`);
      const data = await res.json().catch(() => ({}));
      if (els.sckPermissionHint && typeof data.permission_needed === "boolean") {
        els.sckPermissionHint.hidden = !data.permission_needed;
      }
      showError("");
    } catch (err) {
      showError(err.message || "Failed to update ScreenCaptureKit config.");
    }
  }

  els.sourceModeBtns.forEach((btn) => {
    btn.addEventListener("click", () => {
      const mode = btn.dataset.sourceMode;
      els.sourceModeBtns.forEach((b) => {
        const isMatch = b === btn;
        b.classList.toggle("is-active", isMatch);
        b.setAttribute("aria-pressed", String(isMatch));
      });
      postSckConfig({ source_mode: mode });
    });
  });

  if (els.sckSourceSelect) {
    els.sckSourceSelect.addEventListener("change", (e) => {
      postSckConfig({ source_id: e.target.value });
    });
  }

  if (els.sckRefreshBtn) {
    els.sckRefreshBtn.addEventListener("click", refreshSckSources);
  }

  if (els.effectModeSelect) {
    els.effectModeSelect.addEventListener("change", (e) => {
      sendControl({ effect_mode: e.target.value });
    });
  }

  const debouncedEffectSpeed = debounce((val) => {
    sendControl({ effect_speed: val });
  }, 120);

  if (els.effectSpeedSlider) {
    els.effectSpeedSlider.addEventListener("input", (e) => {
      const val = Number(e.target.value);
      if (els.effectSpeedValue) {
        els.effectSpeedValue.textContent = `${val}%`;
      }
      debouncedEffectSpeed(val);
    });
  }

  if (els.bleRawSend && els.bleRawInput) {
    els.bleRawSend.addEventListener("click", async () => {
      const hex = els.bleRawInput.value.trim();
      if (!hex) return;
      els.bleRawSend.disabled = true;
      if (els.bleRawStatus) els.bleRawStatus.textContent = "Sending...";
      try {
        const res = await fetch("/api/ble/raw", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ hex }),
        });
        if (!res.ok) throw new Error(`BLE raw failed (${res.status})`);
        if (els.bleRawStatus) els.bleRawStatus.textContent = `Sent: ${hex}`;
        showError("");
      } catch (err) {
        if (els.bleRawStatus) els.bleRawStatus.textContent = "Error";
        showError(err.message || "Failed to send raw BLE hex.");
      } finally {
        els.bleRawSend.disabled = false;
      }
    });
  }

  // ==========================================================================
  // Initial Preferences, Status Fetch & SSE Stream
  // ==========================================================================
  applyFont(lyricFont);
  applyScale(lyricScalePct);
  applyAesthetic(aestheticMode);
  applyOffsetReadout(0);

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

/* ==========================================================================
   Hardware Effect Explorer & Favorites (MELK-OA10 42)
   ========================================================================== */
(() => {
  const badgeEl = document.getElementById("ble-effect-badge");
  const indexEl = document.getElementById("ble-effect-index");
  const prevBtn = document.getElementById("ble-effect-prev");
  const nextBtn = document.getElementById("ble-effect-next");
  const nameInput = document.getElementById("ble-effect-name");
  const saveBtn = document.getElementById("ble-effect-save");
  const favListEl = document.getElementById("ble-effect-favorites");

  if (!badgeEl || !prevBtn || !nextBtn || !saveBtn || !favListEl) return;

  let currentHex = "87";
  const speedHex = "50";

  function updateBadge(hexStr) {
    currentHex = hexStr.toUpperCase().replace(/^0X/, "").padStart(2, "0");
    const num = parseInt(currentHex, 16);
    badgeEl.textContent = `0x${currentHex}`;
    if (indexEl && !Number.isNaN(num)) {
      indexEl.textContent = `${num + 1} / 213`;
    }
  }

  async function stepEffect(delta, targetHex = currentHex, targetSpeed = speedHex) {
    try {
      const res = await fetch("/api/ble/effects/step", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ delta, current_hex: targetHex, speed_hex: targetSpeed }),
      });
      if (!res.ok) return;
      const data = await res.json();
      if (data.mode_hex) updateBadge(data.mode_hex);
    } catch {
      // ignore network errors
    }
  }

  function renderFavorites(favorites) {
    favListEl.innerHTML = "";
    for (const fav of favorites || []) {
      const pill = document.createElement("div");
      pill.className = "effect-fav-pill";
      pill.title = `Apply 0x${fav.mode_hex}`;

      const label = document.createElement("span");
      label.textContent = `${fav.name} (0x${fav.mode_hex})`;
      label.addEventListener("click", () => stepEffect(0, fav.mode_hex, fav.speed_hex || speedHex));

      const del = document.createElement("button");
      del.type = "button";
      del.className = "effect-fav-del";
      del.textContent = "×";
      del.title = `Remove ${fav.name}`;
      del.addEventListener("click", async (e) => {
        e.stopPropagation();
        const res = await fetch(`/api/ble/effects/favorites/${encodeURIComponent(fav.name)}`, {
          method: "DELETE",
        });
        if (res.ok) {
          const data = await res.json();
          renderFavorites(data.favorites);
        }
      });

      pill.appendChild(label);
      pill.appendChild(del);
      favListEl.appendChild(pill);
    }
  }

  async function loadFavorites() {
    try {
      const res = await fetch("/api/ble/effects/favorites");
      if (!res.ok) return;
      const data = await res.json();
      renderFavorites(data.favorites);
    } catch {
      // ignore
    }
  }

  prevBtn.addEventListener("click", () => stepEffect(-1));
  nextBtn.addEventListener("click", () => stepEffect(1));

  saveBtn.addEventListener("click", async () => {
    const name = (nameInput?.value || "").trim() || `Effect 0x${currentHex}`;
    const res = await fetch("/api/ble/effects/favorites", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name, mode_hex: currentHex, speed_hex: speedHex }),
    });
    if (res.ok) {
      const data = await res.json();
      renderFavorites(data.favorites);
      if (nameInput) nameInput.value = "";
    }
  });

  updateBadge(currentHex);
  loadFavorites();
})();
