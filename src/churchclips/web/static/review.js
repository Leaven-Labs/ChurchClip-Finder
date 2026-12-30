// Plays exactly one candidate's range: seek to its start, pause at its end. Clicking a word in
// its transcript plays from that word to the same end. Delegated, so it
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

  // ---- the transcript's words: click one to play from it ----

  // Put each word of a transcript in a span. The server sends one time per word, or none when
  // it isn't sure; the text itself never changes.
  function wrap(box) {
    if (box.classList.contains("words")) return;
    const times = box.dataset.times.split(" ");
    const spans = [];
    const parts = box.textContent.split(/(\s+)/).filter(Boolean).map((part) => {
      if (!part.trim()) return part;
      const span = document.createElement("span");
      span.textContent = part;
      span.dataset.at = times[spans.length];
      spans.push(span);
      return span;
    });
    if (spans.length !== times.length) return;
    box.replaceChildren(...parts);
    box.classList.add("words");
  }

  function wrapAll() {
    document.querySelectorAll(".candidate:has(button.play) .text[data-times]").forEach(wrap);
  }
  wrapAll();
  document.addEventListener("htmx:load", wrapAll);  // a card was swapped or added

  // ---- karaoke: each word lights up as it is spoken ----

  function light() {
    const box = card.querySelector(".text.words");
    if (!box || calm.matches) return false;
    const spans = [...box.querySelectorAll("span")];
    box.classList.add("singing");
    lit = { box, times: spans.map((span) => Number(span.dataset.at)), spans, at: -1 };
    return true;
  }

  function unlight() {
    if (!lit) return;
    lit.box.classList.remove("singing");
    lit.spans.forEach((span) => span.classList.remove("sung", "now"));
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
      wrapAll();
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
    const word = event.target.closest(".text.words span");
    if (word && !window.getSelection().isCollapsed) return;  // selecting text, not picking a word
    const button = word
      ? word.closest(".candidate").querySelector("button.play")
      : event.target.closest("button.play");
    if (!button) return;
    const start = parseFloat(word ? word.dataset.at : button.dataset.start);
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
