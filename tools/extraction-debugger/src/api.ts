export type Issue = { category: string; error_type: string; path: (string | number)[] };
export type Collection = "assertions";
export type Attempt = {
  stage?: "EQUIPMENT_RECOGNITION" | "ATTRIBUTE_EXTRACTION";
  attempt_id: string; run_id: string; document: string; page: number | null; pages?: number[]; attempt_number: number;
  finished_at: string | null; status: string; provider: string; model: string | null;
  validation: string | null; received: number | null; accepted: number | null;
  quarantined: number | null; output_version?: string | null; output_bytes: number | null; output_sha256: string | null;
  expires_at: string | null; retained: boolean | null; duration_ms: number | null;
  input_tokens: number | null; output_tokens: number | null; cached_input_tokens: number | null;
  cost: string | null; pricing_basis: string | null; published: number | null; error_code: string | null;
};
export type Rejection = { collection: Collection; index: number; issues: Issue[] };
export type Detail = {
  requested_reasoning_effort?: string | null;
  configuration_fingerprint?: string | null;
  attempt: Attempt; request_sha256: string | null; result_sha256: string | null;
  schema_version: string | null; prompt_version: string | null;
  rejections: Rejection[]; fatal: Issue[];
  validated: Record<string, unknown> | null;
};

export const messages: Record<string, string> = {
  authentication_failed: "The operator secret was not accepted.",
  authentication_required: "Your session ended. Sign in again.",
  invalid_request: "Check the UUID or filters.",
  attempt_not_found: "No extraction attempt found for that UUID.",
  not_captured: "This attempt has no retained original response.",
  expired: "The original response has expired. Audit metadata remains available.",
  object_missing: "The original audit object is unexpectedly missing.",
  integrity_failed: "The audit object failed its size or checksum verification.",
  audit_service_unavailable: "Audit storage or the retrieval journal is unavailable.",
  service_unavailable: "The debugger could not reach its diagnostic services.",
};

export async function api(path: string, signal?: AbortSignal, action?: { secret?: string }) {
  const response = await fetch(`/api${path}`, {
    method: action ? "POST" : "GET", cache: "no-store", signal,
    headers: action ? { "X-Debugger-Request": "1", "Content-Type": "application/json" } : {},
    body: action ? JSON.stringify(action) : undefined,
  });
  if (!response.ok) {
    if (response.status === 401 && path !== "/login") window.dispatchEvent(new Event("debugger-session-ended"));
    const body = await response.json().catch(() => ({}));
    throw new Error(typeof body.detail === "string" ? body.detail : "service_unavailable");
  }
  return response;
}

export function errorText(error: unknown) {
  return messages[error instanceof Error ? error.message : ""] ?? messages.service_unavailable;
}
