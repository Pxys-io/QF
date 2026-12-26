// Main JavaScript for HealthOS

// Get CSRF token from meta tag
function getCSRFToken() {
    const token = document.querySelector('meta[name=csrf-token]');
    return token ? token.getAttribute('content') : '';
}

// Theme management
function setTheme(theme) {
    // Remove existing theme classes
    document.documentElement.removeAttribute('data-bs-theme');

    // Apply new theme
    if (theme === 'dark') {
        document.documentElement.setAttribute('data-bs-theme', 'dark');
    } else if (theme === 'light') {
        document.documentElement.setAttribute('data-bs-theme', 'light');
    } else if (theme === 'auto') {
        // Auto theme based on system preference
        const systemPrefersDark = window.matchMedia('(prefers-color-scheme: dark)').matches;
        document.documentElement.setAttribute('data-bs-theme', systemPrefersDark ? 'dark' : 'light');
    }

    // Save theme preference to localStorage
    localStorage.setItem('theme', theme);

    // Update active state in theme selector
    document.querySelectorAll('.theme-option').forEach(option => {
        option.classList.remove('active');
        if (option.dataset.theme === theme) {
            option.classList.add('active');
        }
    });

    // Save theme preference to server
    saveThemePreference(theme);
}

// Save theme preference to server
function saveThemePreference(theme) {
    fetch('/q/api/theme', {
        method: 'POST',
        headers: {
            'Content-Type': 'application/json',
            'X-CSRFToken': getCSRFToken()
        },
        body: JSON.stringify({ theme: theme })
    })
    .then(response => response.json())
    .then(data => {
        if (!data.success) {
            console.error('Failed to save theme preference:', data.error);
        }
    })
    .catch(error => {
        console.error('Error saving theme preference:', error);
    });
}

// Load theme preference from server
function loadThemePreference() {
    fetch('/q/api/theme', {
        method: 'GET',
        headers: {
            'X-CSRFToken': getCSRFToken()
        }
    })
    .then(response => response.json())
    .then(data => {
        // Use server preference if available, otherwise use local storage
        const theme = data.theme || localStorage.getItem('theme') || 'auto';
        setTheme(theme);
    })
    .catch(error => {
        console.error('Error loading theme preference:', error);
        // Fallback to local storage if server request fails
        const savedTheme = localStorage.getItem('theme') || 'auto';
        setTheme(savedTheme);
    });
}

// Initialize theme on page load
document.addEventListener('DOMContentLoaded', function() {
    // Load theme preference from server
    loadThemePreference();

    initConnectivityBanner();
    formatRelativeTimestamps();
    initSearchableSelects(document);
    observeSearchableSelects();

    // Add event listeners to theme options
    document.querySelectorAll('.theme-option').forEach(option => {
        option.addEventListener('click', function(e) {
            e.preventDefault();
            const theme = this.dataset.theme;
            setTheme(theme);
        });
    });

    // Update theme when system preference changes
    window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', function(e) {
        const currentTheme = localStorage.getItem('theme');
        if (currentTheme === 'auto') {
            setTheme('auto');
        }
    });
});

// Initialize DataTables
$(document).ready(function() {
    $('.datatable').DataTable({
        responsive: true,
        pageLength: 25,
        language: {
            search: "Search:",
            searchPlaceholder: "Search records..."
        }
    });

    // Load dynamic navigation
    loadDynamicNavigation();
});

// Auto-hide alerts after 5 seconds
setTimeout(function() {
    $('.alert').fadeOut('slow');
}, 5000);

// Load dynamic navigation menu
function loadDynamicNavigation() {
    fetch('/q/api/query/system.menu_items', {
        credentials: 'same-origin',
        headers: {
            'X-CSRFToken': getCSRFToken()
        }
    })
        .then(response => {
            if (!response.ok) {
                throw new Error('Network response was not ok');
            }
            return response.json();
        })
        .then(data => {
            const navContainer = document.getElementById('dynamic-nav');
            if (navContainer && data.menu_items) {
                navContainer.innerHTML = buildNavigationHTML(data.menu_items);
            }
        })
        .catch(error => {
            console.error('Error loading navigation:', error);
            // Fall back to default navigation if API fails
            loadFallbackNavigation();
        });
}

// Build navigation HTML from menu data
function buildNavigationHTML(menuItems) {
    let html = '';

    menuItems.forEach(item => {
        if (item.menu_type === 'link') {
            html += buildNavLink(item);
        } else if (item.menu_type === 'dropdown') {
            html += buildNavDropdown(item);
        }
    });

    return html;
}

// Build a navigation link
function buildNavLink(item) {
    let url = item.url || '#';
    
    if (!item.url && item.action_type === 'route') {
        // For Flask routes, we need to build the URL properly
        url = buildRouteUrl(item.action_target);
    } else if (item.action_type === 'relative') {
        url = item.action_target;
    } else if (item.action_type === 'full') {
        url = item.action_target;
    }

    return `
        <li class="nav-item">
            <a class="nav-link" href="${url}">
                <i class="${item.icon || 'fas fa-circle'} me-1"></i>
                ${item.display_name}
            </a>
        </li>
    `;
}

// Build a navigation dropdown
function buildNavDropdown(item) {
    let html = `
        <li class="nav-item dropdown">
            <a class="nav-link dropdown-toggle" href="#" data-bs-toggle="dropdown">
                <i class="${item.icon || 'fas fa-folder'} me-1"></i>
                ${item.display_name}
            </a>
            <ul class="dropdown-menu">
    `;

    if (item.children && item.children.length > 0) {
        item.children.forEach(child => {
            if (child.menu_type === 'separator') {
                html += '<li><hr class="dropdown-divider"></li>';
            } else {
                let childUrl = child.url || '#';
                
                if (!child.url && child.action_type === 'route') {
                    childUrl = buildRouteUrl(child.action_target);
                } else if (child.action_type === 'relative') {
                    childUrl = child.action_target;
                } else if (child.action_type === 'full') {
                    childUrl = child.action_target;
                }

                html += `
                    <li>
                        <a class="dropdown-item" href="${childUrl}">
                            <i class="${child.icon || 'fas fa-circle'} me-1"></i>
                            ${child.display_name}
                        </a>
                    </li>
                `;
            }
        });
    }

    html += '</ul></li>';
    return html;
}

// Build route URL from route name
function buildRouteUrl(routeName) {
    // Map common route names to their actual paths based on blueprint registrations
    const routeMap = {
        'dashboard': '/',
        
        // Patient Management routes
        'patients.list_patients': '/patients',
        'patients.create_patient': '/patients/create',
        'patients.view_patient': '/patients',
        'patients.edit_patient': '/patients/edit',
        
        // Clinical Operations routes  
        'clinical.appointments': '/clinical/appointments',
        'clinical.medical_records': '/clinical/medical_records',
        'clinical.lab_tests': '/clinical/lab_tests',
        'clinical.create_appointment': '/clinical/appointments/create',
        'clinical.create_medical_record': '/clinical/medical_records/create',
        'clinical.create_lab_test': '/clinical/lab_tests/create',
        
        // Staff Management routes
        'staff.list_users': '/staff',
        'staff.create_user': '/staff/create',
        'staff.list_roles': '/staff/roles',
        'staff.create_role': '/staff/roles/create',
        
        // Financial Management routes
        'financial.billing': '/financial/billing',
        'financial.create_bill': '/financial/billing/create',
        'financial.payments': '/financial/payments',
        
        // Reporting routes
        'reporting.reports': '/reports',
        'reporting.financial_report': '/reports/financial',
        'reporting.patient_activity': '/reports/patient_activity',
        'reporting.appointment_report': '/reports/appointments',
        
        // Forms routes
        'forms.forms_list': '/forms',
        'forms.create_form': '/forms/create',
        'forms.list': '/forms',
        'forms.create': '/forms/create',
        
        // Core routes
        'core.table_builder': '/core/table_builder',
        'core.meta_tables': '/core/meta_tables',
        'core.list_tables': '/core/tables',
        
        // System Management routes
        'system.list_modules': '/system/modules',
        'system.manage_quick_actions': '/system/quick-actions',
        'system.manage_menu_items': '/system/menu-items',
        'system.role_permissions': '/system/role-permissions',
        
        // Auth routes
        'auth.login': '/auth/login',
        'auth.register': '/auth/register',
        'auth.profile': '/auth/profile',
        'auth.logout': '/auth/logout'
    };

    // If exact match found, return it
    if (routeMap[routeName]) {
        return routeMap[routeName];
    }
    
    // Try to build URL from blueprint pattern
    if (routeName.includes('.')) {
        const parts = routeName.split('.');
        const blueprint = parts[0];
        const endpoint = parts[1];
        
        // Common endpoint mappings
        const endpointMap = {
            'list': '',
            'create': '/create',
            'edit': '/edit',
            'view': '/view',
            'delete': '/delete'
        };
        
        const path = endpointMap[endpoint] || `/${endpoint}`;
        return `/${blueprint}${path}`;
    }
    
    // Fallback: convert dots to slashes
    return `/${routeName.replace(/\./g, '/')}`;
}

// Load fallback navigation when API fails
function loadFallbackNavigation() {
    const navContainer = document.getElementById('dynamic-nav');
    if (navContainer) {
        navContainer.innerHTML = `
            <li class="nav-item">
                <a class="nav-link" href="/">
                    <i class="fas fa-tachometer-alt me-1"></i>
                    Dashboard
                </a>
            </li>
            <li class="nav-item dropdown">
                <a class="nav-link dropdown-toggle" href="#" data-bs-toggle="dropdown">
                    <i class="fas fa-users me-1"></i>
                    Patients
                </a>
                <ul class="dropdown-menu">
                    <li><a class="dropdown-item" href="/patients"><i class="fas fa-list me-1"></i>Patient List</a></li>
                    <li><a class="dropdown-item" href="/patients/create"><i class="fas fa-plus me-1"></i>New Patient</a></li>
                </ul>
            </li>
            <li class="nav-item dropdown">
                <a class="nav-link dropdown-toggle" href="#" data-bs-toggle="dropdown">
                    <i class="fas fa-stethoscope me-1"></i>
                    Clinical
                </a>
                <ul class="dropdown-menu">
                    <li><a class="dropdown-item" href="/clinical/appointments"><i class="fas fa-calendar-alt me-1"></i>Appointments</a></li>
                    <li><a class="dropdown-item" href="/clinical/medical_records"><i class="fas fa-file-medical me-1"></i>Medical Records</a></li>
                    <li><a class="dropdown-item" href="/clinical/lab_tests"><i class="fas fa-vial me-1"></i>Lab Tests</a></li>
                </ul>
            </li>
            <li class="nav-item dropdown">
                <a class="nav-link dropdown-toggle" href="#" data-bs-toggle="dropdown">
                    <i class="fas fa-user-md me-1"></i>
                    Staff
                </a>
                <ul class="dropdown-menu">
                    <li><a class="dropdown-item" href="/staff/users"><i class="fas fa-users me-1"></i>Staff List</a></li>
                    <li><a class="dropdown-item" href="/staff/roles"><i class="fas fa-user-tag me-1"></i>Roles & Permissions</a></li>
                </ul>
            </li>
            <li class="nav-item dropdown">
                <a class="nav-link dropdown-toggle" href="#" data-bs-toggle="dropdown">
                    <i class="fas fa-dollar-sign me-1"></i>
                    Financial
                </a>
                <ul class="dropdown-menu">
                    <li><a class="dropdown-item" href="/financial/billing"><i class="fas fa-file-invoice-dollar me-1"></i>Billing</a></li>
                </ul>
            </li>
            <li class="nav-item dropdown">
                <a class="nav-link dropdown-toggle" href="#" data-bs-toggle="dropdown">
                    <i class="fas fa-chart-bar me-1"></i>
                    Reports
                </a>
                <ul class="dropdown-menu">
                    <li><a class="dropdown-item" href="/reports"><i class="fas fa-chart-bar me-1"></i>All Reports</a></li>
                    <li><a class="dropdown-item" href="/reports/financial"><i class="fas fa-chart-line me-1"></i>Financial Report</a></li>
                    <li><a class="dropdown-item" href="/reports/patient_activity"><i class="fas fa-users me-1"></i>Patient Reports</a></li>
                </ul>
            </li>
            <li class="nav-item dropdown">
                <a class="nav-link dropdown-toggle" href="#" data-bs-toggle="dropdown">
                    <i class="fas fa-file-alt me-1"></i>
                    Forms
                </a>
                <ul class="dropdown-menu">
                    <li><a class="dropdown-item" href="/forms"><i class="fas fa-list me-1"></i>All Forms</a></li>
                    <li><a class="dropdown-item" href="/forms/create"><i class="fas fa-plus me-1"></i>Create Form</a></li>
                </ul>
            </li>
            <li class="nav-item dropdown">
                <a class="nav-link dropdown-toggle" href="#" data-bs-toggle="dropdown">
                    <i class="fas fa-cog me-1"></i>
                    Administration
                </a>
                <ul class="dropdown-menu">
                    <li><a class="dropdown-item" href="/core/table_builder"><i class="fas fa-magic me-1"></i>Table Builder</a></li>
                    <li><a class="dropdown-item" href="/core/meta_tables"><i class="fas fa-table me-1"></i>Dynamic Tables</a></li>
                    <li><a class="dropdown-item" href="/staff/roles"><i class="fas fa-user-shield me-1"></i>User Roles</a></li>
                    <li><a class="dropdown-item" href="/system/modules"><i class="fas fa-cubes me-1"></i>Module Management</a></li>
                    <li><a class="dropdown-item" href="/system/quick-actions"><i class="fas fa-bolt me-1"></i>Quick Actions</a></li>
                    <li><a class="dropdown-item" href="/system/menu-items"><i class="fas fa-bars me-1"></i>Menu Management</a></li>
                </ul>
            </li>
        `;
    }
}
function buildNavLink(item) {
    const url = getItemUrl(item);
    return `
        <li class="nav-item">
            <a class="nav-link" href="${url}">
                <i class="${item.icon} me-1"></i>${item.display_name}
            </a>
        </li>
    `;
}

// Build a navigation dropdown
function buildNavDropdown(item) {
    let html = `
        <li class="nav-item dropdown">
            <a class="nav-link dropdown-toggle" href="#" data-bs-toggle="dropdown">
                <i class="${item.icon} me-1"></i>${item.display_name}
            </a>
            <ul class="dropdown-menu">
    `;

    if (item.children) {
        item.children.forEach(child => {
            if (child.menu_type === 'separator') {
                html += '<li><hr class="dropdown-divider"></li>';
            } else {
                const url = getItemUrl(child);
                html += `
                    <li><a class="dropdown-item" href="${url}">
                        <i class="${child.icon} me-1"></i>${child.display_name}
                    </a></li>
                `;
            }
        });
    }

    html += '</ul></li>';
    return html;
}

// Get URL for menu item based on action type
function getItemUrl(item) {
    if (item.url) return item.url;
    if (!item.action_target) return '#';

    switch (item.action_type) {
        case 'route':
            // Use the buildRouteUrl function for proper route mapping
            return buildRouteUrl(item.action_target);
        case 'relative':
            return item.action_target;
        case 'full':
            return item.action_target;
        default:
            return '#';
    }
}

// Fallback navigation if API fails
function loadFallbackNavigation() {
    const navContainer = document.getElementById('dynamic-nav');
    navContainer.innerHTML = `
        <li class="nav-item">
            <a class="nav-link" href="/">
                <i class="fas fa-tachometer-alt me-1"></i>Dashboard
            </a>
        </li>
        <li class="nav-item dropdown">
            <a class="nav-link dropdown-toggle" href="#" data-bs-toggle="dropdown">
                <i class="fas fa-users me-1"></i>Patients
            </a>
            <ul class="dropdown-menu">
                <li><a class="dropdown-item" href="/patients"><i class="fas fa-list me-1"></i>Patient List</a></li>
                <li><a class="dropdown-item" href="/patients/create"><i class="fas fa-plus me-1"></i>New Patient</a></li>
            </ul>
        </li>
        <li class="nav-item dropdown">
            <a class="nav-link dropdown-toggle" href="#" data-bs-toggle="dropdown">
                <i class="fas fa-cog me-1"></i>Administration
            </a>
            <ul class="dropdown-menu">
                <li><a class="dropdown-item" href="/system/menu-items"><i class="fas fa-bars me-1"></i>Menu Management</a></li>
            </ul>
        </li>
    `;
}

// Form validation helpers
function validateForm(formId) {
    const form = document.getElementById(formId);
    if (!form.checkValidity()) {
        event.preventDefault();
        event.stopPropagation();
    }
    form.classList.add('was-validated');
}

// Confirmation dialogs
function confirmDelete(message = 'Are you sure you want to delete this item?') {
    return confirm(message);
}

// Auto-format phone numbers
function formatPhone(input) {
    let value = input.value.replace(/\D/g, '');
    if (value.length >= 6) {
        value = value.slice(0, 3) + '-' + value.slice(3, 6) + '-' + value.slice(6, 10);
    } else if (value.length >= 3) {
        value = value.slice(0, 3) + '-' + value.slice(3);
    }
    input.value = value;
}

function loadTableTree() {
    fetch('/core/api/table_tree', {
        credentials: 'same-origin',
        headers: {
            'X-CSRFToken': getCSRFToken()
        }
    })
        .then(response => {
            if (!response.ok) {
                throw new Error('Network response was not ok');
            }
            return response.json();
        })
        .then(data => {
            const treeContainer = document.getElementById('table-tree');
            if (!treeContainer) return;

            // Convert grouped modules to flat tables array
            const tables = [];
            Object.keys(data).forEach(module => {
                if (Array.isArray(data[module])) {
                    data[module].forEach(table => {
                        table.module_name = module;
                        tables.push(table);
                    });
                }
            });

            if (tables.length > 0) {
                treeContainer.innerHTML = buildTableTree(tables);
            } else {
                treeContainer.innerHTML = '<div class="text-muted small">No tables found</div>';
            }
        })
        .catch(error => {
            console.error('Error loading table tree:', error);
            const treeContainer = document.getElementById('table-tree');
            if (treeContainer) {
                treeContainer.innerHTML = '<div class="text-danger small">Error loading tables</div>';
            }
        });
}
// Offline banner: clinical work must never look saved when it is not.
function initConnectivityBanner() {
    if (document.getElementById('connectivity-banner')) { return; }
    var banner = document.createElement('div');
    banner.id = 'connectivity-banner';
    banner.className = 'alert alert-warning alert-dismissible d-none mb-0 rounded-0 border-0 text-center';
    banner.setAttribute('role', 'status');
    banner.innerHTML = '<i class="fas fa-wifi me-2"></i>' +
        'No internet connection. Changes are not being saved. ' +
        '<button type="button" class="btn btn-sm btn-outline-dark ms-2">Retry</button>';
    document.body.insertBefore(banner, document.body.firstChild);
    banner.querySelector('button').addEventListener('click', function () {
        window.location.reload();
    });
    function update() {
        banner.classList.toggle('d-none', navigator.onLine !== false);
    }
    window.addEventListener('online', update);
    window.addEventListener('offline', update);
    update();
}

// Render ISO timestamps in the clinician's local format.
function formatRelativeTimestamps() {
    document.querySelectorAll('.js-short-datetime').forEach(function (node) {
        var text = (node.textContent || '').trim();
        if (!text) { return; }
        var parsed = new Date(text);
        if (!isNaN(parsed.getTime())) {
            node.textContent = parsed.toLocaleString(undefined, {
                year: 'numeric', month: 'short', day: '2-digit',
                hour: '2-digit', minute: '2-digit'
            });
        }
    });
}

// Every dropdown is searchable. Select2 is already shipped with the app.
function initSearchableSelects(root) {
    if (!window.jQuery || !jQuery.fn.select2) { return; }
    jQuery(root || document).find('select.form-select').each(function () {
        var $select = jQuery(this);
        if ($select.data('select2')) { return; }
        $select.select2({
            theme: 'bootstrap-5',
            width: '100%',
            closeOnSelect: true
        });
    });
}

function observeSearchableSelects() {
    if (!window.MutationObserver || !document.body) { return; }
    var pending = false;
    var observer = new MutationObserver(function () {
        if (pending) { return; }
        pending = true;
        window.requestAnimationFrame(function () {
            pending = false;
            initSearchableSelects(document);
        });
    });
    observer.observe(document.body, { childList: true, subtree: true });
}

window.initSearchableSelects = initSearchableSelects;

// Expandable list rows (nursing history, medication administration, ...).
document.addEventListener('click', function (event) {
    var button = event.target.closest('[data-details-toggle]');
    if (!button) { return; }
    var row = document.getElementById(button.getAttribute('data-details-toggle'));
    if (!row) { return; }
    row.classList.toggle('d-none');
    var icon = button.querySelector('i');
    if (icon) {
        icon.classList.toggle('fa-chevron-right');
        icon.classList.toggle('fa-chevron-down');
    }
});

// Global search autocomplete (metadata-driven QF search API).
(function () {
    var input = document.getElementById('qf-global-search-input');
    var box = document.getElementById('qf-global-search-results');
    if (!input || !box) { return; }
    var form = input.closest('form');
    var api = (form && form.getAttribute('data-search-api')) || '/q/api/search';
    var timer = null;
    var last = '';

    function hide() { box.classList.remove('show'); box.innerHTML = ''; }
    function show() { box.classList.add('show'); }

    function escapeHtml(value) {
        return String(value || '').replace(/[&<>"']/g, function (c) {
            return ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'})[c];
        });
    }

    function render(data) {
        var groups = (data && data.groups) || [];
        if (!groups.length) {
            box.innerHTML = '<span class="dropdown-item-text text-muted small">No results</span>';
            show();
            return;
        }
        var html = '';
        groups.forEach(function (group) {
            html += '<h6 class="dropdown-header">' + escapeHtml(group.label || group.entity || 'Results') + '</h6>';
            (group.items || []).forEach(function (item) {
                var title = item.title || '(untitled)';
                var sub = item.subtitle || '';
                var snippet = item.snippet || '';
                var safeSnippet = escapeHtml(snippet).replace(/&lt;mark&gt;/g,'<mark>').replace(/&lt;\/mark&gt;/g,'</mark>');
                html += '<a class="dropdown-item py-2" href="' + escapeHtml(item.url || '#') + '">'
                    + '<div class="fw-semibold">' + escapeHtml(title) + '</div>'
                    + (sub ? '<div class="small text-muted">' + escapeHtml(sub) + '</div>' : '')
                    + (snippet && snippet !== sub ? '<div class="small text-muted">' + safeSnippet + '</div>' : '')
                    + '</a>';
            });
        });
        var q = encodeURIComponent(input.value || '');
        html += '<div class="dropdown-divider"></div>';
        html += '<a class="dropdown-item small text-primary" href="' + escapeHtml((form && form.action) || '/q/search.results') + '?q=' + q + '">See all results</a>';
        box.innerHTML = html;
        show();
    }

    input.addEventListener('input', function () {
        var q = (input.value || '').trim();
        if (q === last) { return; }
        last = q;
        window.clearTimeout(timer);
        if (q.length < 2) { hide(); return; }
        timer = window.setTimeout(function () {
            fetch(api + '?q=' + encodeURIComponent(q) + '&limit=8', {headers: {'Accept': 'application/json'}})
                .then(function (r) { return r.ok ? r.json() : null; })
                .then(function (data) { if (data) { render(data); } })
                .catch(function () { /* ignore */ });
        }, 180);
    });

    input.addEventListener('focus', function () {
        if ((input.value || '').trim().length >= 2 && box.innerHTML) { show(); }
    });

    document.addEventListener('click', function (e) {
        if (!box.contains(e.target) && e.target !== input) { hide(); }
    });

    input.addEventListener('keydown', function (e) {
        if (e.key === 'Escape') { hide(); input.blur(); }
    });
})();
