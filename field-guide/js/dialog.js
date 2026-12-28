/* Dialog (Field Guide). Opens a fg.dialog from any [data-dialog-open="id"] button with showModal(), which keeps focus
   inside and closes on Escape. A click on the scrim closes it too, and focus goes back to where it came from.
   Without this script the openers stay hidden and each [data-dialog-fallback] stays, so nobody is stuck. */
(function () {
  "use strict";

  if (!window.HTMLDialogElement) return;
  var openers = document.querySelectorAll("[data-dialog-open]");
  if (!openers.length) return;
  openers.forEach(function (b) { b.hidden = false; });
  document.querySelectorAll("[data-dialog-fallback]").forEach(function (f) { f.hidden = true; });

  var cameFrom = null;

  document.addEventListener("click", function (e) {
    var opener = e.target.closest && e.target.closest("[data-dialog-open]");
    if (opener) {
      var dialog = document.getElementById(opener.getAttribute("data-dialog-open"));
      if (!dialog) return;
      var menu = opener.closest("details");
      if (menu) menu.open = false;
      cameFrom = menu ? menu.querySelector("summary") : opener;
      dialog.showModal();
      dialog.querySelector("[data-dialog-title]").focus();
    } else if (e.target.matches && e.target.matches("dialog.fg-dialog")) {
      e.target.close();   // only the scrim reports the dialog itself: its content fills it edge to edge
    }
  });

  document.addEventListener("close", function (e) {
    if (e.target.matches && e.target.matches("dialog.fg-dialog") && cameFrom) cameFrom.focus();
  }, true);
})();
