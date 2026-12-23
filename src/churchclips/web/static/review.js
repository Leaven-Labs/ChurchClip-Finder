// Plays exactly one candidate's range: seek to its start, pause at its end. Delegated, so it
// keeps working after HTMX swaps a card (a nudge changes data-start / data-end).
(function () {
  const video = document.getElementById("video");
  const now = document.getElementById("now");
  if (!video) return;
  let stopAt = null;
  let card = null;
  let lit = null;  // the words being lit: their box, its plain text, a span and a time for each
  let following = 0;  // the next frame's number, so only one loop runs
  const calm = window.matchMedia("(prefers-reduced-motion: reduce)");

  function mark(next) {
    unlight();
    if (card) card.classList.remove("playing");
    card = next;
    if (!card) return;
    card.classList.add("playing");
    if (light()) card.querySelector("details:has(> .text)").open = true;
    again();
  }

  // ---- karaoke: each word lights up as it is spoken ----

  // Put each word of the playing card's transcript in a span. The server sends one time per
  // word, or none when it isn't sure; the text itself never changes.
  function light() {
    const box = card.querySelector(".text[data-times]");
    if (!box || calm.matches) return false;
    const plain = box.textContent;
    const times = box.dataset.times.split(" ").map(Number);
    const spans = [];
    const parts = plain.split(/(\s+)/).filter(Boolean).map((part) => {
      if (!part.trim()) return part;
      const span = document.createElement("span");
      span.textContent = part;
      spans.push(span);
      return span;
    });
    if (spans.length !== times.length) return false;
    box.replaceChildren(...parts);
    box.classList.add("singing");
    lit = { box, plain, times, spans, at: -1 };
    return true;
  }

  function unlight() {
    if (!lit) return;
    lit.box.classList.remove("singing");
    lit.box.textContent = lit.plain;
    lit = null;
  }

  function again() {
    cancelAnimationFrame(following);
    following = requestAnimationFrame(follow);
  }

  function follow() {
    if (!card) return;
    if (!card.isConnected) {  // approved or nudged while it plays: go on with the new card
      lit = null;
      card = document.getElementById(card.id);
      if (!card) return;
      light();
    }
    card.classList.add("playing");  // htmx puts the old card's classes on a new one for a moment
    if (lit) {
      const at = lit.times.findLastIndex((t) => t <= video.currentTime);
      if (at !== lit.at) {
        lit.spans.forEach((span, n) => {
          span.classList.toggle("sung", n < at);
          span.classList.toggle("now", n === at);
        });
        lit.at = at;
      }
    }
    if (!video.paused) again();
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

  video.addEventListener("play", again);
  video.addEventListener("seeked", again);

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
