/* app.js -- the switchback page. All the building happens in worker.js (Python).
   Same structure as road/app.js and intersection/app.js. */
"use strict";

const $ = (id) => document.getElementById(id);

// ---------------------------------------------------------------------------
// Worker plumbing
// ---------------------------------------------------------------------------
const worker = new Worker("worker.js");
const pending = new Map();
let nextId = 1;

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
const POINTS = [["start_a", "Start A"], ["start_b", "Start B"], ["end_a", "End A"], ["end_b", "End B"]];
let MAX_HAIRPINS = 40;

function buildCoordInputs() {
  const grid = $("coords");
  for (const [key, label] of POINTS) {
    const name = document.createElement("span");
    name.textContent = label;
    grid.appendChild(name);
    for (const axis of "xyz") {
      const input = document.createElement("input");
      input.type = "number";          // iPhone shows a keyboard with the minus sign
      input.step = "1";
      input.id = `${key}_${axis}`;
      input.addEventListener("input", markStale);
      grid.appendChild(input);
    }
  }
}

function fillSelect(select, names, value) {
  select.replaceChildren(...names.map((n) => new Option(n.replace(/_/g, " "), n)));
  if (value) select.value = value;
}

function updateRows() {
  $("barsRow").classList.toggle("off", !$("guardRails").checked);
}

function number(id, label, { whole = false, optional = false, min = 0 } = {}) {
  const v = $(id).value.trim();
  if (!v && optional) return null;
  const n = Number(v);
  if (!v || !Number.isFinite(n) || n < min || (whole && !Number.isInteger(n))) {
    throw new Error(`${label} must be ${whole ? "a whole number" : "a number"} of at least ${min}` +
                    (optional ? " (or blank for auto)." : "."));
  }
  return n;
}

function readParams() {
  const params = {};
  for (const [key, label] of POINTS) {
    params[key] = [..."xyz"].map((axis) => {
      const v = $(`${key}_${axis}`).value.trim();
      if (!/^-?\d+$/.test(v)) throw new Error(`${label} needs whole-number X, Y and Z values.`);
      return parseInt(v, 10);
    });
  }
  const hairpins = number("hairpins", "Hairpins", { whole: true, optional: true });
  if (hairpins !== null && hairpins > MAX_HAIRPINS) throw new Error(`Hairpins can be at most ${MAX_HAIRPINS}.`);
  return {
    ...params,
    width: number("width", "Road width", { whole: true, min: 1 }),
    max_grade: number("grade", "Max grade", { min: 1 }),
    hairpins,
    hairpin_radius: number("radius", "Hairpin radius", { optional: true, min: 1 }),
    first_turn: $("firstTurn").value,
    guard_rails: $("guardRails").checked,
    bars: $("bars").value,
  };
}

// Any change after a preview means the shown switchback is out of date.
function markStale() {
  if (!$("result").classList.contains("hidden")) {
    $("result").classList.add("hidden");
    result = null;
  }
}

$("guardRails").addEventListener("change", () => { updateRows(); markStale(); });
["bars", "firstTurn"].forEach((id) => $(id).addEventListener("change", markStale));
["width", "grade", "hairpins", "radius"].forEach((id) => $(id).addEventListener("input", markStale));

// ---------------------------------------------------------------------------
// Preview drawing (same as the bridge app)
// ---------------------------------------------------------------------------
function drawView(canvas, rects, { flipY, maxHeight }) {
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
  drawView($("topView"), lastPreview.plan, { flipY: false, maxHeight: 420 });
  drawView($("heightView"), lastPreview.heights, { flipY: false, maxHeight: 420 });
  drawView($("profileView"), lastPreview.profile, { flipY: true, maxHeight: 200 });
}
window.addEventListener("resize", drawPreview);

// ---------------------------------------------------------------------------
// Generate + send
// ---------------------------------------------------------------------------
let result = null;   // { file, bytes, name }

$("runBtn").onclick = async () => {
  let params;
  try { params = readParams(); } catch (e) { return alert(e.message); }
  const name = safeName($("fileName").value) || "Switchback";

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
    alert("Couldn't build the switchback\n\n" + e.message);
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
  share(result.file, { title: `Switchback: ${result.name}`, text: `For ${CONFIG.EMAIL_TO}` });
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
async function onPythonReady() {
  const opts = await call("options");
  fillSelect($("bars"), opts.bars, "Iron Bars");
  MAX_HAIRPINS = opts.max_hairpins;
  updateRows();
  $("runBtn").disabled = false;
}

buildCoordInputs();
updateRows();

if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("sw.js").catch(() => {});
}
