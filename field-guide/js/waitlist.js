/* The request-access form (SC-85): sending, then the thank-you, without leaving the page. Without this script the form
   is a plain post and the server renders the same states. */
(function () {
  "use strict";

  var form = document.getElementById("waitlist-form");
  if (!form || !window.fetch) return;

  var input = form.elements.email;
  var button = document.getElementById("waitlist-button");
  var label = button.querySelector(".waitlist-label");
  var spinner = button.querySelector(".fg-spinner");
  var error = document.getElementById("email-error");

  function view(name) {
    Array.prototype.forEach.call(document.querySelectorAll("[data-view]"), function (box) {
      box.hidden = box.getAttribute("data-view") !== name;
    });
  }

  function message(state) {
    Array.prototype.forEach.call(form.querySelectorAll("[data-state]"), function (box) {
      box.hidden = box.getAttribute("data-state") !== state;
    });
  }

  function invalid(on) {
    error.hidden = !on;
    if (on) {
      input.setAttribute("aria-invalid", "true");
      input.setAttribute("aria-describedby", "email-error");
    } else {
      input.removeAttribute("aria-invalid");
      input.removeAttribute("aria-describedby");
    }
  }

  /* Busy is aria-busy and aria-disabled, never disabled, so focus stays. */
  function busy(on) {
    if (on) {
      button.setAttribute("aria-busy", "true");
      button.setAttribute("aria-disabled", "true");
    } else {
      button.removeAttribute("aria-busy");
      button.removeAttribute("aria-disabled");
    }
    spinner.hidden = !on;
    label.textContent = on ? "Sending\u2026" : "Join waitlist";
  }

  form.addEventListener("submit", function (event) {
    event.preventDefault();
    if (button.getAttribute("aria-busy") === "true") return;
    var email = input.value.trim();
    message(null);
    if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email)) {
      invalid(true);
      input.focus();
      return;
    }
    invalid(false);
    busy(true);
    fetch(form.getAttribute("action"), {
      method: "POST",
      body: new URLSearchParams({ email: email, hp_note: form.elements.hp_note.value }),
      credentials: "same-origin"
    }).then(function (response) {
      busy(false);
      if (response.status === 429) return message("limited");
      if (response.status === 400) { invalid(true); return input.focus(); }
      if (!response.ok) return message("failed");
      document.querySelector("[data-view=done] [data-email]").textContent = email.toLowerCase();
      view("done");
      document.getElementById("done-title").focus();
    }).catch(function () {
      busy(false);
      message("failed");
    });
  });

  input.addEventListener("input", function () {
    invalid(false);
    message(null);
  });

  document.getElementById("waitlist-again").addEventListener("click", function (event) {
    event.preventDefault();
    input.value = "";
    view("form");
    input.focus();
  });
})();
