/* Job alerts in Settings (SC-94). Permission is asked only after a tap on a Turn on button. The server keeps the list of
   devices; this works out which of the designed states this browser is in and shows it. */
(function () {
  "use strict";

  var box = document.querySelector("[data-alerts]");
  if (!box) return;

  var key = "", devices = [], mine = null, busy = false, emails = false;
  // What to say about email, only once the server says the email backup is on.
  var EMAIL_LINES = {
    off: "Until then, I email you once after each search with anything new.",
    safari: "Until then, I email you once after each search with anything new.",
    on: "Email alerts are paused while a device has alerts on.",
    blocked: "I'll keep emailing you once after each search in the meantime.",
    unsupported: "I'll keep emailing you once after each search."
  };
  var ua = navigator.userAgent;
  var iOS = /iPhone|iPad|iPod/.test(ua) || (/Macintosh/.test(ua) && navigator.maxTouchPoints > 1);
  var installed = navigator.standalone === true || window.matchMedia("(display-mode: standalone)").matches;
  var supported = "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;

  function $(selector) { return box.querySelector(selector); }

  function kind() {
    if (/iPhone/.test(ua)) return "iPhone";
    if (iOS) return "iPad";
    if (/Android/.test(ua)) return /Mobile/.test(ua) ? "Android phone" : "Android tablet";
    if (/Macintosh/.test(ua)) return "Mac";
    if (/Windows/.test(ua)) return "Windows PC";
    return "computer";
  }

  function deviceName() {
    var type = kind();
    if (type === "iPhone" || type === "iPad" || /^Android/.test(type)) return type;
    var browser = /Edg\//.test(ua) ? "Edge" : /Firefox\//.test(ua) ? "Firefox" : /Chrome\//.test(ua) ? "Chrome"
      : /Safari\//.test(ua) ? "Safari" : "A browser";
    return browser + " on a " + type;
  }

  function bytes(base64url) {
    var text = atob(base64url.replace(/-/g, "+").replace(/_/g, "/") + "===".slice((base64url.length + 3) % 4));
    return Uint8Array.from(text, function (c) { return c.charCodeAt(0); });
  }

  function ask(url, body) {
    return fetch(url, body === undefined ? { headers: { "Accept": "application/json" } } : {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body)
    }).then(function (r) {
      if (!r.ok || !/json/.test(r.headers.get("content-type") || "")) throw new Error("refused");
      return r.json();
    });
  }

  function subscription() {
    return navigator.serviceWorker.getRegistration("/").then(function (reg) {
      return reg ? reg.pushManager.getSubscription() : null;
    });
  }

  function view(name) {
    // A browser that can't turn alerts on still lists the devices that have them, so they can be turned off.
    var listToo = devices.length && (name === "safari" || name === "blocked" || name === "unsupported");
    Array.prototype.forEach.call(box.querySelectorAll("[data-view]"), function (part) {
      var which = part.getAttribute("data-view");
      part.hidden = which !== name && !(listToo && which === "on");
    });
    $("[data-alerts-word]").textContent = { on: "On", asking: "Waiting", blocked: "Blocked here" }[name] || (emails && !devices.length ? "Off · by email" : "Off");
    var line = $("[data-alerts-email]");
    line.textContent = emails ? EMAIL_LINES[devices.length ? "on" : name] || "" : "";
    line.hidden = !line.textContent;
    $("[data-alerts-status]").classList.toggle("fg-status--paused", name !== "on");
  }

  function isHere(d) { return !!mine && d.endpoint === mine.endpoint; }

  function draw() {
    var list = $("[data-alerts-devices]");
    list.textContent = "";
    devices.forEach(function (d) {
      var row = document.createElement("li"), words = document.createElement("span"), off = document.createElement("button");
      var name = isHere(d) ? "This " + kind() : d.name;
      var title = document.createElement("p"), since = document.createElement("p"), hidden = document.createElement("span");
      row.className = "fg-list-row";
      title.className = "fg-list-title";
      title.textContent = name;
      since.className = "fg-list-meta";
      since.textContent = "On since " + d.since;
      words.appendChild(title);
      words.appendChild(since);
      off.type = "button";
      off.className = "fg-button fg-button--ghost";
      off.textContent = "Turn off";
      hidden.className = "fg-visually-hidden";
      hidden.textContent = " for " + name;
      off.appendChild(hidden);
      off.addEventListener("click", function () { turnOff(d); });
      row.appendChild(words);
      row.appendChild(off);
      list.appendChild(row);
    });
  }

  function show() {
    draw();
    var here = devices.some(isHere);
    var canTurnOn = supported && !(iOS && !installed) && Notification.permission !== "denied";
    $("[data-alerts-here]").hidden = here || !canTurnOn;
    // This browser's own state comes first: another device being on must not hide the steps or the block here.
    if (iOS && !installed) view("safari");
    else if (supported && Notification.permission === "denied") view("blocked");
    else if (devices.length) view("on");
    else if (!supported) view("unsupported");
    else view("off");
    box.hidden = false;
  }

  function fail(text) {
    var line = $("[data-alerts-error]");
    line.textContent = text;
    line.hidden = !text;
  }

  function turnOn() {
    if (busy || !supported) return;
    busy = true;
    fail("");
    view("asking");
    $("[data-view=asking] button").focus();
    Notification.requestPermission().then(function (answer) {
      if (answer !== "granted") return null;
      return navigator.serviceWorker.register("/sw.js").then(function () {
        return navigator.serviceWorker.ready;
      }).then(function (reg) {
        return reg.pushManager.getSubscription().then(function (existing) {
          return existing || reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: bytes(key) });
        });
      }).then(function (sub) {
        mine = sub;
        var data = sub.toJSON();
        return ask("/alerts/on", { endpoint: data.endpoint, keys: data.keys, device: deviceName() });
      }).then(function (result) {
        devices = result.devices;
        $("[data-alerts-just-on]").textContent = "Alerts are on for this device." + (emails ? " I'll stop emailing you while a device has them on." : "");
        $("[data-alerts-just-on]").hidden = false;
      });
    }).catch(function () {
      fail("I couldn't turn alerts on just now. Try again in a moment.");
    }).then(function () {
      busy = false;
      show();
    });
  }

  function turnOff(d) {
    fail("");
    var here = isHere(d);
    ask("/alerts/off", { id: d.id }).then(function (result) {
      devices = result.devices;
      $("[data-alerts-just-on]").hidden = true;
      $("[data-alerts-tested]").hidden = true;
      if (here && mine) { mine.unsubscribe(); mine = null; }
      show();
      var next = box.querySelector("[data-view]:not([hidden]) button:not([hidden])");
      if (next) next.focus();
    }).catch(function () { fail("I couldn't turn that device off. Try again in a moment."); });
  }

  function test() {
    var line = $("[data-alerts-tested]");
    line.hidden = true;
    fail("");
    ask("/alerts/test", {}).then(function (result) {
      devices = result.devices;
      show();
      line.textContent = result.sent
        ? "Sent. It should arrive on each device above in a few seconds."
        : "I couldn't send it. Turn the device off and on again, then try once more.";
      line.hidden = false;
    }).catch(function () { fail("I couldn't send the test just now. Try again in a moment."); });
  }

  // Signing out turns alerts off on this device, so a shared or lost browser stops getting them.
  document.addEventListener("submit", function (e) {
    var form = e.target, here = devices.filter(isHere)[0];
    if (form.getAttribute("action") !== "/logout" || !here) return;
    e.preventDefault();
    // Both, each on its own: if Scout can't be told, the browser still unsubscribes and the next push finds it gone.
    var off = Promise.all([ask("/alerts/off", { id: here.id }).catch(function () {}), mine.unsubscribe()]);
    var slow = new Promise(function (done) { setTimeout(done, 4000); });  // never keep someone from signing out
    Promise.race([off, slow]).catch(function () {}).then(function () { form.submit(); });
  });

  box.addEventListener("click", function (e) {
    if (e.target.closest("[data-alerts-turn-on]")) turnOn();
    else if (e.target.closest("[data-alerts-test]")) test();
  });

  Promise.all([ask("/alerts/state"), supported ? subscription() : null]).then(function (got) {
    key = got[0].key;
    emails = got[0].emails === true;
    devices = got[0].devices;
    mine = got[1];
    show();
    // A tap on the test alert lands here (?settings=1): open the dialog it was sent from.
    var opener = /[?&]settings=1(&|$)/.test(location.search) && document.querySelector("[data-dialog-open=settings]");
    if (opener) opener.click();
  }).catch(function () { /* the rest of Settings works without this block */ });
})();
