# PowerForge Design Reference v2

**UI/UX design specification and architecture record**  
**Status:** Approved design baseline. Production implementation is separate.  
**Scope:** Application-wide visual system and workspace interaction design, including the Phase 6R Documents workflow.

## Contents

1. [Purpose and authority](#1-purpose-and-authority)
2. [Design principles](#2-design-principles)
3. [Application shell and navigation](#3-application-shell-and-navigation)
4. [Visual design system](#4-visual-design-system)
5. [Shared components and interaction patterns](#5-shared-components-and-interaction-patterns)
6. [UI architecture and asynchronous state](#6-ui-architecture-and-asynchronous-state)
7. [Workspace specifications](#7-workspace-specifications)
8. [Documents register and inspector](#8-documents-register-and-inspector)
9. [AI extraction lifecycle](#9-ai-extraction-lifecycle)
10. [Document viewer and evidence browser](#10-document-viewer-and-evidence-browser)
11. [Engineering data integrity](#11-engineering-data-integrity)
12. [Accessibility, responsiveness and motion](#12-accessibility-responsiveness-and-motion)
13. [Reference assets and validation](#13-reference-assets-and-validation)

## 1. Purpose and authority

This reference defines how PowerForge's engineering workspaces should look and behave. It is a design specification, not a production API contract or an executable engineering model. The approved interactive HTML files are the primary visual and layout specimens; this document defines the durable design rules, semantics and interaction requirements that are not always visible in a static screen.

| Authority | Governs |
| --- | --- |
| Current application repository, backend contracts and engineering architecture | Functional capabilities, domain rules, access control, routes, persistence, validation and actual data |
| This specification and the approved v2 HTML prototypes | Intended interaction model, screen composition, visible controls, layout and visual states |
| Matching preview images and semantic token/control assets | Visual comparison, styling and component details |
| Approved Figma Option A ([App Shell and Equipment List](https://www.figma.com/design/YEcVV661Evf26gqMgrolCk?node-id=2-34)) | Supplementary visual context only where consistent with this reference |

Production should match the approved prototypes as closely as reasonably possible: structure, order, widths, proportions, spacing, typography hierarchy, alignment, colors, borders and controls. Do not independently add, remove, rearrange or restyle visible elements. Necessary deviations for real data, backend limitations, accessibility, permissions, responsiveness or unavoidable technical constraints must be minimal and documented. Conflicts between an approved interaction and available functionality must be resolved explicitly, not hidden by mock behavior.

Retain the application's existing font family. The prototype font choices illustrate hierarchy and density, not a font migration. Implementation may freely choose maintainable React/Next.js component boundaries, hooks, routing integration, data-fetching and state-management techniques consistent with the repository.

All sample data, drawings, local progress controls, simulated storage, and prototype navigation are illustrative. They are not production code or evidence of completed engineering work. Implementation-specific requirements belong in [CODEX_HANDOFF.md](CODEX_HANDOFF.md); a version-to-version change record, when maintained, belongs in `CHANGELOG.md`, not this specification.

## 2. Design principles

- Prioritize engineering information, compact readable layouts and predictable interactions over decorative UI.
- Preserve the user's project, revision, document and inspection context. Prefer a list with contextual inspection to needless navigation.
- Give each action a clear purpose and one obvious location; use progressive disclosure for secondary and technical details.
- Separate the user's intent from execution mechanics. Show meaningful states and recovery actions without exposing unnecessary orchestration internals.
- Treat server-confirmed state as authoritative. Never imply a write, extraction, approval or verification has succeeded before confirmation.
- Preserve useful prior results during refresh, processing, and recoverable failure, with accurate status and provenance.
- Clearly distinguish observations and proposed attributes from canonical equipment, reconciled values and engineer-verified facts.

## 3. Application shell and navigation

The persistent desktop shell uses a 236 px navigation sidebar and a contextual header with breadcrumbs. Keep workspaces scoped to their project and revision. Do not repeat the breadcrumb as a decorative uppercase route label above the main heading.

| Navigation group | Destinations |
| --- | --- |
| General | Projects |
| Project | Overview; Revisions |
| Current Revision | Revision label and selector; Documents; Engineering Model (Equipment, Topology) |
| Footer | System Status |

The revision label opens Revision Overview; its adjacent chevron opens the revision switcher. A revision switch changes route, context and query identity. Stable identifiers, rather than display names, identify resources. Preserve direct links to supported screens, selected objects and historical results. A condensed navigation treatment must retain accessible names, context and wayfinding; do not expose nonimplemented future workspaces as active destinations.

Documents is the revision-scoped register. The dedicated document viewer opens a source document from that register; it is not a second Documents main page. Run Logs lives within the document viewer, not in a separate global extraction workspace.

## 4. Visual design system

### 4.1 Semantic palette

Centralize tokens in the application theme/CSS variables. Use semantic roles instead of scattered literal colors. The reference asset `design-tokens.css` defines the shared baseline.

| Token | Value | Use |
| --- | --- | --- |
| `--pf-canvas` | `#F6F8FA` | Page canvas |
| `--pf-surface`, `--pf-sidebar` | `#FFFFFF` | Cards, panels and navigation |
| `--pf-border` | `#DBE3EA` | Dividers, borders and field boundaries |
| `--pf-soft` | `#F0F3F6` | Nested controls, headers and quiet surfaces |
| `--pf-text-primary` | `#182638` | Titles and values |
| `--pf-text-secondary` | `#526477` | Secondary labels and metadata |
| `--pf-text-tertiary` | `#8597A8` | Subtle metadata only where contrast permits |
| `--pf-action` | `#24557A` | Primary actions and selection |
| `--pf-action-hover` | `#193E5B` | Primary-action hover |
| `--pf-action-tint` | `#E6EEF4` | Active navigation and selected options |
| `--pf-option-hover` | `#F5F8FA` | Unselected select option highlight |
| `--pf-option-selected-hover` | `#D6E3ED` | Selected option pointer hover |
| `--pf-positive`, `--pf-positive-tint` | `#0F766E`, `#E9F6F2` | Positive/active status |
| `--pf-warning`, `--pf-warning-tint` | `#8D621D`, `#FFF4DD` | Review/caution |
| `--pf-danger`, `--pf-danger-tint` | `#AA3541`, `#FFF0F1` | Error/destructive state |
| `--pf-ring` | `#4F86AF` | Keyboard focus indication |

Semantic colors are paired with readable status labels, not used as the sole signal. Test contrast for actual text sizes and surfaces; tertiary text is not the default for field labels or body text.

### 4.2 Typography and density

| Foundation | Reference |
| --- | --- |
| Font | Existing production family; illustrative HTML uses Instrument Sans/Inter and, where applicable, JetBrains Mono |
| Body | 13–14 px |
| Main workbench heading | Approximately 29 px |
| Section heading | 17–18 px; compact sidebar/card headings follow their specimens |
| Table text | 12–13 px |
| Spacing scale | 4, 8, 12, 16, 24, 32 px |
| Default controls | Approximately 40 px; compact variants as shown in workspaces |
| Register rows | Approximately 48–60 px, expandable for multi-line status |
| Desktop navigation | 236 px |
| Corner radii | Small 7 px, medium 9 px, large 12 px; control-specific radii below |
| Elevation | Quiet borders; minimal shadows, primarily floating overlays |

Use aligned values, restrained weight changes, consistent row separators and meaningful whitespace. Preserve the document canvas as the primary visual surface in the viewer. Inspector widths and responsive adjustments follow the corresponding HTML specimens rather than imposing a uniform width on every workspace.

## 5. Shared components and interaction patterns

### 5.1 Controls and status

- **Buttons:** primary, secondary/outline, ghost and danger; default and small variants. One strongest action per context. Provide visible focus, disabled and pending states; avoid duplicate submission and decorative gradients.
- **Status badges:** use separate lifecycle, processing, classification, extraction, information, verification and origin semantics. A lifecycle or job status is not engineering approval. Keep ordinary values unbadged; emphasize actionable uncertainty, error or state changes.
- **Fields:** associated labels, helper text, units, required/error state, and appropriate input type. Numeric engineering drafts preserve exact decimal strings. Do not silently convert, round or substitute enum values.
- **Tables:** compact headings, consistent padding and hover/selected/focus treatments; clickable rows with keyboard equivalents, contextual menus for distinct actions, clear truncation and overflow behavior. Do not add a redundant View action when row activation already opens details.
- **Filters:** visible search/scope and compact advanced-filter disclosure, with active-filter indication, clear/reset action and a distinct no-matches state. Retain meaningful selection across filtering where specified.

### 5.2 Themed select and checkbox

Selects use a white closed control, 8 px radius, cool-gray 1 px border, dark text, subtle chevron and approximately 40 px default minimum height. The open menu uses a matching floating surface, quiet shadow, 10 px radius, scrollable options and approximately 6 px row radii. Selection is indicated by a checkmark, blue tint and stronger weight. Use an accessible maintained select primitive rather than copying the demo implementation.

| Option state | Background | Text |
| --- | --- | --- |
| Unselected, resting | `#FFFFFF` | `#182638` |
| Unselected, pointer hover or keyboard active | `#F5F8FA` | `#182638` |
| Selected, resting | `#E6EEF4` | `#24557A` |
| Selected, pointer hover | `#D6E3ED` | `#24557A` |
| Disabled | No new hover effect | Muted |

Keyboard navigation changes the active option, not the committed value. Opening the menu retains the selected tint; simply moving focus to the selected option does not replace it with the darker hover color. Selected checkmark persists while other options are highlighted. Use 150 ms transitions unless reduced motion is requested. Support pointer, touch, Tab, arrows, Home/End, Enter/Space, Escape, typeahead, disabled options, viewport collision and correct overlay stacking. Keep scalar/string values and registry semantics intact.

Checkboxes are themed 18 px rounded squares with neutral border, white resting surface, dark blue checked fill and white checkmark. Provide mixed/indeterminate, disabled, focus, error and labelled hit-area states. Indeterminate is a presentation state, not a new stored boolean value.

### 5.3 Inspection, editing and dialogs

A **QuickInspector** is a nonmodal contextual pane; keep the surrounding list usable and its filters, selection and scroll intact. On narrower screens an overlay presentation may be necessary; use accessibility semantics appropriate to actual modality. A dedicated editor or **EditSheet** owns a local draft. Save only through explicit actions and server-confirmed outcomes. Preserve dirty drafts through background updates; guard leaving via close, sidebar, breadcrumbs, browser Back or selection changes. Avoid repeated confirmation loops.

Use **ConfirmDialog** for impactful/destructive actions and for acknowledgements required by the backend. Modal dialogs trap focus, support Escape when safe, restore focus to their trigger, and preserve visible Save/Cancel actions. Nonmodal panes must not claim `aria-modal=true`.

Use transient toast/notice feedback for acknowledgements and persistent inline actionable errors. Do not rely on a toast alone for a failed job or a recoverable form error. Announce important status changes accessibly. Distinguish an initial-load skeleton, action-level spinner and measurable background progress; never fabricate progress from a timer.

## 6. UI architecture and asynchronous state

### 6.1 State ownership

- Server state owns resource identity, current data, eligibility, job progress, permissions, provenance and mutation outcomes. The client owns transient view state, filters, expansion, selection, scroll and isolated local drafts.
- Reuse the application's established query/cache infrastructure and shared UI primitives. Scope stable query keys by project/revision/document/run and relevant source identity and filters. Avoid introducing competing caches.
- On confirmed mutation, invalidate/refetch affected data rather than reloading the entire page. Equipment changes may affect terminals and connections; topology changes may affect owning equipment views; project/revision metadata affects selectors and headers; document mutations affect rows, source artifacts, classification, run logs and evidence.
- Reject stale responses from a previous route, revision, source or selection. A refetch must not replace an unsaved draft. Only safe, reversible UI-only changes may be optimistic; consequential engineering writes and lifecycle operations must wait for server confirmation.

### 6.2 Request-state contract

| State | Presentation and behavior |
| --- | --- |
| Initial load | Skeleton inside the stable shell |
| Success | Stable real data |
| Background refresh | Small refresh indication, existing content remains usable |
| Initial error | Inline explanation and Retry |
| Refresh error | Last known data with explicit warning and recovery |
| Empty dataset | Contextual empty state and permitted next action |
| No matching results | Clear filters or change search; distinguish from empty dataset |
| Mutation pending | Keep draft visible; disable duplicate action |
| Mutation success | Confirmed response, targeted refresh, appropriate acknowledgement |
| Mutation failure | Preserve draft and existing data; field or inline backend error |
| Read-only/ineligible | Inspection remains available where authorized; suppress or disable writes with meaningful explanation |

### 6.3 Jobs and synchronization

Use bounded polling or the established reactive mechanism for active processing, classification and extraction work. Stop or reduce polling in terminal states; handle visibility, backoff, stale worker recovery and manual refresh. Choose intervals based on actual load and requirements, not prototype timing. Synchronize the register, inspector and viewer from authoritative responses. The API decides retry eligibility and completion; a partial result remains distinguishable from a complete result. Do not introduce a transport or background-job architecture merely to reproduce a visual design.

## 7. Workspace specifications

### 7.1 Projects

The Projects list is searchable and filterable by lifecycle state, with compact rows and direct navigation. The single canonical Project Overview is in `prototypes/powerforge-projects-prototype.html#project/p1`: Project Information and contextual Edit/lifecycle controls first, followed by current work, active revision information, metrics and clickable revision history. Avoid duplicating the overview or its active-revision card.

Create project supports project number/name, optional client, address, scope, description and engineers, plus optional initial revision details. Project number is immutable after creation. Edit project presents permitted metadata and protects unsaved changes. Initial revision creation is a distinct outcome: if the project succeeds but its initial revision fails, retain the created project and offer recovery. Lifecycle actions use server-authorized transitions and meaningful confirmation, pending and error states; no automatic inferred activation or restoration status.

### 7.2 Revisions

Revisions is a project-level list, with search, lifecycle filters and ancestry, and clickable/keyboard-accessible rows without an Actions/View column. Revision Overview is distinct from Project Overview and the working revision workspaces; it exposes revision information, ancestry, inheritance and current-work navigation. The revision prototype links to the canonical Project Overview.

Create revision supports identifier, description, optional base revision, independent carry-forward flags for documents and engineering model, and optional activation. Follow server eligibility for all options. The Revision Information card has its Edit action at the top right; its compact body uses the specified 8 px top padding. Edit permitted identifier, description and manual engineering settings, maintaining stable IDs and exact decimal values. System frequency and phase count are manual settings; never populate them from document extraction. Renames refresh all contextual labels. Lifecycle, ancestry and inheritance are not silently changed by metadata editing.

Activation is deliberate and confirmed, with authoritative eligibility and resulting supersession of the former active revision. Read-only constraints for historical revisions and project states are determined by the actual operation's policy, not solely by a label. Distinguish descriptive metadata permissions from engineering-model mutability.

### 7.3 Engineering Model — Equipment

The equipment register opens nonmodal Quick Details on row selection. Preserve list and filter context. Quick Details leads to a dedicated URL-addressable Full Editor with General, Attributes and Terminals sections sharing one draft/save transaction. Compact attribute rows must support the registry's full types, units, precision, information state, notes, origin, verification, critical/required hints and enum metadata, including cases not depicted by the specimen. Do not lose information merely to simplify display.

Terminal management follows equipment profiles and server-owned constraints. Canonical equipment writes are atomic where the domain requires it; preserve inherited/lifecycle information, terminal reconciliation and soft removal. Evidence observations in Documents are not equipment records and are not editable through this canonical equipment editor.

### 7.4 Engineering Model — Topology

Show Nodes and Connections on one revision-scoped screen, with compact searchable/filterable tables, shared Active/Removed/All lifecycle filter and contextual nonmodal inspector. Right-side forms manage standalone electrical nodes and connections. Equipment terminals are normally profile-generated; custom terminals are managed through the owning Equipment workspace. Managed terminals do not expose independent changes to kind, ownership, key or lifecycle; labels may be editable where allowed.

Connections expose permitted endpoints, kind (`ELECTRICAL`, `GROUNDING`, `OTHER`), direction (`UNDIRECTED`, `NOMINAL_FROM_TO`), phase text and optional positive nominal voltage with server-owned conversion to kV. Preserve exact decimals. Parallel connections are permitted; self-links are not. Creation, rewiring and restoration require active endpoints. Node removal soft-removes active incident connections; restoring a node does not restore those connections automatically. Explain consequential effects and preserve read-only inspection. No graph editor, topology inference or new engineering schema is implied by this reference.

### 7.5 System Status

System Status remains a secondary utility destination. Retain the established production capabilities and shared visual system; this reference does not introduce a new status dashboard or redesign the extraction debugger.

## 8. Documents register and inspector

### 8.1 Register

The revision-scoped Documents workspace is the primary entry point for managing source documents. Keep the existing search by filename, number and description; All, Needs Review, Issues and Removed quick views; upload and reuse actions; row inspection; distinct contextual actions (view pages, download/original, remove/restore). Maintain classification suggestion review and explicit acceptance; do not automatically accept AI-suggested types. Preserve metadata editing, source processing retry and revision read-only behavior.

Advanced Filters includes document type, origin, processing, AI classification and AI extraction status. The extraction column separates execution status from successful page coverage. Do not create another permanent set of extraction quick-view tabs. Include extraction failures in relevant issue summaries according to authoritative status.

Coverage must be explicit: **3/5 document pages** means three successfully processed pages of a five-page document for the displayed run; **3/4 requested pages succeeded** means a partial outcome for that run's four requested pages. A completed one-page selection in a 28-page document is a successful selected-page run, not completion of all 28 pages. Use run/source-specific denominators and labels. Never silently union coverage across historical runs or imply exhaustive equipment/attribute recognition. During active work display selected-page progress; distinguish it from previous usable result coverage.

### 8.2 Bulk selection

Checkboxes select documents without opening the row inspector. The header checkbox selects eligible visible rows with a mixed state when applicable; a separate select-all-eligible action may span filters. Preserve checked IDs across filters; show total selected, hidden selected and newly ineligible counts with clear selection. Do not silently process hidden documents or drop ineligible items. The start dialog explicitly identifies excluded documents/reasons and the actual selection being authorized. Clear incompatible selection on revision/context change. The server supplies final eligibility and limits.

### 8.3 Document inspector

Use the established contextual document details panel, with document metadata, source processing, classification, explicit suggestion actions and document lifecycle controls. Consolidate extraction into a single **AI Extraction** section. Display state-dependent information rather than repeating job and preparation details across sections.

| State | Summary and actions |
| --- | --- |
| Not extracted | Start/Run extraction if eligible |
| Queued / preparing / running | Current status, selected-page progress, recognition and attribute counters where applicable, Cancel extraction, Run Logs |
| Completed | Run-specific coverage, equipment/attribute counts, latest run date, View results, Run Logs |
| Partially completed / failed | Failed pages or actionable reason, available result context, Retry if eligible, Run Logs; fresh extraction available when eligible |
| Cancelled / blocked | Accurate outcome, previous results if available, permitted recovery |

When a rerun is active or fails, distinguish previous usable result counts/date from current operation progress. Preserve access to earlier results. Keep technical run IDs, detailed attempts and historical lists out of the compact inspector. Do not add a second Engineering/Tables summary, saved-operation selector or operation modal.

## 9. AI extraction lifecycle

### 9.1 Start extraction

Use one single-screen **Start extraction** dialog from the register, inspector or viewer. It handles one document or a batch; opening it from the viewer must keep the viewer in place. Show actual documents and source/page availability, excluded selections, page range input, All pages shortcut, and explicit mode: **Extract / reuse compatible results** (`ensure`) or **Re-extract (new run)** (`reextract`). Use a fixed single-page range for one-page sources. For multi-page sources, accept explicit numbers/ranges (e.g. `1, 4–6`); validate ascending ranges, no duplicates, positive in-bounds pages and operation limits. A limited initial selection for a large document must be clearly disclosed. All pages is explicit and must not bypass limits or silently truncate the selection.

Source preparation is automatic. Use a live server-generated preview reflecting the actual selection, reusable source work, capacity/eligibility and planned processing. Revalidate after changes and on expiry; make changed plans explicit. Display required external AI processing consent with meaningful scope and verification caveat. Enable the final Start extraction action only for an eligible, reviewed selection with valid consent. Do not expose force OCR or separate Engineering/Table extraction profiles as routine controls. Preserve supported internal preparation behavior.

### 9.2 Progress and execution

A document operation can be queued or preparing before a run exists. Its page-level extraction has two stages: **Equipment recognition** and **Attribute extraction**. Represent one document run with two stages, not independent run families. Present progress inline in the inspector and Run Logs, with selected-page total, pages finished and stage-specific counters; successful no-equipment pages are valid outcomes, and attribute extraction may correctly be skipped when no eligible attributes exist. Do not equate a skip with failure or invent progress. Derive counters and statuses from authoritative work-unit outcomes. Preparation failures must remain visible even when no extraction run was created.

For an active multi-document operation, show a compact **Batch extraction** summary above the register with aggregate document/page progress and an explicitly scoped **Cancel batch** action. Single-document status stays in that document's inspector/Run Logs. No separate operation monitor, View operation button or Operation details link is required.

### 9.3 Recovery and cancellation

| User action | Intent |
| --- | --- |
| Retry | Finish eligible unsuccessful work on the existing operation/run; retain successful stages and pinned sources |
| Re-extract | Explicit fresh extraction with the original run's page range prefilled and editable |
| Run extraction | Open the standard dialog for a new extraction intent |
| Cancel extraction | Stop remaining work for this document only, even within a batch |
| Cancel batch | Stop remaining work across the explicitly identified batch |

Retry is the preferred recovery action for partial or failed work, including preparation failure where supported. The backend selects eligible work and honors dependencies; successful recognition is reused if only attributes failed. Show Retry only when authorized and eligible; preserve any required acknowledgement of unknown earlier provider outcome and possible additional charge. Never silently start a fresh extraction when Retry is unavailable. Re-extract remains inside finished Run details, opens the standard dialog with previous selection prefilled, and allows All pages or manual ranges; no separate failed-page re-extraction action or competing recovery menus.

Document cancellation must never accidentally cancel other documents in a batch. Confirm scope and communicate that previously published results remain accessible; already-dispatched work may still incur charges. Show pending/cancellation outcome only from the backend. The intended design covers queued/preparing as well as admitted runs; a production capability gap must be resolved rather than representing an unsupported individual cancellation as successful. The handoff defines implementation verification of these capabilities.

## 10. Document viewer and evidence browser

### 10.1 Canvas and toolbar

The source-page canvas is the central work area. Keep thumbnail rail, direct editable page number/jump, page count, zoom controls, fit page/width, pan and scroll. Use subtle labelled thumbnail/toolbar extraction-state indicators for the selected result: not extracted/not selected, extracted, no equipment, failed, not completed or cancelled as applicable. A successful empty page must not be mistaken for a failed page.

The viewer opens directly to **Equipment**. The top toolbar contains the **Equipment / Run Logs** switch and a consistently labelled **Run extraction** button. Run extraction opens the same dialog when eligible, including after partial failure; disable during an active operation, in read-only context or when ineligible. Never change its label to View Run Logs. Metadata is available in the Documents inspector, not a duplicate Document details mode in this viewer.

The right sidebar can be resized from its left edge, including a keyboard-accessible separator, or collapsed via one toggle. Selecting either toolbar tab reopens it. Preserve the prototype's default width and responsive treatment; do not allow the panel to make the canvas or required controls unusable.

### 10.2 Equipment sidebar hierarchy

Use one header followed by controls in this order:

1. **Equipment observations**.
2. Caption: **Page-local results · Not engineer-verified**.
3. Counts on a separate line: e.g. **4 equipment · 19 attributes**.
4. **All pages / Current page** scope switch.
5. Search row (**Search tag, attribute or value…**) with **Filters** beside it; expandable filter controls immediately below when open.
6. Equipment-type groups, matching observations and incremental loading.

Search operates within the selected run and page scope. Match observation name/tag/type and relevant attribute names, values, conditions and source expressions. Provide the approved equipment-type and attribute review/origin/ownership filters; clear filters and indicate active criteria. Group by type for browsing only. Untagged observations on different pages stay distinct; do not invent a tag. Provide matching unassigned claims without counting them as equipment. Use a drill-down detail view, not a long expanded attribute list for every item. Preserve scalability through pagination/incremental loading and accessible loading/empty/error states.

**Count semantics:** Total equipment is the number of actual page-local equipment observations in the selected run, excluding the unassigned group. The matching equipment count reflects scope/search/filters across all matching items, independent of pagination. When constrained, show e.g. `2 of 4 equipment · 10 attributes`. The attribute count is the number of distinct assertions belonging to matching items, including matching unassigned assertions; shared assertions are counted once even when associated with multiple observations. It is not a count of matching search-text occurrences or visible loaded rows. If global totals cannot be obtained from current APIs, do not represent a loaded subset as an exact total.

### 10.3 Observation and attribute detail

Use a compact detail panel with back-to-equipment navigation, type/page/tag context, attribute rows and an optional locate-equipment action when a source region is available. Show the registry attribute name, value and unit or unresolved source expression. Conditions that materially qualify a value stay visible. Group multiple assertions for the same registry attribute within an observation, preserving each conditional/alternative value and independently selectable evidence. Do not reconcile conflicting values or collapse distinct observations into canonical assets.

Expose inferred/calculated origin with a subtle indication and material unresolved/ownership warnings. Ordinary normalized values need no repetitive normalized badge. Selected assertion reveals its original expression and evidence; disclose calculation inputs, rationale, ownership, corroboration, technical details and source binding progressively. Preserve dispositions and uncertainty (specified, provisional, alternative, requested modification, review comment where represented); don't present alternative or uncertain claims as established values. Shared, uncertain and unassigned claims remain accessible and honestly labelled. Normalization is not verification.

Selecting an assertion locates its reported source page and region; multiple regions have compact sequential navigation. Preserve page/zoom/pan whenever possible, scrolling only as necessary to reveal a selected region. Page-only or unresolved evidence must not receive invented bounding boxes. Approximate regions are reported evidence, not proof of exact grounding; deterministic corroboration and engineering verification are separate states. Bind evidence to the exact run/source artifact, not a newer page image that happens to look similar.

### 10.4 Run Logs

Header: **Extraction runs**. Caption: **Monitor progress and review previous runs**. Run count on its own line, e.g. `6 runs` or `1 active · 6 previous runs`. Count a retrying active run only once; exclude its duplicate historical entry.

At the top, show a **Current operation** card for queued/preparing/running work, with state, date, batch association when relevant, selected pages/progress, recognition and attribute counters, and Cancel extraction where allowed. Show this card even before the run is admitted. On completion transition to the finished run representation rather than retaining a separate redundant operation card. Preserve a meaningful preparation-failure or cancelled-before-admission record without inventing a run ID.

Finished cards distinguish latest finished run from prior runs and show date, status, page selection, succeeded/requested count, available equipment/attribute counts, failed pages or reason, View results when available, and Retry when eligible. A clean empty successful result is not a failed run; make its outcome inspectable. Under **Run details**, reveal stage counts and pinned source, plus Re-extract when eligible; place run/operation identifiers and technical diagnostics inside further disclosure. Do not expose a separate operation details dialog. Diagnostics/debugger remain distinct technical tools.

View results selects that run's own evidence and source snapshot. A contextual previous-run notice identifies date, page selection and source, with View latest to return to the current result. When new work is in progress, failed or cancelled, clearly label the available previous results; do not silently change the selected historical run or blend runs together.

### 10.5 Context preservation

Switching Equipment/Run Logs preserves selected run, search, page scope, filters, expanded types, pagination, selected observation and attribute, selected evidence region, and each tab's independent scroll position. Preserve canvas page, zoom and pan. Back from observation details returns to the corresponding list context. Keep deep links consistent with stable document/run/observation/attribute/region identities; do not resolve stale IDs against a different run. Explicitly selecting a different historical run deliberately resets the equipment browsing context and binds the correct source. Changing revision/document or losing authorization must clear incompatible state. Avoid accidental reset on background refresh.

## 11. Engineering data integrity

- Use registry types, exact decimal/string handling, units, enum/null distinctions, and server-owned normalization and validation. Preserve `NOT_POPULATED`, `MISSING` and `NOT_APPLICABLE` as distinct information states.
- Keep canonical writes, equipment/terminal/connection lifecycle, inheritance, revision activation and writable guards authoritative. Never implement model mutations from mock HTML or client-derived guesses.
- Extraction is document-scoped and source-pinned, with revision-scoped visibility. Phase 6R produces page-local recognition and registry-scoped attribute assertions, not reconciled assets. Equipment types/tags may be observed without being verified; untagged observations are legitimate.
- Distinguish `EXTRACTED`, `INFERRED` and `CALCULATED` origins; preserve source expressions, optional normalized typed values, conditions, rationale and inputs. Do not introduce raw-unmapped extraction as a normal browsing workflow. Preserve admitted unresolved assertions rather than manufacture a scalar. Individual/shared/uncertain/unassigned ownership is not proof of a canonical owner.
- Explicit document values take precedence over inferred or calculated values when resolving the same fact; preserve conflicts and their provenance for downstream handling, not UI-level consolidation.
- Identity resolution, topology inference, cross-source reconciliation, deterministic engineering validation, engineer approval and canonical publication are distinct downstream responsibilities. Do not imply that recognition grouping, extraction coverage, source highlighting or normalization performs any of them. No canonical edit/approval action in the evidence browser.
- Manual revision-wide system frequency and phase count are not extraction targets. Preserve actual source visibility, provider consent and authorization. Technical identifiers remain available for audit without crowding everyday UI.

## 12. Accessibility, responsiveness and motion

All interactive controls must be keyboard reachable with visible focus. Associate labels and errors; expose tab and selection semantics; support Left/Right/Home/End for tab navigation, appropriate Escape behavior for disclosures and menus, and accessible row actions. Use actual `dialog`/`alertdialog` semantics only for modals. Restore focus after dismissal; prevent inaccessible background interaction when modal. Use text alongside status colors and announce relevant job/error changes without flooding assistive technology.

Validate actual WCAG contrast combinations, 200% zoom, font scaling, desktop and narrower widths (1440, 1024, 768, 390 px), horizontal overflow and accessible target sizes. Keep required Save/Cancel controls visible. Preserve canvas space and permit deliberate table scrolling when engineering columns cannot reasonably fit. Responsive adaptations should retain meaningful navigation names and functions, not merely mimic an icon-only demo rail.

Hover/press transitions use approximately 150 ms; panel/dialog motion 180–220 ms. Prefer color, opacity and small transforms over layout animation that makes engineering tables jump. Respect `prefers-reduced-motion: reduce`, including select transitions. Loading and progress must remain understandable without animation. Toasts need sufficient reading time; persistent failure details remain inline.

## 13. Reference assets and validation

### 13.1 Package map

| Workspace / specimen | Reference path |
| --- | --- |
| Prototype gallery | `index.html` |
| Projects list and unified Project Overview | `prototypes/powerforge-projects-prototype.html` |
| Revisions / Revision Overview | `prototypes/powerforge-project-revisions-prototype.html` |
| Documents register and inspector | `prototypes/powerforge-documents-prototype.html` |
| Document viewer, Equipment and Run Logs | `prototypes/powerforge-document-evidence-prototype.html` |
| Engineering Model Equipment | `prototypes/powerforge-equipment-prototype.html` |
| Engineering Model Topology | `prototypes/powerforge-topology-prototype.html` |
| Shared design system specimens | `prototypes/powerforge-design-system-prototype.html` |
| Tokens and selection control examples | `design-tokens.css`, `assets/powerforge-controls.css`, `assets/powerforge-controls.js` |
| Matching images and prototype tests | `previews/`, `qa/` |

Open the gallery in a desktop browser. The standalone HTML files require no application build or backend. For linked Documents/viewer simulations and shared local browser storage, serve the reference directory from a common local HTTP origin (e.g. `python3 -m http.server 8765`, then open `http://localhost:8765/index.html`). Keep relative file paths intact. Prototype test scripts use Python Playwright/Chromium where provided; browser-specific setup is a test concern, not a product requirement. All fixture IDs, sample counts, example page limits, drawings and simulated state changes are illustrative. Real limits, data, provider behavior and permissions come from production.

### 13.2 Review and acceptance

The shared design-system specimen demonstrates Foundations, Components, API & Jobs, Feedback & Forms, Motion & Accessibility, and Selects & Checkboxes. Review the real application against these states as well as the workspace layouts.

Validate the complete document flow: intentional subset versus partial failure; hidden/ineligible bulk selections; start dialog preview and consent; queued/preparation/recognition/attribute progress; Retry preserving successful stages; explicit new extraction; individual versus batch cancellation; previous results and historical source binding; dynamic counts independent of pagination; conditional/shared/uncertain/unassigned evidence; page and region navigation; tab/list context preservation; read-only and error outcomes. Confirm actual linked navigation rather than only isolated page rendering. No visual prototype test substitutes for production API, security, engineering or accessibility tests.

The integrated v2 package must use the approved HTML and matching preview assets. The production implementation checklist and any capability gaps are tracked separately in the handoff.
