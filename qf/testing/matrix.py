"""Permission matrix test generation.

Generates fail-closed cases for pages/actions/queries from QF page definitions.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable


@dataclass
class PermissionCase:
    kind: str  # page|action|query
    name: str
    page_key: str | None = None
    action: str | None = None
    query: str | None = None
    permission: str | None = None
    roles: list[str] | None = None


def _iter_page_definitions():
    from hms.services.pages import load_page_file, page_files
    for path in page_files():
        try:
            data = load_page_file(path)
        except Exception:
            continue
        yield data


def permission_matrix_cases(*, kinds: Iterable[str] = ('page', 'action', 'query'),
                            include_public: bool = False) -> list[PermissionCase]:
    """Build permission cases from loaded QF page definitions.

    Only includes items that declare a permission/roles (i.e. are protected).
    """
    cases: list[PermissionCase] = []
    seen: set[tuple[str, str]] = set()
    kinds = set(kinds)
    for page in _iter_page_definitions():
        page_key = page.get('page', {}).get('key') or page.get('key')
        page_perms = page.get('page', {}).get('permissions') or []
        if not page_perms and page.get('page', {}).get('permission'):
            page_perms = [page.get('page', {}).get('permission')]
        page_roles = page.get('page', {}).get('roles') or []
        # also consider tab-level permissions as protected pages
        tab_perms = []
        for tab in (page.get('page', {}).get('tabs') or []):
            if tab.get('permission'):
                tab_perms.append(tab['permission'])
            if tab.get('permissions'):
                tab_perms.extend(tab['permissions'])
        effective = page_perms or tab_perms
        if 'page' in kinds and (effective or page_roles or include_public):
            key = ('page', str(page_key))
            if key not in seen:
                seen.add(key)
                cases.append(PermissionCase(
                    kind='page', name=f'page:{page_key}', page_key=page_key,
                    permission=(effective[0] if effective else None),
                    roles=list(page_roles) or None,
                ))
        for action_name, action in (page.get('actions') or {}).items():
            perms = action.get('permissions') or []
            if not perms and action.get('permission'):
                perms = [action.get('permission')]
            roles = action.get('roles') or []
            if 'action' not in kinds:
                continue
            if not perms and not roles and not include_public:
                continue
            key = ('action', f'{page_key}:{action_name}')
            if key in seen:
                continue
            seen.add(key)
            cases.append(PermissionCase(
                kind='action', name=f'action:{page_key}:{action_name}',
                page_key=page_key, action=action_name,
                permission=(perms[0] if perms else None),
                roles=list(roles) or None,
            ))
        for view in (page.get('views') or {}).values():
            query_name = view.get('query') if isinstance(view, dict) else None
            if not query_name or 'query' not in kinds:
                continue
            key = ('query', str(query_name))
            if key in seen:
                continue
            # query permissions are enforced by action/page context; include as contract case
            seen.add(key)
            cases.append(PermissionCase(
                kind='query', name=f'query:{query_name}', page_key=page_key,
                query=query_name, permission=None, roles=None,
            ))
    return cases


def assert_cases_fail_closed(harness, cases: list[PermissionCase], *, actor=None) -> list[dict]:
    """Assert each case is denied for an unauthenticated/underprivileged actor.

    Returns results for reporting. Raises AssertionError on the first failure.
    """
    results = []
    # use a logged-out client; for underprivileged actor login as them
    if actor is None:
        harness.logout()
    else:
        harness.login(actor)
    for case in cases:
        if case.kind == 'page':
            resp = harness.get_page(case.page_key)
            ok = resp.status_code in (401, 403) or (
                resp.status_code in (301, 302, 303)
                and '/auth/login' in (resp.headers.get('Location', '') or ''))
            detail = {'case': case.name, 'status': resp.status_code,
                      'location': resp.headers.get('Location')}
        elif case.kind == 'action':
            resp = harness.post_action(case.page_key, case.action, data={})
            location = resp.headers.get('Location', '')
            ok = resp.status_code in (401, 403) or (
                resp.status_code in (301, 302, 303)
                and ('/auth/login' in location or 'denied' in location.lower()))
            detail = {'case': case.name, 'status': resp.status_code, 'location': location}
        elif case.kind == 'query':
            resp = harness.get_query(case.query)
            ok = resp.status_code in (401, 403)
            detail = {'case': case.name, 'status': resp.status_code}
        else:
            ok, detail = True, {'case': case.name, 'skipped': True}
        detail['ok'] = ok
        results.append(detail)
        if not ok:
            raise AssertionError(f'Permission case not fail-closed: {detail}')
    return results
