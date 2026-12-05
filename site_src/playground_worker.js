// Runs Exhale's Python package in Pyodide, off the page's main thread.
// Off the main thread, a live Claude call (a synchronous request) never freezes the page.
const PYODIDE_URL = "__PYODIDE_URL__";
let handle = null;

async function boot() {
  const progress = (pct, step) => postMessage({type: "progress", pct, step});
  progress(15, "Loading the Python runtime (Pyodide)…");
  importScripts(PYODIDE_URL + "pyodide.js");
  const py = await loadPyodide({indexURL: PYODIDE_URL});
  progress(45, "Loading pydantic and PyYAML…");
  await py.loadPackage(["pydantic", "pyyaml"]);
  progress(70, "Unpacking Exhale's code, policies and synthetic data…");
  const buf = await (await fetch("exhale-bundle.zip")).arrayBuffer();
  py.unpackArchive(buf, "zip", {extractDir: "/home/pyodide/exhale-agents"});
  progress(90, "Starting the playground…");
  py.runPython(`import sys; sys.path.insert(0, "/home/pyodide/exhale-agents/src")
from exhale import playground`);
  handle = py.globals.get("playground").handle;
  postMessage({type: "ready"});
}

onmessage = (e) => {
  const {id, request} = e.data;
  try {
    postMessage({type: "result", id, data: JSON.parse(handle(JSON.stringify(request)))});
  } catch (err) {
    postMessage({type: "result", id, data: {error: String(err).split("\n").slice(-2).join(" ")}});
  }
};

boot().catch(err => postMessage({type: "failed", message: String(err)}));
