// The card 'Your cloud': sign in to OneDrive or Google Drive, choose the systems to put there, and
// follow the upload. Everything comes from state.cloud; see bootanything/cloud.py.
//
// cloudSection() gets the page: { state, act, redraw }. act() calls the server and redraws.

import { ago, details, h, size } from "./ui.js";

const DOCS = "https://github.com/leopck/Boot-Anything/blob/main/docs/cloud.md";
// Kept here while open, because the dashboard is redrawn while somebody types.
let form = null; // { systems, password }

export function cloudSection(page) {
  const cloud = page.state.cloud;
  return h("section", { id: "cloud" }, h("h2", {}, "Your cloud"),
    h("p", { class: "muted" }, "Start PCs from your own OneDrive or Google Drive, with no server at home. Boot-Anything puts the systems there, and a PC with the Boot-Anything stick loads one over any internet connection."),
    cloud.sign_in ? signingIn(page)
      : cloud.service ? signedIn(page)
        : signIn(page));
}

function label(cloud, service) {
  return cloud.services.find((item) => item.id === service)?.label ?? service;
}

function signIn({ state, act }) {
  const cloud = state.cloud;
  if (!cloud.services.some((service) => service.is_set_up)) {
    return h("p", { class: "notice warn", id: "cloud-not-set-up" },
      "Not set up yet. Signing in to OneDrive or Google Drive needs Boot-Anything's own registration at Microsoft and Google, which this copy of Boot-Anything does not have. ",
      h("a", { href: DOCS, target: "_blank", rel: "noreferrer" }, "What is missing"));
  }
  return h("div", {},
    h("div", { class: "actions" }, cloud.services.filter((service) => service.is_set_up).map((service) => h("button", {
      id: `cloud-sign-in-${service.id}`, onclick: () => act("/api/cloud/sign-in", { service: service.id }),
    }, `Sign in to ${service.label}`))),
    cloud.upload.error && h("p", { class: "notice bad" }, cloud.upload.error),
    h("p", { class: "hint" }, "You sign in on Microsoft's or Google's own page, with a code. Boot-Anything sees only its own folder there, never your other files."));
}

function signingIn({ state, act }) {
  const { sign_in: signIn } = state.cloud;
  const cancel = h("button", { class: "quiet", id: "cloud-cancel", onclick: () => act("/api/cloud/cancel-sign-in") }, "Cancel");
  if (signIn.error) {
    return h("div", {}, h("p", { class: "notice bad", role: "alert" }, signIn.error),
      h("div", { class: "actions" }, cancel,
        h("button", { class: "primary", id: "cloud-again", onclick: () => act("/api/cloud/sign-in", { service: signIn.service }) }, "New code")));
  }
  const until = new Date(signIn.expires_at * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  return h("div", {},
    h("p", {}, "Open ", h("a", { href: signIn.url, target: "_blank", rel: "noreferrer", id: "cloud-address" }, signIn.url.replace(/^https?:\/\//, "")),
      ` on this or any other device, sign in to ${label(state.cloud, signIn.service)}, and type this code:`),
    h("pre", { id: "cloud-code", style: "font-size: 2em; text-align: center; letter-spacing: .15em" }, signIn.code),
    h("p", { class: "hint" }, `The code works until ${until}. Anyone who sees it can use it until then, so do not share it. This page goes on by itself once you allowed Boot-Anything there.`),
    h("div", { class: "actions" }, cancel));
}

function uploadStatus(cloud) {
  const upload = cloud.upload;
  if (upload.state === "checking") return h("p", { class: "muted", role: "status" }, "Checking what changed…");
  if (upload.state === "uploading") {
    return h("div", { role: "status" },
      h("p", { class: "muted" }, `Uploading ${upload.file.replace(/-[0-9a-f]{16}$/, "")}: ${size(upload.done_bytes)} of ${size(upload.total_bytes)}. It goes on after a restart where it stopped.`),
      h("progress", { max: upload.total_bytes || 1, value: upload.done_bytes, "aria-label": "Upload to your cloud" }));
  }
  if (upload.state === "failed") return h("p", { class: "notice bad", role: "alert" }, upload.error, " Boot-Anything tries again every minute.");
  if (upload.state === "done" || cloud.is_uploaded) {
    return h("p", { class: "good-text", role: "status" }, "Your cloud has the chosen systems", upload.finished_at ? `, checked ${ago(upload.finished_at)}.` : ".");
  }
  return null;
}

function systemsForm({ state, act, redraw }) {
  const cloud = state.cloud;
  form ??= { systems: [...cloud.systems], password: "" };
  const service = label(cloud, cloud.service);
  const save = async (event) => {
    event.preventDefault();
    if (await act("/api/cloud/systems", form)) form = null;
  };
  return h("form", { class: "panel", onsubmit: save },
    h("fieldset", {}, h("legend", {}, "Systems to put there"),
      cloud.choices.map((choice) => {
        const system = state.systems.find((item) => item.id === choice.id);
        return h("label", { class: "check" }, h("input", {
          type: "checkbox", id: `cloud-system-${choice.id}`, checked: form.systems.includes(choice.id), disabled: !choice.is_ready,
          onchange: (event) => {
            form.systems = event.target.checked ? [...form.systems, choice.id] : form.systems.filter((id) => id !== choice.id);
          },
        }), choice.label, h("small", { class: "muted" }, choice.is_ready
          ? ` about ${size((system?.size_mb ?? 0) * 1e6)}, needs ${(system?.memory_gb ?? 4) + 1} GB of memory on the PC`
          : " download it on this server first"));
      }),
      h("p", { class: "hint" }, "Other systems need a network that they can start from, which a PC elsewhere does not have.")),
    h("label", { class: "field" }, "Password for this Ubuntu", h("input", {
      type: "text", id: "cloud-password", value: form.password, autocomplete: "off", spellcheck: false, autocapitalize: "off",
      placeholder: cloud.has_password ? "Unchanged" : "At least 8 characters",
      oninput: (event) => { form.password = event.target.value; },
    }),
    h("span", { class: "hint" }, `The user name is ubuntu. Use a password that is not this server's: it is stored as plain text in the folder, so anyone who can open your ${service} can read it, and so can anyone with this server's data folder.`)),
    cloud.same_password && h("p", { class: "notice bad" }, "This is the password of this server's Ubuntu. Choose another one."),
    h("div", { class: "actions" },
      h("button", { type: "button", class: "quiet", onclick: () => { form = null; redraw(); } }, "Undo"),
      h("button", { class: "primary", type: "submit", id: "cloud-save" }, `Put them in my ${service}`)));
}

function pcNeeds(state) {
  const cloud = state.cloud;
  const memory = Math.max(0, ...cloud.systems.map((id) => (state.systems.find((system) => system.id === id)?.memory_gb ?? 0) + 1));
  return details("cloud-pc", "What the PC needs",
    h("ul", {},
      h("li", {}, "The Boot-Anything stick, with boot-anything-linux.efi. It needs no settings for the cloud."),
      h("li", {}, "Internet, by cable or Wi-Fi. A system is loaded whole before it starts: about 1 GB for Ubuntu."),
      memory > 0 && h("li", {}, `At least ${memory} GB of memory, because the system runs from memory.`),
      h("li", {}, `In its home menu, choose Start from your cloud, then ${label(cloud, cloud.service)}, and type the code that it shows on your phone or another computer.`)),
    h("p", { class: "hint" }, "The PC keeps its sign-in only in memory, until the system starts or it turns off. Every piece that it loads is checked against the list that this server put in the folder."));
}

function signedIn(page) {
  const { state, act } = page;
  const cloud = state.cloud;
  return h("div", {},
    h("div", { class: "row" },
      h("div", { class: "grow" }, h("strong", {}, label(cloud, cloud.service)), h("span", { class: "muted" }, `Signed in as ${cloud.account}`)),
      h("button", {
        class: "quiet", id: "cloud-sign-out",
        onclick: () => confirm(`Sign out of ${label(cloud, cloud.service)}? The files stay there, and PCs can still start from them.`) && act("/api/cloud/sign-out"),
      }, "Sign out")),
    uploadStatus(cloud),
    cloud.upload.state === "failed" && h("button", { id: "cloud-upload", onclick: () => act("/api/cloud/upload") }, "Try again now"),
    systemsForm(page),
    pcNeeds(state));
}
