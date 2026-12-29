# AI engineering extraction

Start extraction from Documents. The review dialog defaults to the whole
document and allows a page selection and spending ceiling. The server binds
consent to the reviewed document, original page numbers, profile and budget.
Re-extraction creates a new consent and run.

## Execution

1. **Equipment recognition.** GPT-6.1 Terra with low reasoning receives the
   selected page images and available native PDF text. The result preserves
   distinct occurrences, reported parents, quantity groups and unresolved
   observations. Standalone source preparation and layout remain available.
2. **Attribute extraction.** PowerForge routes eligible equipment using the
   admitted source associations. Strategy D batches at most four individuals
   of the same equipment type per document. Each pair must share a source
   page. Reported parent and page overlap guide grouping. An oversized batch
   can fall back to individual requests before generation. Quantity groups
   and explicitly verified common configurations keep their own units.
3. **Admission and persistence.** Each assertion and calculation input is
   checked against its owner's authorized pages. Valid siblings survive
   partial admission. Claims preserve conditions, evidence, uncertainty and
   engineering review independently of structural admission.

The extraction worker enforces input capacity, concurrency and the authorized
spending ceiling. Cancellation prevents new work from dispatching. Uncertain
provider outcomes hold their reservation pending reconciliation. Provider
generations have no automatic paid retries.

## Review and operation

The equipment browser shows held and excluded equipment, extraction outcomes
and attributes. Evidence navigation opens the bound original page. Run Logs
show recognition, extraction-unit progress, provider requests and diagnostic
outcomes. The restricted Extraction Debugger shows admission and retained
audit receipts.

Live provider access requires the extraction and external-provider gates,
an OpenAI project with access to the pinned model, and private audit storage.
Supply the OpenAI key to the API, extraction worker and extraction control
worker. Supply audit bucket access and lifecycle verification permissions to
both workers via the deployment environment. The API and workers must use
the same deployed release and schema. Source
assets and provider audit receipts use separate retention policies.

See the [production integration specification](specs/phase-6.5r-production-integration.md)
and [cutover procedure](EXTRACTION_CUTOVER.md).
