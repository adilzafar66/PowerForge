# PowerForge

Engineering data extraction platform. Electrical engineers upload project documents; PowerForge extracts structured electrical information, reconciles it across sources, and produces a centralized, traceable engineering model. The engineer remains the final authority.

**Current implemented phase:** Phase 6.5R — Unified document extraction. I.7G.3 completes the offline cleanup and verification pass.

Implementation status is authoritative in [docs/PROJECT_STATUS.md](docs/PROJECT_STATUS.md). Intended future scope lives in [docs/ROADMAP.md](docs/ROADMAP.md), preserving Phase 0–13 numbering. Do not treat chat history as the source of truth.

Engineers can create projects and revisions, upload PDF and image documents to a revision (stored unchanged in S3-compatible storage, MinIO locally), classify and edit them, remove and restore them per revision, reuse a document from another revision, and have new revisions inherit the previous revision's documents without copying files; see [ADR-004](decisions/ADR-004-document-storage-and-revision-inheritance.md). Phase 3 renders each immutable document into stable pages, an analysis image, a thumbnail, and native PDF text when the page already has a text layer. Phase 4 suggests a document type after that processing completes, and an engineer accepts it or keeps the confirmed type. It does not run OCR, extract equipment, or integrate ETAP/SKM/EasyPower. Phase 0 setup notes remain in [docs/PHASE0_HANDOFF.md](docs/PHASE0_HANDOFF.md).

The Engineering Model supports revision-scoped equipment, attributes and topology. Documents supports two-stage extraction with automatic equipment routing, Strategy D batching, reviewable evidence and an authorized spending ceiling. See [Engineering Model](docs/ENGINEERING_MODEL.md) and [Extraction](docs/EXTRACTION.md).

When you run Compose, uploads go from the browser to the API, so `CORS_ORIGINS` must include the origin you open the web app from, and signed download links use `S3_PUBLIC_ENDPOINT_URL` (`http://localhost:9000`); see [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md#phase-2-configuration-document-storage).

## Quick start

For extraction setup, see [Extraction](docs/EXTRACTION.md). Older development databases may require the [document-only cutover](docs/EXTRACTION_CUTOVER.md).

**Docker Compose** (PostgreSQL, Redis, MinIO, API, workers, web):

```bash
docker compose up --build
```

- Web: http://localhost:3000
- API health: http://localhost:8000/health
- API ready: http://localhost:8000/ready
- API docs: http://localhost:8000/docs

**Native development** (Python 3.12 + Node.js 22+): see [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md).

## Architecture

Start with [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). Domain documents:

- [Engineering model](docs/ENGINEERING_MODEL.md)
- [Document pipeline](docs/DOCUMENT_PIPELINE.md)
- [Extraction](docs/EXTRACTION.md)
- [Topology](docs/TOPOLOGY.md)
- [Validation](docs/VALIDATION.md)
- [Provenance](docs/PROVENANCE.md)
- [Review workflow](docs/REVIEW_WORKFLOW.md)
- [Coding standards](docs/CODING_STANDARDS.md)

Decisions: [decisions/](decisions/).

## Layout

```
apps/web                  Next.js UI
services/api              FastAPI
services/document-worker  Celery (`document_processing` queue)
services/extraction-worker
services/validation-worker
packages/*                Domain packages (no AI vendor SDKs in the engineering model)
docs/specs/               Product and per-phase implementation specifications
database/                 Alembic migrations
```
