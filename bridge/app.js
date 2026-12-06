/* app.js -- the page. All bridge building happens in worker.js (Python). */
"use strict";

const $ = (id) => document.getElementById(id);
const POINTS = [["start1", "Start 1"], ["start2", "Start 2"], ["end1", "End 1"], ["end2", "End 2"]];
// Rectangle mode shows only two rows: Start 1 becomes Corner A, End 2 becomes Corner B.
const RECT_ROWS = { start1: "Corner A", end2: "Corner B" };
const HINTS = {
  "4": "Start 1 and Start 2 are the two edges of the road at one end; End 1 and End 2 at the other.",
  "2": "Two opposite corners of the road's rectangle. The bridge runs along the longer side.",
};
const rowEls = {};   // key -> [label, x, y, z]
const WATER = "#cfe3f5", GROUND = "#d9c9a8";

// ---------------------------------------------------------------------------
// Worker plumbing
// ---------------------------------------------------------------------------
const worker = new Worker("worker.js");
const pending = new Map();
let nextId = 1;
let seaLevel = 62;

function call(type, data = {}) {
  const id = nextId++;
  return new Promise((resolve, reject) => {
    pending.set(id, { resolve, reject });
    worker.postMessage({ id, type, ...data });
  });
}

worker.onmessage = ({ data }) => {
  if (data.id) {
    const p = pending.get(data.id);
    pending.delete(data.id);
    data.ok ? p.resolve(data.result) : p.reject(new Error(data.error));
  } else if (data.type === "status") {
    $("ready").textContent = data.text === "Ready" ? "" : data.text;
    if (data.text === "Ready") onPythonReady();
  } else if (data.type === "fatal") {
    $("ready").textContent = "Couldn't start: " + data.text +
      " — the first launch needs an internet connection.";
    $("ready").classList.add("bad");
  }
};

// ---------------------------------------------------------------------------
// Helpers (same as the Map Art app)
// ---------------------------------------------------------------------------
const safeName = (s) => s.replace(/[^A-Za-z0-9 _-]/g, "").trim();

function toBase64(bytes) {
  let s = "";
  for (let i = 0; i < bytes.length; i += 0x8000) {
    s += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
  }
  return btoa(s);
}

function share(file, extra = {}) {
  // Must run straight from a tap -- iOS only opens the share sheet then.
  if (navigator.canShare && navigator.canShare({ files: [file] })) {
    navigator.share({ files: [file], ...extra }).catch((e) => {
      if (e.name !== "AbortError") download(file);
    });
  } else {
    download(file);
  }
}

function download(file) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(file);
  a.download = file.name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 10000);
}

// ---------------------------------------------------------------------------
// Form
// ---------------------------------------------------------------------------
function buildCoordInputs() {
  const grid = $("coords");
  for (const [key, label] of POINTS) {
    const name = document.createElement("span");
    name.textContent = label;
    grid.appendChild(name);
    rowEls[key] = [name];
    for (const axis of "xyz") {
      const input = document.createElement("input");
      input.type = "number";          // iPhone shows a keyboard with the minus sign
      input.step = "1";
      input.id = `${key}_${axis}`;
      input.addEventListener("input", () => { markStale(); updateTowerNote(); });
      grid.appendChild(input);
      rowEls[key].push(input);
    }
  }
}

function fillSelect(select, names, value) {
  select.replaceChildren(...names.map((n) => new Option(n.replace(/_/g, " "), n)));
  if (value) select.value = value;
}

const rectMode = () => $("inputMode").value === "2";

function updateMode() {
  const rect = rectMode();
  for (const [key, label] of POINTS) {
    const [name, ...inputs] = rowEls[key];
    if (key in RECT_ROWS) {
      name.textContent = rect ? RECT_ROWS[key] : label;
    } else {
      [name, ...inputs].forEach((el) => el.classList.toggle("hidden", rect));
    }
  }
  $("cornerHint").textContent = HINTS[$("inputMode").value];
}

// Tells the user straight away when the coordinates make a long bridge.
let noteTimer = null;
function updateTowerNote() {
  clearTimeout(noteTimer);
  noteTimer = setTimeout(async () => {
    let text = "";
    if (pythonReady && ($("suspension").checked || $("seaArch").checked)) {
      try { text = await call("tower_note", { params: readParams() }); } catch { text = ""; }
    }
    $("towerNote").textContent = text;
    $("towerNote").classList.toggle("hidden", !text);
  }, 250);
}

function updateRows() {
  const susp = $("suspension").checked;
  $("cableRow").classList.toggle("off", !susp);
  $("towerRow").classList.toggle("off", !susp);
  $("colorRow").classList.toggle("off", !(susp || $("guardRails").checked));
  $("floorRow").classList.toggle("hidden", !$("notOverSea").checked);
  if (!$("notOverSea").checked) $("floorY").value = seaLevel;   // back to sea level
}

function readParams() {
  const params = { rectangle: rectMode() };
  for (const [key, label] of POINTS) {
    if (rectMode() && !(key in RECT_ROWS)) { params[key] = null; continue; }
    const shown = rectMode() ? RECT_ROWS[key] : label;
    params[key] = [..."xyz"].map((axis) => {
      const v = $(`${key}_${axis}`).value.trim();
      if (!/^-?\d+$/.test(v)) throw new Error(`${shown} needs whole-number X, Y and Z values.`);
      return parseInt(v, 10);
    });
  }
  const floor = $("notOverSea").checked ? $("floorY").value.trim() : String(seaLevel);
  if (!/^-?\d+$/.test(floor)) throw new Error("Floor Y needs a whole number.");
  return {
    ...params,
    sea_arch: $("seaArch").checked,
    suspension: $("suspension").checked,
    guard_rails: $("guardRails").checked,
    tower_size: $("towerSize").value,
    color: $("color").value,
    cable: $("cable").value,
    floor_y: parseInt(floor, 10),
    over_sea: !$("notOverSea").checked,
    extra_towers: $("extraTowers").checked,
  };
}

// Any change after a preview means the shown bridge is out of date.
function markStale() {
  if (!$("result").classList.contains("hidden")) {
    $("result").classList.add("hidden");
    result = null;
  }
}

["seaArch", "suspension", "guardRails", "notOverSea", "extraTowers"].forEach((id) =>
  $(id).addEventListener("change", () => { updateRows(); markStale(); updateTowerNote(); }));
$("inputMode").addEventListener("change", () => { updateMode(); markStale(); updateTowerNote(); });
["floorY", "color", "cable", "towerSize"].forEach((id) => $(id).addEventListener("change", markStale));

// ---------------------------------------------------------------------------
// Preview drawing (same layout as the Windows preview)
// ---------------------------------------------------------------------------
function drawView(canvas, rects, { flipY, maxHeight, floorY = null, overSea = true }) {
  const dpr = window.devicePixelRatio || 1;
  const width = canvas.clientWidth;
  const pad = 8;
  const hMin = Math.min(...rects.map((r) => r[0])), hMax = Math.max(...rects.map((r) => r[2]));
  const vMin = Math.min(...rects.map((r) => r[1])), vMax = Math.max(...rects.map((r) => r[3]));
  const scale = Math.min((width - 2 * pad) / Math.max(hMax - hMin, 1),
                         (maxHeight - 2 * pad) / Math.max(vMax - vMin, 1), 20);
  const height = Math.ceil((vMax - vMin) * scale + 2 * pad);

  canvas.width = Math.round(width * dpr);
  canvas.height = Math.round(height * dpr);
  canvas.style.height = height + "px";
  const ctx = canvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, width, height);

  const px = (h) => pad + (h - hMin) * scale;
  const py = (v) => flipY ? height - pad - (v - vMin) * scale : pad + (v - vMin) * scale;

  if (floorY !== null && vMin <= floorY) {            // water / ground below the floor
    ctx.fillStyle = overSea ? WATER : GROUND;
    ctx.fillRect(0, py(floorY), width, height - py(floorY));
  }
  for (const [h0, v0, h1, v1, color] of rects) {
    const x0 = px(h0), x1 = px(h1), y0 = py(v0), y1 = py(v1);
    ctx.fillStyle = color;
    // +0.5 px overlap hides hairline gaps between neighbouring blocks
    ctx.fillRect(Math.min(x0, x1), Math.min(y0, y1), Math.abs(x1 - x0) + 0.5, Math.abs(y1 - y0) + 0.5);
  }
}

let lastPreview = null;
function drawPreview() {
  if (!lastPreview) return;
  drawView($("sideView"), lastPreview.side,
           { flipY: true, maxHeight: 260, floorY: lastPreview.floor_y, overSea: lastPreview.over_sea });
  drawView($("topView"), lastPreview.top, { flipY: false, maxHeight: 220 });
}
window.addEventListener("resize", drawPreview);

// ---------------------------------------------------------------------------
// Generate + send
// ---------------------------------------------------------------------------
let result = null;   // { file, bytes, name }

$("runBtn").onclick = async () => {
  let params;
  try { params = readParams(); } catch (e) { return alert(e.message); }
  const name = safeName($("bridgeName").value) || "Bridge";

  $("runBtn").disabled = true;
  $("runBtn").textContent = "Generating…";
  try {
    lastPreview = await call("generate", { params });
    // Write the .schem right away so the Email button can open the share
    // sheet straight from the tap (iOS needs that).
    const saved = await call("save", { name });
    result = {
      name,
      bytes: saved.schem,
      file: new File([saved.schem], `${name}.schem`, { type: "application/octet-stream" }),
    };
    const [ox, oy, oz] = saved.origin, [w, h, l] = saved.size;
    $("summary").textContent = lastPreview.summary +
      `\nSize (W x H x L): ${w} x ${h} x ${l}\nPaste min corner at: ${ox}, ${oy}, ${oz}`;
    $("resultTitle").textContent = name;
    $("emailStatus").classList.add("hidden");
    $("result").classList.remove("hidden");
    drawPreview();
    $("result").scrollIntoView({ behavior: "smooth", block: "start" });
  } catch (e) {
    alert("Couldn't build the bridge\n\n" + e.message);
  } finally {
    $("runBtn").disabled = false;
    $("runBtn").textContent = "Generate Preview";
  }
};

function setEmailStatus(text, kind = "") {
  $("emailStatus").textContent = text;
  $("emailStatus").className = "email " + kind;
}

function shareSchem() {
  // The share sheet can't fill in the recipient, so the address goes on the
  // clipboard to paste into "To".
  try { navigator.clipboard?.writeText(CONFIG.EMAIL_TO).catch(() => {}); } catch {}
  share(result.file, { title: `Bridge: ${result.name}`, text: `For ${CONFIG.EMAIL_TO}` });
}

// Sends only the .schem to CONFIG.EMAIL_TO through the Google Apps Script,
// or opens the share sheet if that isn't set up.
$("sendBtn").onclick = async () => {
  if (!result) return;
  if (!CONFIG.SCRIPT_URL) {
    setEmailStatus(`Pick Mail and paste ${CONFIG.EMAIL_TO} into “To” — the address was copied.`);
    shareSchem();
    return;
  }
  $("sendBtn").disabled = true;
  setEmailStatus(`Emailing ${result.file.name} to ${CONFIG.EMAIL_TO}…`);
  try {
    const resp = await fetch(CONFIG.SCRIPT_URL, {
      method: "POST",
      headers: { "Content-Type": "text/plain;charset=utf-8" },  // avoids a CORS preflight
      body: JSON.stringify({ action: "email", filename: result.file.name, data: toBase64(result.bytes) }),
    });
    const out = await resp.json();
    if (!out.ok) throw new Error(out.error || "send failed");
    setEmailStatus(`✓ Emailed ${result.file.name} to ${CONFIG.EMAIL_TO}`, "ok");
  } catch (e) {
    setEmailStatus(`Couldn't email automatically (${e.message}). Tap Email .schem again to use the share sheet.`, "bad");
    CONFIG.SCRIPT_URL = "";   // next tap falls back to the share sheet
  } finally {
    $("sendBtn").disabled = false;
  }
};

// ---------------------------------------------------------------------------
// Start-up
// ---------------------------------------------------------------------------
let pythonReady = false;
async function onPythonReady() {
  pythonReady = true;
  const opts = await call("options");
  seaLevel = opts.sea_level;
  fillSelect($("color"), opts.colors, "white");
  fillSelect($("cable"), opts.cables, "Iron Bars");
  updateRows();
  $("runBtn").disabled = false;
}

buildCoordInputs();
updateMode();
updateRows();

if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("sw.js").catch(() => {});
}
