// Plays exactly one candidate's range: seek to its start, pause at its end. Delegated, so it
// keeps working after HTMX swaps a card (a nudge changes data-start / data-end).
(function () {
  const video = document.getElementById("video");
  const now = document.getElementById("now");
  if (!video) return;
  let stopAt = null;
  let card = null;

  function mark(next) {
    if (card) card.classList.remove("playing");
    card = next;
    if (card) card.classList.add("playing");
  }

  document.addEventListener("click", (event) => {
    const button = event.target.closest("button.play");
    if (!button) return;
    const start = parseFloat(button.dataset.start);
    stopAt = parseFloat(button.dataset.end);
    mark(button.closest(".candidate"));
    if (now) now.textContent = button.dataset.label || "";
    video.currentTime = start;
    video.play();
  });

  video.addEventListener("timeupdate", () => {
    if (stopAt !== null && video.currentTime >= stopAt) {
      video.pause();
      stopAt = null;
      mark(null);
    }
  });
  // Seeking by hand ends the clip playback.
  video.addEventListener("seeking", () => {
    if (stopAt !== null && video.currentTime > stopAt + 0.5) { stopAt = null; mark(null); }
  });
})();

// The 9:16 framing window: drawn over the frame where the slider puts it; the part of
// the frame inside the window is shown at full brightness.
(function () {
  function place(framing) {
    const slider = framing.closest(".vertical").querySelector(".crop-slider");
    const win = framing.querySelector(".window");
    const img = framing.querySelector("img");
    const w = parseFloat(framing.dataset.window);
    // A preview of the followed path has its own center; the main frame uses the slider.
    const center = framing.dataset.center ? parseFloat(framing.dataset.center) : parseFloat(slider.value);
    const left = Math.min(1 - w, Math.max(0, center - w / 2));
    win.style.left = (left * 100) + "%";
    win.style.width = (w * 100) + "%";
    win.style.backgroundImage = `url("${img.src}")`;
    win.style.backgroundSize = `${100 / w}% 100%`;
    win.style.backgroundPosition = `${w < 1 ? (left / (1 - w)) * 100 : 0}% 0`;
  }
  function all() { document.querySelectorAll(".framing").forEach(place); }
  document.addEventListener("input", (e) => {
    if (e.target.classList.contains("crop-slider")) {
      e.target.closest(".vertical").querySelectorAll(".framing:not([data-center])").forEach(place);
    }
  });
  document.addEventListener("htmx:afterSwap", all);
  window.addEventListener("load", all);
  document.addEventListener("load", (e) => { if (e.target.closest && e.target.closest(".framing")) all(); }, true);
  all();
})();
