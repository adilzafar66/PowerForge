"""Versions for document extraction contracts and their sealed identity material."""

# Execution and persistence
EXTRACTION_VERSION = "extraction-v1"
WORKFLOW_VERSION = "document-extraction-v1"
ROUTING_VERSION = "routing-v1"
ADMISSION_VERSION = "admission-v1"
BATCH_VERSION = "batching-v1"

# Provider inputs and output contracts
RECOGNITION_VERSION = "recognition-v1"
RECOGNITION_SCHEMA_VERSION = "recognition-schema-v1"
SELECTED_PAGE_RECOGNITION_VERSION = "selected-page-recognition-v1"
ATTRIBUTES_VERSION = "attributes-v1"
ATTRIBUTES_SCHEMA_VERSION = "attributes-schema-v1"
REGISTRY_GUIDANCE_VERSION = "registry-guidance-v1"
HANDOFF_VERSION = "handoff-v1"
SHARED_EXTRACTION_VERSION = "shared-extraction-v1"
SOURCE_REPRESENTATION_VERSION = "source-representation-v1"

# Historical values accepted by read paths. Only the current pair can execute.
HISTORICAL_EXTRACTION_VERSION = "unified-terra-low-v1"
HISTORICAL_WORKFLOW_VERSION = "unified-document-v1"
READABLE_EXTRACTION_VERSIONS = (EXTRACTION_VERSION, HISTORICAL_EXTRACTION_VERSION)
READABLE_WORKFLOW_VERSIONS = (WORKFLOW_VERSION, HISTORICAL_WORKFLOW_VERSION)

# These inputs were hashed into recognition and then echoed as equipment IDs in
# Stage 2. Keep the exact v1 hash material so a metadata rename leaves wire bytes
# intact. Use literal keys so later version increments use their own hash material.
_V1_IDENTITY_MATERIAL = {
    "extraction-v1": HISTORICAL_EXTRACTION_VERSION,
    "recognition-v1": "i7g1a-inventory-v3",
    "selected-page-recognition-v1": "original-page-selection-v1",
    "recognition-schema-v1": "refined-inventory-v1",
    "attributes-v1": "i7g1c-attributes-v6",
    "attributes-schema-v1": "multi-page-assertions-v3",
    "registry-guidance-v1": "appendix-b-h11d-i7g1c-v3",
    "handoff-v1": "role-labelled-context-v1",
    "shared-extraction-v1": "explicit-common-selection-v1",
    "admission-v1": "unified-structural-admission-v1",
    "source-representation-v1": "numbered-native-text-lossless-webp-v1",
}


def identity_version(value: str) -> str:
    return _V1_IDENTITY_MATERIAL.get(value, value)
