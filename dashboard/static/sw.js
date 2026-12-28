/* Scout's service worker (SC-94): shows a job alert and opens the right page when it is tapped. It caches nothing. */
self.addEventListener("push", function (event) {
  var data = {};
  try { data = event.data.json(); } catch (e) { /* an empty push still has to show something */ }
  event.waitUntil(self.registration.showNotification(data.title || "Scout", {
    body: data.body || "", icon: "/static/icon-192.png", badge: "/static/icon-192.png", data: { url: data.url || "/" }
  }));
});

self.addEventListener("notificationclick", function (event) {
  event.notification.close();
  var url = new URL((event.notification.data && event.notification.data.url) || "/", self.location.origin);
  if (url.origin !== self.location.origin) url = new URL("/", self.location.origin);
  event.waitUntil(self.clients.matchAll({ type: "window", includeUncontrolled: true }).then(function (windows) {
    if (!windows.length || !windows[0].navigate) return self.clients.openWindow(url.href);
    return windows[0].navigate(url.href).then(function (w) { return w && w.focus(); })
      .catch(function () { return self.clients.openWindow(url.href); });
  }));
});
