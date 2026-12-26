/* QF live form preview — declarative view.preview.
 *
 * Reads a preview config from [data-qf-preview], watches the referenced
 * fields, fetches the configured query and renders a calculated table.
 * Server remains authoritative; this is a preview only.
 */
(function () {
  "use strict";

  var form = document.getElementById("qrokflow-form");
  var card = document.querySelector("[data-qf-preview]");
  if (!form || !card) return;

  var cfg = {};
  try { cfg = JSON.parse(card.getAttribute("data-qf-preview") || "{}"); } catch (e) { return; }
  var body = card.querySelector("[data-qf-preview-body]");
  if (!body || !cfg.query) return;

  function field(name) { return name ? form.querySelector('[name="' + name + '"]') : null; }
  function num(name) {
    var input = field(name);
    var value = input ? parseFloat(input.value) : NaN;
    return isFinite(value) ? value : 0;
  }

  var cache = {};

  function fetchRegimen(protocolId) {
    if (cache[protocolId]) return Promise.resolve(cache[protocolId]);
    var url = "/q/api/query/" + encodeURIComponent(cfg.query) +
      "?protocol_id=" + encodeURIComponent(protocolId);
    return fetch(url, { headers: { Accept: "application/json" } })
      .then(function (r) { return r.json(); })
      .then(function (data) {
        var rows = Array.isArray(data) ? data : (data.rows || []);
        cache[protocolId] = rows;
        return rows;
      })
      .catch(function () { return []; });
  }

  function calc(row, bsa, weight, crcl, aucTarget) {
    var type = String(row.dose_type || "BSA").toUpperCase();
    var base = 0;
    if (type === "BSA") {
      base = Number(row.dose_mg_m2 || 0) * Math.min(bsa, 2.0);
    } else if (type === "WEIGHT") {
      base = Number(row.dose_mg_kg || 0) * weight;
    } else if (type === "AUC") {
      var target = Number(row.fixed_dose || 0) || aucTarget;
      base = target * (crcl + 25);
    } else {
      base = Number(row.fixed_dose || 0);
    }
    var max = Number(row.max_dose || 0);
    var capped = max > 0 ? Math.min(base, max) : base;
    return { base: base, capped: capped, cappedByMax: max > 0 && base > max };
  }

  function render(rows) {
    if (!rows.length) {
      body.innerHTML = '<div class="p-3 text-muted small">No regimen drugs for this protocol.</div>';
      return;
    }
    var bsa = 0;
    var height = num(cfg.height_field);
    var weight = num(cfg.weight_field);
    if (height > 0 && weight > 0) bsa = Math.round(Math.sqrt((height * weight) / 3600) * 100) / 100;
    var bsaCapped = Math.min(bsa, 2.0);
    var crcl = num(cfg.crcl_field);
    var aucTarget = num(cfg.auc_field);

    var html = '<div class="table-responsive"><table class="table table-sm align-middle mb-0">' +
      '<thead><tr><th>Drug</th><th>Basis</th><th>Calculated</th><th>Dose (editable)</th><th>Days</th><th>Route</th></tr></thead><tbody>';
    var anyAuc = false;
    rows.forEach(function (row) {
      var type = String(row.dose_type || "BSA").toUpperCase();
      if (type === "AUC") anyAuc = true;
      var result = calc(row, bsaCapped, weight, crcl, aucTarget);
      var dose = result.capped;
      var label = dose.toFixed(2) + ' ' + (row.dose_unit || 'mg');
      var inputId = 'md_' + row.id;
      var previous = body.querySelector('[name="' + inputId + '"]');
      var edited = previous && previous.dataset.edited === '1';
      var value = edited ? previous.value : dose.toFixed(2);
      html += '<tr data-qf-row="' + row.id + '">' +
        '<td>' + escapeHtml(row.drug_name || '') + '</td>' +
        '<td><span class="badge text-bg-secondary">' + escapeHtml(type) + '</span></td>' +
        '<td class="text-muted">' + label +
          (result.cappedByMax ? ' <span class="badge text-bg-warning">max</span>' : '') + '</td>' +
        '<td><input class="form-control form-control-sm" style="max-width:110px" type="number" step="0.01" ' +
          'form="qrokflow-form" name="' + inputId + '" value="' + value + '" ' +
          'data-calculated="' + dose.toFixed(2) + '" data-edited="' + (edited ? '1' : '0') + '"> ' +
          '<span class="badge text-bg-primary" data-qf-md="' + row.id + '" style="' + (edited ? '' : 'display:none') + '">MD</span></td>' +
        '<td>' + escapeHtml(row.day_schedule || '—') + '</td>' +
        '<td>' + escapeHtml(row.route || '') + '</td>' +
        '</tr>';
    });
    html += '</tbody></table></div>';
    html += '<div class="px-3 py-2 small text-muted">BSA ' + (bsa || '—') +
      (bsa > 2 ? ' (capped at 2.0 for dosing)' : '') +
      (anyAuc ? ' · AUC uses the regimen target or the AUC field + CrCl' : '') +
      ' · Edit any dose to override; it will be marked MD.</div>';
    body.innerHTML = html;
    body.querySelectorAll('input[name^="md_"]').forEach(function (input) {
      input.addEventListener('input', function () {
        var id = input.name.slice(3);
        var badge = body.querySelector('[data-qf-md="' + id + '"]');
        var changed = input.value !== input.dataset.calculated;
        input.dataset.edited = changed ? '1' : '0';
        if (badge) badge.style.display = changed ? '' : 'none';
      });
    });
  }

  function escapeHtml(value) {
    return String(value).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }

  function update() {
    var protocol = field(cfg.protocol_field);
    if (!protocol || !protocol.value) {
      body.innerHTML = '<div class="p-3 text-muted small">Select a regimen to preview calculated doses.</div>';
      return;
    }
    fetchRegimen(protocol.value).then(render);
  }

  function bindInput(input, handler) {
    if (!input) return;
    input.addEventListener("input", handler);
    input.addEventListener("change", handler);
    // Select2/jQuery does not always reach native listeners.
    if (window.jQuery) {
      try { window.jQuery(input).on("change select2:select select2:clear", handler); } catch (e) {}
    }
  }

  [cfg.protocol_field, cfg.height_field, cfg.weight_field, cfg.crcl_field, cfg.auc_field]
    .forEach(function (name) { bindInput(field(name), update); });

  var protocolInput = field(cfg.protocol_field);
  document.addEventListener("qf:options-loaded", function (event) {
    if (!protocolInput || event.target === protocolInput) update();
  });

  update();
})();
