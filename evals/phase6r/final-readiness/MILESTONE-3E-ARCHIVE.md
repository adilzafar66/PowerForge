# Phase 6R history and reproducibility policy

Use existing Git history as the committed archive. Remove obsolete files from the current tree after transferring their significant conclusions and resolving active consumers. The future checkout needs no parallel archive directory or copies of old prompts, reports, annotations, dispatch scripts or results. The original per-cohort Git tree references remain in the 3E.1 inventory committed at `ab8761388e68b895b18845b8221f42c4d54f2523`.

Three maintained reports replace the scattered research navigation.

- [Experimental history and decisions](../../../docs/PHASE6R_EXPERIMENTS.md) covers tested, adopted, rejected and deferred approaches with date-independent commit and path locators.
- [Engineering evaluation and qualification](../../../docs/PHASE6R_ENGINEERING_QUALIFICATION.md) preserves original thresholds, material engineering outcomes, per-cohort denominators, uncertainty, failed gates and qualification limitations.
- [Performance and operating cost](../../../docs/PHASE6R_PERFORMANCE.md) preserves comparable throughput, publication success, overlap, recovery delay, latency, tokens, reservations and historical estimates.

The retained current-candidate request pins enable 3F checks. Historical candidate pins, trial matrices, campaign entry points, result joins and manifests are fetched from their exact Git tree. An archive entry needs its original commit and paths for code/report/manifests, the pinned runtime commit, source and prerequisite digests, response hashes, scoring logic and applicable scope restrictions. Use `git show <commit>:<path>` and isolated checkouts. Replay existing results offline with network dispatch disabled. Check exact provider bodies where all required originals remain available. An operationally approved clone of the historical toolchain can use existing no-network mock dispatch to verify settlement. Missing or expired originals remain documented as unavailable. Git alone cannot reproduce private raster or exact audit inputs.

## Protected local assets

Retain unique or sole known copies of authorized source PDFs, selected analysis and provider rasters, responses, annotations unavailable in Git, restricted overlays, original ledgers and audit exports. A read-only SHA-256 and size scan within each private root counted 17,373 regular files under private extraction, representing 2,801 distinct byte sequences. The 14,572 repeated copies account for 199,752,545 logical bytes (190.5 MiB). Private spatial has 218 files, 142 distinct byte sequences and 809,233 repeated logical bytes. Private classification had one file. These are upper bounds on duplicate byte occurrences. Two identical payloads can still satisfy different paths, access controls, expiry terms or request/audit references. An object should only leave local storage after checking its role and proving its canonical copy can satisfy those bindings. Public inventory contains aggregate counts only.

Determine local disposition in a restricted allowlist separate from the tracked plan.

| Category | Required disposition and proof |
| --- | --- |
| Unique protected material or only intact binding | Retain under original access and lifecycle policy. Verify identity, exact readback, ordered page/request/prerequisite/response joins, reader permissions and restore proof. No relocation before permission. |
| Same byte content across multiple private work products | Candidate to remove only if the retained copy, lookup and retention support every required manifest. Include an ordinary replay from an isolated clean working directory. Keep multiple copies when rights, retention or operational bindings differ. |
| Derived screenshots, context captures, logs and replay intermediates | Review each for unique engineering/operational evidence and sensitive content. Retain final required overlays and diagnostic traces. Delete stale, reproducible intermediates only after scope approval. |
| Caches, dependencies and environments | Distinguish active development and release rehearsal installs from unneeded experiment-specific trees. Record toolchain/lockfile references, check process/build consumers, and prove clean recreation before allowing a stale environment to be removed. Keep credentials, local configuration and human-authored policy under their existing controls. |
| Docker resources | Correlate exact current container and volume IDs, mounts, networks and ownership. Named working volumes, shared resources and mixed Milestone 2/3 stores are protected. Review specific stopped/stale experiment resources only after required data has a verified restore. Engine reclaimable bytes are host-wide estimates. Blanket prune is excluded. |

The cleanup inventory commits no local paths or object IDs that reveal private files. Scoped disposal, if approved, is a separate operation with per-object reconciliation against the protected list.
