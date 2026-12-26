"""Registry for code-side Qrokflow capabilities.

A capability is a reusable domain command. It receives a context and validated
payload, performs one domain operation, and returns instance context updates.
Workflow definitions reference capabilities by name.
"""
from __future__ import annotations

from collections.abc import Callable

COMMANDS: dict[str, Callable] = {}
# Original ``@command`` implementations. YAML registration may replace an entry
# in ``COMMANDS``; a QF ``service:`` spec calls this snapshot directly so the
# domain service stays a connector and never recurses through its YAML wrapper.
PYTHON_COMMANDS: dict[str, Callable] = {}


class WorkflowError(Exception):
    """A workflow definition, transition or capability request is invalid."""


class CapabilityError(WorkflowError):
    """A capability is missing or cannot perform the request."""


def command(name: str):
    def decorator(func):
        if name in COMMANDS:
            raise RuntimeError(f'Duplicate Qrokflow capability: {name}')
        COMMANDS[name] = func
        PYTHON_COMMANDS[name] = func
        return func
    return decorator


def domain_command(domain: str, name: str):
    """Register a domain-service implementation behind a QF ``service:`` spec.

    The function stays callable through ``COMMANDS``/``PYTHON_COMMANDS`` for
    backward compatibility, but it is not a feature function: the QF spec is.
    """
    def decorator(func):
        from hms.services.qf_domain import register
        register(domain, 'command', name, func)
        COMMANDS[name] = func
        PYTHON_COMMANDS[name] = func
        return func
    return decorator


def run_command(name: str, context: dict, payload: dict) -> dict:
    func = COMMANDS.get(name)
    if func is None:
        raise CapabilityError(f'Qrokflow capability {name!r} is not registered.')
    context = dict(context or {})
    if 'tenant_id' not in context or context.get('tenant') is None:
        try:
            from hms.services.qf_tenancy import tenant_context_dict
            context.update({k: v for k, v in tenant_context_dict().items()
                            if context.get(k) is None})
        except Exception:
            pass
    return func(context, payload) or {}
