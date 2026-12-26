"""Three engine-level domain services for the strict QF purity target.

Every feature function is declared in Qrokflow YAML. A QF ``service:`` spec that
needs domain logic calls one of three engine services:

* ``domain.clinical``  — encounters, queues, labs, vitals, blood, pharmacy,
  emergency, patient registry, referrals, results, chat, beds.
* ``domain.finance``   — billing, invoices, payments, deposits, claims, RCM.
* ``domain.system``    — MetaTable/DDL, forms, templates, staff/auth, system,
  workflows, reports, dashboard.

The three services are the only Python implementations counted by the strict
purity metric. They are dispatchers: the feature contract, permission, fields,
required/validate and redirect stay in QF.
"""
from __future__ import annotations

from collections.abc import Callable

DOMAIN_NAMES = ('domain.clinical', 'domain.finance', 'domain.system')
DOMAIN_LABELS = {
    'domain.clinical': 'Clinical domain service',
    'domain.finance': 'Finance domain service',
    'domain.system': 'System domain service',
}

# domain -> {(kind, name): callable}
DOMAIN_SERVICES: dict[str, dict[tuple[str, str], Callable]] = {
    name: {} for name in DOMAIN_NAMES
}


class DomainServiceError(Exception):
    """A domain service name or implementation is missing."""


def register(domain: str, kind: str, name: str, func: Callable) -> None:
    if domain not in DOMAIN_SERVICES:
        raise DomainServiceError(f'Unknown domain service {domain!r}.')
    if kind not in ('query', 'command'):
        raise DomainServiceError(f'Unknown domain service kind {kind!r}.')
    DOMAIN_SERVICES[domain][(kind, name)] = func


def resolve(domain: str, kind: str, name: str) -> Callable | None:
    return DOMAIN_SERVICES.get(domain, {}).get((kind, name))


def call(domain: str, kind: str, name: str, context: dict, payload):
    func = resolve(domain, kind, name)
    if func is None:
        raise DomainServiceError(
            f'Domain service {domain} has no {kind} {name!r}.')
    return func(context, payload)


def is_domain(value: str | None) -> bool:
    return bool(value) and value in DOMAIN_SERVICES


def domain_for(kind: str, name: str) -> str | None:
    """Reverse lookup: which domain provides (kind, name)."""
    for domain, items in DOMAIN_SERVICES.items():
        if (kind, name) in items:
            return domain
    return None


def names() -> list[str]:
    return list(DOMAIN_NAMES)


def count() -> int:
    return len(DOMAIN_NAMES)
