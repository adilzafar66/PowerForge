// Phase 6R API design reference. The running API's OpenAPI document defines the full wire schema.
export type Id = string;
export type Sha256 = string;
export type DecimalString = string;
export type AIStage = "EQUIPMENT_RECOGNITION" | "ATTRIBUTE_EXTRACTION";
export type Status = "PENDING" | "RUNNING" | "COMPLETED" | "PARTIALLY_COMPLETED" | "FAILED" | "CANCELLED";
export type MappingStatus = "MAPPED" | "UNMAPPED" | "INVALID";
export type ValueSourceSupport = "TEXT_MATCH" | "TEXT_MISMATCH" | "UNVERIFIED";
export type Association = "ASSERTED" | "UNCERTAIN" | "UNASSIGNED";
export type EvidenceRole = "EQUIPMENT" | "TAG" | "LABEL" | "HEADER" | "VALUE" | "UNIT" | "QUALIFIER" | "CONTEXT";

export interface DocumentSelection {
  revision_document_id: Id;
  pages: number[];
  force_ocr_pages: number[];
}

export interface SourceOption {
  revision_document_id: Id;
  document_id: Id;
  processing_run_id: Id | null;
  pages: Array<{ page_number: number; page_id: Id; available: boolean }>;
}

export interface OperationPreview {
  selection: { documents: DocumentSelection[] };
  review_hash: Sha256;
  expires_at: string;
  documents: Array<{
    revision_document_id: Id;
    page_ids: Id[];
    reusable_run_id: Id | null;
    preparation_required: boolean;
  }>;
  max_provider_calls: number;
  max_ocr_attempts: number;
}

export interface StartOperation {
  selection: OperationPreview["selection"];
  review_hash: Sha256;
  request_key: Id;
  external_processing_consent: true;
}

export interface Operation {
  id: Id;
  status: Status;
  created_at: string;
  documents: Array<{
    revision_document_id: Id;
    run_id: Id;
    preparation_status: Status;
    status: Status;
  }>;
}

export type OperationRetry = { revision_document_id: Id } & (
  | RetryAttempt
  | { stage: "PREPARATION"; page_id: Id; expected_attempt: number }
  | { stage: "RESUME" }
);

export interface RetryAttempt {
  page_id: Id;
  stage: AIStage;
  expected_attempt: number;
  acknowledge_unknown_outcome: boolean;
}

export interface Usage {
  input_tokens: number;
  output_tokens: number;
}

export interface EstimatedCost {
  currency: string;
  amount: DecimalString;
  pricing_version: string;
}

export type AssertionCounts = { received: number; accepted: number; quarantined: number };

export interface Attempt {
  id: Id;
  attempt_number: number;
  stage: AIStage;
  status: Status;
  error_code: string | null;
  retryable: boolean;
  provider_calls: number;
  usage: Usage | null;
  latency_ms: number | null;
  estimated_cost: EstimatedCost | null;
  result_sha256: Sha256 | null;
  assertion_validation: {
    state: "VALIDATED" | "PARTIALLY_VALIDATED" | "REJECTED";
    counts: AssertionCounts | null;
    rejections: { category: string; error_type: string; path: (string | number)[] }[];
  } | null;
  stage_outcome: "RESULT" | "NO_ELIGIBLE_ATTRIBUTES" | null;
  output_counts: Record<string, number>;
  stage_diagnostics: { code: string; ref?: string; role?: string; locator?: number; omitted?: number }[];
}

export interface RunSummary {
  id: Id;
  status: Status;
  created_at: string;
  page_count: number;
  pages_completed: number;
  pages_failed: number;
}

export interface RegisterExtractionRun {
  id: Id;
  status: Status;
  processing_run_id: Id;
  profile_key: string;
  created_at: string;
  recognition_empty: boolean;
}

export interface PageBinding {
  document_id: Id;
  page_id: Id;
  page_number: number;
  page_image_id: Id;
  processing_run_id: Id;
  preparation_id: Id;
  layout_id: Id;
  page_context_hash: Sha256;
}

export interface PinnedRunSource {
  assertion_counts: AssertionCounts | null;
  document_id: Id;
  page_id: Id;
  page_number: number;
  page_image_id: Id;
  processing_run_id: Id;
  prepared_result_id: Id;
  spatial_result_id: Id;
  prepared_manifest_hash: Sha256;
  spatial_manifest_hash: Sha256;
  preparation_producer_run_id: Id;
  layout_producer_run_id: Id;
  text_coverage: "UNKNOWN";
  printed_text_independently_verified: false;
  page_context_hash: Sha256 | null;
}

export interface RunSources {
  items: PinnedRunSource[];
}

export interface RunDetail extends RunSummary {
  document_id: Id;
  registry_version: string;
  profile_sha256: Sha256;
  pages: Array<{
    page_id: Id;
    page_number: number;
    preparation_status: Status;
    binding: PageBinding | null;
    attempts: Attempt[];
  }>;
}

export interface Page<T> {
  items: T[];
  next_cursor: string | null;
}

export interface CandidateBase {
  id: Id;
  page_id: Id;
  attempt_id: Id;
  mapping_status: MappingStatus;
  reason_code: string | null;
  evidence_ids: Id[];
  conflict: boolean;
}

export interface EquipmentCandidate extends CandidateBase {
  kind: "EQUIPMENT";
  display_name: string;
  registry_display_name: string;
  registry_type: string;
  tag: string | null;
}

export type NormalizedValue =
  | { type: "NUMBER" | "INTEGER"; value: DecimalString; unit: string | null }
  | { type: "TEXT" | "ENUM"; value: string; unit: null }
  | { type: "BOOLEAN"; value: boolean; unit: null };

export interface AttributeCandidate extends CandidateBase {
  kind: "ATTRIBUTE";
  equipment_id: Id | null;
  association: Association;
  raw_unmapped: boolean;
  origin: "EXTRACTED" | "INFERRED";
  attribute_display_name: string | null;
  raw_label: string | null;
  raw_value: string | null;
  raw_unit: string | null;
  proposed_value: string | null;
  /** Registry unit proposed for the literal source unit or inferred value. */
  proposed_unit: string | null;
  inference_explanation: string | null;
  inference_basis: "DOCUMENT_CONTEXT" | "EQUIPMENT_CHARACTERISTICS" | "ENGINEERING_KNOWLEDGE" | null;
  source_expression: string | null;
  source_display_label: string | null;
  redundant_with_id: Id | null;
  value_source_support: ValueSourceSupport;
  qualifiers: string[];
  value_form: "SINGLE" | "RANGE" | "MULTIPLE" | "QUALIFIED" | null;
  proposed_attribute_key: string | null;
  proposed_enum_value: string | null;
  normalized: NormalizedValue | null;
}

export type Candidate = EquipmentCandidate | AttributeCandidate;

export type CandidateGroupId = Id | "unassigned";

export interface CandidateFilters {
  search?: string;
  page_id?: Id;
  equipment_type?: string;
  mapping_status?: MappingStatus;
  kind?: Candidate["kind"];
}

type CandidatePagination = { limit?: number; cursor?: string };

export type CandidateQuery = CandidateFilters & CandidatePagination & (
  | { view: "groups" }
  | { view: "members"; group_id: CandidateGroupId; candidate_id?: Id }
  | { view?: "flat"; equipment_id?: Id }
);

export type CandidateGroup = {
  page_numbers: number[];
  matching_candidate_count: number;
  matching_attribute_count: number;
  matching_identification_count: number;
} & (
  | { kind: "EQUIPMENT"; group_id: Id; label: string; tag: string | null; registry_type: string }
  | { kind: "UNASSIGNED"; group_id: "unassigned"; label: "Ungrouped observations"; tag: null; registry_type: null }
);

export interface CandidateBrowserPage<T> extends Page<T> {
  total: number;
  previous_cursor: string | null;
}

export type CandidateGroupList = CandidateBrowserPage<CandidateGroup>;
export type CandidateGroupMembers = CandidateBrowserPage<Candidate> & {
  group: CandidateGroup;
  identification: EquipmentCandidate | null;
};

export interface Region {
  x: DecimalString;
  y: DecimalString;
  width: DecimalString;
  height: DecimalString;
}

export interface SignedEvidenceArtifact {
  id: Id;
  sha256: Sha256;
  url: string;
  expires_seconds: number;
}

interface EvidenceBase {
  id: Id;
  candidate_id: Id;
  role: EvidenceRole;
  page_id: Id;
  page_image_id: Id;
  page_image: SignedEvidenceArtifact;
  page_image_width: number;
  page_image_height: number;
  candidate_value_source_support: ValueSourceSupport | null;
}

export type Evidence =
  | (EvidenceBase & {
      localization: "RESOLVED";
      modality: "NATIVE_PDF" | "OCR";
      text_artifact_id: Id;
      text_artifact: SignedEvidenceArtifact;
      start: number;
      end: number;
      quote: string;
      regions: Region[];
      source_issues: string[];
    })
  | (EvidenceBase & {
      localization: "VISUAL_REPORTED";
      reported_text: string | null;
      region: Region;
    })
  | (EvidenceBase & {
      localization: "PAGE_REPORTED";
      role: "EQUIPMENT" | "TAG";
      page_basis: string;
    })
  | (EvidenceBase & {
      localization: "UNRESOLVED";
      reason_code: string;
    });
