/* QF metadata-driven search autocomplete.
 *
 * Progressive enhancement for [data-qf-search-input]: queries the generic QF
 * query API (`qf.search.suggest`) and renders clickable suggestions that deep
 * link to the record page. Forms still submit normally without JavaScript.
 */
(function () {
  "use strict";

  function hide(container) {
    if (!container) return;
    container.classList.add("d-none");
    container.textContent = "";
  }

  function render(container, suggestions) {
    if (!container) return;
    container.textContent = "";
    if (!suggestions || !suggestions.length) {
      hide(container);
      return;
    }
    suggestions.forEach(function (item) {
      var link = document.createElement("a");
      link.className = "list-group-item list-group-item-action";
      link.href = item.url || "#";
      var title = document.createElement("div");
      title.className = "fw-semibold";
      title.textContent = item.title || "";
      link.appendChild(title);
      if (item.subtitle) {
        var subtitle = document.createElement("div");
        subtitle.className = "small text-muted";
        subtitle.textContent = item.subtitle;
        link.appendChild(subtitle);
      }
      if (item.entity_label) {
        var badge = document.createElement("span");
        badge.className = "badge text-bg-secondary mt-1";
        badge.textContent = item.entity_label;
        link.appendChild(badge);
      }
      container.appendChild(link);
    });
    container.classList.remove("d-none");
  }

  function init(input) {
    if (input.__qfSearchBound) return;
    input.__qfSearchBound = true;
    var url = input.getAttribute("data-qf-suggest-url");
    if (!url) return;
    var form = input.closest("form");
    var container = form ? form.querySelector("[data-qf-suggestions]") : null;
    var timer = null;
    var sequence = 0;

    input.addEventListener("input", function () {
      clearTimeout(timer);
      var value = input.value.trim();
      var current = ++sequence;
      if (!value) {
        hide(container);
        return;
      }
      timer = setTimeout(function () {
        var separator = url.indexOf("?") >= 0 ? "&" : "?";
        fetch(url + separator + "q=" + encodeURIComponent(value), {
          headers: { Accept: "application/json" },
          credentials: "same-origin"
        }).then(function (response) {
          return response.ok ? response.json() : { suggestions: [] };
        }).then(function (data) {
          if (current !== sequence) return;
          render(container, (data && data.suggestions) || []);
        }).catch(function () { hide(container); });
      }, 180);
    });

    input.addEventListener("keydown", function (event) {
      if (event.key === "Escape") hide(container);
    });
    document.addEventListener("click", function (event) {
      if (form && !form.contains(event.target)) hide(container);
    });
  }

  document.addEventListener("DOMContentLoaded", function () {
    document.querySelectorAll("[data-qf-search-input]").forEach(init);
  });
})();
