#!/usr/bin/env node
/**
 * ChromaPulse Agent CLI — deterministic local control & verification bridge.
 * Talks to the local ChromaPulse backend on http://127.0.0.1:8765.
 */

const BASE_URL = process.env.CHROMA_API_URL || "http://127.0.0.1:8765";

function parseArgs(argv) {
  const positionals = [];
  const flags = {};
  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    if (arg.startsWith("--")) {
      const key = arg.slice(2);
      const next = argv[i + 1];
      if (next !== undefined && !next.startsWith("--")) {
        flags[key] = next;
        i += 1;
      } else {
        flags[key] = true;
      }
    } else {
      positionals.push(arg);
    }
  }
  return { command: positionals[0] || "help", flags };
}

function parseBoolFlag(val) {
  if (val === true || val === "true" || val === "1") return true;
  if (val === false || val === "false" || val === "0") return false;
  return undefined;
}

function mapSource(appName) {
  if (!appName) return null;
  const lower = String(appName).toLowerCase();
  if (lower.includes("chrome") || lower.includes("arc") || lower.includes("brave") || lower.includes("safari") || lower.includes("edge")) {
    return "chrome";
  }
  if (lower.includes("spotify")) return "spotify";
  if (lower.includes("music")) return "apple-music";
  return lower;
}

function formatStatus(snapshot) {
  const track = snapshot.track || {};
  const rawState = track.player_state || "stopped";
  const playbackState = rawState === "stopped" ? "idle" : rawState;
  const hasTrack = Boolean(track.name) && playbackState !== "idle";
  const artworkUrl = hasTrack ? track.artwork_url || null : null;
  const artworkStatus = !hasTrack ? "hidden" : artworkUrl ? "loaded" : "placeholder";

  const bleConnected = Boolean(snapshot.ble_enabled && snapshot.ble_status === "connected");
  const wledConnected = Boolean(snapshot.wled_enabled && snapshot.wled_status === "connected");
  let mode = "visualizer-only";
  let deviceName = null;
  let connected = false;

  if (snapshot.ble_enabled && snapshot.selected_device) {
    mode = "ble";
    deviceName = snapshot.selected_device.name || "BLE Light";
    connected = bleConnected;
  } else if (snapshot.wled_enabled && snapshot.wled_host) {
    mode = "wled";
    deviceName = snapshot.wled_host;
    connected = wledConnected;
  }

  return {
    playbackState,
    source: hasTrack ? mapSource(track.app_name) : null,
    title: hasTrack ? track.name || null : null,
    artist: hasTrack ? track.artist || null : null,
    artworkUrl,
    artworkStatus,
    uiMode: snapshot.lyric_style || "kinetic",
    zenMode: Boolean(snapshot.zen_mode),
    minimalMode: Boolean(snapshot.minimal_mode),
    edgeLight: snapshot.edge_light || {
      enabled: false,
      style: "reactive",
      sizePx: 28,
      opacity: 65,
    },
    lightDevice: {
      name: deviceName,
      connected,
      mode,
      activeHex: snapshot.active_hex || "#FF4081",
      brightness: typeof snapshot.brightness === "number" ? snapshot.brightness : 100,
    },
  };
}

async function apiFetch(path, options = {}) {
  let res;
  try {
    res = await fetch(`${BASE_URL}${path}`, {
      ...options,
      headers: {
        "Content-Type": "application/json",
        ...(options.headers || {}),
      },
    });
  } catch (err) {
    throw new Error(`ChromaPulse backend unreachable at ${BASE_URL}: ${err.message}`);
  }
  const text = await res.text();
  let data;
  try {
    data = text ? JSON.parse(text) : {};
  } catch {
    data = { raw: text };
  }
  if (!res.ok) {
    throw new Error(data.detail || `HTTP ${res.status} from ${path}`);
  }
  return data;
}

function printOutput(obj, asJson) {
  if (asJson) {
    console.log(JSON.stringify(obj, null, 2));
  } else {
    console.log(JSON.stringify(obj, null, 2));
  }
}

async function main() {
  const { command, flags } = parseArgs(process.argv.slice(2));
  const asJson = Boolean(flags.json);

  switch (command) {
    case "status": {
      const snap = await apiFetch("/api/status");
      printOutput(formatStatus(snap), asJson);
      break;
    }

    case "simulate-track": {
      if (!flags.title || typeof flags.title !== "string") {
        throw new Error("--title <str> is required");
      }
      const payload = {
        title: flags.title,
        artist: typeof flags.artist === "string" ? flags.artist : null,
        source: typeof flags.source === "string" ? flags.source : "chrome",
        artwork: typeof flags.artwork === "string" ? flags.artwork : "none",
        duration: flags.duration !== undefined ? Number(flags.duration) : 180,
      };
      const snap = await apiFetch("/api/debug/simulate-track", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      printOutput(formatStatus(snap), asJson);
      break;
    }

    case "simulate-idle": {
      const snap = await apiFetch("/api/debug/simulate-idle", {
        method: "POST",
        body: "{}",
      });
      printOutput(formatStatus(snap), asJson);
      break;
    }

    case "poll-now": {
      const res = await apiFetch("/api/debug/poll-now");
      printOutput(res, asJson);
      break;
    }

    case "set-ui": {
      const payload = {};
      if (typeof flags.mode === "string") payload.mode = flags.mode;
      const zenVal = parseBoolFlag(flags.zen);
      if (zenVal !== undefined) payload.zen = zenVal;
      const minimalVal = parseBoolFlag(flags.minimal);
      if (minimalVal !== undefined) payload.minimal = minimalVal;
      const snap = await apiFetch("/api/ui", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      printOutput(formatStatus(snap), asJson);
      break;
    }

    case "test-light": {
      if (!flags.hex || typeof flags.hex !== "string") {
        throw new Error("--hex <color> is required");
      }
      const payload = { color: flags.hex };
      if (flags.brightness !== undefined) {
        payload.brightness = Number(flags.brightness);
      }
      const snap = await apiFetch("/api/control", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      printOutput({ ok: true, lightDevice: formatStatus(snap).lightDevice }, asJson);
      break;
    }

    case "set-edge": {
      const payload = {};
      const enabledVal = parseBoolFlag(flags.enabled);
      if (enabledVal !== undefined) payload.enabled = enabledVal;
      if (typeof flags.style === "string") payload.style = flags.style;
      else if (typeof flags.mode === "string") payload.style = flags.mode;
      if (flags.size !== undefined) payload.sizePx = Number(flags.size);
      else if (flags.thickness !== undefined) payload.sizePx = Number(flags.thickness);
      if (flags.opacity !== undefined) payload.opacity = Number(flags.opacity);
      const snap = await apiFetch("/api/edge-light", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      printOutput(formatStatus(snap), asJson);
      break;
    }

    case "sck-sources": {
      const data = await apiFetch("/api/sck/sources");
      printOutput(data, asJson);
      break;
    }

    case "sck-mode": {
      const payload = {};
      if (typeof flags.mode === "string") payload.source_mode = flags.mode;
      if (typeof flags.type === "string") payload.target_type = flags.type;
      if (flags.id !== undefined) payload.target_id = Number(flags.id);
      if (flags.fps !== undefined) payload.fps = Number(flags.fps);
      const snap = await apiFetch("/api/sck/config", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      printOutput(formatStatus(snap), asJson);
      break;
    }

    case "set-effect": {
      const payload = {};
      if (flags.mode !== undefined) {
        const m = String(flags.mode);
        payload.effect_mode = m.startsWith("0x") ? parseInt(m, 16) : Number(m);
      }
      if (flags.speed !== undefined) {
        const s = String(flags.speed);
        payload.effect_speed = s.startsWith("0x") ? parseInt(s, 16) : Number(s);
      }
      const snap = await apiFetch("/api/control", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      printOutput(formatStatus(snap), asJson);
      break;
    }

    case "ble-raw": {
      if (typeof flags.hex !== "string" || !flags.hex.trim()) {
        throw new Error("--hex is required for ble-raw");
      }
      const res = await apiFetch("/api/ble/raw", {
        method: "POST",
        body: JSON.stringify({ hex: flags.hex }),
      });
      printOutput(res, asJson);
      break;
    }

    default: {
      console.log(`Usage: npm run cli -- <command> [options] [--json]

Commands:
  status [--json]
  simulate-track --title <str> [--artist <str>] [--source chrome|spotify|apple-music] [--artwork <url|none>] [--duration <sec>] [--json]
  simulate-idle [--json]
  poll-now [--json]
  set-ui [--mode kinetic|codestyle|constellation|messages] [--zen true|false] [--minimal true|false] [--json]
  set-edge [--enabled true|false] [--size <8-80>] [--opacity <10-100>] [--style all|top|reactive] [--json]
  test-light --hex <color> [--brightness <0-100>] [--json]
  sck-sources [--json]
  sck-mode --mode <now_playing|sck_live> [--type display|window] [--id <id>] [--json]
  set-effect [--mode <int|0xHex>] [--speed <0-255>] [--json]
  ble-raw --hex "<bytes>" [--json]`);
      break;
    }
  }
}

main().catch((err) => {
  console.error(JSON.stringify({ error: err.message }));
  process.exit(1);
});
