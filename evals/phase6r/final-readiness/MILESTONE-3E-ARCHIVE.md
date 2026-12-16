# Phase 6R experimental archive proposal

Consolidate Phase 6R history behind one checked-in index. Curate the key engineering findings, exact evaluation entry points and immutable references there. Original material and original paths remain addressable in their Git trees. Keep active regression material close to its tests. Keep originals subject to sharing restrictions, exact source rasters, raw provider responses, restricted visual overlays, provider settlement exports and secrets outside the public archive.

```text
evals/
  archive/
    phase6r/
      README.md                       # chronology, findings and review decisions
      index.json                      # immutable commit/path pins and replay availability
      01-architecture/                # original and superseding decisions
      02-source-and-recognition/      # spatial/OCR, recognition, assembly, multiplicity
      03-attributes-and-reconciliation/ # registry, attribute and downstream evaluations
      04-performance-and-operations/  # latency, budget, qualification and cutover evidence
      05-release/                     # approved gates, exceptions and archived release trials
  regression/
    source/                           # reusable authored fixtures and spatial scoring
    extraction/                       # reusable offline execution, request and audit checks
```

This layout is proposed. Existing paths remain available during 3E.1. After migration the active completion plan and canonical specifications should link to the archive index and current release pins. Keep architecture decisions in `decisions/` with historical status and links. For studies with several result variants, the curated entry points to all approved matrices and original reports, including failed arms, separate adjudications and any change in scope.

## Tracked archive inventory and replay boundaries

The sizes below describe the audited Git snapshot. Full commit IDs and exact counts/bytes are in the [inventory](milestone-3e-inventory.json). The path-touch commit identifies a historical tree that includes the path. Campaign input manifests and reports supply the distinct tested runtime identities. Always consult those before replay.

| Existing cohort | Size and snapshot | Findings to preserve and active dependencies | Disposition |
| --- | --- | --- | --- |
| `evals/phase6r (root files)` | 206 KiB · `57d05383` | Initial feasibility, timing, reasoning, output contract, source modality and engineering quality findings. The region replay and gold inputs are linked by historic reports. Move cross-study tooling only if a current consumer exists. | Archive study scripts and reports. Consolidate the entry index. |
| `evals/phase6r/f1a` | 4825 KiB · `0ba462bd` | Reviewed ground truth, native/OCR and table ablations, and coverage scoring. Uses installed source preparation and spatial tools. The associated six-document corpus has restricted originals. | Archive historical variants. Consolidate reusable scorers and authorized fixtures. |
| `evals/phase6r/f1b` | 229 KiB · `0ba462bd` | Reviewed occurrences, schedules, multiplicity and error categories. Used by later recognition campaign adjudication. | Archive occurrences and benchmark decisions with frozen references. |
| `evals/phase6r/f1b3` | 769 KiB · `19272e78` | A–E comparisons, schema/evidence diagnostics, reasoning studies and grouped attributes. Downstream pilots depend on original occurrence bindings. | Archive results, retained-response references and rejected approaches. |
| `evals/phase6r/f1b5` | 486 KiB · `b39c67f7` | Canonical recognition baseline, holdouts, one-shot audits and targeted prompt evaluation. Shared live driver has later imports. F1-C roadmap still records active versus deferred decisions. | Archive trials, keep roadmap pointer, isolate reusable driver safeguards. |
| `evals/phase6r/f1c1` | 147 KiB · `28710ac0` | Attribute baseline and approved objective-aligned scoring overlay. Original gold and original scores stay separate. | Archive both benchmark forms and replay rules. |
| `evals/phase6r/f1c2` | 194 KiB · `28ec0d34` | Source representation, ownership and evidence studies used by Stage 2 specification. | Archive frozen cases and findings. |
| `evals/phase6r/f1c3` | 130 KiB · `3837caa8` | Contract, prompt and admission choice and closeout. Approved production contract now resides under docs/specs. | Archive exploratory variants and keep a decision pointer. |
| `evals/phase6r/f1c4` | 235 KiB · `4f304b12` | Physical reconciliation findings, rejected manually adjudication-dependent design, and hybrid autonomous feasibility. Future reconciliation phase will need source-retrieval and reducer findings. | Archive offline and live packets and preserve the approved downstream feasibility direction. |
| `evals/phase6r/f1c4g1` | 175 KiB · `42a19dc6` | G1/G2/G2-R global recognition, including improved conditional page association and persistent omissions, grouping and localization failures. | Archive tested architecture as rejected. Preserve decision to keep page-level Stage 1. |
| `evals/phase6r/f1c4p1` | 238 KiB · `17c3493a` | P1/P2/P2-R alternative architecture screening and admission sensitivity. Original and recovery results and no-retry ledger remain distinct. | Archive replay manifests, both admission results and rejected alternatives. |
| `evals/phase6r/f1c5` | 243 KiB · `b39c67f7` | Canonical Stage 2 milestones, restricted cutover rehearsal, tested ownership, initial live screen and shared dispatch fixture. | Archive screening and prior-head rehearsal with operator runbook references. Keep reusable isolated dispatcher checks. |
| `evals/phase6r/f1c6` | 231 KiB · `758c03ec` | Scope-adjusted quality and correction campaign. Branford and Johnston County retain their historical denominator and separate scope/control report. | Archive adjudications, comparisons and original scores. |
| `evals/phase6r/f1c7` | 73 KiB · `29377d54` | Engineering conventions, evidence review and numerical reliability. Approved conventions remain referenced by current specs. | Archive experiments. Keep an active link to approved conventions and display-only precision decision. |
| `evals/phase6r/f1c8` | 189 KiB · `9381a3e5` | Final extraction screen and live API schema compatibility. Uses prior frozen references. | Archive original gate outcomes and holdout summaries. |
| `evals/phase6r/assembly` | 133 KiB · `28498a77` | Assembly review, relationship precision and recall, optional evidence, development controls. | Archive results. Current additive migrations, prompt/schema tests and Documents relationship UI remain active. |
| `evals/phase6r/assembly-screenshots` | 177 KiB · `16bf20bc` | Assembly UI verification. Report links to captured states. | Archive shareable screenshots after privacy review. Keep live browser coverage in QA. |
| `evals/phase6r/multiplicity` | 214 KiB · `6254bf2f` | Corrected assembly baseline, expanded and partial reversion trials across repeated devices, schedules and controls. | Archive matched comparisons and historical prompt pins. |
| `evals/phase6r/stage2-e1` | 1005 KiB · `97953cba` | Source review, E2 campaigns, Eaton interruption recovery, E3/E3-R disputes and adopted refined Stage 2 result. | Archive exact freeze and decisions. Keep E closeout and baseline pointer from the release record. |
| `evals/phase6r/final-readiness` | 423 KiB · `ad4821ea` | Milestones 1/2/3A–3D: live and offline engineering gates, archive overlays, exact profile and request replays, conditional skips, suite fixes and proposed exceptions. | Keep authoritative acceptance index, established fixtures and pins. Archive historical trial-specific implementation and results with preserved links. |

### Reviewed history anchors

| Original record | Exact Git commit or pinned source |
| --- | --- |
| Recognition redesign and preflight | `375b474fb9c543d776564e2586606f2448225ca6` specification, `129e42e81123aa58843b29b0d751f3bb3849ff81` completed redesign and `761bc25337f2b96664e50203d260cda64f469402` F1-B5 preflight. Each frozen run retains its own provider manifest. |
| P2 architecture screening and rejection of global recognition | `609c6cdedd3820f7659ca41d34ffd24d663f13f8` P2, `42a19dc669cf5762d7e6ad2fee3eafc33229f951` G2-R and `3837caa83b916fef0d82d053903647e8198d4230` global-recognition closeout. |
| Downstream autonomous reconciliation | `235c90f0c5329b7fcd28c3ccaffac0901313e871` corrected direction, `a427b1c91296fc31645903de77655b671c8ba199` preflight and `4f304b12bc694989e53ac526038785d8fa6c0a37` live feasibility. |
| Cutover and canonical Stage 2 engineering | `195f5d2c008bfaf3bceed589860a6713df66ce27` earlier-head rehearsal, `48e205fae4e67c85836a28a7864196a651181c6c` F1-C6 live, `9381a3e50a248f9d12b570217f46a7944fb8d67d` F1-C8 live. |
| Assembly and multiplicity | `28498a777211fd64f470f76cced74dba017ee5f0` initial assembly live screen and `6254bf2f2c24edc72fc75d0499fe7da3fec7e109` C-R comparison. Preserve the prior 90% precision and 85% recall thresholds and informational association evidence. |
| Refined Stage 2 and subsequent wording | `b39c67f748335cb4030f99e93871eea6a34b4091` E2, `a21587ca8b630bbad9fab79fc394026553c69927` E3, `a6bf22cc11fe9fca89d3cd590b1852d1ecaccb28` E3-R, `97953cba91851b103a16e41c207ccde09168d513` stage baseline adoption, `3c5f8560104382424c951e9a842bf282dac58ed1` subsequent identifier note change. See the arm pins for matched instructions, recognition prerequisites and image identity. |
| Release evidence and qualification | `2f8e41504ff4cb2d034762cb1d52a24665ceea13` matrix, `6b94be903753fdcdfa6f5efd53fe97972eacdad7` qualified runtime, `3dab7b398a8c29ae7fc910a6d640b1072b6ce9a0` qualification, `593575587bc2bf9386f4c0840aad224c3caa6c0e` evidence replay, `9d278085189100056ed567a5d651e12fb8b85105` deferral. |
| Final live trials and independent review | `aa7f1fa176afa0f0b32af81de60da36441d40e4f` 13-slot results, `44056d39e92a3a1f84120a75671082ea5529e068` original adjudication, `fe745a07516c9c86e470fcf555b23b1ad0a67fea` 3B, `00e66aafddc6bd4b89c6c7f77272a4a42b915607` 3C, `ad4821ea59eec028a5fd0d138621a76357a4c616` combined candidate and qualification. |

The execution-phase index must tie each full commit ID to its exact report and manifest paths. Preserve development and holdout labels, stage-by-stage costs and latency, repeatability denominators, raw versus admitted versus published results, and frozen thresholds alongside any later engineering sensitivity. The closeout index must retain the seven failed gate rows and quantitative limits in 3D, the targeted tag acceptance and trial LV guidance rejection, deferred assembly repeatability and localization, and the absence of broad live validation of the final combined configuration. [3D acceptance and proposed exceptions](FINAL-CANDIDATE.md)

### What an archive entry must preserve

- Study ID, decision status and authority, immutable full commits, exact repository paths, and report and manifest byte digests.
- Configuration and environment needed to reproduce the original request or offline score, including schema/catalog/profile hashes, source and prerequisite digests, renderer version, approved gold, scoring version, per-run and attempt identity and documented synthetic/held-out status.
- Benchmarks and conclusions with stage and cohort denominators, original versus revised adjudication, performance and cost assumptions, and unresolved limitations. Record whether reproducibility means metadata inspection, recorded-response replay, or exact body reconstruction. Missing or expired originals remain explicitly unavailable.
- Restricted custodian reference, source rights and retention policy in a private manifest. Keep original object keys, audit response identity, ledger settlement and source-to-result bindings there. Share only authorized case IDs, fingerprints and aggregates in the public index.

To verify a frozen study, resolve its commit and paths with `git cat-file` and `git show`, use an isolated checkout for the original code or approved test adapters, restore authorized data read-only, and run the original replay with provider dispatch disabled. Compare pins, published result joins, score and denominators to the stored result. For controlled trials reproduce positional invocation and skip behavior with a no-network provider. A normalized new score is a new result. Preserve the raw decision and original thresholds.

### Restricted storage

Use an approved access-controlled location with separate read and write roles. Keep lifecycle and retention commitments, including expiring response audits and source-specific sharing permissions. Do not extend retention or copy a restricted object to another environment without authorization. Maintain a private, integrity-checked mapping from source bytes and ordered page identities to requests, raw audited responses, normalization, adjudication and page rasters. Retain redacted public records and redact visual overlays separately. Check file/object counts and bytes, hashes, restricted restores plus negative authorization checks, and sample original request-to-audit-to-publication joins before approving any cleanup. Credentials remain in the approved secret store. An expired audit without a separately authorized verified copy is a documented limit on replay.

For future execution, inventory exact mounts and allowed paths with the custodian, mark the deletion list and protected exclusions, dry-run the operation and validate restore evidence independently. Avoid packaging the archive or private evaluation inputs into runtime images. Freeze historical dispatch adapters at their Git revisions and expose only reusable mock/replay utilities in the active workflow. Leave the canonical operator audit/export path available.
