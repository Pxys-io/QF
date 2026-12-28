"""Healthcare vertical connector pack.

This package is an external adapter; the QF core must boot without it. Enable it
with ``QF_PACKS=core_platform,healthcare`` (the default for this deployment).
Generic admin connectors (core/forms/staff/system/workflows) live in
``packs.core_platform``.
"""
from __future__ import annotations


def register() -> None:
    # ORM models first: connectors import them from hms.models.
    from hms.services.qf_models import register_models
    from packs.healthcare import models as _models
    register_models(_models)

    # Pack permissions must be in the catalogue before connectors import
    # ALL_PERMISSIONS (e.g. the role-matrix connector).
    from packs.healthcare import permissions as _permissions  # noqa: F401

    # Importing a connector module runs its @domain_command/@domain_query
    # decorators, which register the implementation with the generic core
    # domain dispatcher.
    from . import (  # noqa: F401
        billing, chat, clinical, emergency, encounter, features, financial,
        locations, nursing, operations, patient, pharmacy, profile, queries,
        rcm,
    )

    # Optional generic hooks the core exposes for packs.
    from hms.services.qf_context import register_provider
    from hms.services.qf_seeders import register_seeder
    from packs.healthcare.services.encounters import find_open_encounter
    from packs.healthcare.services.rcm import ensure_rcm_seed
    register_provider('patient_encounter', find_open_encounter)
    register_seeder('rcm', ensure_rcm_seed)

    # Pack-owned data seeders used by `ensure:` query specs.
    from packs.healthcare.services.dictionaries import (
        ensure_lab_test_types, ensure_medications, ensure_radiology_exams,
        ensure_service_catalog,
    )
    register_seeder('radiology_exams', ensure_radiology_exams)
    register_seeder('lab_test_types', ensure_lab_test_types)
    register_seeder('medications', ensure_medications)
    register_seeder('service_catalog', ensure_service_catalog)

    # Pack-owned demo data and seed profile.
    from hms.services.qf_seeders import register_seed_profile
    from packs.healthcare import seed as _seed
    register_seed_profile('healthcare', _seed.seed_profile)
    register_seed_profile('hms', _seed.seed_profile)
