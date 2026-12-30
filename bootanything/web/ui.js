// Small helpers for building the page. They know nothing about Boot-Anything.

const open = new Set(); // Names of the <details> that are open, because the dashboard is redrawn.

export function h(tag, properties = {}, ...children) {
  const element = document.createElement(tag);
  for (const [name, value] of Object.entries(properties)) {
    if (name.startsWith("on")) element.addEventListener(name.slice(2), value);
    else if (name === "class") element.className = value;
    else if (name in element && name !== "list") element[name] = value;
    else if (value !== null && value !== false) element.setAttribute(name, value);
  }
  element.append(...children.flat().filter((child) => child !== null && child !== undefined && child !== false));
  return element;
}

export function icon(name) {
  const element = h("span", { class: `icon icon-${name}`, "aria-hidden": "true" });
  element.style.setProperty("--shape", `url("icons/${name}.svg")`);
  return element;
}

export function details(name, summary, ...children) {
  return h("details", {
    open: open.has(name),
    ontoggle: (event) => (event.target.open ? open.add(name) : open.delete(name)),
  }, h("summary", { id: `open-${name}` }, summary), ...children);
}

export function openDetails(name, isOpen = true) {
  if (isOpen) open.add(name);
  else open.delete(name);
}

export function size(bytes) {
  if (bytes >= 1e9) return `${(bytes / 1e9).toFixed(1)} GB`;
  return `${Math.max(1, Math.round(bytes / 1e6))} MB`;
}

export function plural(count, one, many = `${one}s`) {
  return `${count} ${count === 1 ? one : many}`;
}

export function ago(seconds) {
  const passed = Math.max(0, Date.now() / 1000 - seconds);
  if (passed < 60) return "just now";
  if (passed < 3600) return `${Math.floor(passed / 60)} min ago`;
  if (passed < 86400) return `${Math.floor(passed / 3600)} h ago`;
  return new Date(seconds * 1000).toLocaleDateString();
}

/** A labelled input that writes into `target[name]`. */
export function field(target, name, label, attributes = {}, prefix = "field") {
  const { options, rows, hint, ...rest } = attributes;
  const common = { id: `${prefix}-${name}`, ...rest };
  const change = (event) => { target[name] = rest.type === "number" ? event.target.valueAsNumber || 0 : event.target.value; };
  const control = options
    ? h("select", { ...common, onchange: (event) => { change(event); rest.onpick?.(); } },
      options.map(([value, text]) => h("option", { value, selected: String(value) === String(target[name] ?? "") }, text)))
    : h(rows ? "textarea" : "input", { ...(rows ? { rows } : { type: "text" }), spellcheck: false, autocapitalize: "off", ...common, value: target[name] ?? "", oninput: change });
  return h("label", { class: "field" }, label, control, hint && h("span", { class: "hint" }, hint));
}

export function check(target, name, label, prefix = "check") {
  return h("label", { class: "check" }, h("input", {
    type: "checkbox", id: `${prefix}-${name}`, checked: Boolean(target[name]),
    onchange: (event) => { target[name] = event.target.checked; },
  }), label);
}
