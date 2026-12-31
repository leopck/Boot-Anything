// What the dashboard offers for each computer, and for computers that Boot-Anything starts by itself or elsewhere.
//
// Every function gets the page: { state, act, redraw }. act() calls the server and redraws.

import { ago, check, details, field, h, icon, plural } from "./ui.js";

// Forms live here while they are open, because the dashboard is redrawn while somebody types.
let starting = null; // { mac, target, wake }
let rule = null;
let linkName = "";
let address = null;

export function targetName(state, target) {
  if (target === "disk") return "its own disk";
  return state.systems.find((system) => system.id === target)?.label
    ?? state.images.find((image) => `image:${image.id}` === target)?.name ?? "a system";
}

function startTargets(state) {
  const chosen = state.systems.filter((system) => state.settings.systems.includes(system.id)
    && (!system.download || system.download.version));
  return [
    ...state.images.filter((image) => image.kind === "windows" && image.versions.length).map((image) => [`image:${image.id}`, image.name]),
    ...chosen.map((system) => [system.id, `${system.label}${system.section === "Install" ? " (installer)" : ""}`]),
    ["disk", "Its own disk"],
  ];
}

const INSTALL_STATES = {
  offered: "The automatic install was offered in its menu.",
  started: "The automatic install is running.",
  finished: "The automatic install finished.",
  refused: "The automatic install was refused.",
  gave_up: "The automatic install was offered twice and never started.",
};

/** Buttons and news below a computer on the dashboard. */
export function computerExtras(page, computer) {
  const { state, act, redraw } = page;
  const hardware = state.hardware[computer.mac];
  const once = state.one_time_starts.find((start) => start.mac === computer.mac && start.state === "waiting");
  const install = state.autoinstall.computers[computer.mac];
  const refusal = state.autoinstall.refusals[computer.mac];
  const warnings = hardware?.changes.filter((change) => change.severity === "warning") ?? [];
  const call = (action, values) => act(`/api/computers/${computer.mac}/${action}`, values);
  return [
    warnings.length > 0 && h("div", { class: "notice warn" }, h("strong", {}, "Different since its last start"),
      h("ul", {}, warnings.map((change) => h("li", {}, change.text)))),
    once && h("p", { class: "note" }, `Starts ${targetName(state, once.target)} at its next start. `,
      h("button", { class: "link", id: `cancel-start-${computer.mac}`, onclick: () => call("cancel-start") }, "Cancel")),
    (install || refusal) && h("p", { class: "note" }, refusal ? `No automatic install: ${refusal}` : [INSTALL_STATES[install.progress], install.reason && ` ${install.reason}`], " ",
      install && h("button", { class: "link", id: `reset-install-${computer.mac}`, onclick: () => call("reset-install") }, "Allow it again")),
    starting?.mac === computer.mac
      ? startForm(page, computer)
      : h("div", { class: "row-actions flush" },
        h("button", { class: "quiet", id: `once-${computer.mac}`, onclick: () => { starting = { mac: computer.mac, target: startTargets(state)[0][0], wake: true }; redraw(); } }, "Start once…"),
        h("button", { class: "quiet", id: `wake-${computer.mac}`, onclick: () => call("wake") }, "Wake"),
        hardware && h("a", { class: "button quiet", id: `report-${computer.mac}`, href: `/report?pc=${computer.mac}`, target: "_blank" }, "Save PC report")),
    hardware && details(`hardware-${computer.mac}`, "Hardware", hardwareTable(hardware)),
  ];
}

function startForm({ state, act, redraw }, computer) {
  return h("form", {
    class: "panel",
    onsubmit: (event) => {
      event.preventDefault();
      const { mac, ...values } = starting;
      starting = null;
      act(`/api/computers/${mac}/start-once`, values);
    },
  },
  h("p", {}, "The next time this computer opens the boot menu, it starts this by itself after a short countdown. After that, everything is as before."),
  field(starting, "target", "Start", { options: startTargets(state) }, "once"),
  check(starting, "wake", "Wake it over the network now", "once"),
  h("p", { class: "hint" }, "Waking works only if it is turned on in the computer's BIOS settings, and with a network cable."),
  h("div", { class: "actions" },
    h("button", { type: "button", id: "once-cancel", onclick: () => { starting = null; redraw(); } }, "Cancel"),
    h("button", { class: "primary", type: "submit", id: "once-save" }, "Save")));
}

const HEALTH = { ok: "healthy", warning: "wearing out", failing: "failing", unknown: "" };
const CONTENT = { empty: "empty", partitioned: "in use", unknown: "" };

function hardwareTable(hardware) {
  const rows = (name, items) => items.length > 0 && [h("dt", {}, name), h("dd", {}, items.map((item) => h("div", {}, item)))];
  const join = (...parts) => parts.filter(Boolean).join(", ");
  return h("dl", { class: "compact" },
    rows("Serial number", [hardware.serial].filter(Boolean)),
    rows("Mainboard", [hardware.board].filter(Boolean)),
    rows("BIOS", [hardware.bios].filter(Boolean)),
    rows("Processor", hardware.processors.map((cpu) => join(cpu.model, cpu.cores && plural(cpu.cores, "core")))),
    rows("Memory", hardware.modules.map((module) => join(`${module.slot}: ${module.size} ${module.kind}`.trim(), module.speed_mts && `${module.speed_mts} MT/s`, `${module.maker} ${module.part}`.trim()))),
    rows("Disks", hardware.disks.map((disk) => h("span", { class: disk.health === "failing" ? "bad-text" : "" },
      join(`${disk.name}, ${disk.size}`, disk.serial && `serial ${disk.serial}`, HEALTH[disk.health], CONTENT[disk.content], disk.temperature_c && `${disk.temperature_c} °C`)))),
    rows("Network", hardware.adapters.map((adapter) => join(adapter.mac, adapter.is_boot && "started from this one"))),
    rows("Last report", [ago(hardware.received_at)]));
}

// Automatic installs

const newRule = () => ({
  name: "", maker: "", model: "", serial: "", mac: "", distribution: "ubuntu", disk: "only", disk_serial: "", may_erase_existing: false,
  locale: "en_US", keyboard: "us", timezone: Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC", user_name: "", password: "", ssh_keys: "", packages: "",
});

export function installsSection(page) {
  const { state, act } = page;
  const rules = state.autoinstall.rules;
  const change = (item, action, values) => act(`/api/autoinstall/rules/${item.id}/${action}`, values);
  return details("installs", `Automatic installs${rules.length ? ` (${rules.filter((item) => item.is_enabled).length} on)` : ""}`,
    h("p", { class: "muted" }, "Computers that match a rule install a system by themselves when they start from the network, once each."),
    h("p", { class: "notice warn" }, "An automatic install erases a disk. A rule stays off until you turn it on, and changing it turns it off again. Computers whose disks are not empty are refused unless the rule allows it."),
    h("ul", { class: "rows" }, rules.map((item, index) => h("li", {},
      h("div", { class: "row" }, icon("wand"),
        h("div", { class: "grow" }, h("strong", {}, item.name),
          h("span", { class: item.is_enabled ? "good-text" : "muted" }, `${item.is_enabled ? "On" : "Off"}. ${describeRule(state, item)}`))),
      h("div", { class: "row-actions" },
        h("button", {
          class: item.is_enabled ? "quiet" : "", id: `rule-toggle-${item.id}`,
          onclick: () => (item.is_enabled || confirm(`Turn on ${item.name}? Matching computers will have a disk erased.`)) && change(item, item.is_enabled ? "disable" : "enable"),
        }, item.is_enabled ? "Turn off" : "Turn on"),
        h("button", { class: "quiet", id: `rule-edit-${item.id}`, onclick: () => { rule = editRule(item); page.redraw(); } }, "Change"),
        index > 0 && h("button", { class: "quiet", id: `rule-up-${item.id}`, onclick: () => change(item, "move", { position: index - 1 }) }, "Move up"),
        h("button", { class: "quiet", id: `rule-remove-${item.id}`, onclick: () => confirm(`Delete the rule ${item.name}?`) && change(item, "remove") }, "Delete"))))),
    rule ? ruleForm(page) : h("button", { id: "rule-new", onclick: () => { rule = newRule(); page.redraw(); } }, "Add a rule"));
}

function describeRule(state, item) {
  const names = { maker: "maker", model: "model", serial: "serial number", mac: "network address" };
  const match = Object.entries(item.match).filter(([, value]) => value !== "*").map(([key, value]) => `${names[key]} ${value}`).join(", ");
  const system = state.systems.find((entry) => entry.id === `${item.distribution}-install`)?.label;
  return `${system} on computers with ${match}${item.may_erase_existing ? ", also when they are not empty" : ""}.`;
}

function editRule(item) {
  const { match, answers, ...rest } = item;
  const text = Object.fromEntries(Object.entries(match).map(([key, value]) => [key, value === "*" ? "" : value]));
  return { ...rest, ...text, ...answers, locale: answers.locale.replace(".UTF-8", ""), password: "", ssh_keys: answers.ssh_keys.join("\n"), packages: answers.packages.join(" ") };
}

function ruleForm({ state, act, redraw }) {
  const put = (name, label, attributes) => field(rule, name, label, attributes, "rule");
  const known = state.computers.map((computer) => state.hardware[computer.mac] ?? computer).filter((computer) => computer.model);
  return h("form", {
    class: "panel",
    onsubmit: async (event) => {
      event.preventDefault();
      if (await act("/api/autoinstall/rules", rule)) { rule = null; redraw(); }
    },
  },
  put("name", "Name of the rule", { placeholder: "Reception PCs" }),
  h("h3", {}, "Which computers"),
  h("p", { class: "hint" }, `Fill in at least one. * stands for anything, as in "OptiPlex 70*".${known.length ? ` Seen here: ${[...new Set(known.map((computer) => `${computer.maker} ${computer.model}`.trim()))].slice(0, 4).join("; ")}.` : ""}`),
  h("div", { class: "pairs" },
    put("maker", "Maker", { placeholder: "Dell*" }), put("model", "Model", { placeholder: "OptiPlex 70*" }),
    put("serial", "Serial number", {}), put("mac", "Network address", { placeholder: "52:54:00:*" })),
  h("h3", {}, "What to install"),
  h("div", { class: "pairs" },
    put("distribution", "System", { options: [["ubuntu", "Ubuntu Server"], ["debian", "Debian"], ["fedora", "Fedora"]] }),
    put("disk", "Disk", { options: [["only", "Its only disk"], ["largest", "The largest disk"], ["smallest", "The smallest disk"], ["serial", "The disk with this serial number"]], onpick: redraw })),
  rule.disk === "serial" && put("disk_serial", "Serial number of the disk", {}),
  check(rule, "may_erase_existing", "Also erase computers that already have a system or data", "rule"),
  h("h3", {}, "Settings"),
  h("div", { class: "pairs" },
    put("user_name", "User name", { placeholder: "alex" }),
    put("password", "Password", { type: "password", autocomplete: "new-password", placeholder: rule.id ? "Unchanged" : "" }),
    put("locale", "Language", { placeholder: "en_US" }), put("keyboard", "Keyboard", { placeholder: "us" }),
    put("timezone", "Time zone", {}), put("packages", "Extra packages", { placeholder: "htop git" })),
  put("ssh_keys", "Public SSH keys (optional)", { rows: 2, placeholder: "ssh-ed25519 AAAA… you@laptop" }),
  h("div", { class: "actions" },
    h("button", { type: "button", id: "rule-cancel", onclick: () => { rule = null; redraw(); } }, "Cancel"),
    h("button", { class: "primary", type: "submit", id: "rule-save" }, "Save, turned off")));
}

// Computers elsewhere

const LATEST = "https://github.com/leopck/Boot-Anything/releases/latest/download/boot-anything-stick.img";

export function stickHelp({ state }) {
  const isHere = state.systems.some((system) => system.id === "browser" && system.download?.state === "ready");
  return h("section", {}, h("h2", {}, "Start from a USB stick"),
    h("p", { class: "muted" }, "Opens a web browser on any PC, and starts systems from your cloud or this server. Works with a cable or Wi-Fi."),
    h("p", {}, h("a", { class: "button", href: isHere ? "/api/linux-stick.img" : LATEST, id: "linux-stick" }, "Download the stick")),
    h("p", { class: "hint" }, isHere ? "It already knows this server’s address."
      : "This one comes from GitHub. Add “Web browser” under Settings, and this server makes one that knows its address."),
    h("p", { class: "muted" }, "PC without network boot? The small stick opens the network boot menu, with Windows and the games. It needs a cable."),
    h("p", {}, h("a", { class: "button", href: "/api/stick.img", id: "stick" }, "Download the small stick")),
    state.settings.boot_method === "http" && h("p", { class: "hint" }, "Make a new stick if this server’s address changes."),
    h("p", { class: "hint" }, "Write the file to a stick with balenaEtcher or a similar program. Everything on the stick is replaced. Secure Boot must be off."));
}

export function internetSection({ state, act }) {
  const { links } = state.remote;
  address ??= state.remote.address ?? "";
  const form = { address, name: linkName };
  return details("internet", `Start from anywhere${links.length ? ` (${plural(links.length, "link")})` : ""}`,
    h("p", { class: "muted" }, "A computer in another place can open this menu over the internet, with a link that only it has. It gets Ubuntu, the memory test and the installers."),
    h("ol", {}, h("li", {}, "Give this server an address on the internet, for example with Tailscale Funnel. ",
      h("a", { href: "https://github.com/leopck/Boot-Anything/blob/main/docs/usb-and-internet.md", target: "_blank", rel: "noreferrer" }, "How to do that"), "."),
    h("li", {}, "Enter the address here, and make a link for each place."), h("li", {}, "Start the computer from the link's USB stick.")),
    h("form", { class: "inline", onsubmit: (event) => { event.preventDefault(); act("/api/remote/address", { address }); } },
      h("input", {
        type: "url", id: "remote-address", "aria-label": "Internet address", value: form.address, placeholder: "https://boot-anything.example.ts.net",
        oninput: (event) => { address = event.target.value; },
      }), h("button", { type: "submit", id: "remote-save" }, "Save")),
    state.remote.address && h("form", {
      class: "inline",
      onsubmit: (event) => { event.preventDefault(); const name = linkName; linkName = ""; act("/api/remote/links", { name }); },
    },
    h("input", { type: "text", id: "remote-name", "aria-label": "Name of the place", value: form.name, placeholder: "Parents' house", oninput: (event) => { linkName = event.target.value; } }),
    h("button", { type: "submit", id: "remote-add" }, "Make a link")),
    links.length > 0 && h("p", { class: "notice warn" }, "Anyone with a link can start Ubuntu and the memory test from this server, and sees the Ubuntu password. Remove a link when its stick is lost."),
    h("ul", { class: "rows" }, links.map((link) => h("li", {}, h("div", { class: "row" }, icon("usb"),
      h("div", { class: "grow" }, h("strong", {}, link.name), h("span", { class: "muted" }, `Made ${link.created}`)),
      link.url && h("a", { class: "button", href: `/api/remote/${link.id}/stick.img` }, "Stick"),
      h("button", { class: "quiet", id: `remote-remove-${link.id}`, onclick: () => confirm(`Remove ${link.name}? Its stick stops working at once.`) && act(`/api/remote/links/${link.id}/remove`) }, "Remove"))))));
}

// Secure Boot

export function secureBootSection({ state, act }) {
  const { is_ready, has_key, problem } = state.secure_boot;
  const chosen = state.systems.filter((system) => state.settings.systems.includes(system.id));
  const refused = chosen.filter((system) => !["signed", "shim"].includes(system.secure_boot));
  return details("secure-boot", "Secure Boot",
    problem && h("p", { class: "notice bad" }, problem),
    !is_ready && !problem && h("p", {}, "Downloading the signed files…"),
    refused.length > 0 && h("p", { class: "muted" }, `These do not start while Secure Boot is on: ${refused.map((system) => system.label).join(", ")}.`),
    has_key
      ? h("div", {}, h("p", {}, "This server has a key of its own. A computer that trusts it shows the graphical menu, and starts the games, with Secure Boot on."),
        h("p", {}, h("a", { class: "button", href: "/boot/signed/boot-anything.cer", download: "boot-anything.cer" }, "Download the certificate"), " ",
          h("a", { href: "https://github.com/leopck/Boot-Anything/blob/main/docs/secure-boot.md#your-own-key", target: "_blank", rel: "noreferrer" }, "How a computer gets to trust it")))
      : h("div", {}, h("p", { class: "muted" }, "Computers with Secure Boot on show a plain menu. To get the graphical one, make a key and let each computer trust it once."),
        h("button", { id: "make-key", onclick: () => act("/api/secure-boot/key") }, "Make a key")));
}
