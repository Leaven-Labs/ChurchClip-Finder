// When a request fails, htmx leaves the page as it was and says nothing. This says it, in one
// notice at the bottom of the page: a new problem replaces the one before.
(function () {
  const place = document.getElementById("trouble");
  if (!place) return;
  let failed = null;  // what the notice is about: who asked, which file, was there an answer
  let closed = "";    // what was closed: a job that asks every second doesn't bring it back

  // Who asked: the person, by a click or a form; a file they dropped (drop.js sends it); or
  // the page by itself, as for a job's progress every second.
  function asker(request) {
    if (request.triggeringEvent) return "person";
    return request.verb.toLowerCase() === "get" ? "page" : "file";
  }

  function say(text, request, answer) {
    const by = asker(request);
    const now = place.querySelector("p");
    if (by === "page" && (closed === text || (now && now.textContent === text))) return;
    failed = { by, answer, file: by === "file" ? request.parameters.path : null };
    closed = "";
    const notice = document.createElement("div");
    notice.className = "notice no";
    const words = document.createElement("p");
    words.textContent = text;
    const close = document.createElement("button");
    close.type = "button";
    close.className = "mini";
    close.textContent = "Close";
    close.addEventListener("click", () => { closed = text; place.replaceChildren(); });
    notice.append(words, close);
    place.replaceChildren(notice);
  }

  document.body.addEventListener("htmx:responseError", (event) => {
    const { xhr, pathInfo, requestConfig } = event.detail;
    if (xhr.status === 409 || xhr.status === 403) {  // refused, and the answer says why
      let why = "";
      try { why = JSON.parse(xhr.responseText).detail; } catch { /* said below */ }
      if (typeof why === "string" && why) return say(why, requestConfig, true);
    }
    say(xhr.status === 404 && pathInfo.requestPath.startsWith("/candidates/")
      ? "That clip was removed. Reload the page to see your clips as they are now."
      : "That didn't work. Try again, or reload the page.", requestConfig, true);
  });

  document.body.addEventListener("htmx:sendError", (event) => {
    say("The app isn't answering. Check that it's still open.", event.detail.requestConfig, false);
  });

  // Whether a request that worked settles what the notice says.
  function settles(request) {
    const by = asker(request);
    if (!failed || by === "person") return true;
    // A dropped file that failed: only the same file, dropped again, makes that good.
    if (failed.by === "file") return by === "file" && request.parameters.path === failed.file;
    // The page's own requests come every second: they would clear it before it could be read.
    return by === "file" || failed.by === "page" || !failed.answer;
  }

  document.body.addEventListener("htmx:afterRequest", (event) => {
    if (!event.detail.successful || !settles(event.detail.requestConfig)) return;
    failed = null;
    closed = "";
    place.replaceChildren();
  });
})();
