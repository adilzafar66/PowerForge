import { request, resolveBase } from "@/lib/api";
import { readExtractionValues, type DocumentScope } from "@/lib/extraction";

export const extractionProfile = "unified-terra-low-v1";
export type SourceAnchor = { page: number; anchor: string };
type Scalar = string | number | bigint | boolean | null;
type Correction = { value: Scalar; unit: string | null; conditions: string | null };
export type ClaimReview = {
  occurrence_id: string;
  expected_review_id: number | null;
  disposition: "supported" | "withheld" | "unresolved";
  rationale: string;
  evidence: SourceAnchor[];
  prerequisites?: number[];
  correction?: Correction;
};
export type ExtractionSubject = {
  occurrence_id: string; ordinal: number; equipment_type: string;
  kind: "individual" | "group" | "context"; scope: string; tag: string | null;
  position: string | null; parent_assembly: string | null; quantity: number | null;
  sources: { page: number; description: string }[]; uncertainties: string[];
};
export type ClaimMember = {
  occurrence_id: string; review_id: number | null; disposition: string; effective_disposition: string | null;
  reviewed_correction: Correction | null; reviewed_by: string | null; review_rationale: string | null;
  review_evidence: SourceAnchor[] | null; reviewed_at: string | null;
};
export type ExtractionClaim = {
  unit_id: string; work_unit_id: string; ordinal: number;
  canonical_value: Scalar; canonical_unit: string | null;
  proposal: Correction & {
    attribute: string; origin: "EXTRACTED" | "CALCULATED" | "INFERRED" | "UNRESOLVED";
    reason: string | null; relationship?: string;
    inputs?: (Omit<Correction, "conditions"> & { name: string })[];
  };
  citations: { input_ordinal: number; locator_ordinal: number; page_number: number; anchor: string }[];
  members: ClaimMember[];
};
type AdmissionStatus = "completed" | "partial" | "invalid";
export type DocumentDiagnostic = {
  code: string;
  ordinal?: number | null;
  source_ordinal?: number | null;
  equipment_id?: string | null;
};
export type DocumentAdmission = {
  work_unit_id: string;
  unit_key?: string;
  stage: string;
  status: AdmissionStatus;
  diagnostics: DocumentDiagnostic[];
  equipment_results?: {
    unit_id: string;
    status: AdmissionStatus;
    response_ordinal: number | null;
  }[];
};
export type DocumentResults = {
  inventory: ExtractionSubject[]; unresolved: string[]; selected_pages: number[];
  can_review: boolean; claims: ExtractionClaim[];
  plan: { manifest: {
    status: string;
    decisions: { ordinal: number; disposition: string; reason: string; pages: number[]; unit_id: string | null }[];
    units: { unit: { unit_id: string; kind: string; quantity: number; member_ids: string[] }; pages: number[] }[];
    batches?: { unit_key: string; unit_ids: string[] }[];
  } } | null;
  admissions: DocumentAdmission[];
};
export type ReviewEvent = {
  id: number; disposition: string; actor: string; rationale: string; recorded_at: string;
  evidence: SourceAnchor[]; correction: Correction | null; prerequisites: number[];
};

function endpoint(scope: DocumentScope, run: string) {
  return ["/api/projects", scope.projectId, "revisions", scope.revisionId, "documents", scope.documentId,
    "extraction", "runs", run].map((part, index) => index ? encodeURIComponent(part) : part).join("/");
}

export function getDocumentResults(scope: DocumentScope, run: string, signal?: AbortSignal) {
  return request<DocumentResults>(`${endpoint(scope, run)}/document-results`, { signal }, { read: readExtractionValues });
}

export function documentEvidenceImage(scope: DocumentScope, run: string, page: number) {
  return `${resolveBase()}${endpoint(scope, run)}/document-sources/${page}/image`;
}

function reviews(scope: DocumentScope, run: string, claim: ExtractionClaim) {
  return `${endpoint(scope, run)}/claims/${encodeURIComponent(claim.work_unit_id)}/${claim.ordinal}/reviews`;
}

export function saveClaimReview(scope: DocumentScope, run: string, claim: ExtractionClaim, body: ClaimReview) {
  return request<{ id: number }>(reviews(scope, run, claim), { method: "POST", body: JSON.stringify(body) });
}

export function getClaimReviews(scope: DocumentScope, run: string, claim: ExtractionClaim, occurrence: string, signal?: AbortSignal) {
  return request<{ items: ReviewEvent[] }>(`${reviews(scope, run, claim)}/${encodeURIComponent(occurrence)}`, { signal }, { read: readExtractionValues });
}

export function claimKey(claim: ExtractionClaim) {
  return `${claim.work_unit_id}:${claim.ordinal}`;
}
