/* app.js -- the intersection page. All the building happens in worker.js (Python).
   Same structure as road/app.js. */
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
// Form: one block of Edge A / Edge B rows per road (3 to MAX_ROADS)
// ---------------------------------------------------------------------------
let MIN_ROADS = 3, MAX_ROADS = 8;
let roadCount = 3;

function coordValues() {
  return [...$("coords").querySelectorAll("input")].map((i) => [i.id, i.value]);
}

function buildCoordInputs() {
  const keep = new Map(coordValues());
  const grid = $("coords");
  grid.replaceChildren();
  for (let n = 1; n <= roadCount; n++) {
    const head = document.createElement("div");
    head.className = "road-head";
    head.textContent = `Road ${n}`;
    if (roadCount > MIN_ROADS) {
      const remove = document.createElement("button");
      remove.textContent = "Remove";
      remove.onclick = () => removeRoad(n);
      head.appendChild(remove);
    }
    grid.appendChild(head);
    grid.appendChild(document.createElement("span"));        // over the Edge labels
    for (const axis of "XYZ") {
      const s = document.createElement("span");
      s.className = "ax";
      s.textContent = axis;
      grid.appendChild(s);
    }
    for (const edge of ["a", "b"]) {
      const name = document.createElement("span");
      name.textContent = `Edge ${edge.toUpperCase()}`;
      grid.appendChild(name);
      for (const axis of "xyz") {
        const input = document.createElement("input");
        input.type = "number";          // iPhone shows a keyboard with the minus sign
        input.step = "1";
        input.id = `r${n}${edge}_${axis}`;
        input.value = keep.get(input.id) ?? "";
        input.addEventListener("input", markStale);
        grid.appendChild(input);
      }
    }
  }
  $("addRoad").disabled = roadCount >= MAX_ROADS;
}

function addRoad() {
  if (roadCount >= MAX_ROADS) return;
  roadCount++;
  buildCoordInputs();
  markStale();
}

function removeRoad(n) {
  // Shift the later roads up one so the numbering stays 1, 2, 3...
  const values = new Map(coordValues());
  for (let k = n; k < roadCount; k++) {
    for (const edge of ["a", "b"]) for (const axis of "xyz") {
      values.set(`r${k}${edge}_${axis}`, values.get(`r${k + 1}${edge}_${axis}`) ?? "");
    }
  }
  roadCount--;
  buildCoordInputs();
  for (const [id, v] of values) if ($(id)) $(id).value = v;
  markStale();
}

$("addRoad").onclick = addRoad;

function updateRows() {
  $("radiusRow").classList.toggle("off", !$("roundabout").checked);
}

function optionalNumber(id, label) {
  const v = $(id).value.trim();
  if (!v) return null;
  const n = Number(v);
  if (!Number.isFinite(n) || n < 0) throw new Error(`${label} must be a positive number (or blank for auto).`);
  return n;
}

function readParams() {
  const roads = [];
  for (let n = 1; n <= roadCount; n++) {
    roads.push(["a", "b"].map((edge) => [..."xyz"].map((axis) => {
      const v = $(`r${n}${edge}_${axis}`).value.trim();
      if (!/^-?\d+$/.test(v)) throw new Error(`Road ${n} Edge ${edge.toUpperCase()} needs whole-number X, Y and Z values.`);
      return parseInt(v, 10);
    })));
  }
  const roundabout = $("roundabout").checked;
  return {
    roads,
    roundabout,
    radius: roundabout ? optionalNumber("radius", "Roundabout radius") : null,
    corner_radius: optionalNumber("corner", "Corner radius"),
  };
}

// Any change after a preview means the shown junction is out of date.
function markStale() {
  if (!$("result").classList.contains("hidden")) {
    $("result").classList.add("hidden");
    result = null;
  }
}

$("roundabout").addEventListener("change", () => { updateRows(); markStale(); });
["radius", "corner"].forEach((id) => $(id).addEventListener("input", markStale));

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
}
window.addEventListener("resize", drawPreview);

// ---------------------------------------------------------------------------
// Generate + send
// ---------------------------------------------------------------------------
let result = null;   // { file, bytes, name }

$("runBtn").onclick = async () => {
  let params;
  try { params = readParams(); } catch (e) { return alert(e.message); }
  const name = safeName($("fileName").value) || "Intersection";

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
    alert("Couldn't build the intersection\n\n" + e.message);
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
  share(result.file, { title: `Intersection: ${result.name}`, text: `For ${CONFIG.EMAIL_TO}` });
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
  MIN_ROADS = opts.min_roads;
  MAX_ROADS = opts.max_roads;
  buildCoordInputs();
  updateRows();
  $("runBtn").disabled = false;
}

buildCoordInputs();
updateRows();

if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("sw.js").catch(() => {});
}
