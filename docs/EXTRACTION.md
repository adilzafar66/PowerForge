# AI engineering extraction

Start extraction from Documents. The review dialog defaults to the whole
document and allows a page selection and spending ceiling. The server binds
consent to the reviewed document, original page numbers, profile and budget.
Re-extraction creates a new consent and run.

## Execution

1. **Equipment recognition.** The configured recognition model receives the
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

After a launch or cancellation commits, the API wakes the extraction control
worker. The extraction worker sends the same operation-scoped notification
after a terminal attempt commits. The control worker advances that operation
using the normal routing and settlement records, then dispatches eligible
work from the PostgreSQL delivery records. Keep the recovery scheduler
running. Its default 15-second interval covers lost notifications,
interrupted attempts and receipt reconciliation.

Dispatch accounts for work already queued or running before publishing new
provider jobs. It honors global and per-document slots and checks the pinned
budget and outstanding reservations for jobs with exact counts. A temporarily
blocked job can remain ready in PostgreSQL without repeatedly rebuilding its
request. Workers still make the final admission and spending decisions.

To diagnose **Preparing extraction**, check `attribute extraction planned`
on the control worker. Its `recognition_wait_ms`, `source_load_ms`,
`planning_ms` and `enqueue_records_ms` distinguish the wait for control from
local source loading and plan construction. `trigger` identifies notification
and periodic progression. Control and extraction workers log `queue_wait_ms`
for Celery delivery. The extraction worker logs request rebuild, provider
input counting and generation times separately. These timings are operational
logs. The workflow and billing ledger remain authoritative in PostgreSQL.

Manual document type is metadata. Extraction works independently of it.
`powerforge_ai` owns provider formatting, token counts, usage, pricing and
transport. The extraction package owns authorization, the job lifecycle,
engineering admission and the [qualified equipment guidance](../packages/extraction/src/powerforge_extraction/configuration/resources/registry-guidance.json).
The engineering registry supplies canonical fields and units. Current extraction requires database revision `65_0029_document_types`.
See [AI classification retirement](EXTRACTION_CUTOVER.md#ai-classification-retirement).

The deployment settings `EXTRACTION_MAX_IMAGES`,
`EXTRACTION_REQUESTS_PER_MINUTE` and `EXTRACTION_TOKENS_PER_MINUTE` default
to 500, 5,000 and 1,000,000. If you previously set a custom value under an
`EXTRACTION_UNIFIED_*` name, transfer it to the corresponding new name before
recreating the extraction services. The stored transport policy fields keep
their existing names and values.

## Stage models

Both stages default to OpenAI `gpt-6.1-terra` with `low` reasoning,
32,768 output tokens and a 100-second request timeout. The exact input gates
remain 200,000 tokens for recognition and 60,000 for attribute extraction.
Stage-specific timeout values can range from 1 to 300 seconds. A blank timeout
inherits `EXTRACTION_TIMEOUT_SECONDS`. The output cap must fit the selected
model along with the stage's input gate.

To keep Terra Low for recognition and use Luna High for attribute extraction,
set the following in the local `.env`.

```dotenv
EXTRACTION_STAGE1_PROVIDER=openai
EXTRACTION_STAGE1_MODEL=gpt-6.1-terra
EXTRACTION_STAGE1_REASONING_EFFORT=low
EXTRACTION_STAGE2_PROVIDER=openai
EXTRACTION_STAGE2_MODEL=gpt-6-luna
EXTRACTION_STAGE2_REASONING_EFFORT=high
```

To switch a stage back to Terra Low, set its `_MODEL` to `gpt-6.1-terra` and its
`_REASONING_EFFORT` to `low`. To use Luna High for both stages, set the
corresponding Stage 1 variables to `gpt-6-luna` and `high` too. With the I.7G
images installed and the database upgraded to `65_0029_document_types`,
apply environment changes by recreating the three services.

```sh
docker compose up -d --no-deps --force-recreate api extraction-worker extraction-control-worker
```

Authorized operations keep their frozen stage settings and rates. Preview shows
the effective settings for new operations. Run Logs and the restricted debugger
show stage and request provenance.

### Register a compatible model

Copy the [bundled registry](../packages/ai/src/powerforge_ai/models/models.toml)
in `powerforge_ai` to a deployment-owned TOML file. The registry move keeps
the existing environment variable names and container mount path. If your
local configuration references the old bundled source path, remove that
override or point it to your deployment-owned copy. For example, set
`EXTRACTION_MODEL_REGISTRY_FILE=./extraction-models.local.toml` in Compose,
or `EXTRACTION_MODEL_REGISTRY=/absolute/path/to/extraction-models.toml` when
running the services directly. Keep credentials outside this file.

As an example, duplicate the entry headed `[openai."gpt-6-luna"]` and replace
the quoted key with the candidate's exact API model ID. Set
`reasoning_efforts`, `context_window`, `output_limit`, `capabilities`,
`pricing_basis`, `input_per_million`, `cached_input_per_million` and
`output_per_million` to its documented values. Include the documented
long-context threshold and multipliers where applicable. Then select that ID
with the appropriate stage's `_MODEL` setting. A model must support the
existing text and original-detail image input, exact counts, strict structured
output, explicit cache mode, disabled storage and disabled truncation. A new
provider requires a transport and response adapter.

| OpenAI Standard, USD per 1M tokens | Input | Cached input | Output |
| --- | ---: | ---: | ---: |
| GPT-6.1 Terra | 1.00 | 0.05 | 5.00 |
| GPT-6 Luna | 0.10 | 0.01 | 0.50 |

For both models, requests above 272,000 input tokens use 2× input and cached
input pricing and 1.5× output pricing. The current stage gates are below that
threshold. The adapter uses Standard global processing, without explicit
cache writes, regional processing, Fast, Flex or Batch API pricing. The
listed rates apply to API projects billed at the documented Standard rates.
[Terra model and pricing](https://developers.openai.com/api/docs/models/gpt-6.1-terra) ·
[Luna model and pricing](https://developers.openai.com/api/docs/models/gpt-6-luna) ·
[OpenAI token counting](https://developers.openai.com/api/docs/guides/token-counting)

## Review and operation

The equipment browser shows held and excluded equipment, extraction outcomes
and attributes. Evidence navigation opens the bound original page. Run Logs
show recognition, extraction-unit progress, provider requests and diagnostic
outcomes. The restricted Extraction Debugger shows admission and retained
audit receipts.

Live provider access requires the extraction and external-provider gates,
an OpenAI project with access to the pinned model, and private audit storage.
Compose supplies `OPENAI_API_KEY` to the API and extraction worker for
live launch and dispatch, and to the control worker for the pinned recovery
authorization check. The API receives no audit-storage credentials.

Both extraction workers need the restricted audit bucket and its lifecycle
and versioning inspection permissions. Use separate credentials with
`EXTRACTION_RESPONSE_AUDIT_WRITE_*` for the extraction worker and
`EXTRACTION_RESPONSE_AUDIT_READ_*` for the control worker. Grant
`s3:PutObject` and `s3:GetObject` to the writer on the audit receipt prefixes
so it can verify an existing receipt after an object collision. Grant only
`s3:GetObject` on those prefixes to the control worker. Neither identity
needs object deletion or permission to change bucket policies. The API and
workers must use the same deployed release and schema.

See the [production integration specification](specs/phase-6.5r-production-integration.md)
and [cutover procedure](EXTRACTION_CUTOVER.md).
