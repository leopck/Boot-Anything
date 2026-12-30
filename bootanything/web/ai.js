// The card 'AI assistants': the two switches, the token, and what to paste into each assistant.
// Everything comes from state.ai; see bootanything/mcp.py.
//
// aiSection() gets the page: { state, act, redraw }. act() calls the server and redraws.

import { ago, details, h } from "./ui.js";

const GUIDE = "https://github.com/leopck/Boot-Anything/blob/main/docs/ai-assistants.md";
const PLACEHOLDER = "PASTE-THE-TOKEN-HERE";
const BRIDGE_ELSEWHERE = "/path/to/Boot-Anything/bootanything/mcp_stdio.py";
// The server keeps only a fingerprint of the token, so a new one is shown from here until the page reloads.
let newToken = null;

export function aiSection(page) {
  const ai = page.state.ai;
  const mode = !ai.is_on ? "" : ai.may_act ? " (reading and acting)" : " (reading)";
  return details("ai", `AI assistants${mode}`,
    h("p", { class: "muted" }, "Let Claude, ChatGPT, Cursor and other assistants answer questions about your PCs: which ones started, where one got stuck, what is inside it and which disk is failing. They connect over the Model Context Protocol and never see passwords, keys, links or the network log."),
    switches(page),
    ai.is_on && token(page),
    ai.is_on && (ai.has_token || newToken) && snippets(page),
    h("p", { class: "hint" }, h("a", { href: GUIDE, target: "_blank", rel: "noreferrer" }, "How to set up each assistant"), ", with questions to try."));
}

function switches({ state, act }) {
  const ai = state.ai;
  const toggle = (id, checked, label, values) => h("label", { class: "check" },
    h("input", { type: "checkbox", id, checked, onchange: (event) => act("/api/ai/switches", values(event.target.checked)) }), label);
  return h("div", {},
    toggle("ai-on", ai.is_on, "Let AI assistants read the PCs, their hardware and how far each start got",
      (checked) => ({ is_on: checked, may_act: false })),
    ai.is_on && toggle("ai-act", ai.may_act, "Also let them wake PCs and start something once, such as the memory test",
      (checked) => ({ is_on: true, may_act: checked })),
    ai.is_on && h("p", { class: "hint" }, "Assistants can never install a system, erase or change a disk, change images or settings. They cannot wake a PC that an automatic install rule may match, or whose menu starts an installer by itself."));
}

function token({ state, act, redraw }) {
  const ai = state.ai;
  const make = () => (!ai.has_token || confirm("Make a new token? Assistants with the old one stop working at once."))
    && makeToken(redraw);
  const remove = () => {
    if (!confirm("Remove the token? Every assistant stops working at once.")) return;
    newToken = null;
    act("/api/ai/token/remove");
  };
  if (newToken) {
    return h("div", {},
      h("p", { class: "notice warn" }, "Copy the token now. Boot-Anything keeps only a fingerprint of it, so it cannot show it again. It is already in the set-up below."),
      copyable("ai-token", newToken));
  }
  if (!ai.has_token) {
    return h("div", { class: "row-actions flush" }, h("button", { id: "ai-token-make", onclick: make }, "Make a token"));
  }
  return h("div", {},
    h("p", {}, `A token was made ${ago(ai.token_created)}. Lost it? Make a new one; the old one then stops working.`),
    h("div", { class: "row-actions flush" },
      h("button", { class: "quiet", id: "ai-token-make", onclick: make }, "Make a new token"),
      h("button", { class: "quiet", id: "ai-token-remove", onclick: remove }, "Remove the token")));
}

/** Like act(), but the answer is the new token instead of the state. */
async function makeToken(redraw) {
  const response = await fetch("/api/ai/token", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
  if (response.status === 401) location.reload();
  if (!response.ok) return alert(`Boot-Anything answered ${response.status}.`);
  newToken = (await response.json()).token;
  redraw();
}

/** What to put where for each assistant, given the MCP address, the token and the path of mcp_stdio.py. */
const ASSISTANTS = {
  "claude-code": {
    name: "Claude Code",
    where: "Run this in a terminal.",
    text: (url, key) => `claude mcp add --transport http boot-anything ${url} --header "Authorization: Bearer ${key}"`,
  },
  "claude-desktop": {
    name: "Claude Desktop",
    where: "In Claude Desktop, open Settings, then Developer, then Edit Config, and add this to the file. It starts mcp_stdio.py, a small program of Boot-Anything that needs Python 3. On another PC, copy that file there and change its path.",
    text: (url, key, bridge) => servers({ command: "python3", args: [bridge, url], env: { BOOT_ANYTHING_AI_TOKEN: key } }),
  },
  cursor: {
    name: "Cursor",
    where: "Add this to ~/.cursor/mcp.json.",
    text: (url, key) => servers({ url, headers: { Authorization: `Bearer ${key}` } }),
  },
  codex: {
    name: "ChatGPT app and Codex",
    where: "Add this to ~/.codex/config.toml. ChatGPT in a web browser cannot use it, because it connects from the internet.",
    text: (url, key) => `[mcp_servers.boot-anything]\nurl = "${url}"\nhttp_headers = { Authorization = "Bearer ${key}" }`,
  },
  other: {
    name: "Other assistants",
    where: "The address and header for Streamable HTTP. For an assistant that only starts programs, use the command for Claude Desktop.",
    text: (url, key) => `${url}\nAuthorization: Bearer ${key}`,
  },
};
let assistant = "claude-code";

function servers(entry) {
  return JSON.stringify({ mcpServers: { "boot-anything": entry } }, null, 2);
}

function snippets({ state, redraw }) {
  // The address that PCs use reaches this server from other PCs as well; this page may be on localhost.
  const url = `http://${state.service.url ? new URL(state.service.url).host : location.host}${state.ai.path}`;
  const chosen = ASSISTANTS[assistant];
  return h("div", {},
    h("h3", {}, "Set up an assistant"),
    h("label", { class: "field" },
      h("select", { id: "ai-assistant", "aria-label": "Assistant", onchange: (event) => { assistant = event.target.value; redraw(); } },
        Object.entries(ASSISTANTS).map(([id, { name }]) => h("option", { value: id, selected: id === assistant }, name)))),
    h("p", { class: "hint" }, chosen.where),
    copyable("ai-setup", chosen.text(url, newToken ?? PLACEHOLDER, state.ai.bridge_file ?? BRIDGE_ELSEWHERE)),
    newToken === null && h("p", { class: "hint" }, `Replace ${PLACEHOLDER} with your token.`));
}

function copyable(id, text) {
  return h("div", { class: "copyable" },
    h("pre", { id }, text),
    h("button", { class: "quiet", onclick: (event) => copy(text, event.target) }, "Copy"));
}

async function copy(text, button) {
  try {
    await navigator.clipboard.writeText(text);
  } catch {
    // Browsers allow the clipboard only on https and localhost, and this page is often plain http.
    const area = h("textarea", { value: text, readOnly: true, class: "offscreen" });
    document.body.append(area);
    area.select();
    document.execCommand("copy");
    area.remove();
  }
  button.textContent = "Copied";
}
