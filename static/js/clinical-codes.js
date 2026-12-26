/* Clinical code comboboxes.
 *
 * Markup:
 *   <div class="code-combobox">
 *     <input class="form-control code-search" data-code-system="icd10cm"
 *            data-code-target="#primary_diagnosis_code" autocomplete="off">
 *     <input class="form-control code-value" id="primary_diagnosis_code"
 *            data-code-system="icd10cm" data-code-target="#primary_diagnosis">
 *   </div>
 *
 * The search input queries /clinical/api/codes and shows a filtered list.
 * Choosing a result fills both the description and the code. Typing free text
 * is never blocked; typing a known code in the code input back-fills the
 * description.
 */
(function () {
  'use strict';

  var API = '/clinical/api/codes';
  var timers = new WeakMap();
  var activeMenu = null;

  function qs(root, selector) {
    if (!selector) return null;
    if (selector[0] === '#') return document.getElementById(selector.slice(1));
    return root.querySelector(selector);
  }

  function ensureWrapper(input) {
    var wrapper = input.closest('.code-combobox');
    if (!wrapper) {
      wrapper = document.createElement('div');
      wrapper.className = 'code-combobox position-relative';
      input.parentNode.insertBefore(wrapper, input);
      wrapper.appendChild(input);
    }
    return wrapper;
  }

  function ensureMenu(wrapper) {
    var menu = wrapper.querySelector('.code-menu');
    if (!menu) {
      menu = document.createElement('div');
      menu.className = 'code-menu dropdown-menu';
      menu.setAttribute('role', 'listbox');
      wrapper.appendChild(menu);
    }
    return menu;
  }

  function closeMenus(except) {
    document.querySelectorAll('.code-menu.show').forEach(function (menu) {
      if (menu !== except) menu.classList.remove('show');
    });
    activeMenu = except || null;
  }

  function render(menu, results, onPick, query) {
    menu.innerHTML = '';
    if (!results.length) {
      var empty = document.createElement('div');
      empty.className = 'dropdown-item-text text-muted small';
      empty.textContent = query
        ? 'No match. Free text is allowed — keep typing or enter a code.'
        : 'Start typing to search, or enter free text.';
      menu.appendChild(empty);
      menu.classList.add('show');
      return;
    }
    results.forEach(function (item, index) {
      var button = document.createElement('button');
      button.type = 'button';
      button.className = 'dropdown-item code-option';
      button.setAttribute('role', 'option');
      button.dataset.index = String(index);
      button.dataset.code = item.code;
      button.dataset.description = item.description;
      button.innerHTML = '<span class="code-badge">' + escapeHtml(item.code) +
        '</span> <span class="code-description">' + escapeHtml(item.description) +
        '</span>' +
        (item.system_label ? ' <span class="badge bg-secondary code-system">' +
          escapeHtml(item.system_label) + '</span>' : '');
      button.addEventListener('mousedown', function (event) {
        event.preventDefault();
        onPick(item);
      });
      menu.appendChild(button);
    });
    menu.classList.add('show');
  }

  function escapeHtml(value) {
    return String(value == null ? '' : value)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }

  function fill(input, item) {
    var wrapper = input.closest('.code-combobox') || input.parentNode;
    var descriptionInput = input.classList.contains('code-search')
      ? input : qs(wrapper, input.dataset.codeTarget);
    var codeInput = input.classList.contains('code-value')
      ? input : qs(wrapper, input.dataset.codeTarget);
    if (descriptionInput) {
      descriptionInput.value = item.description;
      descriptionInput.dispatchEvent(new Event('change', { bubbles: true }));
    }
    if (codeInput) {
      codeInput.value = item.code;
      codeInput.dataset.lastCode = item.code;
      codeInput.dispatchEvent(new Event('change', { bubbles: true }));
    }
    closeMenus();
  }

  function fetchCodes(system, query, code) {
    var params = new URLSearchParams({ system: system, limit: '20' });
    if (code) params.set('code', code);
    else params.set('q', query);
    return fetch(API + '?' + params.toString(), {
      credentials: 'same-origin',
      headers: { 'Accept': 'application/json' }
    }).then(function (response) {
      if (!response.ok) throw new Error('lookup failed');
      return response.json();
    });
  }

  function handleSearchInput(input) {
    var wrapper = ensureWrapper(input);
    var menu = ensureMenu(wrapper);
    var system = input.dataset.codeSystem || 'icd10cm';
    var query = input.value.trim();
    clearTimeout(timers.get(input));
    closeMenus(menu);
    timers.set(input, setTimeout(function () {
      fetchCodes(system, query, null).then(function (results) {
        render(menu, results, function (item) {
          fill(input, item);
        }, query);
      }).catch(function () {
        render(menu, [], function () {}, query);
      });
    }, 220));
  }

  function handleCodeInput(input) {
    var wrapper = ensureWrapper(input);
    var system = input.dataset.codeSystem || 'icd10cm';
    var code = input.value.trim();
    if (!code) return;
    if (input.dataset.lastCode === code) return;
    fetchCodes(system, '', code).then(function (results) {
      if (results.length) {
        input.dataset.lastCode = code;
        var descriptionInput = qs(wrapper, input.dataset.codeTarget);
        if (descriptionInput && !descriptionInput.value.trim()) {
          descriptionInput.value = results[0].description;
          descriptionInput.dispatchEvent(new Event('change', { bubbles: true }));
        }
      }
    }).catch(function () { /* free text remains valid */ });
  }

  document.addEventListener('input', function (event) {
    var input = event.target;
    if (input.classList.contains('code-search')) {
      handleSearchInput(input);
    }
  });

  document.addEventListener('change', function (event) {
    var input = event.target;
    if (input.classList.contains('code-value')) {
      handleCodeInput(input);
    }
  });

  document.addEventListener('keydown', function (event) {
    var input = event.target;
    if (!input.classList.contains('code-search')) return;
    var wrapper = input.closest('.code-combobox');
    var menu = wrapper && wrapper.querySelector('.code-menu');
    if (!menu || !menu.classList.contains('show')) return;
    var options = Array.prototype.slice.call(menu.querySelectorAll('.code-option'));
    if (!options.length) return;
    var current = options.findIndex(function (option) {
      return option.classList.contains('active');
    });
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault();
      var next = event.key === 'ArrowDown'
        ? Math.min(current + 1, options.length - 1)
        : Math.max(current - 1, 0);
      options.forEach(function (option) { option.classList.remove('active'); });
      options[next].classList.add('active');
      options[next].scrollIntoView({ block: 'nearest' });
    } else if (event.key === 'Enter') {
      if (current >= 0) {
        event.preventDefault();
        options[current].dispatchEvent(new MouseEvent('mousedown', { bubbles: true }));
      }
    } else if (event.key === 'Escape') {
      closeMenus();
    }
  });

  document.addEventListener('focusin', function (event) {
    if (event.target.classList.contains('code-search')) {
      var wrapper = ensureWrapper(event.target);
      ensureMenu(wrapper);
    }
  });

  document.addEventListener('mousedown', function (event) {
    if (!event.target.closest('.code-combobox')) closeMenus();
  });
})();

/* Medication dictionary picker.
 * <input data-drug-search data-drug-dosage-target=".dosage-input">
 */
(function () {
  'use strict';
  var MED_API = '/clinical/api/medications';
  var timers = new WeakMap();

  function escapeHtml(value) {
    return String(value == null ? '' : value)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }

  function wrapperFor(input) {
    var wrapper = input.closest('.drug-combobox');
    if (!wrapper) {
      wrapper = document.createElement('div');
      wrapper.className = 'drug-combobox position-relative';
      input.parentNode.insertBefore(wrapper, input);
      wrapper.appendChild(input);
    }
    return wrapper;
  }

  function menuFor(wrapper) {
    var menu = wrapper.querySelector('.code-menu');
    if (!menu) {
      menu = document.createElement('div');
      menu.className = 'code-menu dropdown-menu';
      wrapper.appendChild(menu);
    }
    return menu;
  }

  function render(menu, items, input) {
    menu.innerHTML = '';
    if (!items.length) {
      menu.innerHTML = '<div class="dropdown-item-text text-muted small">No dictionary match — free text is allowed.</div>';
      menu.classList.add('show');
      return;
    }
    items.forEach(function (item) {
      var button = document.createElement('button');
      button.type = 'button';
      button.className = 'dropdown-item code-option';
      button.innerHTML = '<strong>' + escapeHtml(item.name) + '</strong>' +
        (item.strength ? ' <span class="badge bg-secondary">' + escapeHtml(item.strength) + '</span>' : '') +
        (item.form ? ' <small class="text-muted">' + escapeHtml(item.form) + '</small>' : '') +
        (item.generic_name ? '<br><small class="text-muted">' + escapeHtml(item.generic_name) +
          (item.atc_code ? ' · ATC ' + escapeHtml(item.atc_code) : '') + '</small>' : '');
      button.addEventListener('mousedown', function (event) {
        event.preventDefault();
        input.value = item.name;
        var target = input.dataset.drugDosageTarget;
        if (target) {
          var dosage = input.closest('.medication-row, .med-row, .drug-combobox')
            ? input.closest('.medication-row, .med-row, .drug-combobox').querySelector(target)
            : null;
          if (dosage && !dosage.value.trim() && item.strength) dosage.value = item.strength;
        }
        input.dispatchEvent(new Event('change', { bubbles: true }));
        menu.classList.remove('show');
      });
      menu.appendChild(button);
    });
    menu.classList.add('show');
  }

  document.addEventListener('input', function (event) {
    var input = event.target;
    if (!input.hasAttribute('data-drug-search')) return;
    var wrapper = wrapperFor(input);
    var menu = menuFor(wrapper);
    clearTimeout(timers.get(input));
    timers.set(input, setTimeout(function () {
      var params = new URLSearchParams({ q: input.value.trim(), limit: '20' });
      fetch(MED_API + '?' + params.toString(), { credentials: 'same-origin' })
        .then(function (response) { return response.ok ? response.json() : []; })
        .then(function (items) { render(menu, items, input); })
        .catch(function () { render(menu, [], input); });
    }, 200));
  });

  document.addEventListener('focusin', function (event) {
    if (event.target.hasAttribute('data-drug-search')) {
      var wrapper = wrapperFor(event.target);
      menuFor(wrapper);
    }
  });

  document.addEventListener('mousedown', function (event) {
    if (!event.target.closest('.drug-combobox')) {
      document.querySelectorAll('.drug-combobox .code-menu.show').forEach(function (menu) {
        menu.classList.remove('show');
      });
    }
  });
})();
