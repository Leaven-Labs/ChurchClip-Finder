// The share-ready clip's framing: draws the window over a still of the clip where the
// framing says, lets a person drag it (or move it with the arrow keys), and keeps the preview
// up to date. The server works out the real window, the preview and every saved value; this
// only shows where they are, with the same sums. Delegated, so it works after HTMX swaps.
(function () {
  const SHAPES = { "9:16": [1080, 1920], "4:5": [1080, 1350], "1:1": [1080, 1080], "16:9": [1920, 1080] };

  // The window's size as a share of the frame's width and height (framing.window_size).
  function windowShare(sw, sh, shape, zoom) {
    const [ow, oh] = SHAPES[shape] || SHAPES["9:16"];
    let w, h;
    if (sw * oh >= sh * ow) { h = sh / zoom; w = sh * ow / oh / zoom; } else { w = sw / zoom; h = sw * oh / ow / zoom; }
    return [Math.min(1, w / sw), Math.min(1, h / sh)];
  }

  // The values a framing element shows: its form's controls, or its own data (the stills of a
  // followed path).
  function valuesOf(framing) {
    const form = framing.closest("form.vframing");
    const d = framing.dataset;
    if (!form || d.x) {
      return { shape: d.shape || "9:16", zoom: +d.zoom || 1, x: +d.x || 0.5, y: d.y === undefined ? 0.5 : +d.y };
    }
    const shape = (form.querySelector('[name="shape"]:checked') || {}).value || "9:16";
    return {
      shape,
      zoom: +form.querySelector('[name="zoom"]').value,
      x: +form.querySelector('[name="x"]').value,
      y: +form.querySelector('[name="y"]').value,
    };
  }

  function place(framing) {
    const win = framing.querySelector(".window");
    const img = framing.querySelector("img");
    if (!win || !img) return;
    const sw = +framing.dataset.sourceW || 1920, sh = +framing.dataset.sourceH || 1080;
    const v = valuesOf(framing);
    const [w, h] = windowShare(sw, sh, v.shape, v.zoom);
    const left = Math.min(1 - w, Math.max(0, v.x - w / 2));
    const top = Math.min(1 - h, Math.max(0, v.y - h / 2));
    Object.assign(win.style, {
      left: left * 100 + "%", top: top * 100 + "%", width: w * 100 + "%", height: h * 100 + "%",
      backgroundImage: `url("${img.src}")`,
      backgroundSize: `${100 / w}% ${100 / h}%`,
      backgroundPosition: `${w < 1 ? (left / (1 - w)) * 100 : 0}% ${h < 1 ? (top / (1 - h)) * 100 : 0}%`,
    });
  }

  function all() { document.querySelectorAll(".framing").forEach(place); }

  // The preview: the newest request wins, because changing the picture's address drops the
  // one before. Asked for a moment after the last change, not on every step of a drag.
  const timers = new WeakMap();
  function refresh(form) {
    clearTimeout(timers.get(form));
    timers.set(form, setTimeout(() => {
      const picture = form.querySelector(".vpreview img");
      if (!picture) return;
      const look = document.querySelector(form.dataset.look);
      const params = new URLSearchParams(new FormData(form));
      if (look) for (const [k, v] of new FormData(look)) params.set(k, v);
      picture.src = form.dataset.preview + "?" + params.toString();
    }, 300));
  }

  function saved(form) { form.dispatchEvent(new Event("change", { bubbles: true })); }

  function moveTo(framing, x, y) {
    const form = framing.closest("form.vframing");
    form.querySelector('[name="x"]').value = Math.min(1, Math.max(0, x)).toFixed(3);
    form.querySelector('[name="y"]').value = Math.min(1, Math.max(0, y)).toFixed(3);
    place(framing);
    refresh(form);
  }

  // Dragging the window with a mouse, a pen or a finger.
  let drag = null;
  document.addEventListener("pointerdown", (e) => {
    const win = e.target.closest("form.vframing .window");
    if (!win) return;
    const framing = win.closest(".framing");
    const box = framing.getBoundingClientRect();
    const v = valuesOf(framing);
    drag = { framing, box, dx: e.clientX - (box.left + v.x * box.width), dy: e.clientY - (box.top + v.y * box.height) };
    win.setPointerCapture(e.pointerId);
    e.preventDefault();
  });
  document.addEventListener("pointermove", (e) => {
    if (!drag) return;
    const { framing, box, dx, dy } = drag;
    moveTo(framing, (e.clientX - dx - box.left) / box.width, (e.clientY - dy - box.top) / box.height);
  });
  document.addEventListener("pointerup", () => {
    if (!drag) return;
    const form = drag.framing.closest("form.vframing");
    drag = null;
    saved(form);
  });

  // The arrow keys move the focused window; with Shift, in bigger steps.
  document.addEventListener("keydown", (e) => {
    const win = e.target.closest && e.target.closest("form.vframing .window");
    if (!win) return;
    const step = e.shiftKey ? 0.05 : 0.01;
    const move = { ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, -step], ArrowDown: [0, step] }[e.key];
    if (!move) return;
    e.preventDefault();
    const framing = win.closest(".framing");
    const v = valuesOf(framing);
    moveTo(framing, v.x + move[0], v.y + move[1]);
    saved(framing.closest("form.vframing"));
  });

  document.addEventListener("click", (e) => {
    const reset = e.target.closest("[data-reset-framing]");
    if (!reset) return;
    const form = reset.closest("form.vframing");
    form.querySelector('[name="shape"][value="9:16"]').checked = true;
    form.querySelector('[name="zoom"]').value = 1;
    form.querySelector('[name="x"]').value = 0.5;
    form.querySelector('[name="y"]').value = 0.5;
    place(form.querySelector(".framing"));
    refresh(form);
    saved(form);
  });

  // Sliders and choices: the window and preview follow while they move; HTMX saves on change.
  document.addEventListener("input", (e) => {
    const form = e.target.closest("form.vframing");
    if (form) { place(form.querySelector(".framing")); refresh(form); return; }
    const look = e.target.closest("form.vlook");
    if (look) {
      const framingForm = document.querySelector(`form.vframing[data-look="#${look.id}"]`);
      if (framingForm) refresh(framingForm);
    }
  });
  document.addEventListener("change", (e) => {
    const look = e.target.closest("form.vlook");
    if (!look) return;
    const framingForm = document.querySelector(`form.vframing[data-look="#${look.id}"]`);
    if (framingForm) refresh(framingForm);
  });

  // A look's controls are redrawn when another base look is chosen: show its preview then.
  document.addEventListener("htmx:afterSettle", (e) => {
    all();
    const target = e.detail && e.detail.target;
    const look = target && target.closest ? target.closest(".vertical") : null;
    if (look) look.querySelectorAll("form.vframing").forEach(refresh);
  });
  document.addEventListener("load", (e) => {
    if (e.target.closest && e.target.closest(".framing")) place(e.target.closest(".framing"));
  }, true);
  window.addEventListener("resize", all);
  all();
})();
