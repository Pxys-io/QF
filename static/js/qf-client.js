/* QF declarative client runtime — foundation slice.
 *
 * - reads the server JSON payload embedded by the shell
 * - mirrors the server predicate grammar (visible_when / required_when)
 * - exposes optional SortableJS binding for declarative reordering
 *
 * No SPA, no build step. Alpine (CSP build) is loaded for future view types;
 * this file stays framework-agnostic on purpose.
 */
(function () {
  "use strict";

  var QF = window.QF = window.QF || {};

  QF.payload = function () {
    var node = document.querySelector('script[data-qf-payload]');
    if (!node) return {};
    try { return JSON.parse(node.textContent || '{}'); } catch (e) { return {}; }
  };

  function lookup(values, path) {
    var current = values;
    String(path).split('.').forEach(function (part) {
      if (current === null || current === undefined) return;
      current = (typeof current === 'object') ? current[part] : undefined;
    });
    return current;
  }

  QF.lookup = lookup;

  // Mirrors hms/services/qf_predicates.py
  QF.evaluate = function (predicate, values) {
    if (predicate === null || predicate === undefined) return true;
    if (typeof predicate === 'boolean') return predicate;
    if (Array.isArray(predicate)) {
      return predicate.every(function (item) { return QF.evaluate(item, values); });
    }
    if (typeof predicate !== 'object') return Boolean(predicate);
    if ('all' in predicate) {
      return (predicate.all || []).every(function (item) { return QF.evaluate(item, values); });
    }
    if ('any' in predicate) {
      return (predicate.any || []).some(function (item) { return QF.evaluate(item, values); });
    }
    if ('not' in predicate) return !QF.evaluate(predicate.not, values);
    return leaf(predicate, values);
  };

  function leaf(pred, values) {
    var actual = lookup(values, pred.field);
    var expected = pred.value;
    if (expected && typeof expected === 'object' && 'field' in expected) {
      expected = lookup(values, expected.field);
    }
    var op = String(pred.op || 'eq').toLowerCase();
    switch (op) {
      case 'eq': case '=': return String(actual) === String(expected);
      case 'ne': case '!=': return String(actual) !== String(expected);
      case 'in': return (expected || []).map(String).indexOf(String(actual)) !== -1;
      case 'not_in': return (expected || []).map(String).indexOf(String(actual)) === -1;
      case 'contains': return String(actual || '').indexOf(String(expected)) !== -1;
      case 'truthy': return Boolean(actual);
      case 'falsy': return !actual;
      case 'empty': return actual === null || actual === '' || actual === undefined;
      case 'not_empty': return !(actual === null || actual === '' || actual === undefined);
      case 'gt': return Number(actual) > Number(expected);
      case 'gte': return Number(actual) >= Number(expected);
      case 'lt': return Number(actual) < Number(expected);
      case 'lte': return Number(actual) <= Number(expected);
      default: return false;
    }
  }

  // Declarative reordering: <div data-qf-sortable data-qf-sortable-url="...">
  QF.bindSortables = function (root) {
    if (!window.Sortable) return;
    (root || document).querySelectorAll('[data-qf-sortable]').forEach(function (el) {
      if (el.__qfSortable) return;
      el.__qfSortable = window.Sortable.create(el, {
        handle: '[data-qf-drag]',
        animation: 150,
        onEnd: function () {
          var order = Array.prototype.map.call(
            el.querySelectorAll('[data-qf-id]'),
            function (item) { return item.getAttribute('data-qf-id'); });
          el.dispatchEvent(new CustomEvent('qf:reorder', {bubbles: true, detail: {order: order}}));
        }
      });
    });
  };

  document.addEventListener('DOMContentLoaded', function () {
    QF.bindSortables(document);
    document.dispatchEvent(new CustomEvent('qf:ready', {detail: QF.payload()}));
  });
})();
