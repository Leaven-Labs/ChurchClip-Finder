// Marking golden clips: set start/end from the playhead, show what's being said, preview.
(function () {
  const video = document.getElementById("video");
  if (!video) return;
  const clock = document.getElementById("clock");
  const saying = document.getElementById("saying");
  const start = document.getElementById("start");
  const end = document.getElementById("end");
  const length = document.getElementById("length");
  let sentences = [];

  fetch(window.GOLDEN_SENTENCES).then((r) => r.json()).then((s) => { sentences = s; });

  function tc(t) {
    const tenths = Math.round(Math.max(0, t) * 10);
    const h = Math.floor(tenths / 36000), m = Math.floor(tenths / 600) % 60;
    const s = Math.floor(tenths / 10) % 60, d = tenths % 10;
    const p = (n) => String(n).padStart(2, "0");
    return `${p(h)}:${p(m)}:${p(s)}.${d}`;
  }
  function seconds(text) {
    const parts = text.trim().split(":").map(Number);
    if (!parts.length || parts.some(isNaN)) return NaN;
    return parts.reduce((acc, n) => acc * 60 + n, 0);
  }
  function showLength() {
    const a = seconds(start.value), b = seconds(end.value);
    length.textContent = isNaN(a) || isNaN(b) ? "" : `${(b - a).toFixed(1)} s`;
  }

  video.addEventListener("timeupdate", () => {
    const t = video.currentTime;
    clock.textContent = tc(t);
    const s = sentences.find((x) => x[0] <= t + 0.05 && t <= x[1] + 0.4);
    saying.textContent = s ? s[2] : "";
  });
  document.querySelectorAll("button[data-set]").forEach((b) => {
    b.addEventListener("click", () => {
      (b.dataset.set === "start" ? start : end).value = tc(video.currentTime);
      showLength();
    });
  });
  start.addEventListener("input", showLength);
  end.addEventListener("input", showLength);
  document.getElementById("preview").addEventListener("click", () => {
    const a = seconds(start.value), b = seconds(end.value);
    if (isNaN(a) || isNaN(b) || b <= a) return;
    const fake = document.createElement("button");
    fake.className = "play";
    fake.dataset.start = a; fake.dataset.end = b; fake.dataset.label = "Preview";
    fake.hidden = true;
    document.body.appendChild(fake);
    fake.click();
    fake.remove();
  });
  document.body.addEventListener("htmx:afterSwap", (e) => {
    if (e.detail.target.id === "golden-clips" && !e.detail.target.querySelector(".notice.no")) {
      start.value = ""; end.value = ""; length.textContent = "";
      document.querySelector("#golden-form input[name=note]").value = "";
    }
  });
})();
