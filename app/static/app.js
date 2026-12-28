// Small behaviours kept out of the HTML so the content security policy can forbid inline scripts.
document.addEventListener("DOMContentLoaded", function () {
  // <select data-autosubmit>: submit its form when the choice changes
  document.querySelectorAll("[data-autosubmit]").forEach(function (el) {
    el.addEventListener("change", function () { el.form.submit(); });
  });

  // <button data-confirm="Are you sure?">: ask before submitting
  document.querySelectorAll("[data-confirm]").forEach(function (el) {
    el.addEventListener("click", function (ev) {
      if (!window.confirm(el.dataset.confirm)) ev.preventDefault();
    });
  });

  // Theme toggle: light -> dark -> follow system
  var btn = document.getElementById("theme-toggle");
  if (btn) {
    var root = document.documentElement;
    var label = function () {
      var t = root.dataset.theme;
      btn.textContent = t === "dark" ? "Dark" : t === "light" ? "Light" : "Auto";
      btn.title = "Theme: " + btn.textContent + " (click to change)";
    };
    label();
    btn.addEventListener("click", function () {
      var next = { light: "dark", dark: "", "": "light" }[root.dataset.theme || ""];
      if (next) root.dataset.theme = next; else delete root.dataset.theme;
      try { next ? localStorage.setItem("theme", next) : localStorage.removeItem("theme"); } catch (e) {}
      label();
    });
  }
});

// ---- Valuation form helpers (the shortcuts the old Excel macros had) ----

// A field's current value, whatever control shows it: a yes/no switch (a hidden "no" input plus a checkbox),
// a row of buttons (radios) or an ordinary input, list or text box.
function fieldValue(name) {
  var els = document.querySelectorAll('[name="' + name + '"]');
  var value = "";
  Array.prototype.forEach.call(els, function (el) {
    if (el.type === "radio" || el.type === "checkbox") { if (el.checked) value = el.value; }
    else if (el.type === "hidden" && els.length > 1) { if (!value) value = el.value; }
    else value = el.value;
  });
  return value;
}
function onFieldChange(name, fn) {
  document.querySelectorAll('[name="' + name + '"]').forEach(function (el) { el.addEventListener("change", fn); });
}

document.addEventListener("DOMContentLoaded", function () {
  var form = document.getElementById("property-form");

  // Shown only when other fields have given values: data-show-if="report_format=Form 170;f170_ip=Yes"
  // (every condition must hold; "a|b" allows either value)
  document.querySelectorAll("[data-show-if]").forEach(function (el) {
    var conds = el.dataset.showIf.split(";").map(function (c) {
      var parts = c.split("=");
      return { name: parts[0], wanted: parts.slice(1).join("=").split("|") };
    });
    if (conds.some(function (c) { return !document.querySelector('[name="' + c.name + '"]'); })) return;
    var update = function () {
      el.hidden = !conds.every(function (c) { return c.wanted.indexOf(fieldValue(c.name)) !== -1; });
    };
    conds.forEach(function (c) { onFieldChange(c.name, update); });
    update();
  });

  // "+ Another client": copy the surname of the last client typed
  document.querySelectorAll("[data-copy-client]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      var rows = btn.parentElement.querySelectorAll(".client-row");
      var last = rows[rows.length - 1];
      var clone = last.cloneNode(true);
      var names = Array.prototype.map.call(rows, function (r) { return r.querySelector('[name="client_name"]').value.trim(); })
        .filter(Boolean);
      var surname = names.length ? names[names.length - 1].split(/\s+/).slice(-1)[0] : "";
      clone.querySelector('[name="client_name"]').value = surname ? " " + surname : "";
      clone.querySelector('[name="client_phone"]').value = "";
      last.parentElement.appendChild(clone);
      var input = clone.querySelector('[name="client_name"]');
      input.focus();
      input.setSelectionRange(0, 0);
    });
  });

  if (!form) return;
  var get = function (n) { return form.querySelector('[name="' + n + '"]'); };

  // Floor from the property number: A-404 -> Fourth floor (shown as a placeholder suggestion)
  var unit = get("unit_no"), floor = get("floor");
  var floorFixed = floor && floor.placeholder;
  var WORDS = ["Ground", "First", "Second", "Third", "Fourth", "Fifth", "Sixth", "Seventh", "Eighth", "Ninth", "Tenth",
               "Eleventh", "Twelfth", "Thirteenth", "Fourteenth", "Fifteenth", "Sixteenth", "Seventeenth",
               "Eighteenth", "Nineteenth", "Twentieth"];
  var suggestFloor = function () {
    var m = (unit.value || "").match(/\d+/);
    if (!m) { floor.placeholder = floorFixed || ""; return; }
    var n = parseInt(m[0], 10), level = n >= 100 ? Math.floor(n / 100) : Math.floor(n / 10);
    floor.placeholder = level < WORDS.length ? WORDS[level] + " floor" : "";
  };
  if (unit && floor) { unit.addEventListener("input", suggestFloor); suggestFloor(); }

  // Pick lists: clicking a phrase adds it to the text box, joined the way the report expects
  form.querySelectorAll("[data-pick-for]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      var box = get(btn.dataset.pickFor), text = btn.textContent.trim(), joiner = btn.dataset.joiner || ", ";
      if (!box) return;
      var bullet = joiner.indexOf("\n") === 0, current = box.value.replace(/\s+$/, "");
      if (current.indexOf(text) !== -1) return;   // already there
      if (bullet) box.value = (current ? current + joiner : joiner.replace(/^\n/, "")) + text;
      else box.value = current ? current.replace(/,$/, "") + joiner + text : text;
      box.dispatchEvent(new Event("input", { bubbles: true }));
    });
  });

  // A row of buttons: clicking the chosen one again clears it, like choosing "—" in a list
  form.querySelectorAll(".seg-opt input").forEach(function (radio) {
    var was = false;
    radio.closest("label").addEventListener("pointerdown", function () { was = radio.checked; });
    radio.addEventListener("click", function () {
      if (was) { radio.checked = false; radio.dispatchEvent(new Event("change", { bubbles: true })); }
      was = false;
    });
  });

  // Valuation method follows the property type (flat, shop, office -> Composite) until chosen by hand
  var ptype = get("property_type");
  if (form.querySelector('[name="report_type"]') && ptype) {
    var chosen = !form.dataset.autoMethod;
    onFieldChange("report_type", function (e) { if (e.isTrusted) chosen = true; });
    ptype.addEventListener("change", function () {
      if (chosen || !ptype.value) return;
      var want = ["Flat", "Shop", "Office"].indexOf(ptype.value) !== -1 ? "Composite" : "L&B";
      form.querySelectorAll('[name="report_type"]').forEach(function (r) {
        r.checked = r.value === want;
        if (r.checked) r.dispatchEvent(new Event("change", { bubbles: true }));
      });
    });
  }

  // Dropdowns whose choices depend on another field (type of property -> property)
  form.querySelectorAll("select[data-options-by]").forEach(function (sel) {
    var spec = JSON.parse(sel.dataset.optionsBy), source = get(spec.field);
    if (!source) return;
    var update = function () {
      var allowed = spec.map[source.value];
      Array.prototype.forEach.call(sel.options, function (o) {
        o.hidden = !!(o.value && allowed && allowed.indexOf(o.value) === -1);
      });
      if (sel.selectedOptions[0] && sel.selectedOptions[0].hidden) sel.value = "";
    };
    source.addEventListener("change", update);
    update();
  });

  // Coordinates from a pasted Google Maps link
  var maps = get("maps_url"), lat = get("latitude"), lng = get("longitude");
  if (maps && lat && lng) {
    maps.addEventListener("change", function () {
      var pats = [/@(-?\d+\.\d+),(-?\d+\.\d+)/, /!3d(-?\d+\.\d+)!4d(-?\d+\.\d+)/,
                  /[?&](?:q|query|ll|destination)=(-?\d+\.\d+),\s*(-?\d+\.\d+)/, /^\s*(-?\d{1,2}\.\d+),\s*(-?\d{1,3}\.\d+)\s*$/];
      for (var i = 0; i < pats.length; i++) {
        var m = maps.value.match(pats[i]);
        if (m) { lat.value = m[1]; lng.value = m[2]; return; }
      }
      if (/goo\.gl|maps\.app/.test(maps.value)) {
        lat.placeholder = "Short link: open it, then copy the full link";
      }
    });
  }

  // Industrial buildings table: add rows, and keep the row costs and totals up to date while typing
  var num = function (el) { var v = parseFloat((el && el.value || "").replace(/[,\s₹]/g, "")); return isFinite(v) ? v : 0; };
  var fmt = function (n) { return n ? Math.round(n).toLocaleString("en-IN") : ""; };
  var shedTable = document.getElementById("shed-table");
  var shedTotals = function () {
    if (!shedTable) return;
    var area = 0, cost = 0;
    shedTable.querySelectorAll(".shed-row").forEach(function (row, i) {
      if (!row.querySelector(".amount")) return;
      var a = num(row.querySelector('[name="shed_area"]')), r = num(row.querySelector('[name="shed_rate"]'));
      var l = num(row.querySelector('[name="shed_lump"]')), amount = a && r ? a * r : l;
      row.querySelector(".sr").textContent = i + 1;
      row.querySelector(".amount").textContent = fmt(amount);
      area += a; cost += amount;
    });
    var shedx = document.getElementById("shedx-table");
    if (shedx) shedx.querySelectorAll(".shed-row").forEach(function (row, i) { row.querySelector(".sr").textContent = i + 1; });
    document.getElementById("shed-area-total").textContent = area ? +area.toFixed(2) : "";
    document.getElementById("shed-cost-total").textContent = fmt(cost);
  };
  if (shedTable) shedTable.addEventListener("input", shedTotals);
  // "+ Add row" under any table: copy the last row, emptied, and renumber
  document.querySelectorAll("[data-add-row]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      var body = document.getElementById(btn.dataset.addRow).tBodies[0], rows = body.rows;
      if (rows.length >= 40) return;
      var clone = rows[rows.length - 1].cloneNode(true);
      clone.querySelectorAll("input, textarea, select").forEach(function (el) { el.value = ""; });
      body.appendChild(clone);
      Array.prototype.forEach.call(body.rows, function (row, i) {
        var sr = row.querySelector(".sr"); if (sr) sr.textContent = i + 1;
      });
      shedTotals();
      var first = clone.querySelector("input, textarea, select");
      if (first) first.focus();
    });
  });

  // Section list: mark the section being worked on
  var navLinks = document.querySelectorAll(".section-nav a");
  if ("IntersectionObserver" in window && navLinks.length) {
    var seen = new IntersectionObserver(function (entries) {
      entries.forEach(function (e) {
        if (!e.isIntersecting) return;
        navLinks.forEach(function (a) { a.classList.toggle("current", a.getAttribute("href") === "#" + e.target.id); });
      });
    }, { rootMargin: "-15% 0px -75% 0px" });
    form.querySelectorAll(".form-section").forEach(function (sec) { seen.observe(sec); });
  }

  // Warn before leaving with unsaved changes, and say so beside the save button
  var dirty = false, unsaved = form.querySelector(".unsaved");
  var markDirty = function () { dirty = true; if (unsaved) unsaved.hidden = false; };
  form.addEventListener("input", markDirty);
  form.addEventListener("change", function (e) { if (e.isTrusted) markDirty(); });
  form.addEventListener("submit", function () { dirty = false; });
  window.addEventListener("beforeunload", function (e) { if (dirty) { e.preventDefault(); e.returnValue = ""; } });
});
