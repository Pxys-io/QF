"""Generic platform connector pack.

Registers generic/admin ORM models, catalogs, settings, widgets and the generic
Qrokflow connectors (core/forms/staff/system/workflows). The QF core boots
without it; enable with ``QF_PACKS=core_platform,healthcare``.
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
    register_catalogs(_catalogs)
    register_dynamic(_dynamic)
    register_workflow(_workflow)
    globals()['operations'] = _operations

    # Generic QF connectors: @domain_query/@domain_command decorators register
    # themselves with the generic domain dispatcher.
    from . import (  # noqa: F401
        core, forms, queries, staff, system, workflows,
    )

    # Pack-owned seed profiles (vertical-neutral platform data).
    from hms.services.qf_seeders import register_seed_profile
    from packs.core_platform import seed as _seed
    register_seed_profile('core_platform', _seed.seed_profile)
    register_seed_profile('core', _seed.seed_profile)
    register_seed_profile('project', _seed.seed_profile)
    register_seed_profile('warehouse', _seed.seed_profile)
    register_seed_profile('oncology', _seed.seed_profile)
