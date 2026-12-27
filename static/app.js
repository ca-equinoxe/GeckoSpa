const DAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];

const state = {
  snapshot: null,
  socket: null,
  reconnectMs: 1000,
  pendingSetpoint: null,
  setpointTimer: null,
  registerQuery: "",
  editingSchedule: null,
  page: "control",
};

const els = {
  badge: document.getElementById("connection-badge"),
  rf: document.getElementById("rf-badge"),
  net: document.getElementById("net-badge"),
  banner: document.getElementById("banner"),
  current: document.getElementById("current-temp"),
  note: document.getElementById("temp-note"),
  setpoint: document.getElementById("setpoint-temp"),
  effective: document.getElementById("effective-setpoint"),
  heater: document.getElementById("heater-pill"),
  controlPage: document.getElementById("control-page"),
  settingsPage: document.getElementById("settings-page"),
  settingsGroups: document.getElementById("settings-groups"),
  settingsEmpty: document.getElementById("settings-empty"),
  navControl: document.getElementById("nav-control"),
  navSettings: document.getElementById("nav-settings"),
  presets: document.getElementById("presets"),
  controls: document.getElementById("controls"),
  controlsEmpty: document.getElementById("controls-empty"),
  modes: document.getElementById("watercare-modes"),
  careCopy: document.getElementById("watercare-copy"),
  schedules: document.getElementById("schedules"),
  reminders: document.getElementById("reminders"),
  sensors: document.getElementById("sensors"),
  sensorsEmpty: document.getElementById("sensors-empty"),
  filter: document.getElementById("filter-pill"),
  telemetry: document.getElementById("telemetry"),
  errors: document.getElementById("error-line"),
  registers: document.getElementById("register-body"),
  search: document.getElementById("register-search"),
};

function showBanner(message) {
  els.banner.hidden = !message;
  els.banner.textContent = message || "";
}

async function api(path, body) {
  const response = await fetch(path, {
    method: body === undefined ? "GET" : "POST",
    headers: body === undefined ? {} : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const payload = await response.json().catch(() => ({ detail: response.statusText }));
  if (!response.ok) {
    const detail = payload.detail || "Request failed";
    throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
  }
  return payload;
}

function formatTemp(value, unit) {
  if (value === null || value === undefined) return "—";
  return `${Number(value).toFixed(1)}${unit || ""}`;
}

function render(snapshot) {
  state.snapshot = snapshot;
  const connection = snapshot.connection || "offline";
  els.badge.className = `badge ${connection}`;
  els.badge.textContent = connection === "connected" ? "Connected" : connection === "offline" ? "Offline" : "Reconnecting";
  const hardware = snapshot.hardware || {};
  els.rf.textContent = hardware.rf_signal_percent == null ? "RF —" : `RF ${hardware.rf_signal_percent}% · ch ${hardware.rf_channel ?? "—"}`;
  els.net.textContent = hardware.ip_address ? `${hardware.ip_address} · ${hardware.mac_address || "no MAC"}` : "No address";
  showBanner(connection === "connected" ? "" : snapshot.connection_detail || "Spa unavailable");

  const temp = snapshot.temperature || {};
  const unit = temp.unit || "";
  els.current.textContent = temp.temperature_valid ? formatTemp(temp.current, unit) : "—";
  const shownSetpoint = state.pendingSetpoint ?? temp.setpoint;
  els.setpoint.textContent = formatTemp(shownSetpoint, unit);
  els.effective.textContent = temp.real_setpoint == null
    ? "Effective setpoint —"
    : `Effective setpoint ${formatTemp(temp.real_setpoint, unit)}`;
  els.heater.textContent = temp.heating ? "Heater heating" : temp.cooling ? "Cooling" : `Heater ${temp.heater || "idle"}`;
  els.heater.className = temp.heating ? "pill heating" : "pill";
  if (!temp.available) {
    els.note.textContent = "Temperature appears when the pack is connected.";
  } else if (!temp.temperature_valid) {
    els.note.textContent = "The pack says the water temperature is not valid yet.";
  } else {
    els.note.textContent = `Range ${formatTemp(temp.minimum, unit)} to ${formatTemp(temp.maximum, unit)}`;
  }
  renderPresets(temp);
  renderControls(snapshot);
  renderCare(snapshot);
  renderSensors(snapshot);
  renderSettings(snapshot);
  renderTelemetry(snapshot);
}

function renderPresets(temp) {
  els.presets.replaceChildren();
  if (!temp.available || temp.minimum == null || temp.maximum == null) return;
  const unit = temp.unit || "";
  const span = temp.maximum - temp.minimum;
  const values = [temp.minimum, temp.minimum + span * 0.5, temp.maximum - (temp.unit_code === "C" ? 1 : 2), temp.maximum];
  const unique = [...new Set(values.map((value) => Math.round(value * 2) / 2))];
  unique.forEach((value) => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "preset";
    button.textContent = formatTemp(value, unit);
    button.addEventListener("click", () => queueSetpoint(value));
    els.presets.append(button);
  });
}

function renderControls(snapshot) {
  const devices = [...(snapshot.accessories || []), ...(snapshot.lights || []), ...(snapshot.switches || [])];
  els.controls.replaceChildren();
  els.controlsEmpty.hidden = devices.length > 0;
  devices.forEach((device) => {
    const card = document.createElement("article");
    card.className = device.is_on ? "device on" : "device";
    const head = document.createElement("header");
    const title = document.createElement("strong");
    title.textContent = device.name;
    const kind = document.createElement("span");
    kind.className = "muted";
    kind.textContent = device.kind || "light";
    head.append(title, kind);
    const states = document.createElement("div");
    states.className = "states";
    const modes = device.modes && device.modes.length ? device.modes : ["OFF", "ON"];
    modes.forEach((mode) => {
      const button = document.createElement("button");
      button.type = "button";
      const active = String(device.state).toUpperCase() === String(mode).toUpperCase()
        || (mode === "ON" && device.is_on && !modes.includes(device.state));
      button.className = active ? "active" : "";
      button.textContent = mode;
      button.addEventListener("click", () => commandDevice(device, mode));
      states.append(button);
    });
    if (device.variable_speed) {
      [25, 50, 75, 100].forEach((speed) => {
        const button = document.createElement("button");
        button.type = "button";
        button.textContent = `${speed}%`;
        button.className = device.percentage === speed ? "active" : "";
        button.addEventListener("click", () => commandDevice(device, String(speed)));
        states.append(button);
      });
    }
    card.append(head, states);
    els.controls.append(card);
  });
}

function renderCare(snapshot) {
  const care = snapshot.water_care || {};
  els.modes.replaceChildren();
  (care.modes || []).forEach((mode) => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = mode === care.mode ? "mode active" : "mode";
    button.textContent = mode;
    button.addEventListener("click", () => run(() => api("/api/watercare", { mode })));
    els.modes.append(button);
  });
  els.careCopy.textContent = care.mode
    ? (care.descriptions && care.descriptions[care.mode]) || care.mode
    : "Water care modes appear when the pack is connected.";
  const filterBits = [];
  if (care.filter_clean != null) filterBits.push(care.filter_clean ? "Filter clean" : "Filter not clean");
  if (care.filter_purge != null) filterBits.push(care.filter_purge ? "Purge running" : "Purge idle");
  els.filter.textContent = filterBits.join(" · ") || "Filter —";

  const schedules = care.schedules || [];
  const keepEditor =
    state.editingSchedule &&
    els.schedules.querySelector(".schedule.editing") &&
    schedules.some((schedule) => scheduleKey(schedule) === state.editingSchedule);
  if (
    state.editingSchedule &&
    !schedules.some((schedule) => scheduleKey(schedule) === state.editingSchedule)
  ) {
    state.editingSchedule = null;
  }

  if (!keepEditor) {
    els.schedules.replaceChildren();
    schedules.forEach((schedule) => {
      const key = scheduleKey(schedule);
      if (state.editingSchedule === key) {
        els.schedules.append(scheduleEditor(schedule));
        return;
      }
      const row = document.createElement("div");
      row.className = "schedule";
      const copy = document.createElement("div");
      copy.className = "schedule-copy";
      const label = document.createElement("span");
      label.textContent = `${schedule.mode} · ${titleCase(schedule.schedule_type)}`;
      const when = document.createElement("strong");
      when.textContent = `${formatDays(schedule)} · ${formatTime(schedule.start_hour, schedule.start_minute)}–${formatTime(schedule.stop_hour, schedule.stop_minute)}`;
      copy.append(label, when);
      const edit = document.createElement("button");
      edit.type = "button";
      edit.className = "button";
      edit.textContent = "Edit";
      edit.addEventListener("click", () => {
        state.editingSchedule = key;
        if (state.snapshot) renderCare(state.snapshot);
      });
      row.append(copy, edit);
      els.schedules.append(row);
    });
  }

  els.reminders.replaceChildren();
  const reminders = snapshot.reminders || [];
  if (!reminders.length) {
    const empty = document.createElement("p");
    empty.className = "muted";
    empty.textContent = "No maintenance reminders reported.";
    els.reminders.append(empty);
  }
  reminders.forEach((reminder) => {
    const row = document.createElement("div");
    row.className = "reminder";
    if (reminder.days_remaining < 0) row.classList.add("overdue");
    else if (reminder.days_remaining <= 7) row.classList.add("due");
    const copy = document.createElement("div");
    copy.className = "reminder-copy";
    const name = document.createElement("span");
    name.textContent = reminder.name;
    const days = document.createElement("strong");
    days.textContent = reminder.status;
    copy.append(name, days);
    const reset = document.createElement("button");
    reset.type = "button";
    reset.className = "button";
    reset.textContent = reminder.reset_days ? `Reset ${reminder.reset_days}d` : "Reset";
    reset.addEventListener("click", () => {
      run(() => api(`/api/reminders/${encodeURIComponent(reminder.id)}`, { action: "reset" }));
    });
    row.append(copy, reset);
    els.reminders.append(row);
  });
}

function settingLabel(setting, value) {
  return (setting.labels && setting.labels[value]) || String(value);
}

function renderSettings(snapshot) {
  const settings = snapshot.settings || {};
  const items = settings.items || [];
  const signature = JSON.stringify(items.map((item) => [item.id, item.value, item.writable]));
  const editing = els.settingsGroups.contains(document.activeElement)
    || els.settingsGroups.querySelector(".setting.dirty");
  if (editing) return;
  if (els.settingsGroups.dataset.signature === signature && els.settingsGroups.childElementCount) return;
  els.settingsGroups.dataset.signature = signature;
  els.settingsGroups.replaceChildren();
  els.settingsEmpty.hidden = items.length > 0;
  const groups = [];
  items.forEach((setting) => {
    if (!groups.includes(setting.group)) groups.push(setting.group);
  });
  groups.forEach((group) => {
    const section = document.createElement("section");
    section.className = "settings-group";
    const heading = document.createElement("h3");
    heading.textContent = group;
    section.append(heading);
    items.filter((setting) => setting.group === group).forEach((setting) => {
      section.append(settingRow(setting));
    });
    els.settingsGroups.append(section);
  });
}

function settingRow(setting) {
  const row = document.createElement("div");
  row.className = "setting";
  const label = document.createElement("label");
  label.textContent = setting.unit ? `${setting.name} (${setting.unit})` : setting.name;
  const controls = document.createElement("div");
  controls.className = "setting-row";
  let input;
  if (setting.kind === "enum") {
    input = document.createElement("select");
    (setting.options || []).forEach((option) => {
      const item = document.createElement("option");
      item.value = option;
      item.textContent = settingLabel(setting, option);
      input.append(item);
    });
    input.value = String(setting.value ?? "");
  } else {
    input = document.createElement("input");
    if (setting.kind === "time") {
      input.type = "time";
      input.value = String(setting.value || "00:00");
    } else {
      input.type = "number";
      input.step = setting.kind === "temperature" ? "0.5" : String(setting.step || 1);
      if (setting.minimum != null) input.min = String(setting.minimum);
      if (setting.maximum != null) input.max = String(setting.maximum);
      input.value = setting.value == null ? "" : String(setting.value);
    }
  }
  input.disabled = !setting.writable;
  input.addEventListener("input", () => row.classList.add("dirty"));
  input.addEventListener("change", () => row.classList.add("dirty"));
  const save = document.createElement("button");
  save.type = "button";
  save.className = "button";
  save.textContent = "Save";
  save.disabled = !setting.writable;
  save.addEventListener("click", () => {
    const next = setting.kind === "number" || setting.kind === "temperature"
      ? Number(input.value)
      : input.value;
    if (setting.id === "LockMode" && next === "FULL") {
      if (!window.confirm("Full lock disables the spa keypad until it is unlocked.")) return;
    }
    row.classList.remove("dirty");
    run(() => api("/api/settings", { id: setting.id, value: next }));
  });
  controls.append(input, save);
  row.append(label, controls);
  return row;
}

function showPage(page) {
  state.page = page;
  const settings = page === "settings";
  els.controlPage.hidden = settings;
  els.settingsPage.hidden = !settings;
  els.navControl.classList.toggle("active", !settings);
  els.navSettings.classList.toggle("active", settings);
}

function renderSensors(snapshot) {
  const sensors = (snapshot.diagnostics && snapshot.diagnostics.sensors) || [];
  els.sensors.replaceChildren();
  els.sensorsEmpty.hidden = sensors.length > 0;
  sensors.forEach((sensor) => {
    const row = document.createElement("div");
    row.className = "sensor";
    const name = document.createElement("span");
    name.textContent = sensor.name;
    const value = document.createElement("strong");
    const unit = sensor.unit ? ` ${sensor.unit}` : "";
    if (sensor.binary) {
      value.textContent = sensor.is_on ? "On" : "Off";
    } else {
      value.textContent = `${sensor.state ?? "—"}${unit}`;
    }
    row.append(name, value);
    els.sensors.append(row);
  });
}

function renderTelemetry(snapshot) {
  const hardware = snapshot.hardware || {};
  const diagnostics = snapshot.diagnostics || {};
  const rows = [
    ["EN firmware", hardware.firmware_en],
    ["CO firmware", hardware.firmware_co],
    ["Pack", hardware.pack_type],
    ["Pack revision", hardware.pack_revision],
    ["Config / log", `${hardware.config_version ?? "—"} / ${hardware.log_version ?? "—"}`],
    ["SpaPackStruct", hardware.spa_pack_struct],
    ["RF link", hardware.rf_link],
    ["Ping", hardware.ping_latency_ms == null ? "—" : `${hardware.ping_latency_ms} ms`],
    ["Heartbeat age", hardware.heartbeat_age_seconds == null ? "—" : `${hardware.heartbeat_age_seconds}s`],
    ["Last ping", hardware.last_ping_at || "—"],
    ["Last data", hardware.last_data_at || "—"],
    ["Library state", diagnostics.library_state || "—"],
    ["Last error", diagnostics.last_error || "—"],
    ["Reconnect attempt", diagnostics.reconnect_attempt || 0],
    ["Next retry", diagnostics.next_retry_seconds == null ? "—" : `${diagnostics.next_retry_seconds}s`],
  ];
  els.telemetry.replaceChildren();
  rows.forEach(([label, value]) => {
    const wrap = document.createElement("div");
    const dt = document.createElement("dt");
    const dd = document.createElement("dd");
    dt.textContent = label;
    dd.textContent = value == null || value === "" ? "—" : String(value);
    wrap.append(dt, dd);
    els.telemetry.append(wrap);
  });
  const errors = diagnostics.errors || [];
  els.errors.textContent = errors.length ? errors.join(", ") : (diagnostics.error_summary || "No active faults");
  els.errors.className = errors.length ? "fault bad" : "fault";
  renderRegisters(diagnostics.registers || []);
}

function renderRegisters(registers) {
  const query = state.registerQuery.trim().toLowerCase();
  els.registers.replaceChildren();
  registers
    .filter((row) => !query || `${row.key} ${row.tag} ${row.value}`.toLowerCase().includes(query))
    .forEach((row) => {
      const tr = document.createElement("tr");
      [row.key, row.value == null ? "—" : String(row.value), row.accessor_type || ""].forEach((value) => {
        const td = document.createElement("td");
        td.textContent = value;
        tr.append(td);
      });
      els.registers.append(tr);
    });
}

function pad(value) {
  return String(value).padStart(2, "0");
}

function titleCase(value) {
  const text = String(value || "").toLowerCase();
  return text ? text[0].toUpperCase() + text.slice(1) : "";
}

function scheduleKey(schedule) {
  return `${schedule.mode}|${schedule.schedule_type}|${schedule.number}`;
}

function formatTime(hour, minute) {
  return `${pad(hour)}:${pad(minute)}`;
}

function formatDays(schedule) {
  if (schedule.start_day === 0 && schedule.stop_day === 6) return "Everyday";
  if (schedule.start_day === 1 && schedule.stop_day === 5) return "Weekdays";
  if (schedule.start_day === 6 && schedule.stop_day === 0) return "Weekend";
  if (schedule.start_day === schedule.stop_day) return DAYS[schedule.start_day] || "Day";
  return `${DAYS[schedule.start_day] || "?"}–${DAYS[schedule.stop_day] || "?"}`;
}

function dayPreset(schedule) {
  if (schedule.start_day === 0 && schedule.stop_day === 6) return "everyday";
  if (schedule.start_day === 1 && schedule.stop_day === 5) return "weekday";
  if (schedule.start_day === 6 && schedule.stop_day === 0) return "weekend";
  return "custom";
}

function daysFromPreset(preset, startDay, stopDay) {
  if (preset === "everyday") return [0, 6];
  if (preset === "weekday") return [1, 5];
  if (preset === "weekend") return [6, 0];
  return [Number(startDay), Number(stopDay)];
}

function parseTime(value) {
  const match = /^(\d{2}):(\d{2})$/.exec(value || "");
  if (!match) throw new Error("Enter a start and stop time");
  return [Number(match[1]), Number(match[2])];
}

function scheduleEditor(schedule) {
  const form = document.createElement("form");
  form.className = "schedule editing";
  const title = document.createElement("strong");
  title.textContent = `${schedule.mode} · ${titleCase(schedule.schedule_type)}`;

  const days = document.createElement("label");
  days.textContent = "Days";
  const preset = document.createElement("select");
  preset.name = "days";
  [
    ["everyday", "Everyday"],
    ["weekday", "Weekdays"],
    ["weekend", "Weekend"],
    ["custom", "Custom"],
  ].forEach(([value, text]) => {
    const option = document.createElement("option");
    option.value = value;
    option.textContent = text;
    preset.append(option);
  });
  preset.value = dayPreset(schedule);
  days.append(preset);

  const custom = document.createElement("div");
  custom.className = "schedule-custom";
  const startDay = daySelect("start_day", schedule.start_day);
  const stopDay = daySelect("stop_day", schedule.stop_day);
  custom.append(startDay.wrap, stopDay.wrap);
  custom.hidden = preset.value !== "custom";
  preset.addEventListener("change", () => {
    custom.hidden = preset.value !== "custom";
  });

  const start = timeField("Start", formatTime(schedule.start_hour, schedule.start_minute));
  const stop = timeField("Stop", formatTime(schedule.stop_hour, schedule.stop_minute));

  const actions = document.createElement("div");
  actions.className = "schedule-actions";
  const save = document.createElement("button");
  save.type = "submit";
  save.className = "button";
  save.textContent = "Save";
  const cancel = document.createElement("button");
  cancel.type = "button";
  cancel.className = "button";
  cancel.textContent = "Cancel";
  cancel.addEventListener("click", () => {
    state.editingSchedule = null;
    if (state.snapshot) renderCare(state.snapshot);
  });
  actions.append(save, cancel);

  form.append(title, days, custom, start.wrap, stop.wrap, actions);
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    try {
      const [startHour, startMinute] = parseTime(start.input.value);
      const [stopHour, stopMinute] = parseTime(stop.input.value);
      const [nextStartDay, nextStopDay] = daysFromPreset(
        preset.value,
        startDay.select.value,
        stopDay.select.value
      );
      state.editingSchedule = null;
      run(() =>
        api("/api/watercare/schedule", {
          mode: schedule.mode,
          schedule_type: schedule.schedule_type,
          number: schedule.number,
          start_day: nextStartDay,
          stop_day: nextStopDay,
          start_hour: startHour,
          start_minute: startMinute,
          stop_hour: stopHour,
          stop_minute: stopMinute,
        })
      );
    } catch (error) {
      showBanner(error.message);
    }
  });
  return form;
}

function daySelect(name, value) {
  const wrap = document.createElement("label");
  wrap.textContent = name === "start_day" ? "From" : "To";
  const select = document.createElement("select");
  select.name = name;
  DAYS.forEach((day, index) => {
    const option = document.createElement("option");
    option.value = String(index);
    option.textContent = day;
    select.append(option);
  });
  select.value = String(value);
  wrap.append(select);
  return { wrap, select };
}

function timeField(label, value) {
  const wrap = document.createElement("label");
  wrap.textContent = label;
  const input = document.createElement("input");
  input.type = "time";
  input.required = true;
  input.value = value;
  wrap.append(input);
  return { wrap, input };
}

async function run(action) {
  try {
    const result = await action();
    if (result.state) render(result.state);
    else if (result.connection) render(result);
    showBanner(state.snapshot && state.snapshot.connection !== "connected" ? state.snapshot.connection_detail : "");
  } catch (error) {
    showBanner(error.message);
  }
}

function commandDevice(device, mode) {
  const light = (state.snapshot.lights || []).some((item) => item.id === device.id);
  const path = light ? `/api/light/${encodeURIComponent(device.id)}` : `/api/accessory/${encodeURIComponent(device.id)}`;
  const body = light ? { mode } : { state: mode };
  run(() => api(path, body));
}

function queueSetpoint(value) {
  const temp = state.snapshot && state.snapshot.temperature;
  if (!temp || !temp.available) return;
  const next = Math.min(temp.maximum, Math.max(temp.minimum, value));
  state.pendingSetpoint = next;
  els.setpoint.textContent = formatTemp(next, temp.unit);
  clearTimeout(state.setpointTimer);
  state.setpointTimer = setTimeout(() => {
    const target = state.pendingSetpoint;
    run(() => api("/api/temperature", { temperature: target })).finally(() => {
      state.pendingSetpoint = null;
      if (state.snapshot) render(state.snapshot);
    });
  }, 450);
}

function nudge(direction) {
  const temp = state.snapshot && state.snapshot.temperature;
  if (!temp || temp.setpoint == null) return;
  const step = temp.unit_code === "C" ? 0.5 : 1;
  const base = state.pendingSetpoint ?? temp.setpoint;
  queueSetpoint(base + direction * step);
}

function connectSocket() {
  const protocol = location.protocol === "https:" ? "wss" : "ws";
  const socket = new WebSocket(`${protocol}://${location.host}/ws`);
  state.socket = socket;
  socket.addEventListener("open", () => {
    state.reconnectMs = 1000;
    socket.send(JSON.stringify({ type: "state" }));
  });
  socket.addEventListener("message", (event) => {
    const message = JSON.parse(event.data);
    if (message.type === "state") render(message.state);
    if (message.type === "error") showBanner(message.detail);
  });
  socket.addEventListener("close", () => {
    showBanner("Live connection lost. Reconnecting…");
    setTimeout(connectSocket, state.reconnectMs);
    state.reconnectMs = Math.min(state.reconnectMs * 2, 15000);
  });
}

els.navControl.addEventListener("click", () => showPage("control"));
els.navSettings.addEventListener("click", () => showPage("settings"));
document.getElementById("temp-down").addEventListener("click", () => nudge(-1));
document.getElementById("temp-up").addEventListener("click", () => nudge(1));
document.getElementById("all-off").addEventListener("click", () => run(() => api("/api/all-off", {})));
document.getElementById("reset-reminders").addEventListener("click", () => {
  if (!window.confirm("Reset every maintenance reminder to the pack defaults?")) return;
  run(() => api("/api/reminders/reset-all", {}));
});
document.getElementById("rescan-button").addEventListener("click", () => run(() => api("/api/rescan", {})));
els.search.addEventListener("input", () => {
  state.registerQuery = els.search.value;
  if (state.snapshot) renderRegisters(state.snapshot.diagnostics.registers || []);
});

if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("/sw.js").catch(() => {});
}

api("/api/state").then(render).catch((error) => showBanner(error.message));
connectSocket();
setInterval(() => {
  if (state.socket && state.socket.readyState === WebSocket.OPEN) {
    state.socket.send(JSON.stringify({ type: "ping" }));
  }
}, 20000);
