"""Generic platform connector pack.

Registers generic/admin ORM models, catalogs, settings and widgets. The QF core
boots without it; enable with ``QF_PACKS=core_platform,healthcare``.
"""
from __future__ import annotations


def register() -> None:
    # Permission catalogue first: connectors import ALL_PERMISSIONS.
    from packs.core_platform import permissions as _permissions  # noqa: F401

    from hms.services.qf_models import register_models
    from packs.core_platform import models as _models
    # Models first: the service modules import them from hms.models.
    register_models(_models)

    from hms.services.qf_catalogs import register_catalogs
    from hms.services.qf_dynamic import register_dynamic
    from hms.services.qf_workflow import register_workflow
    from packs.core_platform.services import catalogs as _catalogs
    from packs.core_platform.services import dynamic as _dynamic
    from packs.core_platform.services import operations as _operations
    from packs.core_platform.services import workflow as _workflow
    from packs.core_platform.connectors import metering as _metering  # noqa: F401
    register_catalogs(_catalogs)
    register_dynamic(_dynamic)
    register_workflow(_workflow)
    globals()['operations'] = _operations

    # Accounting domain services (generic, reusable by any vertical).
    from packs.core_platform.connectors import accounting as _accounting  # noqa: F401
    globals()['accounting'] = _accounting
