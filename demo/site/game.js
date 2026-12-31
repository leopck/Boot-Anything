// Runs one of Boot-Anything's own games, built for the web by demo/build.py with
// demo/games/web_platform.c. The game's loop never returns, so Binaryen's Asyncify lets it pause at
// each sleep: the browser then draws, reads keys, and wakes the game up again.

const UNWINDING = 1;
const REWINDING = 2;
const LONGEST_RUN_MS = 100; // A game that never sleeps still lets the browser draw this often.
// KeyboardEvent.key to enum platform_key in apps/platform/platform.h. Other printable keys are their
// lower-case character.
const KEYS = {
  Backspace: 8, Tab: 9, Enter: 13, Escape: 27, ArrowUp: 256, ArrowDown: 257, ArrowLeft: 258, ArrowRight: 259,
  Shift: 260, Control: 261, Alt: 262,
  ...Object.fromEntries(Array.from({ length: 12 }, (_, index) => [`F${index + 1}`, 288 + index])),
};
// Buttons for screens without a keyboard.
const TOUCH_KEYS = [["←", "ArrowLeft"], ["↑", "ArrowUp"], ["↓", "ArrowDown"], ["→", "ArrowRight"], ["Enter", "Enter"], ["Esc", "Escape"]];

function platformKey(name) {
  if (name in KEYS) return KEYS[name];
  return name.length === 1 && name.charCodeAt(0) < 128 ? name.toLowerCase().charCodeAt(0) : 0;
}

function touchKeys(queue) {
  const row = document.createElement("div");
  row.className = "menu-touch-keys"; // Styled by menu.css.
  for (const [label, name] of TOUCH_KEYS) {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = label;
    button.addEventListener("pointerdown", (event) => { event.preventDefault(); queue(name, true); });
    for (const end of ["pointerup", "pointerleave", "pointercancel"]) button.addEventListener(end, () => queue(name, false));
    row.append(button);
  }
  return row;
}

/** Start the game at `url` on `canvas`. `ended` settles when it returns to the menu; stop() ends it early. */
export function play(url, canvas) {
  const events = [];
  const held = new Set();
  const started = performance.now();
  let lastPause = started;
  let wait = 0;
  let stopped = false;
  let exports = null;
  let area = 0;
  let picture = null;

  const queue = (name, pressed) => {
    const key = platformKey(name);
    if (!key || held.has(key) === pressed) return;
    if (pressed) held.add(key);
    else held.delete(key);
    events.push(key | (pressed ? 1 << 16 : 0));
  };
  const onKey = (event) => {
    if (event.repeat || !platformKey(event.key)) return;
    event.preventDefault();
    queue(event.key, event.type === "keydown");
  };
  const keys = touchKeys(queue);
  canvas.after(keys);
  document.addEventListener("keydown", onKey);
  document.addEventListener("keyup", onKey);

  /** True, after ending the pause, when the game comes back from one. */
  const isWaking = () => {
    if (exports.asyncify_get_state() !== REWINDING) return false;
    exports.asyncify_stop_rewind();
    return true;
  };
  const pause = (milliseconds) => {
    wait = milliseconds;
    lastPause = performance.now();
    area = exports.asyncify_area();
    exports.asyncify_start_unwind(area);
  };
  const draw = (pointer, width, height) => {
    if (canvas.width !== width || canvas.height !== height || !picture) {
      Object.assign(canvas, { width, height });
      picture = new ImageData(width, height);
    }
    // 0x00RRGGBB, little-endian: blue, green, red, unused.
    const source = new Uint8Array(exports.memory.buffer, pointer, width * height * 4);
    const target = picture.data;
    for (let index = 0; index < source.length; index += 4) {
      target[index] = source[index + 2];
      target[index + 1] = source[index + 1];
      target[index + 2] = source[index];
      target[index + 3] = 255;
    }
    canvas.getContext("2d").putImageData(picture, 0, 0);
  };
  const readText = (pointer) => {
    const bytes = new Uint8Array(exports.memory.buffer, pointer);
    return new TextDecoder().decode(bytes.subarray(0, bytes.indexOf(0)));
  };
  const imports = {
    env: {
      present(pointer, width, height) {
        if (isWaking()) return;
        draw(pointer, width, height);
        if (performance.now() - lastPause > LONGEST_RUN_MS) pause(0);
      },
      sleep(milliseconds) {
        if (!isWaking()) pause(milliseconds);
      },
      next_event: () => events.shift() ?? -1,
      milliseconds: () => performance.now() - started,
      fail(pointer) {
        throw new Error(readText(pointer));
      },
    },
  };

  let finish;
  const ended = new Promise((resolve, reject) => {
    finish = (error) => {
      document.removeEventListener("keydown", onKey);
      document.removeEventListener("keyup", onKey);
      keys.remove();
      if (error) reject(error);
      else resolve();
    };
  });

  const run = () => {
    if (stopped) return finish();
    try {
      exports.run();
    } catch (error) {
      return finish(error);
    }
    if (exports.asyncify_get_state() !== UNWINDING) return finish();
    exports.asyncify_stop_unwind();
    setTimeout(() => {
      if (stopped) return finish();
      exports.asyncify_start_rewind(area);
      run();
    }, wait);
  };

  // Not instantiateStreaming(): some local web servers send .wasm files with the wrong type.
  fetch(url)
    .then((response) => {
      if (!response.ok) throw new Error(`${url} answered ${response.status}`);
      return response.arrayBuffer();
    })
    .then((bytes) => WebAssembly.instantiate(bytes, imports))
    .then(({ instance }) => {
      exports = instance.exports;
      run();
    })
    .catch(finish);
  return { ended, stop: () => { stopped = true; } };
}
