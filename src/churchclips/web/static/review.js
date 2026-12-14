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
