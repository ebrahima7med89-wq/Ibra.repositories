// Keeps visit typing on the phone, and queues visits saved with no signal.
(function () {
  var QUEUE = "care-queue";
  var me = document.currentScript;
  if ("serviceWorker" in navigator && me) navigator.serviceWorker.register(me.dataset.sw);

  function queue() { return JSON.parse(localStorage.getItem(QUEUE) || "[]"); }
  function setQueue(v) { localStorage.setItem(QUEUE, JSON.stringify(v)); show(); }
  function show() {
    var b = document.getElementById("offline-banner"), n = queue().length;
    if (!b) return;
    b.hidden = !n;
    b.textContent = n + (n === 1 ? " visit is" : " visits are") + " saved on this phone and will send when there is signal.";
  }
  function newId() {
    return crypto.randomUUID ? crypto.randomUUID()
      : "10000000-1000-4000-8000-100000000000".replace(/[018]/g, function (c) {
          return (c ^ crypto.getRandomValues(new Uint8Array(1))[0] & 15 >> c / 4).toString(16); });
  }

  async function flush() {
    var items = queue(), left = [];
    if (!items.length) return show();
    for (var i = 0; i < items.length; i++) {
      try {
        var r = await fetch(items[i].url, {method: "POST", body: new URLSearchParams(items[i].data), credentials: "same-origin"});
        // Signed out (redirect to login) or rejected: keep it so nothing is lost.
        if (!r.ok || new URL(r.url).pathname.indexOf("/login") === 0) left.push(items[i]);
      } catch (e) { left.push(items[i]); }
    }
    setQueue(left);
  }

  document.addEventListener("DOMContentLoaded", function () {
    var done = document.querySelector("[data-clear-draft]");
    if (done) localStorage.removeItem("care-draft:" + done.dataset.clearDraft);

    var form = document.getElementById("visit-form");
    if (form) {
      var key = "care-draft:" + location.pathname;
      var saved = JSON.parse(localStorage.getItem(key) || "null");
      if (saved && !form.querySelector(".care-err")) Object.keys(saved).forEach(function (k) {
        var el = form.elements[k];
        if (el && k !== "csrfmiddlewaretoken") el.value = saved[k];
      });
      if (!form.elements.client_uuid.value) form.elements.client_uuid.value = newId();
      var keep = function () { localStorage.setItem(key, JSON.stringify(Object.fromEntries(new FormData(form)))); };
      form.addEventListener("input", keep);
      form.addEventListener("submit", function (e) {
        if (navigator.onLine) return;  // normal save; the draft clears on the saved-visit page
        e.preventDefault();
        var items = queue();
        items.push({url: location.href, data: Array.from(new FormData(form))});
        setQueue(items);
        localStorage.removeItem(key);
        form.reset();
        form.elements.client_uuid.value = newId();
        window.scrollTo(0, 0);
      });
    }
    show();
    if (navigator.onLine) flush();
  });
  window.addEventListener("online", flush);
})();
