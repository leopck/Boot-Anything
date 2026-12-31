// The online demo's stand-in for Boot-Anything's server. It loads before app.js and answers the
// website's requests in the browser, from example.json (written by demo/build.py from demo/example.py).
// Nothing is kept: a reload starts the example again. A request it does not know fails loudly, in the
// console and on the page, so that the demo never pretends.

(() => {
  "use strict";

  const realFetch = window.fetch.bind(window);
  const SITE = new URL(".", document.baseURI).pathname; // The demo's own files, such as example.json.
  // The server's own paths, which the website names from the root. They matter when SITE is "/".
  const SERVER_PATHS = /^\/(?:api|boot|report|remote|mcp|health)(?:\/|$|\?)/;
  const ANSWER_DELAY_MS = 120;
  const TICK_MS = 1000;
  const STEP_MS = 3500; // Between the steps of a PC that starts.
  const DOWNLOAD_S = 40; // A download in the demo takes this long, whatever its size.
  const UPLOAD_BYTES_PER_MS = 400_000; // How fast an ISO file pretends to upload.
  const SIGN_IN_S = 12;
  const UPLOAD_TO_CLOUD_S = 20;
  const TIME_KEYS = new Set(["seen_at", "saved_at", "received_at", "created_at", "expires_at", "used_at", "finished_at",
    "token_created"]);
  const WINDOWS_ISO_NOTE = "This looks like Microsoft's setup disc. Add Windows 11 under Settings, and use this file there.";
  const ISO_NAME_ERROR = "Choose a file whose name ends in .iso and has only letters, digits, spaces and . _ - +";
  // What isos.recognise() would find on discs with such names, for files that visitors "upload".
  const ISO_FAMILIES = [
    [/windows|win1\d/i, null],
    [/ubuntu|mint|pop-?os|zorin|elementary/i, ["Ubuntu", "ubuntu"]],
    [/kali|gparted|clonezilla|debian-live/i, ["Debian live", "debian"]],
    [/fedora/i, ["Fedora live", "fedora"]],
    [/arch|systemrescue|endeavour|cachy/i, ["Arch Linux", "arch"]],
    [/alpine/i, ["Alpine Linux", "alpine"]],
    [/proxmox/i, ["Proxmox installer", "disk"]],
    [/debian/i, ["Debian installer", "debian"]],
    [/opensuse/i, ["openSUSE installer", "opensuse"]],
  ];

  let example = null;
  let state = null;
  const timers = []; // [at_ms, action], run by tick().

  class DemoError extends Error {
    constructor(field, message) {
      super(message);
      this.field = field;
    }
  }

  // Time and helpers

  const now = () => Date.now() / 1000;
  const later = (seconds, action) => timers.push([Date.now() + seconds * 1000, action]);
  const randomHex = (length) => Array.from(crypto.getRandomValues(new Uint8Array(length / 2)),
    (byte) => byte.toString(16).padStart(2, "0")).join("");

  /** Turn the example's times, which count from the page opening, into the visitor's clock. */
  function shiftTimes(value, start) {
    if (Array.isArray(value)) return value.map((item) => shiftTimes(item, start));
    if (!value || typeof value !== "object") return value;
    return Object.fromEntries(Object.entries(value).map(([key, item]) => [key,
      TIME_KEYS.has(key) && typeof item === "number" ? start + item : shiftTimes(item, start)]));
  }

  function computer(mac) {
    const found = state.computers.find((item) => item.mac === mac);
    if (!found) throw new DemoError("computer", "Choose a computer from the dashboard.");
    return found;
  }

  function system(id) {
    const found = state.systems.find((item) => item.id === id);
    if (!found) throw new DemoError("systems", `Boot-Anything does not know the system ${id}.`);
    return found;
  }

  function image(id) {
    const found = state.images.find((item) => item.id === id);
    if (!found) throw new DemoError("images", "This image does not exist any more.");
    return found;
  }

  /** What a start target is called on the dashboard: a system, an image or the disk. */
  function targetLabel(target) {
    if (target === "disk") return "";
    if (target.startsWith("image:")) return image(target.slice(6)).name;
    return system(target).label;
  }

  // Computers that start

  /** Move a computer to a stage, and make it the most recent one, as computers.py does. */
  function step(mac, stage, values = {}) {
    const pc = computer(mac);
    Object.assign(pc, values, { stage, seen_at: now(), hint: null });
    state.computers = [pc, ...state.computers.filter((item) => item !== pc)];
  }

  /** A PC that starts from the network: boot file, menu, then what it chose or was told to start. */
  function startComputer(mac, details, chosen) {
    const steps = [
      ["asked", {}],
      ["boot_file", { address: details.address }],
      ["menu", { maker: details.maker, model: details.model, cpu: details.cpu, memory: details.memory, firmware: details.firmware, system: "" }],
    ];
    if (!details.maker) {
      // A PC that never sent its details is one that did not reach the menu before, and it gets stuck again.
      steps.pop();
      later((2 * STEP_MS) / 1000 + 10, () => { computer(mac).hint = example.stuck_hint; });
    }
    // A PC that restarts lets go of the network disks of an image.
    for (const item of state.images) item.computers = item.computers.filter((user) => user !== mac);
    steps.forEach(([stage, values], index) => later((index * STEP_MS) / 1000, () => step(mac, stage, values)));
    if (!details.maker) return;
    const opened = (steps.length * STEP_MS) / 1000;
    later(opened, () => {
      const once = state.one_time_starts.find((start) => start.mac === mac && start.state === "waiting");
      if (once) Object.assign(once, { state: "used", used_at: now() });
      const label = once ? targetLabel(once.target) : chosen;
      if (!label) return;
      if (once?.target.startsWith("image:")) image(once.target.slice(6)).computers.push(mac);
      step(mac, "loading", { system: label });
      later(5, () => step(mac, "started", { system: label }));
      if (label === example.starting.system) later(10, () => step(mac, "ready", { system: label }));
    });
  }

  // Downloads and uploads that move on by themselves

  function moveDownloads() {
    for (const item of state.systems) {
      const download = item.download;
      if (download?.state !== "downloading") continue;
      download.done_bytes = Math.min(download.total_bytes, download.done_bytes + download.total_bytes / DOWNLOAD_S);
      if (download.done_bytes < download.total_bytes) continue;
      download.state = "checking";
      later(3, () => Object.assign(download, { state: "ready", version: example.versions[item.id] ?? "1.0" }));
    }
  }

  function moveCloudUpload() {
    const upload = state.cloud.upload;
    if (upload.state !== "uploading") return;
    upload.done_bytes = Math.min(upload.total_bytes, upload.done_bytes + upload.total_bytes / UPLOAD_TO_CLOUD_S);
    if (upload.done_bytes < upload.total_bytes) return;
    Object.assign(upload, { state: "done", finished_at: now() });
    state.cloud.is_uploaded = true;
  }

  function tick() {
    const due = timers.filter(([at]) => at <= Date.now());
    for (const entry of due) {
      timers.splice(timers.indexOf(entry), 1);
      entry[1]();
    }
    moveDownloads();
    moveCloudUpload();
  }

  // Answers to the website, by method and path. ":name" matches one part of the path.

  function saveSettings(values) {
    if (!state.interfaces.some((item) => item.name === values.interface)) throw new DemoError("interface", "Choose a network that is connected.");
    if (!values.systems?.length && !values.custom?.length) throw new DemoError("systems", "Choose at least one system.");
    if (!/^[!-~]{4,64}$/.test(values.password ?? "")) throw new DemoError("password", "Use 4 to 64 letters, digits or symbols, without spaces.");
    const router = state.interfaces.find((item) => item.name === values.interface).router;
    const keys = typeof values.ssh_keys === "string" ? values.ssh_keys.split("\n").map((key) => key.trim()).filter(Boolean) : [];
    const wasSetUp = Boolean(state.settings);
    state.settings = { ...values, router, ssh_keys: keys };
    for (const id of values.systems) {
      const download = system(id).download;
      if (download && download.state === "missing" && id !== "windows") download.state = "downloading";
    }
    state.service = { state: "starting", problem: "", url: `http://${state.interfaces.find((item) => item.name === values.interface).address}:8080/boot` };
    later(2, () => { state.service.state = "running"; });
    if (!wasSetUp) bringExampleBack();
  }

  function changeImage(id, values) {
    const changed = image(id);
    if (!values.editor) throw new DemoError("images", "Choose the computer that will do this.");
    Object.assign(changed, { editor: values.editor, task: values.adapt ? "adapt" : null, editor_is_on: false });
    later(6, () => { if (changed.editor) changed.editor_is_on = true; });
    later(26, () => {
      if (!changed.editor) return;
      if (changed.task) Object.assign(changed, { task: null, editor: null, report: null, versions: [...changed.versions, { number: (changed.versions.at(-1)?.number ?? 0) + 1, saved_at: now() }] });
      changed.editor_is_on = false;
    });
  }

  function createImage(values) {
    const name = String(values.name ?? "").trim();
    if (!name) throw new DemoError("images", "Name the image.");
    if (!values.editor) throw new DemoError("images", "Choose the computer that will do this.");
    const made = {
      id: randomHex(8), name, kind: values.kind, size_gb: values.size_gb, edition: values.edition ?? 0, versions: [],
      editor: values.editor, task: values.kind === "windows" ? "install" : null, used_bytes: 0, computers: [], editor_is_on: false, report: null,
    };
    state.images.push(made);
    later(5, () => Object.assign(made, { editor_is_on: true, report: "Installing Windows" }));
    later(25, () => Object.assign(made, {
      task: null, editor: null, editor_is_on: false, report: null, used_bytes: 21_500_000_000, versions: [{ number: 1, saved_at: now() }],
    }));
  }

  function saveRule(values) {
    const match = Object.fromEntries(["maker", "model", "serial", "mac"].map((key) => [key, String(values[key] ?? "").trim() || "*"]));
    if (!String(values.name ?? "").trim()) throw new DemoError("name", "Name the rule.");
    if (Object.values(match).every((value) => value === "*")) {
      throw new DemoError("maker", "Name a maker, model, serial number or network address, so that the rule never matches every computer.");
    }
    if (!values.id && String(values.password ?? "").length < 8) throw new DemoError("password", "Use a password of 8 to 128 characters.");
    const rule = {
      id: values.id || randomHex(8), name: values.name.trim(), match, distribution: values.distribution, disk: values.disk,
      is_enabled: false, disk_serial: values.disk_serial ?? "", may_erase_existing: Boolean(values.may_erase_existing),
      answers: {
        user_name: values.user_name, locale: `${values.locale || "en_US"}.UTF-8`, keyboard: values.keyboard || "us", timezone: values.timezone || "UTC",
        ssh_keys: String(values.ssh_keys ?? "").split("\n").map((key) => key.trim()).filter(Boolean),
        packages: String(values.packages ?? "").split(/\s+/).filter(Boolean),
      },
    };
    const rules = state.autoinstall.rules;
    const index = rules.findIndex((item) => item.id === rule.id);
    if (index >= 0) rules[index] = rule;
    else rules.push(rule);
  }

  function rule(id) {
    const found = state.autoinstall.rules.find((item) => item.id === id);
    if (!found) throw new DemoError("rules", "This rule does not exist any more.");
    return found;
  }

  function signIn({ service }) {
    state.cloud.sign_in = { service, code: "KXPM-7WRD", url: service === "google" ? "https://www.google.com/device" : "https://microsoft.com/devicelogin", expires_at: now() + 900, error: "" };
    later(SIGN_IN_S, () => {
      if (!state.cloud.sign_in) return;
      Object.assign(state.cloud, { service, account: "alex@example.com", sign_in: null });
    });
  }

  function chooseCloudSystems({ systems, password }) {
    if (!state.cloud.has_password && String(password ?? "").length < 8) throw new DemoError("password", "Use a password of at least 8 characters.");
    const total = systems.reduce((sum, id) => sum + system(id).size_mb * 1e6, 0);
    Object.assign(state.cloud, { systems, has_password: true, is_uploaded: false });
    state.cloud.upload = systems.length
      ? { state: "uploading", file: `${systems[0]}-${randomHex(16)}`, done_bytes: 0, total_bytes: total, error: "", finished_at: 0 }
      : { ...state.cloud.upload, state: "idle" };
  }

  function addLink({ name }) {
    if (!/^[\w .'-]{1,40}$/.test(String(name ?? "").trim())) throw new DemoError("remote", "Name the place or the stick in up to 40 plain letters and digits.");
    const id = randomHex(12);
    state.remote.links.push({ id, name: name.trim(), created: new Date().toISOString().slice(0, 10), url: `${state.remote.address}/remote/${id}` });
  }

  function guessIso(name, sizeBytes) {
    const [, family] = ISO_FAMILIES.find(([pattern]) => pattern.test(name)) ?? [null, undefined];
    if (family === null) return { family: "", icon: "disk", memory_gb: 0, is_known: false, is_in_menu: false, is_windows: true, note: WINDOWS_ISO_NOTE };
    if (!family) return { family: "Unknown disc", icon: "disk", memory_gb: 0, is_known: false, is_in_menu: true, is_windows: false, note: example.unknown_iso_note };
    return { family: family[0], icon: family[1], memory_gb: Math.ceil(sizeBytes / 1e9 + 2), is_known: true, is_in_menu: true, is_windows: false, note: "" };
  }

  async function addIso(name, sizeBytes) {
    const digest = new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(name)));
    const id = Array.from(digest, (byte) => byte.toString(16).padStart(2, "0")).join("").slice(0, 10);
    state.isos = state.isos.filter((iso) => iso.file !== name);
    state.isos.push({ id, label: name.replace(/\.iso$/i, "").slice(0, 48), file: name, size_bytes: sizeBytes, ...guessIso(name, sizeBytes) });
    state.isos.sort((a, b) => a.file.toLowerCase().localeCompare(b.file.toLowerCase()));
  }

  const ROUTES = [
    ["GET", "/api/state", () => {}],
    ["POST", "/api/settings", (_, values) => saveSettings(values)],
    ["POST", "/api/pause", (_, { paused }) => { state.service.state = paused ? "paused" : "running"; }],
    ["POST", "/api/network/accept", () => { state.service.state = "running"; }],
    ["POST", "/api/windows", () => {}],
    ["POST", "/api/secure-boot/key", () => { state.secure_boot.has_key = true; }],
    ["POST", "/api/systems/:id/download", ({ id }) => { Object.assign(system(id).download, { state: "downloading", done_bytes: 0, error: "" }); }],
    ["POST", "/api/systems/:id/cancel", ({ id }) => { Object.assign(system(id).download, { state: "missing", done_bytes: 0 }); }],
    ["POST", "/api/systems/:id/remove", ({ id }) => { Object.assign(system(id).download, { state: "missing", done_bytes: 0, version: "" }); }],
    ["POST", "/api/images", (_, values) => createImage(values)],
    ["POST", "/api/images/:id/change", ({ id }, values) => changeImage(id, values)],
    ["POST", "/api/images/:id/save", ({ id }) => {
      const saved = image(id);
      Object.assign(saved, { editor: null, editor_is_on: false, versions: [...saved.versions, { number: (saved.versions.at(-1)?.number ?? 0) + 1, saved_at: now() }] });
    }],
    ["POST", "/api/images/:id/discard", ({ id }) => { Object.assign(image(id), { editor: null, editor_is_on: false, task: null }); }],
    ["POST", "/api/images/:id/back", ({ id }) => { image(id).versions.pop(); }],
    ["POST", "/api/images/:id/remove", ({ id }) => { state.images = state.images.filter((item) => item !== image(id)); }],
    ["POST", "/api/computers/:mac/wake", ({ mac }) => { startComputer(mac, { ...computer(mac) }, null); }],
    ["POST", "/api/computers/:mac/start-once", ({ mac }, { target, wake }) => {
      targetLabel(target);
      state.one_time_starts = state.one_time_starts.filter((start) => start.mac !== mac);
      state.one_time_starts.push({ mac, target, created_at: now(), expires_at: now() + 86400, countdown_s: 10, used_at: null, state: "waiting" });
      if (wake) startComputer(mac, { ...computer(mac) }, null);
    }],
    ["POST", "/api/computers/:mac/cancel-start", ({ mac }) => { state.one_time_starts = state.one_time_starts.filter((start) => start.mac !== mac); }],
    ["POST", "/api/computers/:mac/reset-install", ({ mac }) => { delete state.autoinstall.computers[mac]; delete state.autoinstall.refusals[mac]; }],
    ["POST", "/api/autoinstall/rules", (_, values) => saveRule(values)],
    ["POST", "/api/autoinstall/rules/:id/enable", ({ id }) => { rule(id).is_enabled = true; }],
    ["POST", "/api/autoinstall/rules/:id/disable", ({ id }) => { rule(id).is_enabled = false; }],
    ["POST", "/api/autoinstall/rules/:id/move", ({ id }, { position }) => {
      const rules = state.autoinstall.rules;
      const moved = rule(id);
      rules.splice(rules.indexOf(moved), 1);
      rules.splice(position, 0, moved);
    }],
    ["POST", "/api/autoinstall/rules/:id/remove", ({ id }) => { state.autoinstall.rules = state.autoinstall.rules.filter((item) => item !== rule(id)); }],
    ["POST", "/api/remote/address", (_, { address }) => {
      if (!/^https:\/\/[A-Za-z0-9.-]+$/.test(String(address ?? "").replace(/\/$/, ""))) {
        throw new DemoError("remote", "Enter the address that starts with https:// and that your TLS proxy gives you, such as https://boot.example.ts.net.");
      }
      state.remote.address = address.replace(/\/$/, "");
    }],
    ["POST", "/api/remote/links", (_, values) => addLink(values)],
    ["POST", "/api/remote/links/:id/remove", ({ id }) => { state.remote.links = state.remote.links.filter((link) => link.id !== id); }],
    ["POST", "/api/ai/switches", (_, { is_on, may_act }) => { Object.assign(state.ai, { is_on: Boolean(is_on), may_act: Boolean(is_on && may_act) }); }],
    ["POST", "/api/ai/token", () => {
      Object.assign(state.ai, { has_token: true, token_created: now() });
      return { token: `demo-${randomHex(32)}` };
    }],
    ["POST", "/api/ai/token/remove", () => { Object.assign(state.ai, { has_token: false, token_created: null }); }],
    ["POST", "/api/cloud/sign-in", (_, values) => signIn(values)],
    ["POST", "/api/cloud/cancel-sign-in", () => { state.cloud.sign_in = null; }],
    ["POST", "/api/cloud/sign-out", () => { Object.assign(state.cloud, { service: null, account: "", systems: [], is_uploaded: false }); }],
    ["POST", "/api/cloud/systems", (_, values) => chooseCloudSystems(values)],
    ["POST", "/api/cloud/upload", () => { state.cloud.upload.state = "uploading"; }],
    ["POST", "/api/isos/:id/remove", ({ id }) => { state.isos = state.isos.filter((iso) => iso.id !== id); }],
    // Only uploads use this, through XMLHttpRequest; see DemoRequest.
    ["PUT", "/api/isos/:name", () => {}],
  ].map(([method, pattern, answer]) => ({
    method, pattern, answer,
    regex: new RegExp(`^${pattern.replace(/:(\w+)/g, "(?<$1>[^/]+)")}$`),
  }));

  function findRoute(method, path) {
    for (const route of ROUTES) {
      const match = route.method === method && route.regex.exec(path);
      if (match) return { route, params: Object.fromEntries(Object.entries(match.groups ?? {}).map(([key, value]) => [key, decodeURIComponent(value)])) };
    }
    return null;
  }

  /** The status and body that Boot-Anything would send. */
  function answer(method, path, values) {
    const found = findRoute(method, path);
    if (!found) {
      console.error(`Boot-Anything demo: no answer for ${method} ${path}. demo/site/demo.js needs a route for it.`);
      showNote(`The online demo cannot do this yet (${method} ${path}).`);
      return [501, { error: `The online demo has no answer for ${method} ${path}.` }];
    }
    try {
      return [200, found.route.answer(found.params, values ?? {}) ?? state];
    } catch (error) {
      if (!(error instanceof DemoError)) throw error;
      return [400, { field: error.field, error: error.message }];
    }
  }

  /** Requests for anything but the demo's own files go to the stand-in server. */
  function isForServer(url) {
    return url.origin === location.origin && (!url.pathname.startsWith(SITE) || SERVER_PATHS.test(url.pathname));
  }

  window.fetch = async (input, options = {}) => {
    const url = new URL(input instanceof Request ? input.url : String(input), document.baseURI);
    if (!isForServer(url)) return realFetch(input, options);
    await loaded;
    await new Promise((resolve) => setTimeout(resolve, ANSWER_DELAY_MS));
    const method = (options.method ?? "GET").toUpperCase();
    const [status, body] = answer(method, url.pathname, options.body ? JSON.parse(options.body) : null);
    return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
  };

  /** XMLHttpRequest for ISO uploads: the file stays in the browser, and only its name and size count. */
  class DemoRequest {
    constructor() {
      this.upload = { onprogress: null };
      this.status = 0;
      this.responseText = "";
      this.onload = this.onerror = this.onabort = null;
      this.aborted = false;
    }

    open(method, url) {
      this.method = method.toUpperCase();
      this.url = new URL(url, document.baseURI);
    }

    setRequestHeader() {}

    abort() {
      this.aborted = true;
      this.onabort?.();
    }

    finish(status, body) {
      if (this.aborted) return;
      this.status = status;
      this.responseText = JSON.stringify(body);
      this.onload?.();
    }

    async send(body) {
      await loaded;
      const path = this.url.pathname;
      const isUpload = this.method === "PUT" && /^\/api\/isos\/[^/]+$/.test(path);
      if (!isForServer(this.url) || !isUpload) return this.finish(...answer(this.method, path, null));
      const name = decodeURIComponent(path.slice("/api/isos/".length));
      if (!new RegExp(`^(?:${example.iso_name_pattern})$`, "i").test(name)) return setTimeout(() => this.finish(400, { field: "iso", error: ISO_NAME_ERROR }), 300);
      const total = body?.size ?? 0;
      const started = Date.now();
      const duration = Math.min(8000, Math.max(2500, total / UPLOAD_BYTES_PER_MS));
      const progress = setInterval(async () => {
        if (this.aborted) return clearInterval(progress);
        const share = Math.min(1, (Date.now() - started) / duration);
        this.upload.onprogress?.({ lengthComputable: true, loaded: share * total, total });
        if (share < 1) return;
        clearInterval(progress);
        await addIso(name, total);
        this.finish(200, state);
      }, 100);
    }
  }
  window.XMLHttpRequest = DemoRequest;

  // The example, and what the page shows around it

  function startSetupFromScratch() {
    example.held = { computers: state.computers, hardware: state.hardware, log: state.log };
    Object.assign(state, { settings: null, service: { state: "setup", problem: "", url: null }, computers: [], hardware: {}, log: [] });
  }

  function bringExampleBack() {
    Object.assign(state, example.held);
    startComputer(example.starting.mac, example.starting, example.starting.system);
  }

  function showNote(text) {
    const note = document.getElementById("demo-note");
    if (!note) return;
    note.textContent = text;
    note.hidden = false;
    clearTimeout(showNote.timer);
    showNote.timer = setTimeout(() => { note.hidden = true; }, 6000);
  }

  // Links to files that only a real server makes, such as a USB stick or a PC report.
  document.addEventListener("click", (event) => {
    const link = event.target.closest?.("a[href]");
    if (!link || !isForServer(new URL(link.href, document.baseURI))) return;
    event.preventDefault();
    showNote("A real Boot-Anything makes this file for your network. The demo has none.");
  }, true);

  const loaded = realFetch("example.json")
    .then((response) => {
      if (!response.ok) throw new Error(`example.json answered ${response.status}`);
      return response.json();
    })
    .then((loadedExample) => {
      example = loadedExample;
      state = shiftTimes(example.state, now());
      if (new URLSearchParams(location.search).has("setup")) startSetupFromScratch();
      else startComputer(example.starting.mac, example.starting, example.starting.system);
      setInterval(tick, TICK_MS);
    });
  loaded.catch((error) => console.error("Boot-Anything demo: the example did not load.", error));
})();
