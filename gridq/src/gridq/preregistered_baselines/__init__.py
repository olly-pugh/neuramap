"""Pre-registered baselines (WP-LEDGER-04): the roadmap product ``preregistered_baselines``.

Two baseline methods, each registered by hash before any demonstrator data exists, each computed
from IC-14 telemetry alone:

- the import-reduction baseline, a replica of Elexon's P376 BL01
  (``docs/methods/import_reduction_baseline_method_v1.md``, `bl01.compute_bl01`);
- the cooling counterfactual, Path E of WP-THERM-04's method
  (``docs/methods/cooling_flex_baseline_method_v1.md``, `cooling.fit_model_card`,
  `cooling.same_day_adjustment`, `cooling.event_baseline`).

`registration` holds the registration records (IC-4 ``baseline_method``, self-issued, ADR-D10
option b) and the pre-registration verdict; `telemetry_binding` binds the methods' quantities to
IC-14 fields. ``python -m gridq.preregistered_baselines`` verifies the registry offline.
"""

from gridq.preregistered_baselines.registration import (
    COOLING_METHOD_HASH,
    IMPORT_REDUCTION_METHOD_HASH,
    SELF_ISSUED_LABEL,
    BaselineRegistration,
    Preregistration,
    load_registry,
    preregistration_verdict,
    registration_for,
    resolve_registration,
)

__all__ = [
    "COOLING_METHOD_HASH",
    "IMPORT_REDUCTION_METHOD_HASH",
    "SELF_ISSUED_LABEL",
    "BaselineRegistration",
    "Preregistration",
    "load_registry",
    "preregistration_verdict",
    "registration_for",
    "resolve_registration",
]
