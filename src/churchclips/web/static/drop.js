// Drag a sermon video onto the window to add it. In the Mac app, the app learns the
// dropped file's location (a web page can't) and calls window.churchclipsDropped.
// In a browser, dropping is refused with a pointer to the Add a sermon page.
(function () {
  var overlay = document.getElementById("drop-overlay");
  var depth = 0;
  function hasFiles(e) {
    return e.dataTransfer && Array.prototype.indexOf.call(e.dataTransfer.types || [], "Files") >= 0;
  }
  function show(on) { if (overlay) overlay.hidden = !on; }
  function inApp() { return !!window.pywebview; }

  document.addEventListener("dragenter", function (e) {
    if (!hasFiles(e)) return;
    depth += 1;
    if (overlay) overlay.classList.toggle("browser", !inApp());
    show(true);
  });
  document.addEventListener("dragleave", function (e) {
    if (!hasFiles(e)) return;
    depth = Math.max(0, depth - 1);
    if (depth === 0) show(false);
  });
  document.addEventListener("dragover", function (e) { if (hasFiles(e)) e.preventDefault(); });
  document.addEventListener("drop", function (e) {
    if (!hasFiles(e)) return;
    e.preventDefault();  // never open the file in the window
    depth = 0;
    show(false);
  });

  function add(paths) {
    paths.forEach(function (path) {
      htmx.ajax("POST", "/sermons/new", { values: { path: path }, target: "#add-jobs", swap: "afterbegin" });
    });
  }
  window.churchclipsDropped = function (paths) {
    if (!paths.length) {
      alert("Only video files can be added (mp4, mov, m4v, mkv, avi, mts, webm).");
      return;
    }
    if (document.getElementById("add-jobs")) { add(paths); return; }
    sessionStorage.setItem("churchclips-dropped", JSON.stringify(paths));
    location.href = "/sermons/new";
  };
  // Dropped on another page: added once the Add page has opened.
  document.addEventListener("DOMContentLoaded", function () {
    var waiting = sessionStorage.getItem("churchclips-dropped");
    if (waiting && document.getElementById("add-jobs")) {
      sessionStorage.removeItem("churchclips-dropped");
      add(JSON.parse(waiting));
    }
  });
})();
