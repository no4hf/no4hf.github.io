/* worker.js -- runs Python (Pyodide) off the main thread so the page stays
   responsive while a map converts. Talks to app.js with {id, type, ...}.

   Nothing is stored on the device: Python's files live in memory, and the
   backgrounds/frames are read from the GitHub repo (downloaded only when
   used; the service worker keeps a copy for offline use). */

const PYODIDE_URL = "https://cdn.jsdelivr.net/pyodide/v0.27.2/full/";
importScripts(PYODIDE_URL + "pyodide.js", "config.js");

const CODE = "/app/code";
const WORK = "/app/work";
const PY_FILES = ["mapart_core.py", "frame.py", "build_schem.py", "mcschematic.py",
                  "web_api.py", "palette.csv", "paletteS.csv"];
const FRAME_FILES = ["corner_tl", "corner_tr", "corner_bl", "corner_br",
                     "edge_top", "edge_bottom", "edge_left", "edge_right"]
  .map((p) => p + ".png").concat(["frame.json", "preview.png"]);
const BG_SUFFIX = "_background";

const REPO_PATH = `${CONFIG.APP_FOLDER}/py`;
const API = `https://api.github.com/repos/${CONFIG.GITHUB_REPO}/contents/${REPO_PATH}`;
const RAW = `https://raw.githubusercontent.com/${CONFIG.GITHUB_REPO}/${CONFIG.GITHUB_BRANCH}/${REPO_PATH}`;

let py, FS, api;
let uploadCount = 0;
// display name -> { file } for backgrounds; frames are just names
let library = { backgrounds: new Map(), frames: new Set() };
const loaded = new Set();  // "background:Stone", "frame:Gold Frame" already in memory

const post = (msg, transfer = []) => postMessage(msg, transfer);
const status = (text) => post({ type: "status", text });
const log = (text) => post({ type: "log", text: String(text) });
const exists = (path) => FS.analyzePath(path).exists;
const enc = (...parts) => parts.map(encodeURIComponent).join("/");

async function fetchBytes(url, opts = {}) {
  const r = await fetch(url, { cache: "no-cache", ...opts });
  if (!r.ok) throw new Error(`Couldn't load ${decodeURIComponent(url.split("/").pop())} (${r.status})`);
  return new Uint8Array(await r.arrayBuffer());
}

function toBase64(bytes) {
  let s = "";
  for (let i = 0; i < bytes.length; i += 0x8000) {
    s += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
  }
  return btoa(s);
}

// ---------------------------------------------------------------------------
// Library from GitHub
// ---------------------------------------------------------------------------
async function listDir(sub) {
  const r = await fetch(`${API}/${sub}?ref=${CONFIG.GITHUB_BRANCH}`,
                        { headers: { Accept: "application/vnd.github+json" } });
  if (r.status === 404) return [];
  if (!r.ok) throw new Error(`GitHub said ${r.status}`);
  return r.json();
}

function displayName(file) {
  let n = file.replace(/\.(txt|csv)$/i, "");
  if (n.toLowerCase().endsWith(BG_SUFFIX)) n = n.slice(0, -BG_SUFFIX.length);
  return n;
}

async function loadLibrary() {
  try {
    const [bgs, frames] = await Promise.all([listDir("backgrounds"), listDir("frames")]);
    library.backgrounds = new Map(bgs
      .filter((f) => f.type === "file" && /\.(txt|csv)$/i.test(f.name))
      .map((f) => [displayName(f.name), { file: f.name }]));
    library.frames = new Set(frames.filter((f) => f.type === "dir").map((f) => f.name));
  } catch (e) {
    log("Couldn't read the backgrounds/frames list from GitHub: " + e.message);
  }
}

const libraryJson = () => ({
  backgrounds: [...library.backgrounds.keys()].sort((a, b) => a.localeCompare(b)),
  frames: [...library.frames].sort((a, b) => a.localeCompare(b)),
});

async function ensure(kind, name) {
  if (!name || loaded.has(kind + ":" + name)) return;
  if (kind === "background") {
    const entry = library.backgrounds.get(name);
    if (!entry) throw new Error(`Background “${name}” isn't in the library.`);
    FS.writeFile(`${CODE}/backgrounds/${entry.file}`,
                 await fetchBytes(`${RAW}/${enc("backgrounds", entry.file)}`));
  } else {
    if (!library.frames.has(name)) throw new Error(`Frame “${name}” isn't in the library.`);
    const data = await Promise.all(FRAME_FILES.map((f) => fetchBytes(`${RAW}/${enc("frames", name, f)}`)));
    FS.mkdirTree(`${CODE}/frames/${name}`);
    FRAME_FILES.forEach((f, i) => FS.writeFile(`${CODE}/frames/${name}/${f}`, data[i]));
  }
  loaded.add(kind + ":" + name);
}

// ---------------------------------------------------------------------------
// Start-up
// ---------------------------------------------------------------------------
async function init() {
  status("Downloading Python (first time only)…");
  const libraryReady = loadLibrary();
  py = await loadPyodide({ indexURL: PYODIDE_URL, stdout: log, stderr: log });
  status("Loading image tools…");
  await py.loadPackage("pillow");
  FS = py.FS;
  FS.mkdirTree(CODE + "/backgrounds");
  FS.mkdirTree(CODE + "/frames");
  FS.mkdirTree(WORK);

  status("Loading map art code…");
  const files = await Promise.all(PY_FILES.map((f) => fetchBytes("py/" + f)));
  PY_FILES.forEach((f, i) => FS.writeFile(`${CODE}/${f}`, files[i]));
  py.runPython(`
import sys, os
sys.path.insert(0, "${CODE}")
os.chdir("${CODE}")
`);
  api = py.pyimport("web_api");
  await libraryReady;
  status("Ready");
}

function cleanError(e) {
  const text = String((e && e.message) || e);
  // Python tracebacks: keep just the message of the final exception.
  const m = [...text.matchAll(/\n(?:[\w.]+\.)?(\w*(?:Error|Exception)): /g)].pop();
  return m ? text.slice(m.index + m[0].length).trim() : text.trim();
}

function readFile(path) {
  const bytes = FS.readFile(path);
  return bytes.buffer.byteLength === bytes.byteLength ? bytes : bytes.slice();
}

async function callScript(payload) {
  if (!CONFIG.SCRIPT_URL) throw new Error("Uploading isn't set up yet (no SCRIPT_URL in config.js).");
  const r = await fetch(CONFIG.SCRIPT_URL, {
    method: "POST",
    headers: { "Content-Type": "text/plain;charset=utf-8" },  // avoids a CORS preflight
    body: JSON.stringify(payload),
  });
  const out = await r.json().catch(() => ({ ok: false, error: `Upload service replied ${r.status}` }));
  if (!out.ok) throw new Error(out.error || "Upload failed");
  return out;
}

// ---------------------------------------------------------------------------
// Requests from the page
// ---------------------------------------------------------------------------
const handlers = {
  async library() { return libraryJson(); },

  async refreshLibrary() { await loadLibrary(); return libraryJson(); },

  async upload({ bytes, prefix, ext }) {
    // A fresh name per upload so cached previews never show an old picture.
    const path = `${WORK}/${prefix}_${++uploadCount}.${ext}`;
    FS.writeFile(path, bytes);
    return path;
  },

  async thumb({ kind, name }) {
    await ensure(kind, name);
    const p = api.thumbnail(kind, name);
    return p ? readFile(p) : null;
  },

  async preview({ opts }) {
    await ensure("background", opts.background);
    await ensure("frame", opts.frame);
    return readFile(api.preview(JSON.stringify(opts)));
  },

  async createBackground({ path, name, staircase }) {
    if (library.backgrounds.has(name)) {
      throw new Error(`A background named “${name}” already exists. Pick another name.`);
    }
    const out = JSON.parse(api.create_background(path, name, staircase));
    const files = [out.txt, out.png].map((p) => ({ name: p.split("/").pop(), data: toBase64(readFile(p)) }));
    let uploaded = false, uploadError = null;
    try {
      await callScript({ action: "upload", kind: "background", name, files });
      uploaded = true;
    } catch (e) {
      uploadError = e.message;
    }
    // Usable right away this session either way.
    library.backgrounds.set(name, { file: out.txt.split("/").pop() });
    loaded.add("background:" + name);
    return { png: readFile(out.png), library: libraryJson(), uploaded, uploadError };
  },

  async run({ params }) {
    await ensure("background", params.background);
    await ensure("frame", params.frame);
    const result = JSON.parse(api.run(JSON.stringify(params), log));
    return { name: result.name, schem: readFile(result.schem), png: readFile(result.png) };
  },
};

const ready = init().catch((e) => {
  post({ type: "fatal", text: cleanError(e) });
  throw e;
});

// Python runs one job at a time, in the order they arrive.
let queue = ready;
onmessage = (event) => {
  const { id, type, ...data } = event.data;
  queue = queue.then(async () => {
    try {
      if (!api) throw new Error("Python didn't start. Check your connection and reload.");
      const result = await handlers[type](data);
      const transfer = [];
      const collect = (v) => {
        if (v instanceof Uint8Array) transfer.push(v.buffer);
        else if (v && typeof v === "object") Object.values(v).forEach(collect);
      };
      collect(result);
      post({ id, ok: true, result }, transfer);
    } catch (e) {
      post({ id, ok: false, error: cleanError(e) });
    }
  }, () => post({ id, ok: false, error: "Python didn't start. Check your connection and reload." }));
};
