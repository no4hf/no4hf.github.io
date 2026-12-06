/* worker.js -- runs the bridge Python (Pyodide) off the main thread so the
   page stays responsive. Talks to app.js with {id, type, ...}.
   Nothing is stored on the device: Python's files live in memory. */

const PYODIDE_URL = "https://cdn.jsdelivr.net/pyodide/v0.27.2/full/";
importScripts(PYODIDE_URL + "pyodide.js");

const CODE = "/app/code";
const PY_FILES = ["bridge_generator.py", "schem_writer.py", "mcschematic.py", "web_api.py"];

let py, FS, api;

const post = (msg, transfer = []) => postMessage(msg, transfer);
const status = (text) => post({ type: "status", text });

async function fetchBytes(url) {
  const r = await fetch(url, { cache: "no-cache" });
  if (!r.ok) throw new Error(`Couldn't load ${url.split("/").pop()} (${r.status})`);
  return new Uint8Array(await r.arrayBuffer());
}

async function init() {
  status("Downloading Python (first time only)…");
  py = await loadPyodide({ indexURL: PYODIDE_URL });
  FS = py.FS;
  FS.mkdirTree(CODE);
  status("Loading bridge code…");
  const files = await Promise.all(PY_FILES.map((f) => fetchBytes("py/" + f)));
  PY_FILES.forEach((f, i) => FS.writeFile(`${CODE}/${f}`, files[i]));
  py.runPython(`
import sys, os
sys.path.insert(0, "${CODE}")
os.chdir("${CODE}")
`);
  api = py.pyimport("web_api");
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

const handlers = {
  async options() { return JSON.parse(api.options()); },
  async generate({ params }) { return JSON.parse(api.generate(JSON.stringify(params))); },
  async tower_note({ params }) { return api.tower_note(JSON.stringify(params)); },
  async save({ name }) {
    const out = JSON.parse(api.save(name));
    return { ...out, schem: readFile(out.path) };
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
      const result = await handlers[type](data);
      const transfer = result && result.schem instanceof Uint8Array ? [result.schem.buffer] : [];
      post({ id, ok: true, result }, transfer);
    } catch (e) {
      post({ id, ok: false, error: cleanError(e) });
    }
  }, () => post({ id, ok: false, error: "Python didn't start. Check your connection and reload." }));
};
