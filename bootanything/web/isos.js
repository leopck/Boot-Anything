// The dashboard's part for ISO files: add one, see how it will start, delete it.

import { h, icon, size } from "./ui.js";

let upload = null; // { name, share } while a file is being sent.
let problem = "";

// A file dropped beside the marked place would otherwise replace this page.
for (const name of ["dragover", "drop"]) window.addEventListener(name, (event) => event.preventDefault());

/** Send one file. fetch() cannot tell how far an upload is, so this uses the older way. */
function send(file, redraw) {
  const request = new XMLHttpRequest();
  upload = { name: file.name, share: 0, request };
  problem = "";
  const finish = (message = "") => {
    upload = null;
    problem = message;
    redraw();
  };
  request.upload.onprogress = (event) => {
    if (!upload || !event.lengthComputable) return;
    upload.share = event.loaded / event.total;
    // Only the bar, because the dashboard is redrawn as a whole.
    const bar = document.getElementById("iso-progress");
    if (bar) bar.value = upload.share;
    const text = document.getElementById("iso-share");
    if (text) text.textContent = `${Math.floor(upload.share * 100)} %`;
  };
  request.onload = () => {
    if (request.status === 200) return finish();
    let answer = {};
    try { answer = JSON.parse(request.responseText); } catch { /* Not from Boot-Anything itself. */ }
    finish(answer.error || `Boot-Anything answered ${request.status}.`);
  };
  request.onerror = () => finish("The connection to the server was lost. Try again.");
  request.onabort = () => finish();
  request.open("PUT", `/api/isos/${encodeURIComponent(file.name)}`);
  request.setRequestHeader("Content-Type", "application/octet-stream");
  request.send(file);
  redraw();
}

function choose(files, { state, redraw }) {
  const file = files[0];
  if (!file || upload) return;
  if (!/\.iso$/i.test(file.name)) problem = "Choose a file whose name ends in .iso.";
  else if (file.size > state.free_bytes) problem = `This server has only ${size(state.free_bytes)} free.`;
  else return send(file, redraw);
  redraw();
}

function row(iso, { act }) {
  const facts = [size(iso.size_bytes), iso.is_known && iso.family, iso.memory_gb && `needs about ${iso.memory_gb} GB of memory`];
  return h("li", {},
    h("div", { class: "row" }, icon(iso.icon),
      h("div", { class: "grow" }, h("strong", {}, iso.label), h("span", { class: "muted" }, facts.filter(Boolean).join(", "))),
      h("button", {
        class: "quiet", id: `iso-remove-${iso.id}`, "aria-label": `Delete ${iso.file}`,
        onclick: () => confirm(`Delete ${iso.file} from this server?`) && act(`/api/isos/${iso.id}/remove`),
      }, "Delete")),
    iso.note && h("p", { class: `notice ${iso.is_in_menu ? "" : "warn"}` }, iso.note));
}

function sending() {
  return h("div", { class: "drop", role: "status" },
    h("p", {}, `Sending ${upload.name} `, h("span", { class: "muted", id: "iso-share" }, `${Math.floor(upload.share * 100)} %`)),
    h("progress", { id: "iso-progress", max: 1, value: upload.share, "aria-label": "Upload" }),
    h("button", { class: "quiet", id: "iso-cancel", onclick: () => upload?.request.abort() }, "Cancel"));
}

function dropArea(dashboard) {
  const input = h("input", {
    type: "file", accept: ".iso", id: "iso-file", class: "file",
    onchange: (event) => choose(event.target.files, dashboard),
  });
  return h("label", {
    class: "drop",
    ondragover: (event) => { event.preventDefault(); event.currentTarget.classList.add("over"); },
    ondragleave: (event) => event.currentTarget.classList.remove("over"),
    ondrop: (event) => { event.preventDefault(); choose(event.dataTransfer.files, dashboard); },
  }, input, h("strong", {}, "Drop an ISO file here"), h("span", { class: "muted" }, "or choose one"));
}

export function isosSection(dashboard) {
  const isos = dashboard.state.isos;
  return h("section", {}, h("h2", {}, "ISO files"),
    h("p", { class: "muted" }, "Start any ISO file. It joins the menu under ISO as soon as it is here."),
    isos.length > 0 && h("ul", { class: "rows" }, isos.map((iso) => row(iso, dashboard))),
    upload ? sending() : dropArea(dashboard),
    problem && h("p", { class: "notice bad", role: "alert" }, problem),
    h("p", { class: "hint" }, "You can also copy files into the folder data/iso on this server. Secure Boot must be off on the computer."));
}
