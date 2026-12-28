"""Generic platform seed steps and seed profiles owned by core_platform.

The baseline auth tables (Role/User) are seeded by ``manage.py``; every
platform resource (modules, menu, quick actions, meta tables, workflows and
Qrokflow pages) is seeded through this pack module so the core can boot and
seed without a vertical.
"""
from __future__ import annotations

import os

from hms.extensions import db

DEFAULT_ADMIN_USERNAME = os.environ.get('ADMIN_USERNAME', 'admin')

DEFAULT_MODULES = [
    ('core', 'Core', 'Dynamic tables, metadata and system administration', 'fas fa-database', '#0d6efd'),
    ('staff_management', 'Staff Management', 'Users, roles and permissions', 'fas fa-user-md', '#6f42c1'),
    ('reporting', 'Reporting', 'Operational and financial reports', 'fas fa-chart-bar', '#20c997'),
    ('forms', 'Forms', 'Dynamic form builder and submissions', 'fas fa-file-alt', '#0dcaf0'),
    ('system_management', 'System Management', 'Modules, menus and quick actions', 'fas fa-cog', '#6c757d'),
]

DEFAULT_MENU = [
    {
        'name': 'dashboard', 'display_name': 'Dashboard', 'icon': 'fas fa-tachometer-alt',
        'menu_type': 'link', 'action_type': 'route', 'action_target': 'dashboard', 'sort_order': 0,
    },
    {
        'name': 'staff', 'display_name': 'Staff', 'icon': 'fas fa-user-md',
        'menu_type': 'dropdown', 'sort_order': 3,
        'children': [
            {'name': 'staff_list', 'display_name': 'Staff List', 'icon': 'fas fa-users', 'menu_type': 'link', 'action_type': 'route', 'action_target': 'staff.list_users'},
            {'name': 'roles', 'display_name': 'Roles & Permissions', 'icon': 'fas fa-user-tag', 'menu_type': 'link', 'action_type': 'route', 'action_target': 'staff.list_roles'},
        ],
    },
    {
        'name': 'forms', 'display_name': 'Forms', 'icon': 'fas fa-file-alt',
        'menu_type': 'dropdown', 'sort_order': 6,
        'children': [
            {'name': 'all_forms', 'display_name': 'All Forms', 'icon': 'fas fa-list', 'menu_type': 'link', 'action_type': 'route', 'action_target': 'forms.forms_list'},
            {'name': 'create_form', 'display_name': 'Create Form', 'icon': 'fas fa-plus', 'menu_type': 'link', 'action_type': 'route', 'action_target': 'forms.create_form'},
        ],
    },
    {
        'name': 'administration', 'display_name': 'Administration', 'icon': 'fas fa-cog',
        'menu_type': 'dropdown', 'sort_order': 7,
        'children': [
            {'name': 'table_builder', 'display_name': 'Table Builder', 'icon': 'fas fa-magic', 'menu_type': 'link', 'action_type': 'route', 'action_target': 'core.table_builder'},
            {'name': 'dynamic_tables', 'display_name': 'Dynamic Tables', 'icon': 'fas fa-table', 'menu_type': 'link', 'action_type': 'route', 'action_target': 'core.meta_tables'},
            {'name': 'user_roles', 'display_name': 'User Roles', 'icon': 'fas fa-user-shield', 'menu_type': 'link', 'action_type': 'route', 'action_target': 'staff.list_roles'},
            {'name': 'module_management', 'display_name': 'Module Management', 'icon': 'fas fa-cubes', 'menu_type': 'link', 'action_type': 'route', 'action_target': 'system.list_modules'},
            {'name': 'quick_actions', 'display_name': 'Quick Actions', 'icon': 'fas fa-bolt', 'menu_type': 'link', 'action_type': 'route', 'action_target': 'system.manage_quick_actions'},
            {'name': 'menu_management', 'display_name': 'Menu Management', 'icon': 'fas fa-bars', 'menu_type': 'link', 'action_type': 'route', 'action_target': 'system.manage_menu_items'},
        ],
    },
]

DEFAULT_QUICK_ACTIONS = [
    ('create_form', 'Create Form', 'fas fa-file-alt', 'info', 'route', 'forms.create_form', 0),
]


def add_menu_items(items, parent_id=None) -> int:
    """Insert missing menu entries and child trees; returns count created."""
    from hms.models import MenuItem
    created = 0
    for order, data in enumerate(items):
        item = MenuItem.query.filter_by(name=data['name']).first()
        if item is None:
            item = MenuItem(
                name=data['name'], display_name=data['display_name'],
                icon=data.get('icon', 'fas fa-circle'), menu_type=data['menu_type'],
                action_type=data.get('action_type'),
                action_target=data.get('action_target'),
                parent_id=parent_id, sort_order=data.get('sort_order', order),
                is_active=True,
            )
            db.session.add(item)
            db.session.flush()
            created += 1
        created += add_menu_items(data.get('children') or [], item.id)
    return created


def seed_modules(extra=(), start_order: int = 0) -> None:
    from hms.models import Module
    created = 0
    rows = list(DEFAULT_MODULES) + list(extra)
    for order, (name, display_name, description, icon, color) in enumerate(rows):
        if not Module.query.filter_by(name=name).first():
            db.session.add(Module(
                name=name, display_name=display_name, description=description,
                icon=icon, color=color,
                sort_order=start_order + order, is_active=True,
            ))
            created += 1
    db.session.commit()
    print(f"  modules: {created} created, {len(rows)} total")


def seed_menu(extra=()) -> None:
    from hms.models import MenuItem
    had_menu = MenuItem.query.count() > 0
    if had_menu and not extra:
        print("  menu: already populated, skipped")
        return
    created = 0
    if not had_menu:
        created += add_menu_items(DEFAULT_MENU)
    if extra:
        created += add_menu_items(extra)
    db.session.commit()
    print(f"  menu: {MenuItem.query.count()} items (new: {created})")


def seed_quick_actions(extra=()) -> None:
    from hms.models import QuickAction
    if QuickAction.query.count() and not extra:
        print("  quick actions: already populated, skipped")
        return
    rows = (list(DEFAULT_QUICK_ACTIONS) if not QuickAction.query.count() else []) + list(extra)
    created = 0
    for name, display_name, icon, color, action_type, target, sort_order in rows:
        if QuickAction.query.filter_by(name=name).first():
            continue
        db.session.add(QuickAction(
            name=name, display_name=display_name, icon=icon, color=color,
            action_type=action_type, action_target=target, sort_order=sort_order,
            is_active=True,
        ))
        created += 1
    db.session.commit()
    print(f"  quick actions: {len(rows)} items (new: {created})")


def seed_workflows() -> None:
    from hms.models import User
    from hms.services.qf_workflow import sync_definitions
    admin = User.query.filter_by(username=DEFAULT_ADMIN_USERNAME).first()
    definitions = sync_definitions(actor_id=admin.id if admin else None)
    db.session.commit()
    print(f"  workflows: {len(definitions)} definitions synced")


def seed_pages() -> None:
    from hms.models import User
    from hms.services.pages import sync_pages
    admin = User.query.filter_by(username=DEFAULT_ADMIN_USERNAME).first()
    pages = sync_pages(actor_id=admin.id if admin else None)
    db.session.commit()
    print(f"  Qrokflow pages: {len(pages)} definitions synced")


def seed_profile() -> None:
    """Vertical-neutral platform seed profile (no healthcare demo data)."""
    seed_modules()
    seed_menu()
    seed_quick_actions()
    seed_workflows()
    seed_pages()
