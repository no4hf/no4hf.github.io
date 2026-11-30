/* app.js -- the page. All conversion work happens in worker.js (Python). */
"use strict";

const $ = (id) => document.getElementById(id);

// ---------------------------------------------------------------------------
// Worker plumbing
// ---------------------------------------------------------------------------
const worker = new Worker("worker.js");
const pending = new Map();
let nextId = 1;
let pythonReady = false;

function call(type, data = {}, transfer = []) {
  const id = nextId++;
  return new Promise((resolve, reject) => {
    pending.set(id, { resolve, reject });
    worker.postMessage({ id, type, ...data }, transfer);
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
  } else if (data.type === "log") {
    addLog(data.text);
  } else if (data.type === "fatal") {
    $("ready").textContent = "Couldn't start: " + data.text +
      " — the first launch needs an internet connection.";
    $("ready").classList.add("bad");
  }
};

// ---------------------------------------------------------------------------
// Small helpers
// ---------------------------------------------------------------------------
const safeName = (s) => s.replace(/[^A-Za-z0-9 _-]/g, "").trim();
const stem = (filename) => filename.replace(/\.[^.]+$/, "");
const urls = new Map();

function showPng(el, bytes) {
  // el is an <img> or a .preview box (gets an <img> inside it)
  const url = URL.createObjectURL(new Blob([bytes], { type: "image/png" }));
  if (urls.has(el)) URL.revokeObjectURL(urls.get(el));
  urls.set(el, url);
  let img = el;
  if (el.tagName !== "IMG") {
    img = el.querySelector("img") || document.createElement("img");
    el.replaceChildren(img);
  }
  img.src = url;
}

function alertError(title, err) {
  alert(`${title}\n\n${err.message || err}`);
}

function toBase64(bytes) {
  let s = "";
  for (let i = 0; i < bytes.length; i += 0x8000) {
    s += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
  }
  return btoa(s);
}

// Turns a picked image into bytes Pillow can read. PNG/GIF/BMP under the
// size limit are passed through untouched (exact colors for block
// textures); photos (JPEG/HEIC) go through a canvas so the phone's rotation
// is applied, and anything huge is shrunk to keep memory in check.
async function imageBytes(file, maxSide = 2048) {
  let source;
  try {
    source = await createImageBitmap(file);
  } catch {
    source = await new Promise((resolve, reject) => {
      const img = new Image();
      img.onload = () => resolve(img);
      img.onerror = () => reject(new Error("This picture couldn't be opened."));
      img.src = URL.createObjectURL(file);
    });
  }
  const w = source.naturalWidth || source.width;
  const h = source.naturalHeight || source.height;
  const raw = /^image\/(png|gif|bmp)$/.test(file.type);
  if (raw && Math.max(w, h) <= maxSide) {
    return { bytes: new Uint8Array(await file.arrayBuffer()), ext: file.type.split("/")[1] };
  }
  const s = Math.min(1, maxSide / Math.max(w, h));
  const canvas = document.createElement("canvas");
  canvas.width = Math.max(1, Math.round(w * s));
  canvas.height = Math.max(1, Math.round(h * s));
  const ctx = canvas.getContext("2d");
  ctx.imageSmoothingQuality = "high";
  ctx.drawImage(source, 0, 0, canvas.width, canvas.height);
  const blob = await new Promise((r) => canvas.toBlob(r, "image/png"));
  return { bytes: new Uint8Array(await blob.arrayBuffer()), ext: "png" };
}

async function uploadImage(file, prefix) {
  const { bytes, ext } = await imageBytes(file);
  return call("upload", { bytes, prefix, ext }, [bytes.buffer]);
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
// Tabs, steppers
// ---------------------------------------------------------------------------
document.querySelectorAll(".tabs button").forEach((b) => {
  b.onclick = () => {
    document.querySelectorAll(".tabs button").forEach((x) => x.classList.toggle("on", x === b));
    document.querySelectorAll("section[data-tab]").forEach((s) =>
      s.classList.toggle("on", s.dataset.tab === b.dataset.go));
    if (b.dataset.go === "saved") renderLibrary();
    window.scrollTo(0, 0);
  };
});

const steppers = {};
document.querySelectorAll("[data-stepper]").forEach((el) => {
  const key = el.dataset.stepper, min = +el.dataset.min, max = +el.dataset.max;
  const [minus, out, plus] = el.children;
  let value = +(el.dataset.value || min);
  const set = (v) => {
    value = Math.min(max, Math.max(min, v));
    out.textContent = value;
    minus.disabled = value <= min;
    plus.disabled = value >= max;
    el.dispatchEvent(new Event("change"));
  };
  minus.onclick = () => set(value - 1);
  plus.onclick = () => set(value + 1);
  steppers[key] = { get: () => value, el };
  set(value);
});

// ---------------------------------------------------------------------------
// Library (backgrounds/frames from GitHub)
// ---------------------------------------------------------------------------
let library = { backgrounds: [], frames: [] };

function fillSelect(select, names, keep) {
  const current = keep ?? select.value;
  select.replaceChildren(...names.map((n) => new Option(n, n)));
  if (names.includes(current)) select.value = current;
}

function setLibrary(lib, { pickBackground } = {}) {
  library = lib;
  fillSelect($("bgSelect"), lib.backgrounds, pickBackground);
  fillSelect($("frameSelect"), lib.frames);

  $("bgOn").disabled = !lib.backgrounds.length;
  if (!lib.backgrounds.length) $("bgOn").checked = false;
  $("frameOn").disabled = !lib.frames.length;
  if (!lib.frames.length) $("frameOn").checked = false;
  $("frameOnLabel").textContent = lib.frames.length ? "Frame image" : "Frame image (none in library)";
  toggleRows();
  if (document.querySelector('section[data-tab="saved"]').classList.contains("on")) renderLibrary();
}

function toggleRows() {
  $("bgRow").classList.toggle("hidden", !$("bgOn").checked);
  $("frameRow").classList.toggle("hidden", !$("frameOn").checked);
}

function renderLibrary() {
  for (const [kind, listEl, names] of [
    ["background", $("bgList"), library.backgrounds],
    ["frame", $("frList"), library.frames],
  ]) {
    if (!names.length) {
      listEl.innerHTML = `<div class="none">None yet.</div>`;
      continue;
    }
    listEl.replaceChildren(...names.map((name) => {
      const row = document.createElement("div");
      row.className = "item";
      row.innerHTML = `<img alt=""><span class="name"></span>`;
      row.querySelector(".name").textContent = name;
      if (pythonReady) {
        call("thumb", { kind, name })
          .then((png) => png && showPng(row.querySelector("img"), png))
          .catch(() => {});
      }
      return row;
    }));
  }
}

$("refreshBtn").onclick = async () => {
  if (!pythonReady) return;
  $("refreshBtn").disabled = true;
  try { setLibrary(await call("refreshLibrary")); renderLibrary(); }
  catch (e) { alertError("Couldn't refresh", e); }
  finally { $("refreshBtn").disabled = false; }
};

// ---------------------------------------------------------------------------
// Map Art tab
// ---------------------------------------------------------------------------
let photoPath = null;
let running = false;

function mapOptions() {
  return {
    cols: steppers.cols.get(),
    rows: steppers.rows.get(),
    staircase: $("staircase").checked,
    background: $("bgOn").checked ? $("bgSelect").value : null,
    frame: $("frameOn").checked ? $("frameSelect").value : null,
    image_path: photoPath,
  };
}

// Live preview: at most one request in flight, always for the newest settings.
let previewTimer = null, previewBusy = false, previewAgain = false;
function schedulePreview() {
  clearTimeout(previewTimer);
  previewTimer = setTimeout(updatePreview, 200);
}
async function updatePreview() {
  if (!pythonReady) return;
  if (previewBusy) { previewAgain = true; return; }
  const o = mapOptions();
  if (!o.image_path && !o.background && !o.frame) {
    $("mapPreview").innerHTML = `<span class="empty">No image</span>`;
    return;
  }
  previewBusy = true;
  try {
    showPng($("mapPreview"), await call("preview", { opts: o }));
  } catch (e) {
    addLog("Preview error: " + e.message);
  } finally {
    previewBusy = false;
    if (previewAgain) { previewAgain = false; updatePreview(); }
  }
}

["staircase", "bgOn", "bgSelect", "frameOn", "frameSelect"].forEach((id) =>
  $(id).addEventListener("change", () => { toggleRows(); schedulePreview(); }));
steppers.cols.el.addEventListener("change", schedulePreview);
steppers.rows.el.addEventListener("change", schedulePreview);

$("photoInput").onchange = async (e) => {
  const file = e.target.files[0];
  e.target.value = "";
  if (!file) return;
  $("photoName").textContent = "Loading…";
  try {
    photoPath = await uploadImage(file, "photo");
    $("photoName").textContent = file.name;
    if (!$("mapName").value.trim()) $("mapName").value = safeName(stem(file.name));
    updatePreview();
  } catch (err) {
    $("photoName").textContent = photoPath ? "Previous image kept" : "No image selected";
    alertError("Couldn't open image", err);
  }
};

function addLog(text) {
  const log = $("log");
  log.textContent += text + "\n";
  log.scrollTop = log.scrollHeight;
  const first = text.split("\n").find((l) => l.trim());
  if (running && first) $("status").textContent = first;
}

let result = null; // { png: File, schem: File, name }

function setEmailStatus(text, kind = "") {
  $("emailStatus").textContent = text;
  $("emailStatus").className = "email " + kind;
}

// Sends the .schem to CONFIG.EMAIL_TO through the Google Apps Script.
async function emailSchem(r) {
  if (!CONFIG.SCRIPT_URL) {
    setEmailStatus(`Tap below and send the .schem to ${CONFIG.EMAIL_TO}. Tapping copies the address — paste it into “To”.`);
    $("emailSchem").classList.remove("hidden");
    return;
  }
  setEmailStatus(`Emailing .schem to ${CONFIG.EMAIL_TO}…`);
  try {
    const resp = await fetch(CONFIG.SCRIPT_URL, {
      method: "POST",
      headers: { "Content-Type": "text/plain;charset=utf-8" },  // avoids a CORS preflight
      body: JSON.stringify({ action: "email", filename: r.schem.name, data: toBase64(r.schemBytes) }),
    });
    const out = await resp.json();
    if (!out.ok) throw new Error(out.error || "send failed");
    setEmailStatus(`✓ Emailed ${r.schem.name} to ${CONFIG.EMAIL_TO}`, "ok");
  } catch (e) {
    setEmailStatus(`Couldn't email automatically (${e.message}). Tap below to send it with Mail instead — ` +
                   `tapping copies ${CONFIG.EMAIL_TO} to paste into “To”.`, "bad");
    $("emailSchem").classList.remove("hidden");
  }
}

$("runBtn").onclick = async () => {
  const name = safeName($("mapName").value);
  if (!name) return alert("Please enter a name for your map.");
  const o = mapOptions();
  if (!o.image_path) {
    if (!o.background) {
      return alert("Choose a photo, or turn on a background to make a background-only map.");
    }
    if (!confirm(`No image is selected, but a background block (“${o.background}”) is.\n\n` +
                 "Generate a map using only the background block (no photo)?")) return;
  }

  running = true;
  $("runBtn").disabled = true;
  $("result").classList.add("hidden");
  $("emailSchem").classList.add("hidden");
  $("progress").classList.remove("hidden");
  $("log").textContent = "";
  $("status").textContent = `Running: ${name} (${o.cols}x${o.rows})…`;
  addLog(`Starting: ${name} (${o.cols}x${o.rows}) ...`);
  let wake = null;
  try { wake = await navigator.wakeLock?.request("screen"); } catch {}

  const t0 = performance.now();
  try {
    const r = await call("run", { params: { ...o, map_name: name } });
    result = {
      png: new File([r.png], `${r.name}.png`, { type: "image/png" }),
      schem: new File([r.schem], `${r.name}.schem`, { type: "application/octet-stream" }),
      schemBytes: r.schem,
      name: r.name,
    };
    showPng($("resultImg"), r.png);
    $("resultTitle").textContent = r.name;
    $("result").classList.remove("hidden");
    $("status").textContent = `Done in ${((performance.now() - t0) / 1000).toFixed(1)} s`;
    $("result").scrollIntoView({ behavior: "smooth", block: "start" });
    await emailSchem(result);
  } catch (e) {
    $("status").textContent = "Error";
    addLog("Error: " + e.message);
    alertError("Error", e);
  } finally {
    running = false;
    $("runBtn").disabled = false;
    wake?.release?.().catch(() => {});
  }
};

$("savePng").onclick = () => result && share(result.png);
$("emailSchem").onclick = () => {
  if (!result) return;
  // The share sheet can't fill in the recipient, so the address goes on the
  // clipboard to paste into "To".
  try { navigator.clipboard?.writeText(CONFIG.EMAIL_TO).catch(() => {}); } catch {}
  share(result.schem, { title: `Map art: ${result.name}`, text: `For ${CONFIG.EMAIL_TO}` });
};

// ---------------------------------------------------------------------------
// Background tab
// ---------------------------------------------------------------------------
let bgSrcPath = null;
$("bgInput").onchange = async (e) => {
  const file = e.target.files[0];
  e.target.value = "";
  if (!file) return;
  try {
    bgSrcPath = await uploadImage(file, "bgsrc");
    showPng($("bgSrcPreview"), (await imageBytes(file, 512)).bytes);
    $("bgSrcName").textContent = file.name;
    if (!$("bgName").value.trim()) $("bgName").value = safeName(stem(file.name));
    $("bgCreate").disabled = !pythonReady;
  } catch (err) { alertError("Couldn't open picture", err); }
};

$("bgCreate").onclick = async () => {
  const name = safeName($("bgName").value);
  if (!bgSrcPath) return alert("Choose a block picture first.");
  if (!name) return alert("Use letters, numbers, spaces, - or _ for the name.");
  if (library.backgrounds.includes(name)) {
    return alert(`A background named “${name}” is already in the library. Pick another name.`);
  }
  $("bgCreate").disabled = true;
  $("bgCreate").textContent = "Creating…";
  try {
    const r = await call("createBackground", { path: bgSrcPath, name, staircase: $("bgStair").checked });
    showPng($("bgResultImg"), r.png);
    $("bgResultHint").textContent = r.uploaded
      ? "Uploaded to GitHub — it's in the Background list now, and everyone gets it on their next launch."
      : `Usable until you close the app, but it wasn't uploaded: ${r.uploadError}`;
    $("bgResult").classList.remove("hidden");
    setLibrary(r.library, { pickBackground: name });
    schedulePreview();
  } catch (e) {
    alertError("Couldn't create background", e);
  } finally {
    $("bgCreate").disabled = false;
    $("bgCreate").textContent = "Create Background";
  }
};

// ---------------------------------------------------------------------------
// Start-up
// ---------------------------------------------------------------------------
async function onPythonReady() {
  pythonReady = true;
  setLibrary(await call("library"));
  $("runBtn").disabled = false;
  $("bgCreate").disabled = !bgSrcPath;
  updatePreview();
}

if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("sw.js").catch(() => {});
}
