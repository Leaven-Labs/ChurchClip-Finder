// The app icon's crop marks, at two moments: new clips are dealt out once after a search, and
// an approved clip gets framed. Decoration only: nothing waits for it, and with reduced motion
// set on the computer none of it runs.
(function () {
  const calm = window.matchMedia("(prefers-reduced-motion: reduce)");

  function marks(kind) {
    const frame = document.createElement("div");
    frame.className = `cropmarks ${kind}`;
    frame.setAttribute("aria-hidden", "true");
    for (let n = 0; n < 4; n++) frame.append(document.createElement("i"));
    frame.addEventListener("animationend", (event) => {
      if (event.target === frame) frame.remove();
    });
    return frame;
  }

  // ---- the reveal ----

  // The server marks the list the first time a new run's clips are opened.
  const list = document.querySelector("[data-reveal]");
  if (list && !calm.matches) {
    const moments = Array.from(list.querySelectorAll(":scope > .moment"));
    moments.forEach((m, n) => m.style.setProperty("--deal", Math.min(n, 8)));
    const done = () => list.classList.remove("dealing");
    if (moments.length) {
      list.classList.add("dealing");
      moments.at(-1).addEventListener("animationend", (event) => {
        if (event.target === event.currentTarget) done();
      });
      for (const act of ["pointerdown", "keydown", "wheel"]) {  // in a hurry: show them all
        window.addEventListener(act, done, { once: true, passive: true });
      }
      const frame = marks("reveal");
      const play = document.createElement("b");
      play.textContent = "▶";
      frame.append(play);
      const { left, right } = list.getBoundingClientRect();  // over the clips, not the video
      frame.style.left = `${left}px`;
      frame.style.right = `${document.documentElement.clientWidth - right}px`;
      document.body.append(frame);
    }
  }

  // ---- approving and rejecting ----

  let answered = null;  // htmx can send this event more than once for the same answer
  document.body.addEventListener("htmx:afterSettle", (event) => {
    const { xhr, requestConfig } = event.detail;
    const clip = /^\/candidates\/(\d+)\/decide$/.exec(requestConfig ? requestConfig.path : "");
    if (!clip || xhr === answered || calm.matches) return;
    answered = xhr;
    const card = document.getElementById(`cand-${clip[1]}`);
    if (!card || card.querySelector(":scope > .notice.no")) return;  // refused: it says why
    const action = requestConfig.parameters.action;
    if (card.classList.contains("approved") && String(action).startsWith("approve")) {
      card.prepend(marks("approve"));
      const pill = card.querySelector(".head .pill.ok");
      if (pill) pill.classList.add("sparkle");
    } else if (card.classList.contains("rejected") && action === "reject") {
      card.classList.add("letgo");
    }
  });
})();
