// The setup wizard and the dashboard. Everything on screen comes from /api/state.

import { aiSection } from "./ai.js";
import { cloudSection } from "./cloud.js";
import { computerExtras, installsSection, internetSection, secureBootSection, stickHelp } from "./fleet.js";
import { isosSection } from "./isos.js";
import { ago, details, h, icon, openDetails, plural, size } from "./ui.js";

const REFRESH_MS = 2000;
const STEPS = ["Network", "Systems", "Preferences", "Review"];
const SECTIONS = {
  Run: "Start without installing anything",
  Repair: "Find and fix problems",
  Install: "Put a new system on a computer",
  Games: "Start right from the menu, without any system",
};
const BOOT_KEYS = [
  ["Acer", "F12"], ["ASUS", "Esc or F8"], ["Dell", "F12"], ["Framework", "F12"],
  ["HP", "F9"], ["Lenovo", "F12"], ["MSI", "F11"], ["Gigabyte", "F12"],
];
const STAGES = ["asked", "boot_file", "menu", "loading", "started", "ready"];
const PASSWORD_LETTERS = "abcdefghjkmnpqrstuvwxyz23456789"; // gitleaks:allow

const page = document.getElementById("page");
const topActions = document.getElementById("top-actions");

let state = null;
let draft = null; // The settings being edited, or null while the dashboard is shown.
let step = 0;
let shown = ""; // What the dashboard shows, to redraw it only after a change.
// Forms on the dashboard are kept here, because it is redrawn while somebody types.
let windowsLink = "";
let newImage = null;
let changing = null; // The image to change and the computer to do it, before the button is pressed.

// Talking to the server

async function call(path, values) {
  const response = await fetch(path, values === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(values),
  });
  if (response.status === 401) location.reload();
  const answer = await response.json().catch(() => ({ error: `Boot-Anything answered ${response.status}.` }));
  if (!response.ok) throw Object.assign(new Error(answer.error), { field: answer.field });
  return answer;
}

async function act(path, values = {}) {
  try {
    state = await call(path, values);
    showDashboard();
    return true;
  } catch (error) {
    alert(error.message);
    return false;
  }
}

async function refresh() {
  try {
    state = await call("/api/state");
    document.getElementById("offline").hidden = true;
    if (!state.settings && !draft) startWizard();
    else if (!draft) showDashboard();
    else if (step === 0) updateNetworks();
  } catch {
    document.getElementById("offline").hidden = false;
  }
  setTimeout(refresh, REFRESH_MS);
}

// The wizard

function newPassword() {
  const numbers = crypto.getRandomValues(new Uint32Array(8));
  return Array.from(numbers, (number) => PASSWORD_LETTERS[number % PASSWORD_LETTERS.length]).join("");
}

function startWizard(atStep = 0) {
  const saved = state.settings;
  draft = saved
    ? { ...structuredClone(saved), ssh_keys: saved.ssh_keys.join("\n") }
    : {
      interface: state.interfaces[0]?.name ?? "",
      boot_method: "pxe",
      systems: state.systems.filter((system) => system.recommended).map((system) => system.id),
      password: newPassword(), show_password: true, ssh_keys: "", autostart: null, autostart_s: 15, custom: [], secure_boot: false,
    };
  showStep(atStep);
}

function showStep(next, error = null) {
  step = next;
  shown = "";
  const title = [
    "Which network are the computers on?", "What should they be able to start?",
    "How should it behave?", "Ready to start?",
  ][step];
  const last = step === STEPS.length - 1;
  topActions.replaceChildren(
    state.settings ? h("button", { class: "quiet", onclick: closeWizard }, "Cancel") : "",
  );
  page.replaceChildren(
    h("ol", { class: "steps" }, STEPS.map((name, index) => h("li", {
      class: index === step ? "current" : index < step ? "done" : "",
      "aria-current": index === step ? "step" : null,
    }, index < step || state.settings
      ? h("button", { class: "link", onclick: () => showStep(index) }, name) : name))),
    h("h1", {}, title),
    h("form", {
      noValidate: true,
      onsubmit: (event) => {
        event.preventDefault();
        if (last) save();
        else advance();
      },
    },
    [networkStep, systemsStep, preferencesStep, reviewStep][step](),
    h("p", { id: "error", class: "notice bad", role: "alert", hidden: !error }, error ?? ""),
    h("div", { class: "actions" },
      step > 0 && h("button", { type: "button", onclick: () => showStep(step - 1) }, "Back"),
      h("button", { class: "primary", type: "submit", id: "next" },
        !last ? "Continue" : state.settings ? "Save changes" : "Start Boot-Anything")),
    ),
  );
  window.scrollTo(0, 0);
  page.focus({ preventScroll: true });
}

function closeWizard() {
  draft = null;
  showDashboard();
}

function showError(message) {
  const element = document.getElementById("error");
  element.textContent = message;
  element.hidden = false;
  element.scrollIntoView({ block: "nearest" });
}

function advance() {
  if (step === 0 && !draft.interface) return showError("Choose a network.");
  if (step === 1 && !draft.systems.length && !draft.custom.length) return showError("Choose at least one system.");
  showStep(step + 1);
}

async function save() {
  const button = document.getElementById("next");
  button.disabled = true;
  try {
    state = await call("/api/settings", draft);
    draft = null;
    showDashboard();
    window.scrollTo(0, 0);
  } catch (error) {
    const steps = { interface: 0, boot_method: 0, systems: 1, custom: 1, password: 2, ssh_keys: 2, autostart: 2, autostart_s: 2 };
    showStep(steps[error.field] ?? step, error.message);
  }
}

// Step 1: network

const BOOT_METHODS = {
  pxe: "Answer PCs by itself",
  http: "PCs open a web address",
};

function bootChoice(method, text) {
  return h("label", { class: "choice" },
    h("input", {
      type: "radio", name: "boot-method", value: method, checked: draft.boot_method === method,
      onchange: () => {
        draft.boot_method = method;
        if (method === "http") draft.secure_boot = false;
      },
    }),
    h("span", { class: "grow" }, h("strong", {}, BOOT_METHODS[method]), h("span", { class: "muted" }, text)));
}

function networkStep() {
  return h("div", {},
    h("p", { class: "lead" }, "Boot-Anything works next to your router. The router keeps giving out addresses, and nothing on it has to change."),
    h("div", { id: "networks", class: "choices" }, networkChoices()),
    h("fieldset", {},
      h("legend", {}, "How should PCs find Boot-Anything?"),
      h("div", { class: "choices" },
        bootChoice("pxe", "Choose network boot (PXE) on the PC. This server needs dnsmasq and administrator rights."),
        bootChoice("http", "Use HTTP Boot in the PC’s firmware or start from a stick. No dnsmasq or administrator rights. Secure Boot must be off."))),
  );
}

function networkChoices() {
  if (!state.interfaces.length) {
    return [h("p", { class: "notice bad" }, "This server is not connected to a network. Plug in a cable or join a Wi-Fi network, and it will show up here.")];
  }
  if (!state.interfaces.some((item) => item.name === draft.interface)) draft.interface = state.interfaces[0].name;
  const chosen = state.interfaces.find((item) => item.name === draft.interface);
  return [
    ...state.interfaces.map((item) => h("label", { class: "choice" },
      h("input", {
        type: "radio", name: "interface", value: item.name, checked: item.name === draft.interface,
        onchange: () => { draft.interface = item.name; updateNetworks(true); },
      }),
      h("span", { class: "grow" },
        h("strong", {}, item.label, item.label !== item.name && h("small", {}, ` ${item.name}`)),
        h("span", { class: "muted" }, `This server is ${item.address}. `,
          item.router ? `The router is ${item.router}.` : "No router was found here.")),
    )),
    chosen.container && h("p", { class: "notice warn" },
      "This looks like Docker's internal network, which other computers cannot reach. On Linux, start Boot-Anything with the supplied compose file. On a Mac or Windows PC, Docker cannot join your network; run Boot-Anything without Docker there."),
    !chosen.container && !chosen.router && h("p", { class: "notice warn" },
      "Computers get their address from a router. Without one on this network, they cannot start."),
    h("p", { class: "hint" }, "The computers need a network cable to the same router. This server can use Wi-Fi, but a cable is much faster."),
  ].filter(Boolean);
}

let networksShown = "";
function updateNetworks(force = false) {
  const current = JSON.stringify(state.interfaces);
  if (current === networksShown && !force) return;
  networksShown = current;
  document.getElementById("networks")?.replaceChildren(...networkChoices());
}

// Step 2: systems

function systemsStep() {
  const total = h("p", { class: "total", role: "status" });
  const update = () => {
    const needed = state.systems
      .filter((system) => system.download && draft.systems.includes(system.id) && system.download.state !== "ready")
      .reduce((sum, system) => sum + system.size_mb * 1e6, 0);
    const enough = needed * 1.3 < state.free_bytes;
    total.className = enough ? "total" : "total notice bad";
    total.textContent = `${plural(draft.systems.length + draft.custom.length, "system")} chosen. `
      + (needed ? `${size(needed)} to download, ${size(state.free_bytes)} free on this server.` : "Nothing to download.")
      + (enough ? "" : " Choose fewer systems or free up some space.");
  };
  update();
  return h("div", {},
    h("p", { class: "lead" }, "The recommended ones are already chosen. You can change this at any time."),
    Object.entries(SECTIONS).map(([section, summary]) => h("fieldset", {},
      h("legend", {}, section, h("small", {}, summary)),
      h("div", { class: "cards" }, state.systems.filter((system) => system.section === section).map((system) =>
        h("label", { class: "card" },
          h("input", {
            type: "checkbox", checked: draft.systems.includes(system.id),
            onchange: (event) => {
              draft.systems = event.target.checked
                ? [...draft.systems, system.id] : draft.systems.filter((id) => id !== system.id);
              if (draft.autostart === system.id) draft.autostart = null;
              update();
            },
          }),
          icon(system.icon),
          h("span", { class: "grow" },
            h("strong", {}, system.label),
            h("span", { class: "muted" }, system.description),
            h("small", {}, facts(system))),
        ))),
      section === "Install" && h("p", { class: "hint" }, "Installers can erase a computer's disk, but only after asking the person in front of it."),
    )),
    customSystems(update),
    total,
  );
}

function facts(system) {
  const parts = [system.is_bundled ? "Comes with Boot-Anything"
    : system.download ? `${size(system.size_mb * 1e6)} on this server` : "Loads from the internet"];
  if (system.download && system.needs_internet) parts.push("also needs internet");
  if (system.memory_gb) parts.push(`needs ${system.memory_gb} GB of memory`);
  if (system.id === "windows") parts.push("asks for Microsoft's ISO after this setup");
  return parts.join(", ");
}

function customSystems(onChange) {
  const list = h("div", {});
  const field = (item, name, label, placeholder) => h("label", { class: "field" }, label, h("input", {
    type: "text", value: item[name] ?? "", placeholder, spellcheck: false, autocapitalize: "off",
    oninput: (event) => { item[name] = event.target.value; },
  }));
  const draw = () => {
    list.replaceChildren(...draft.custom.map((item, index) => h("div", { class: "custom" },
      field(item, "label", "Name in the menu", "Company image"),
      field(item, "kernel", "Kernel address", "http://192.168.1.5/vmlinuz"),
      field(item, "initrd", "Initrd address (optional)", "http://192.168.1.5/initrd"),
      field(item, "args", "Kernel options (optional)", "ip=dhcp"),
      h("button", { type: "button", onclick: () => { draft.custom.splice(index, 1); draw(); onChange(); } }, "Remove"),
    )));
  };
  draw();
  if (draft.custom.length) openDetails("custom");
  return details("custom", "Add a system of your own",
    h("p", { class: "muted" }, "Any Linux that starts from a kernel and an initrd on a web server."),
    list,
    h("button", {
      type: "button",
      onclick: () => {
        if (draft.custom.length >= 9) return showError("Nine systems of your own is the most that fits.");
        draft.custom.push({ label: "", kernel: "", initrd: "", args: "" });
        draw();
        onChange();
      },
    }, "Add a system"));
}

// Step 3: preferences

function preferencesStep() {
  const usesUbuntu = draft.systems.some((id) => id === "ubuntu" || id === "ubuntu-older");
  const choosable = state.systems.filter((system) => draft.systems.includes(system.id) && system.section !== "Install");
  const seconds = h("label", { class: "field", hidden: !draft.autostart }, "Seconds to wait first", h("input", {
    type: "number", min: 3, max: 600, value: draft.autostart_s,
    oninput: (event) => { draft.autostart_s = event.target.valueAsNumber || 0; },
  }));
  return h("div", {},
    usesUbuntu && h("fieldset", {},
      h("legend", {}, "Ubuntu login"),
      h("p", { class: "muted" }, "For the Ubuntu that runs in memory. The user name is ubuntu."),
      h("label", { class: "field" }, "Password", h("input", {
        type: "text", value: draft.password, spellcheck: false, autocomplete: "off", autocapitalize: "off",
        oninput: (event) => { draft.password = event.target.value; },
      })),
      h("label", { class: "check" }, h("input", {
        type: "checkbox", checked: draft.show_password,
        onchange: (event) => { draft.show_password = event.target.checked; },
      }), "Show the password in the boot menu"),
      h("p", { class: "hint" }, "Use a password you do not use anywhere else. Other devices on this network could read it."),
      h("label", { class: "field" }, "Public SSH keys (optional)", h("textarea", {
        rows: 3, value: draft.ssh_keys, spellcheck: false, placeholder: "ssh-ed25519 AAAA… you@laptop",
        oninput: (event) => { draft.ssh_keys = event.target.value; },
      })),
      h("p", { class: "hint" }, "Add one to control the computer from your own. SSH accepts only keys, never the password."),
    ),
    draft.boot_method === "pxe" && h("fieldset", {},
      h("legend", {}, "Secure Boot"),
      h("label", { class: "check" }, h("input", {
        type: "checkbox", id: "secure-boot", checked: draft.secure_boot,
        onchange: (event) => { draft.secure_boot = event.target.checked; },
      }), "Start computers that have Secure Boot turned on"),
      h("p", { class: "hint" }, "Uses the iPXE that its makers have signed. With Secure Boot on, a computer shows a plain text menu; with it off, the usual one. This is new: turn it off again if a computer stops starting."),
    ),
    h("fieldset", {},
      h("legend", {}, "When the menu opens"),
      h("label", { class: "field" }, "If nobody presses a key", h("select", {
        onchange: (event) => { draft.autostart = event.target.value || null; seconds.hidden = !draft.autostart; },
      },
      h("option", { value: "", selected: !draft.autostart }, "Wait for a choice"),
      h("option", { value: "disk", selected: draft.autostart === "disk" }, "Start from the computer's own disk"),
      state.images.filter((image) => image.kind === "windows").map((image) => h("option", {
        value: `image:${image.id}`, selected: draft.autostart === `image:${image.id}`,
      }, `Start ${image.name}`)),
      choosable.map((system) => h("option", { value: system.id, selected: draft.autostart === system.id }, `Start ${system.label}`)))),
      seconds,
      h("p", { class: "hint" }, "Starting from disk suits computers that always try the network first. Installers never start by themselves."),
    ),
  );
}

// Step 4: review

function reviewStep() {
  const network = state.interfaces.find((item) => item.name === draft.interface);
  const chosen = state.systems.filter((system) => draft.systems.includes(system.id));
  const needed = chosen.filter((system) => system.download && system.download.state !== "ready");
  const autostart = draft.autostart === "disk"
    ? "Starts from disk" : `Starts ${state.systems.find((system) => system.id === draft.autostart)?.label
      ?? state.images.find((image) => `image:${image.id}` === draft.autostart)?.name ?? "a system"}`;
  const row = (name, value, target) => [
    h("dt", {}, name), h("dd", {}, value, " ",
      h("button", { type: "button", class: "link", onclick: () => showStep(target), "aria-label": `Change ${name.toLowerCase()}` }, "Change")),
  ];
  return h("div", {},
    h("p", { class: "lead" }, "This is the menu that computers will show."),
    preview(chosen),
    h("dl", {},
      row("Network", network ? `${network.label}, ${network.address}` : "Not connected", 0),
      row("Start", BOOT_METHODS[draft.boot_method], 0),
      row("Download", needed.length
        ? `${plural(needed.length, "system")}, ${size(needed.reduce((sum, system) => sum + system.size_mb * 1e6, 0))}` : "Nothing", 1),
      row("Menu", draft.autostart ? `${autostart} after ${draft.autostart_s} seconds` : "Waits for a choice", 2)),
    h("p", { class: "hint" }, "Boot-Anything answers only on this network. If this server moves to another one, it stops and asks you first."),
  );
}

/** A picture of the boot menu, with the sections working as they do on the computer. */
function preview(chosen) {
  const desktops = state.images.filter((image) => image.kind === "windows" && image.versions.length);
  const pages = ["Run", "Install", "Repair", "Games"].filter((name) => chosen.some((system) => system.section === name));
  if (desktops.length) pages.unshift("Desktops");
  if (draft.custom.length) pages.push("Custom");
  const frame = h("div", { class: "preview", "aria-label": "Preview of the boot menu" });
  const draw = (current) => {
    const items = current === "Custom"
      ? draft.custom.map((item) => ({ icon: "monitor", label: item.label, description: "Added on this Boot-Anything server." }))
      : current === "Desktops"
        ? desktops.map((image) => ({ icon: "desktop", label: image.name, description: "Windows from this network. It starts fresh every time." }))
      : chosen.filter((system) => system.section === current);
    const first = items[0];
    frame.replaceChildren(
      h("div", { class: "preview-tabs" }, [...pages, "This computer", "Power"].map((name) => pages.includes(name)
        ? h("button", { type: "button", class: name === current ? "on" : "", onclick: () => draw(name) }, name)
        : h("span", {}, name))),
      h("div", { class: "preview-body" },
        h("ul", {}, items.map((item, index) => h("li", { class: index ? "" : "on" },
          icon(item.icon), h("span", { class: "grow" }, item.label), h("small", {}, index + 1)))),
        first && h("div", { class: "preview-panel" }, icon(first.icon), h("strong", {}, first.label), h("p", {}, first.description))),
    );
  };
  draw(pages[0]);
  return frame;
}

// The dashboard

const SERVICE = {
  starting: ["warn", "Starting…", "Boot-Anything is getting ready to answer computers."],
  running: ["good", "Ready for computers", ""],
  paused: ["warn", "Paused", "Computers cannot start from the network until you resume."],
  wrong_network: ["bad", "Stopped on a different network", ""],
  problem: ["bad", "Computers cannot start yet", ""],
  setup: ["warn", "Not set up yet", ""],
};

function showDashboard() {
  const { free_bytes, ...visible } = state;
  const current = JSON.stringify([visible, Math.floor(Date.now() / 30000)]);
  if (current === shown) return;
  shown = current;
  const focused = document.activeElement?.id;
  const paused = state.service.state === "paused";
  topActions.replaceChildren(
    h("button", { class: "quiet", onclick: () => act("/api/pause", { paused: !paused }) }, paused ? "Resume" : "Pause"),
    h("button", { class: "quiet", onclick: () => startWizard() }, "Settings"),
  );
  page.replaceChildren(
    statusBanner(),
    h("div", { class: "columns" },
      h("div", {}, computersSection(), desktopsSection(), systemsSection(), isosSection(dashboard()), cloudSection(dashboard())),
      h("aside", {}, instructions(), state.service.url && stickHelp(dashboard()))),
    installsSection(dashboard()),
    ...(state.settings.secure_boot ? [secureBootSection(dashboard())] : []),
    internetSection(dashboard()),
    aiSection(dashboard()),
    ...(state.settings.boot_method === "pxe"
      ? [details("log", "Network log", h("pre", { class: "log" }, state.log.join("\n") || "Nothing yet."))] : []),
  );
  if (focused) document.getElementById(focused)?.focus();
}

/** What the parts in fleet.js work with. */
function dashboard() {
  return { state, act, redraw };
}

function statusBanner() {
  const [tone, title, text] = SERVICE[state.service.state];
  const busy = state.systems.filter((system) => ["queued", "downloading", "checking"].includes(system.download?.state)
    && state.settings.systems.includes(system.id));
  const running = state.service.state === "running";
  return h("section", { class: `status ${tone}`, role: "status" },
    h("h1", {}, title),
    h("p", {}, state.service.problem || text || (busy.length
      ? `${plural(busy.length, "system")} still downloading. Each one joins the menu when it is done.`
      : state.settings.boot_method === "http" ? "Start a PC from this address or a USB stick."
      : "Connect a computer with a network cable and start it from the network.")),
    state.service.state === "wrong_network" && h("button", { class: "primary", id: "accept", onclick: () => act("/api/network/accept") }, "Use this network"),
    state.service.state === "problem" && h("button", { id: "retry", onclick: () => act("/api/pause", { paused: false }) }, "Try again"),
    running && (state.settings.boot_method === "http"
      ? h("p", {}, h("strong", {}, `${state.service.url}/ipxe.efi`))
      : h("p", { class: "muted" }, `Serving on ${new URL(state.service.url).host}`)),
  );
}

const STAGE_TEXT = {
  asked: () => "Asked to start from the network",
  boot_file: () => "Opening the menu",
  menu: () => "In the menu",
  loading: (computer) => `Loading ${computer.system}`,
  started: (computer) => `Started ${computer.system}`,
  ready: (computer) => `${computer.system || "Ubuntu"} is ready`,
};

function computersSection() {
  return h("section", {}, h("h2", {}, "Computers"),
    state.computers.length
      ? h("ul", { class: "rows" }, state.computers.map((computer) => {
        const reached = STAGES.indexOf(computer.stage);
        const name = `${computer.maker} ${computer.model}`.trim() || "New computer";
        const hardware = [computer.cpu, computer.memory && computer.memory !== "unknown" && computer.memory].filter(Boolean).join(", ");
        return h("li", {},
          h("div", { class: "row" },
            h("div", { class: "grow" },
              h("strong", {}, name),
              h("span", { class: "muted" }, hardware || computer.mac)),
            h("div", { class: "end" },
              h("span", { class: computer.hint ? "bad-text" : reached >= 4 ? "good-text" : "" }, STAGE_TEXT[computer.stage](computer)),
              h("small", {}, ago(computer.seen_at)))),
          h("div", { class: "track", "aria-hidden": "true" }, STAGES.slice(0, 5).map((_, index) =>
            h("i", { class: index <= reached ? (computer.hint && index === Math.min(reached, 4) ? "bad" : "on") : "" }))),
          computer.hint && h("p", { class: "notice bad" }, computer.hint),
          computer.stage === "ready" && computer.address && state.settings.ssh_keys.length > 0
            && h("pre", {}, `ssh ubuntu@${computer.address}`),
          computerExtras(dashboard(), computer),
        );
      }))
      : h("p", { class: "empty" }, "No computer has asked to start yet. It shows up here by itself, with hints if it gets stuck."));
}

// Desktops: Windows and games on disks of this server

function computerName(mac) {
  const computer = state.computers.find((item) => item.mac === mac);
  return `${computer?.maker ?? ""} ${computer?.model ?? ""}`.trim() || mac;
}

function chooseComputer(id, value, onchange) {
  return h("label", { class: "field" }, "Computer that does it", h("select", { id, onchange: (event) => onchange(event.target.value) },
    state.computers.map((computer) => h("option", { value: computer.mac, selected: computer.mac === value },
      `${computerName(computer.mac)} (${computer.address || computer.mac})`))));
}

function desktopsSection() {
  const ready = state.systems.find((system) => system.id === "windows").download.version;
  const problem = state.images.length > 0 && state.disk_problem;
  return h("section", {}, h("h2", {}, "Desktops"),
    problem && h("p", { class: "notice bad" }, problem),
    state.images.length
      ? h("ul", { class: "rows" }, state.images.map(imageRow))
      : h("p", { class: "empty" }, "Windows that starts from this server, on computers without a disk of their own. "
        + "Every start is fresh, and all computers share the same games."),
    ready
      ? imageForm()
      : h("p", { class: "hint" }, "To make one, first add Windows 11 to the systems under Settings."));
}

function imageStatus(image) {
  const editor = image.editor && computerName(image.editor);
  if (image.report?.startsWith("failed:")) return ["bad-text", `${image.report.slice(7).trim()}. Restart ${editor} to try again.`];
  if (image.task && image.editor_is_on) return ["muted", `${editor} prepares it: ${(image.report || "starting").toLowerCase()}…`];
  if (image.task) return ["", `Now restart ${editor} and start it from the network. It does the rest by itself.`];
  if (image.editor_is_on) return ["", `${editor} changes it now. Shut that computer down when you are done, then save.`];
  if (image.editor) return ["", `${editor} may change it. Start that computer from the network, or save what it changed.`];
  const version = image.versions.at(-1);
  const users = image.computers.length ? `, used by ${plural(image.computers.length, "computer")}` : "";
  return ["muted", `Version ${version.number}, saved ${ago(version.saved_at)}, ${size(image.used_bytes)}${users}`];
}

function imageRow(image) {
  const [tone, text] = imageStatus(image);
  const button = (label, action, question, kind = "quiet") => h("button", {
    class: kind, id: `${action}-${image.id}`, "aria-label": `${label}: ${image.name}`,
    onclick: () => (!question || confirm(question)) && act(`/api/images/${image.id}/${action}`),
  }, label);
  const mayDiscard = image.editor && !image.editor_is_on;
  return h("li", {},
    h("div", { class: "row" }, icon(image.kind === "games" ? "gamepad" : "desktop"),
      h("div", { class: "grow" }, h("strong", {}, image.name), h("span", { class: tone }, text))),
    changing?.id === image.id ? changeForm(image) : h("div", { class: "row-actions" },
      image.editor && !image.task && !image.editor_is_on && button("Save changes", "save", null, "primary"),
      mayDiscard && image.versions.length > 0 && button("Throw changes away", "discard", `Throw away what changed in ${image.name}?`),
      !image.editor && h("button", {
        class: "quiet", id: `edit-${image.id}`,
        onclick: () => { changing = { id: image.id, editor: state.computers[0]?.mac, adapt: false }; redraw(); },
      }, "Change"),
      !image.editor && image.kind === "windows" && h("button", {
        class: "quiet", id: `adapt-${image.id}`,
        onclick: () => { changing = { id: image.id, editor: state.computers[0]?.mac, adapt: true }; redraw(); },
      }, "Add another kind of computer"),
      !image.editor && image.versions.length > 1 && button(`Back to version ${image.versions.at(-2).number}`, "back",
        `Remove version ${image.versions.at(-1).number} of ${image.name}?`),
      image.computers.length === 0 && button("Delete", "remove", `Delete ${image.name} with everything on it?`)));
}

function changeForm(image) {
  return h("form", {
    class: "panel",
    onsubmit: async (event) => {
      event.preventDefault();
      const { id, ...values } = changing;
      changing = null;
      await act(`/api/images/${id}/change`, values);
    },
  },
  h("p", {}, changing.adapt
    ? "Windows starts from the network only with an adapter it knows. Choose a computer of the new kind. It adds its own adapter and restarts into Windows."
    : `What this computer changes in ${image.name} is kept until you save it or throw it away. All others keep the current version.`),
  state.computers.length
    ? chooseComputer("change-computer", changing.editor, (value) => { changing.editor = value; })
    : h("p", { class: "notice warn" }, "Start the computer from the network once, so that it shows up here."),
  h("div", { class: "actions" },
    h("button", { type: "button", id: "change-cancel", onclick: () => { changing = null; redraw(); } }, "Cancel"),
    h("button", { class: "primary", type: "submit", id: "change-start", disabled: !state.computers.length }, "Continue")));
}

/** Make a new image: Windows, or the one game disk. */
function imageForm() {
  const hasGames = state.images.some((image) => image.kind === "games");
  const pro = state.editions.find((edition) => edition.name.endsWith(" Pro")) ?? state.editions[0];
  newImage ??= { kind: "windows", name: "", size_gb: 128, edition: pro?.number ?? 0 };
  if (hasGames) newImage.kind = "windows";
  newImage.editor = state.computers.some((computer) => computer.mac === newImage.editor)
    ? newImage.editor : state.computers[0]?.mac;
  const isGames = newImage.kind === "games";
  const kind = (value, label, text, size_gb) => h("label", { class: "choice" },
    h("input", {
      type: "radio", name: "image-kind", id: `kind-${value}`, checked: newImage.kind === value,
      onchange: () => { Object.assign(newImage, { kind: value, size_gb, name: value === "games" ? "Games" : "" }); redraw(); },
    }),
    h("span", { class: "grow" }, h("strong", {}, label), h("span", { class: "muted" }, text)));
  return details("new-image", state.images.length ? "Add another disk" : "Add Windows or a game disk",
    h("form", {
      class: "panel",
      onsubmit: async (event) => {
        event.preventDefault();
        try {
          state = await call("/api/images", newImage);
          newImage = null;
          openDetails("new-image", false);
          redraw();
        } catch (error) {
          alert(error.message);
        }
      },
    },
    !hasGames && h("div", { class: "choices" },
      kind("windows", "Windows 11", "One Windows that many computers start from.", 128),
      kind("games", "Game disk", "A second disk that every Windows computer gets, for games and other large programs.", 1000)),
    h("label", { class: "field" }, "Name", h("input", {
      type: "text", id: "image-name", value: newImage.name, maxLength: 30, placeholder: isGames ? "Games" : "Windows 11 for the lab",
      oninput: (event) => { newImage.name = event.target.value; },
    })),
    !isGames && h("label", { class: "field" }, "Edition", h("select", {
      id: "image-edition", onchange: (event) => { newImage.edition = Number(event.target.value); },
    }, state.editions.map((edition) => h("option", { value: edition.number, selected: edition.number === newImage.edition }, edition.name)))),
    h("label", { class: "field" }, "Size in GB", h("input", {
      type: "number", id: "image-size", min: isGames ? 20 : 40, max: 16000, value: newImage.size_gb,
      oninput: (event) => { newImage.size_gb = event.target.valueAsNumber || 0; },
    })),
    h("p", { class: "hint" }, `Only what is stored takes up space. This server has ${size(state.free_bytes)} free.`),
    state.computers.length
      ? chooseComputer("image-computer", newImage.editor, (value) => { newImage.editor = value; })
      : h("p", { class: "notice warn" }, "Start one of the computers from the network once, so that it shows up here. It prepares the disk."),
    !isGames && h("p", { class: "hint" }, "Every computer needs its own Windows license. This does not touch the disk inside the computer."),
    h("button", { class: "primary", type: "submit", id: "image-create", disabled: !state.computers.length }, "Create")));
}

function redraw() {
  shown = "";
  showDashboard();
}

function systemsSection() {
  const chosen = state.systems.filter((system) => state.settings.systems.includes(system.id));
  const online = chosen.filter((system) => !system.download && !system.is_bundled);
  const leftover = state.systems.filter((system) => system.download?.version && !state.settings.systems.includes(system.id));
  return h("section", {}, h("h2", {}, "Systems"),
    h("ul", { class: "rows" }, chosen.filter((system) => system.download).map((system) => systemRow(system, true)),
      state.settings.custom.map((item) => h("li", {}, h("div", { class: "row" }, icon("monitor"),
        h("div", { class: "grow" }, h("strong", {}, item.label), h("span", { class: "muted" }, item.kernel))))),
      online.length > 0 && h("li", {}, h("div", { class: "row" }, icon("globe"),
        h("div", { class: "grow" }, h("strong", {}, "Loaded from the internet when chosen"),
          h("span", { class: "muted" }, online.map((system) => system.label).join(", "))))),
      leftover.map((system) => systemRow(system, false))));
}

/** How to get Windows, which only Microsoft may give out. */
function windowsGuide() {
  const files = state.windows.iso_files;
  const start = (event) => {
    event.preventDefault();
    act("/api/windows", { link: windowsLink });
  };
  return h("div", { class: "windows" },
    h("ol", {},
      h("li", {}, "Open ", h("a", { href: "https://www.microsoft.com/software-download/windows11", target: "_blank", rel: "noreferrer" },
        "Microsoft's Windows 11 page"), " and find \"Disk Image (ISO) for x64 devices\"."),
      h("li", {}, "Choose the edition and a language, and confirm each one."),
      h("li", {}, "Right-click \"64-bit Download\", copy the link and paste it here. It works for 24 hours.")),
    h("form", { class: "inline", onsubmit: start },
      h("input", {
        type: "url", id: "windows-link", value: windowsLink, "aria-label": "Link from Microsoft",
        placeholder: "https://software.download.prss.microsoft.com/…", autocomplete: "off",
        oninput: (event) => { windowsLink = event.target.value; },
      }),
      h("button", { type: "submit", id: "windows-start" }, "Download")),
    files.length
      ? files.map((file) => h("p", {}, `Found ${file}. `, h("button", { class: "link", id: `iso-${file}`, onclick: () => act("/api/windows", { file }) }, "Use this file")))
      : h("p", { class: "hint" }, "Already have the ISO file? Put it in the data/iso folder on this server, and it shows up here."));
}

function systemRow(system, inMenu) {
  const download = system.download;
  const isWindows = system.id === "windows";
  const needsIso = isWindows && inMenu && ["missing", "failed"].includes(download.state);
  const button = (label, action, id = action) => h("button", {
    class: "quiet", id: `${id}-${system.id}`, "aria-label": `${label} ${system.label}`,
    onclick: () => act(`/api/systems/${system.id}/${action}`),
  }, label);
  const states = {
    missing: isWindows ? ["Needs an ISO file from Microsoft", null] : ["Not downloaded", button("Download", "download")],
    queued: ["Waiting to download", button("Cancel", "cancel")],
    downloading: [`${size(download.done_bytes)} of ${size(download.total_bytes)}`, button("Cancel", "cancel")],
    checking: ["Checking and unpacking", null],
    ready: [inMenu ? `Version ${download.version}` : `Not in the menu, using ${size(system.size_mb * 1e6)}`,
      inMenu && !isWindows ? button("Update", "download", "update") : button("Delete", "remove")],
    failed: [download.error, isWindows ? null : button("Try again", "download", "again")],
  };
  const [text, action] = states[download.state];
  return h("li", {},
    h("div", { class: "row" }, icon(system.icon),
      h("div", { class: "grow" }, h("strong", {}, system.label),
        h("span", { class: download.state === "failed" ? "bad-text" : "muted" }, text)),
      action),
    needsIso && windowsGuide(),
    isWindows && inMenu && !state.windows.samba && h("p", { class: "notice warn" },
      "Windows also needs Samba on this server, for sharing its files. On a Mac, run: brew install samba. On Debian or Ubuntu, run: sudo apt install samba 7zip. Then restart Boot-Anything."),
    isWindows && inMenu && state.windows.firewall && h("p", { class: "notice bad" }, state.windows.firewall),
    isWindows && inMenu && download.state === "ready" && details("drivers", "No disk or network in the Windows setup?",
      h("p", { class: "muted" }, "Some computers need drivers that Windows does not include, often for Intel storage (called VMD or RST). Get them from the computer maker, unpack them, and put the folder with the .inf files in data/drivers on this server. Boot-Anything loads them by itself the next time the setup starts.")),
    download.state === "downloading" && h("progress", { max: download.total_bytes || 1, value: download.done_bytes, "aria-label": `${system.label} download` }));
}

function instructions() {
  if (state.settings.boot_method === "http") {
    if (state.service.state !== "running") return null;
    return h("section", { class: "guide" }, h("h2", {}, "Start from a web address"),
      h("ol", {},
        h("li", {}, "Connect a network cable and turn off Secure Boot."),
        h("li", {}, "In the PC’s firmware, look for ", h("strong", {}, "HTTP Boot"), ". Enter the address above as the ", h("strong", {}, "URI"), "."),
        h("li", {}, "Choose HTTP Boot (IPv4) in the boot menu.")),
      h("p", { class: "hint" }, "Only some PCs let you enter a URI. If yours does not, try a stick."),
      h("p", { class: "hint" }, "On a router that supports it, send the same address in DHCP option 67 only to PCs with vendor class HTTPClient."));
  }
  return h("section", { class: "guide" }, h("h2", {}, "Start a computer"),
    h("ol", {},
      h("li", {}, h("strong", {}, "Connect a network cable"), " to the same router."),
      state.settings.secure_boot
        ? h("li", {}, h("strong", {}, "Turn on network boot"), " in its BIOS settings, also called PXE. Secure Boot can stay on.")
        : h("li", {}, h("strong", {}, "Turn off Secure Boot"), " in its BIOS settings, and turn on network boot or PXE."),
      h("li", {}, h("strong", {}, "Open the boot menu"), " while it turns on, and choose the IPv4 network entry."),
    ),
    h("table", {}, h("caption", {}, "Boot menu keys"),
      h("tbody", {}, BOOT_KEYS.map(([maker, key]) => h("tr", {}, h("th", { scope: "row" }, maker), h("td", {}, key))))),
    h("p", { class: "hint" }, "Keys differ between models. The first screen often names the right one."),
  );
}

refresh();
