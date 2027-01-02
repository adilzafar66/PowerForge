# Phase 7 — SLD and topology extraction

## 7A · Design and evaluation scope

Status — Proposed contract for an offline prototype. The first question is whether PowerForge can recover the correct terminal connections from a single-line drawing even when tags are missing or repeated.

Start with selected pages from supported PDFs and images. Use the existing page render, available native text and Phase 6.5R recognition results when available. Record missing symbols and unmatched recognition results separately. Manual document type is optional. Phase 6.6 format extensions can proceed independently.

## Output for one drawing

1. Record revision, source version, page, render dimensions, rotation and extraction version. Locate each symbol, tag and connection trace in the same page coordinate system. Keep the transform back to the source.
2. Give each depicted occurrence a local ID, equipment type candidate, observed tag and evidence regions. Link to a recognition result only with supporting evidence. Repeated tags alone never collapse occurrences.
3. Use the [terminal profiles](../TOPOLOGY.md#code-owned-terminal-profiles) for candidate endpoints. Preserve unresolved terminal roles explicitly. Represent a physical bus as BUS equipment and a pure junction as an electrical node.
4. For each proposed connection, retain both endpoint references, connection kind, supporting trace, and any ambiguity or competing interpretation. Default to undirected. Keep a drawn switch’s open or closed state separate from its external wiring.
5. Keep unresolved off-page references, ambiguous crossings and uncertain labels available for review. A line crossing alone is insufficient evidence of a junction. Distinguish power conductors from control lines, leaders and enclosure boundaries using the drawing legend.

Phase 7 produces evidence-backed proposals only. Phase 8 can use neighboring equipment to resolve physical identity across sources. Phase 9 compares conflicting claims. No automatic writes to canonical equipment, terminals, connections or verified values.

## Worked acceptance case

A bus feeds breaker CB-1, followed by cable C-1 and transformer TX-1. The drawing establishes the terminal roles below.

| Endpoint A | Endpoint B |
| --- | --- |
| BUS-1.BUS | CB-1.INPUT |
| CB-1.OUTPUT | C-1.END_A |
| C-1.END_B | TX-1.PRIMARY |

Expect four occurrences and three external connections. C-1 is equipment. Do not add a direct breaker-to-transformer connection. If the cable ends lack distinguishing labels, accept a consistent reversal of END_A and END_B. A second feeder crossing the cable without a junction must remain separate.

## 7B · First offline experiment

Build a small, manually labelled fixture set covering the worked feeder, a tapped bus, connected and unconnected crossings, an open tie, a double-throw switch, repeated tags and an off-page continuation. Include vector and scanned examples where available. Keep reference answers separate from extraction inputs.

Compare topology with supplied symbol locations against topology with recognition results. Report occurrence recall, tag association accuracy, terminal-pair precision and recall, false joins, missed branches and unresolved cases. Match endpoints under undirected reversal and preserve parallel edge counts. Count unresolved expected connections as misses for recall. Reject dangling references, self-connections and invalid known terminal roles.

Inspect errors page by page before choosing a production approach. Later work covers multi-page tracing, persistence, review UI and integration. Preserve existing extraction behavior throughout.
