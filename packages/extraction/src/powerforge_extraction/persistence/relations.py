"""Transaction-scoped storage for document extraction on the existing attempt ledger."""

from sqlalchemy import column, table
from sqlalchemy.dialects.postgresql import JSONB

RECOGNITION_KEY = "EQUIPMENT_RECOGNITION:document"


def _relation(suffix: str, plain: str, json: str = ""):
    # Lightweight Core mappings. The versioned migration owns the keys and constraints.
    return table(
        f"extraction_document_{suffix}",
        *(column(name) for name in plain.split()),
        *(column(name, JSONB(none_as_null=True)) for name in json.split()),
    )


WORKFLOWS = _relation(
    "workflows",
    "run_id document_id processing_run_id source_identity manifest_hash "
    "recognition_identity request_hash count_hash",
    "manifest",
)
PAGES = _relation("pages", "run_id document_id document_page_id page_number")
PLANS = _relation(
    "plans", "run_id recognition_work_unit_id recognition_result_identity plan_hash", "manifest"
)
UNITS = _relation(
    "units",
    "run_id unit_key unit_id kind quantity equipment_type request_identity request_hash count_hash",
    "pages member_ids",
)
BATCHES = _relation(
    "batches", "run_id batch_id unit_key equipment_type request_hash count_hash", "pages unit_ids"
)
BATCH_OWNERS = _relation(
    "batch_owners", "work_unit_id run_id unit_id status response_ordinal", "ordinals diagnostics"
)
UNIT_PAGES = _relation("unit_pages", "run_id unit_id page_number")
MEMBERS = _relation("members", "run_id unit_id occurrence_id")
RESULTS = _relation(
    "results",
    "work_unit_id run_id unit_key unit_id stage status request_identity request_hash "
    "result_identity recorded_at",
    "ordinals diagnostics unresolved",
)
OCCURRENCES = _relation("occurrences", "run_id occurrence_id work_unit_id ordinal", "observation")
CLAIMS = _relation(
    "claims", "work_unit_id run_id unit_id ordinal canonical_unit", "proposal canonical_value"
)
CITATIONS = _relation(
    "citations",
    "work_unit_id run_id unit_id assertion_ordinal input_ordinal "
    "locator_ordinal page_number anchor",
)
APPLICABILITY = _relation(
    "applicability", "work_unit_id run_id unit_id assertion_ordinal occurrence_id disposition"
)
_REVIEW_COLUMNS = (
    "id run_id unit_id work_unit_id assertion_ordinal occurrence_id previous_id "
    "actor disposition rationale recorded_at"
)
REVIEWS = _relation("reviews", _REVIEW_COLUMNS, "evidence prerequisites correction")
CURRENT_REVIEWS = _relation(
    "current_reviews",
    _REVIEW_COLUMNS + " effective_disposition",
    "evidence prerequisites correction",
)
