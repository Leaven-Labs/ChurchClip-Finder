// When a request fails, htmx leaves the page as it was and says nothing. This says it, in one
// notice at the bottom of the page: a new problem replaces the one before.
(function () {
  const place = document.getElementById("trouble");
  if (!place) return;
  let byItself = false;  // the request that failed was one the page makes by itself
  let closed = "";       // what was closed: a job that asks every second doesn't bring it back

  const automatic = (event) => !event.detail.requestConfig.triggeringEvent;

  function say(text, event) {
    const now = place.querySelector("p");
    if (automatic(event) && (closed === text || (now && now.textContent === text))) return;
    byItself = automatic(event);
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
    const { xhr, pathInfo } = event.detail;
    say(xhr.status === 404 && pathInfo.requestPath.startsWith("/candidates/")
      ? "That clip was removed. Reload the page to see your clips as they are now."
      : "That didn't work. Try again, or reload the page.", event);
  });

  document.body.addEventListener("htmx:sendError", (event) => {
    say("The app isn't answering. Check that it's still open.", event);
    byItself = true;  // any answer at all shows that it is
  });

  // A later request that works clears it. A job's own progress, asked for every second, clears
  // only what such a request said: else the notice would be gone before it could be read.
  document.body.addEventListener("htmx:afterRequest", (event) => {
    if (!event.detail.successful || (automatic(event) && !byItself)) return;
    closed = "";
    place.replaceChildren();
  });
})();
