// Make your own clip: marks the sentences a person clicks, and finds text in the transcript.
// The server works out every length and problem. What is picked lives in the hidden fields of
// #maker-pick, so the bar that comes back after making a clip also clears the marks.
// Delegated, because HTMX loads the transcript after the page.
(function () {
  const holder = document.getElementById("clip-maker");
  const opener = document.getElementById("clip-maker-open");
  if (!holder || !opener) return;

  const one = (selector) => holder.querySelector(selector);
  const sentences = () => Array.from(holder.querySelectorAll(".sentence"));
  const field = (name) => one(`#maker-pick [name="${name}"]`);

  // ---- picking ----

  // Draw what the hidden fields say, and ask the server about a range with both ends.
  function show() {
    const start = field("start").value, end = field("end").value;
    const ends = [Number(start), Number(end === "" ? start : end)];
    const first = Math.min(...ends), last = Math.max(...ends);
    for (const s of sentences()) {
      const n = Number(s.dataset.n);
      const on = start !== "" && n >= first && n <= last;
      s.setAttribute("aria-pressed", String(on));
      s.classList.toggle("first", on && n === first);
      s.classList.toggle("last", on && n === last);
    }
    const both = start !== "" && end !== "";
    one("[data-one-end]").hidden = start === "" || both;
    one("#maker-make button").disabled = !both;
    if (both) {
      htmx.trigger("#maker-pick", "picked");
    } else {  // an answer still on its way is about sentences no longer picked
      htmx.trigger("#maker-pick", "htmx:abort");
      one("#maker-check").replaceChildren();
    }
  }

  // The first click sets one end, the second the other, a third starts over. While a clip is
  // being made the picked sentences stay as they were sent (htmx marks the form meanwhile).
  function pick(sentence) {
    if (one("#maker-make").classList.contains("htmx-request")) return;
    const start = field("start"), end = field("end");
    if (start.value !== "" && end.value === "") {
      end.value = sentence.dataset.n;
    } else {
      start.value = sentence.dataset.n;
      end.value = "";
    }
    const said = one(".said");
    if (said) said.remove();
    stopAt(sentence);
    show();
  }

  // Tab stops at one sentence, not at all of them; the arrow keys move between them.
  function stopAt(sentence) {
    for (const s of holder.querySelectorAll('.sentence[tabindex="0"]')) s.tabIndex = -1;
    sentence.tabIndex = 0;
  }

  // ---- finding ----

  const plain = (text) => text.toLowerCase().replace(/[‘’ʼ´`]/g, "'")
    .replace(/\s+/g, " ").trim();

  function find(text) {
    const wanted = plain(text);
    for (const s of sentences()) {
      s.classList.toggle("hit", wanted !== "" && plain(s.textContent).includes(wanted));
      s.classList.remove("here");
    }
    move(1);
    if (wanted === "") one("#maker-count").textContent = "";
  }

  // Go on to the next match, or back, round and round. Only the transcript scrolls.
  function move(step) {
    const hits = Array.from(holder.querySelectorAll(".sentence.hit"));
    const at = hits.findIndex((s) => s.classList.contains("here"));
    const count = one("#maker-count");
    if (!hits.length) {
      count.textContent = one("#maker-find").value.trim() ? "No matches" : "";
      return;
    }
    const next = at < 0 ? 0 : (at + step + hits.length) % hits.length;
    if (at >= 0) hits[at].classList.remove("here");
    hits[next].classList.add("here");
    stopAt(hits[next]);
    count.textContent = `${next + 1} of ${hits.length}`;
    const box = one(".makertext");
    const middle = (box.clientHeight - hits[next].offsetHeight) / 2;
    box.scrollTop += hits[next].getBoundingClientRect().top - box.getBoundingClientRect().top - middle;
  }

  // ---- events ----

  holder.addEventListener("click", (event) => {
    const button = event.target.closest("button");
    if (!button) return;
    if (button.classList.contains("sentence")) pick(button);
    else if (button.dataset.find) move(Number(button.dataset.find));
    else if ("close" in button.dataset) {
      holder.replaceChildren();
      opener.hidden = false;
      opener.focus();
    }
  });

  holder.addEventListener("input", (event) => {
    if (event.target.id === "maker-find") find(event.target.value);
  });

  holder.addEventListener("keydown", (event) => {
    if (event.target.id === "maker-find") {
      const step = { Enter: event.shiftKey ? -1 : 1, ArrowDown: 1, ArrowUp: -1 }[event.key];
      if (!step) return;
      event.preventDefault();
      move(step);
    } else if (event.target.classList.contains("sentence")) {
      const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[event.key];
      if (!step) return;
      event.preventDefault();
      const all = sentences();
      const next = all[all.indexOf(event.target) + step];
      if (next) { stopAt(next); next.focus(); }
    }
  });

  document.body.addEventListener("htmx:afterSwap", (event) => {
    const target = event.detail.target;
    if (target && target.id === "clip-maker" && one(".makerhint")) {  // opened
      opener.hidden = true;
      one(".makerhint").focus({ preventScroll: true });
    }
  });

  // Made, or refused: only once htmx has settled does the new form listen for "picked".
  // htmx can send this event for more than one element of the same answer.
  let answered = null;
  document.body.addEventListener("htmx:afterSettle", (event) => {
    const { target, xhr } = event.detail;
    if (!target || target.id !== "maker-bar" || xhr === answered || !one("#maker-pick")) return;
    answered = xhr;
    show();
    const said = one(".said");
    if (said) said.focus({ preventScroll: true });
  });
})();
