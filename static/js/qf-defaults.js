/* QF declarative defaults — fill fields from the latest related record.
 *
 * view.defaults_from:
 *   patient_field: patient_id
 *   query: onco.patient_last_vitals
 *   map: {height_cm: height_cm, weight_kg: weight_kg}
 */
(function () {
  "use strict";

  var form = document.getElementById("qrokflow-form");
  if (!form) return;
  var cfg = {};
  try { cfg = JSON.parse(form.getAttribute("data-qf-defaults") || "{}"); } catch (e) { return; }
  if (!cfg.query || !cfg.patient_field) return;

  var patient = form.querySelector('[name="' + cfg.patient_field + '"]');
  if (!patient) return;
  var map = cfg.map || {};
  var touched = {};

  function bindInput(input, handler) {
    input.addEventListener("input", handler);
    input.addEventListener("change", handler);
    if (window.jQuery) {
      try { window.jQuery(input).on("change select2:select select2:clear", handler); } catch (e) {}
    }
  }

  Object.keys(map).forEach(function (target) {
    var input = form.querySelector('[name="' + target + '"]');
    if (input) {
      input.addEventListener("input", function () { touched[target] = true; });
    }
  });

  function apply(row, force) {
    if (!row) return;
    Object.keys(map).forEach(function (target) {
      var input = form.querySelector('[name="' + target + '"]');
      if (!input) return;
      if (!force && (touched[target] || input.value)) return;
      var value = row[map[target]];
      if (value === null || value === undefined || value === "") return;
      input.value = value;
      input.dispatchEvent(new Event("input", { bubbles: true }));
      input.dispatchEvent(new Event("change", { bubbles: true }));
    });
  }

  function load(force) {
    var pid = patient.value;
    if (!pid) return;
    fetch("/q/api/query/" + encodeURIComponent(cfg.query) +
          "?patient_id=" + encodeURIComponent(pid),
          { headers: { Accept: "application/json" } })
      .then(function (r) { return r.json(); })
      .then(function (data) {
        var rows = Array.isArray(data) ? data : (data.rows || []);
        apply(rows[0], force);
      })
      .catch(function () {});
  }

  var applied = false;
  document.addEventListener("qf:options-loaded", function (event) {
    if (event.target !== patient || applied) return;
    applied = true;
    if (patient.value) load(false);
  });
  patient.addEventListener("change", function () { applied = true; load(true); });
  if (patient.value) { applied = true; load(false); }
})();
