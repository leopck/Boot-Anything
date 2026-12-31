// The boot menu of the example PC, drawn like ipxe/menu_gui.c draws it: sections at the top, the
// choices on the left, a panel about the chosen one on the right, keys at the bottom. menu.json comes
// from demo/build.py: the pages are read from the real menu script, and the layout numbers, colours
// and fonts from ipxe/menu_gui.c and ipxe/assets.py.

import { play } from "./game.js";

const SCREEN = { width: 1280, height: 800 }; // A common laptop screen; menu_gui.c uses its smallest scale here.
const LOADING_MS = 2500;
const KEYS = { ArrowUp: -1, ArrowDown: 1 };

const data = await (await fetch("menu.json")).json();
const gui = data.layout; // The #defines of ipxe/menu_gui.c, in pixels at scale 4.
const screen = document.getElementById("screen");
const stage = document.getElementById("stage");

let page = data.start;
let selected = 0; // Index among the current page's choices.
let mode = "menu"; // "menu", "text" or "game"

// Layout, as layout_compute() and cover_space() in menu_gui.c work it out at scale 4

function computeLayout() {
  const width = Math.min(SCREEN.width - 2 * gui.MARGIN, gui.CONTENT_MAX_WIDTH);
  const left = (SCREEN.width - width) / 2;
  const footerBaseline = SCREEN.height - gui.FOOTER_FROM_BOTTOM;
  const listWidth = Math.floor((width * gui.LIST_SHARE_PERCENT) / 100);
  const height = footerBaseline - gui.CONTENT_BOTTOM_GAP - gui.LIST_TOP;
  const panelX = left + listWidth + gui.COLUMN_GAP;
  const panelWidth = left + width - panelX;
  return {
    left, width, footerBaseline, listWidth, height, panelX, panelWidth,
    pictureHeight: Math.min(Math.floor((panelWidth * 9) / 16), Math.floor((height * 2) / 5)),
  };
}

const layout = computeLayout();

function factsHeight(facts) {
  return facts.reduce((sum, [, value]) => sum + (value ? gui.FACT_HEIGHT : gui.FACT_HEADING_HEIGHT), 0);
}

function coverHeight(factsSize) {
  const text = gui.TITLE_GAP + gui.DESCRIPTION_GAP + 2 * gui.LINE_HEIGHT + gui.FACT_RULE_GAP + gui.PANEL_PADDING + factsSize;
  const height = Math.min(layout.height - text, layout.pictureHeight);
  return height >= gui.COVER_MIN ? height : 0;
}

function applyTheme() {
  const set = (name, value) => screen.style.setProperty(name, value);
  for (const [name, value] of Object.entries(gui)) set(`--${name}`, `${value}px`);
  for (const [name, colour] of Object.entries(data.palette)) set(`--menu-${name}`, colour);
  for (const [name, font] of Object.entries(data.fonts)) {
    set(`--${name}-size`, `${font.size}px`);
    set(`--${name}-weight`, font.weight);
  }
  set("--screen-width", `${SCREEN.width}px`);
  set("--screen-height", `${SCREEN.height}px`);
  set("--left", `${layout.left}px`);
  set("--content-width", `${layout.width}px`);
  set("--list-width", `${layout.listWidth}px`);
  set("--content-height", `${layout.height}px`);
  set("--panel-x", `${layout.panelX}px`);
  set("--panel-width", `${layout.panelWidth}px`);
  set("--footer-baseline", `${layout.footerBaseline}px`);
}

function fitToWindow() {
  const scale = Math.min(stage.clientWidth / SCREEN.width, (window.innerHeight * 0.8) / SCREEN.height, 1.5);
  screen.style.transform = `scale(${scale})`;
  stage.style.height = `${SCREEN.height * scale}px`;
}

// Drawing

/** An element whose classes get the prefix "menu-", so that the website's style.css leaves them alone. */
function element(tag, classes, ...children) {
  const made = document.createElement(tag);
  if (classes) made.className = classes.split(" ").map((name) => `menu-${name}`).join(" ");
  made.append(...children.filter((child) => child !== null && child !== undefined && child !== false));
  return made;
}

/** The icon is named by the part of the item's name before its underscore, as find_icon() does. */
function icon(name, size, colour) {
  const made = document.createElement("span");
  made.className = `icon ${size}`;
  made.style.setProperty("--shape", `url("icons/${name.split("_")[0]}.svg")`);
  if (colour) made.style.setProperty("--icon-colour", colour);
  return made;
}

function logoColour(name) {
  return data.logos[name.split("_")[0]] ?? null;
}

function choices() {
  return data.pages[page].rows.filter((row) => row.kind === "choice");
}

function tabsRow() {
  const current = data.tabs.findIndex((tab) => tab.page === page);
  const track = element("div", "tabs", ...data.tabs.map((tab, index) => {
    const button = element("button", index === current ? "tab on" : "tab", tab.label);
    button.type = "button";
    button.addEventListener("click", () => openPage(tab.page));
    return button;
  }));
  return track;
}

function row(item, isSelected, onClick) {
  if (item.kind === "space") return element("div", "row space");
  if (item.kind === "value") return element("div", "row value", element("span", "name", item.label), element("span", "value", item.value));
  const made = element("button", isSelected ? "row choice on" : "row choice",
    icon(item.name, "small", logoColour(item.name) ?? (isSelected ? "var(--menu-accent)" : "var(--menu-muted)")),
    element("span", "label", item.label),
    item.key && element("span", "keycap", item.key));
  made.type = "button";
  made.addEventListener("click", onClick);
  return made;
}

function list() {
  const pageChoices = choices();
  const rows = data.pages[page].rows.map((item) => {
    const index = pageChoices.indexOf(item);
    return row(item, index === selected, () => (index === selected ? choose(item) : select(index)));
  });
  return element("div", "list", ...rows);
}

function cover(item, height) {
  const made = element("div", "cover");
  made.style.height = `${height}px`;
  const picture = data.pictures[item.name];
  if (picture) {
    made.style.backgroundImage = `url("${picture}")`;
    made.classList.add("menu-picture");
    return made;
  }
  made.style.setProperty("--tint", logoColour(item.name) ?? "var(--menu-accent)");
  made.append(icon(item.name, "hero", logoColour(item.name) ?? "var(--menu-accent)"));
  return made;
}

function panel(item) {
  if (!item?.description) return element("div", "panel empty");
  const height = coverHeight(factsHeight(item.facts));
  const hasPicture = height && data.pictures[item.name];
  const title = element("h2", "title",
    (hasPicture || !height) && icon(item.name, "small", logoColour(item.name) ?? "var(--menu-accent)"), item.label);
  const facts = item.facts.length > 0 && element("dl", "facts", ...item.facts.flatMap(([name, value]) => value
    ? [element("dt", "", name), element("dd", "", value)]
    : [element("dt", "heading", name), element("dd", "", "")]));
  return element("div", "panel", height ? cover(item, height) : null,
    element("div", "panel-text", title, element("p", "description", item.description)), facts);
}

function footer() {
  const [first, ...rest] = data.status;
  const status = element("div", "status", element("span", "first", first ?? ""),
    ...rest.flatMap((field) => [element("i", "dot"), element("span", "", field)]));
  const hint = (key, word) => element("span", "hint", key, element("span", "", word));
  const keyIcon = (name) => icon(name, "small", "var(--menu-text)");
  const hints = [
    data.pages[page].has_tabs ? hint(keyIcon("leftright"), "section") : hint(element("b", "", "Esc"), "back"),
    hint(keyIcon("updown"), "choose"),
    hint(element("b", "", "Enter"), "start"),
  ];
  return element("div", "footer", status, element("div", "hints", ...hints));
}

function drawMenu() {
  const current = data.pages[page];
  screen.replaceChildren(
    current.has_tabs ? tabsRow() : element("h1", "page-title", current.title),
    list(),
    panel(choices()[selected]),
    footer(),
  );
  showSelectedRow();
}

/** Scroll the list, never the page, so that the chosen row shows. */
function showSelectedRow() {
  const list = screen.querySelector(".menu-list");
  const row = list?.querySelector(".menu-on");
  if (!row) return;
  if (row.offsetTop < list.scrollTop) list.scrollTop = row.offsetTop;
  else if (row.offsetTop + row.offsetHeight > list.scrollTop + list.clientHeight) list.scrollTop = row.offsetTop + row.offsetHeight - list.clientHeight;
}

// What a choice does: open a page, start a game, or show what a real PC would do now

const MESSAGES = {
  disk_start: "The PC now leaves this menu and starts whatever is installed on its own disk.",
  restart_now: "The PC restarts now.",
  power_off: "The PC turns off now.",
  sliders_bios: "The PC restarts into its firmware settings now, for the boot order and Secure Boot.",
  shell_ipxe: "A real PC shows iPXE's command line here. Type exit to come back to the menu.",
};

function textPage(item, text, progress) {
  mode = "text";
  const bar = element("div", "progress", element("i", ""));
  const message = element("p", "message", text);
  message.hidden = progress;
  screen.replaceChildren(element("div", "text-page",
    icon(progress ? "download" : item.name, "hero", "var(--menu-accent)"),
    element("h1", "", progress ? `Loading ${item.label}` : item.label),
    progress && bar,
    message,
    element("p", "back", "Press Esc, or click, to go back to the menu.")));
  if (!progress) return;
  bar.firstChild.animate([{ width: "0%" }, { width: "100%" }], { duration: LOADING_MS, fill: "forwards" })
    .finished.then(() => { message.hidden = false; });
}

function checkInternet(item) {
  textPage(item, "", true);
  setTimeout(() => {
    if (mode !== "text") return;
    const internet = data.pages.computer.rows.find((row) => row.kind === "value" && row.label === "Internet");
    if (internet) internet.value = "Connected";
    backToMenu();
  }, LOADING_MS);
}

async function startGame(item) {
  mode = "game";
  const canvas = element("canvas", "game");
  const leave = element("button", "leave", "Back to the menu");
  leave.type = "button";
  screen.replaceChildren(element("div", "game-page", canvas, leave));
  const game = play(data.games[item.name], canvas);
  leave.addEventListener("click", () => game.stop());
  canvas.focus();
  try {
    await game.ended;
    backToMenu();
  } catch (error) {
    console.error(error);
    textPage(item, `The game stopped: ${error.message}`, false);
  }
}

function choose(item) {
  if (data.targets[item.name]) return openPage(data.targets[item.name]);
  if (data.games[item.name]) return startGame(item);
  if (item.name === "globe_check") return checkInternet(item);
  if (MESSAGES[item.name]) return textPage(item, MESSAGES[item.name], false);
  return textPage(item, `On a real PC, ${item.label} starts now. The online demo stops here.`, true);
}

function select(index) {
  selected = Math.max(0, Math.min(choices().length - 1, index));
  drawMenu();
}

function openPage(next) {
  page = next;
  selected = 0;
  mode = "menu";
  drawMenu();
}

function backToMenu() {
  mode = "menu";
  drawMenu();
  screen.focus({ preventScroll: true });
}

function moveTab(direction) {
  const index = data.tabs.findIndex((tab) => tab.page === page);
  const next = data.tabs[index + direction];
  if (index >= 0 && next) openPage(next.page);
}

function onKey(event) {
  if (mode === "game") return;
  if (mode === "text") {
    if (event.key === "Escape" || event.key === "Enter") backToMenu();
    return;
  }
  const current = data.pages[page];
  const byKey = choices().find((item) => item.key && item.key === event.key);
  if (event.key in KEYS) select(selected + KEYS[event.key]);
  else if (event.key === "ArrowLeft" && current.has_tabs) moveTab(-1);
  else if (event.key === "ArrowRight" && current.has_tabs) moveTab(1);
  else if (event.key === "Enter") choose(choices()[selected]);
  else if (event.key === "Escape" && current.back) openPage(current.back);
  else if (byKey) choose(byKey);
  else return;
  event.preventDefault();
}

applyTheme();
fitToWindow();
drawMenu();
window.addEventListener("resize", fitToWindow);
document.addEventListener("keydown", onKey);
screen.addEventListener("click", (event) => { if (mode === "text" && event.target.closest(".menu-text-page")) backToMenu(); });
screen.focus({ preventScroll: true });
