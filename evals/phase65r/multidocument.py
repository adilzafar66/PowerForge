"""R1.3H.4 request construction and sequential, content-bound evaluation."""

import argparse
import json
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from time import monotonic

from powerforge_extraction.identities import canonical_json, identity_hash

from .attribute_supplement_preview import COUNT_FIELDS, SUPPLEMENT_PROFILE
from .attribute_trial_admission import admit_provider_response
from .attribute_trial_preview import build_preview
from .direct_review import (
    admit_response,
    preflight_profile,
    private_destination,
    save_preflight,
    verify_preflight,
)
from .direct_review_contract import IN_SCOPE
from .ledger import locked_run, publish, read_json, unique_keys
from .requests import sha

DOCUMENTS = (
    "mv_transformer_delta",
    "mv_transformer_triton",
    "fuse_drawing_bussman",
    "ats_drawing",
    "dist_drawings_schneider",
    "mixed_drawings_eaton_2",
    "generator_drawings_teksan_2",
    "ups_mixed_drawings",
)
REVIEW_INPUT_GATE = 272_000
LARGE_REVIEW_INPUT_GATE = 320_000
MAX_ATTRIBUTE_GENERATIONS = 256
MAX_REQUESTS = len(DOCUMENTS) + MAX_ATTRIBUTE_GENERATIONS
PROPOSED_CEILING = Decimal("5.82")
ATTRIBUTE_INPUT_GATE = 48_000
REVIEW_PROFILE = preflight_profile()


@dataclass(frozen=True)
class Request:
    wire: bytes
    gate: int

    @property
    def digest(self):
        return sha(self.wire)

    @property
    def count_body(self):
        body = json.loads(self.wire, object_pairs_hook=unique_keys)
        return canonical_json({key: body[key] for key in COUNT_FIELDS}).encode()

    def reserve(self, tokens):
        return Decimal(str(REVIEW_PROFILE.cost(tokens, SUPPLEMENT_PROFILE.output_limit)))


def review_input_gate(name):
    return LARGE_REVIEW_INPUT_GATE if name == "ups_mixed_drawings" else REVIEW_INPUT_GATE


def extraction_requests(review_request, manifest, admitted):
    """Use admitted occurrence routes only. Every subject has an observable disposition."""
    if admitted["status"] not in {"completed", "partial"}:
        return []
    original = json.loads(review_request.wire, object_pairs_hook=unique_keys)
    rows = []
    for subject in admitted["proposal"]["subjects"]:
        primary = {locator["page"] for locator in subject["primary_pages"]}
        selection = {locator["page"] for locator in subject["selection_sources"]}
        pages = primary | selection
        state = None
        request = None
        if subject["scope"] == "unresolved":
            state = "unresolved_scope"
        elif subject["scope"] not in IN_SCOPE:
            state = "outside_scope"
        elif subject["granularity"] != "occurrence":
            state = "unresolved_group"
        elif subject["equipment_type"] == "OTHER":
            state = "unsupported_registry_type"
        elif not primary:
            state = "no_applicable_primary_pages"
        elif subject["subject_id"] in admitted.get("extraction_holds", {}):
            state = "quarantined_applicability"
        else:
            try:
                body, _ = build_preview(original, manifest, subject, pages)
            except ValueError as exc:
                if str(exc) not in (
                    "Preview exceeds payload limit",
                    "Invalid request page scope",
                ):
                    raise
                state = "request_capacity"
            else:
                # H.3B uses the historical text-anchor contract with the supplement cap.
                body["max_output_tokens"] = SUPPLEMENT_PROFILE.output_limit
                request = Request(canonical_json(body).encode(), ATTRIBUTE_INPUT_GATE)
        rows.append((subject, sorted(pages), state, request))
    return rows


def prepare_corpus(source, target):
    target = private_destination(target)
    with locked_run(target):
        rows = []
        for name in DOCUMENTS:
            path = source / f"{name}.pdf"
            try:
                row = save_preflight(path, target / name, REVIEW_PROFILE)
            except ValueError as exc:
                if "limit" not in str(exc) and "capacity" not in str(exc):
                    raise
                row = {"source_sha256": sha(path.read_bytes()), "blocked_capacity": str(exc)}
            rows.append({"document": name} | row)
        publish(target / "corpus.json", {"documents": rows, "binding": identity_hash(rows)})
    return rows


@dataclass
class Budget:
    """One reservation against all remaining ceilings before each billable operation."""

    maximum_generations: int
    maximum_counts: int
    ceiling: Decimal
    generations: int = 0
    attribute_generations: int = 0
    counts: int = 0
    accrued: Decimal = Decimal("0")

    def dispatch(self, directory, request, count, generate, admit, *, attribute=False):
        with locked_run(directory):
            return self._dispatch(directory, request, count, generate, admit, attribute)

    def _dispatch(self, directory, request, count, generate, admit, attribute):
        if (directory / "attempt.json").exists():
            raise ValueError("Existing attempt requires independent replay")
        record = {"body_sha256": request.digest, "count_body_sha256": sha(request.count_body)}
        (directory / "request.json").write_bytes(request.wire)
        (directory / "count-request.json").write_bytes(request.count_body)
        if (
            self.generations >= self.maximum_generations
            or (attribute and self.attribute_generations >= MAX_ATTRIBUTE_GENERATIONS)
            or self.counts >= self.maximum_counts
            or self.accrued + request.reserve(request.gate) > self.ceiling
        ):
            return self._finish(directory, record | {"status": "budget_limit"})
        self.counts += 1
        self._finish(directory, record | {"status": "count_pending"})
        start = monotonic()
        try:
            count_bytes = count(request.count_body)
            (directory / "count-response.bin").write_bytes(count_bytes)
            tokens = json.loads(count_bytes, object_pairs_hook=unique_keys)["input_tokens"]
            if type(tokens) is not int or tokens < 1:
                raise ValueError("Invalid exact input count")
        except Exception as exc:
            return self._finish(
                directory, record | {"status": "count_failed", "error_type": type(exc).__name__}
            )
        record |= {
            "input_tokens_exact": tokens,
            "count_response_sha256": sha(count_bytes),
            "count_latency_ms": (monotonic() - start) * 1000,
        }
        if tokens > request.gate:
            return self._finish(directory, record | {"status": "input_capacity"})
        reserved = request.reserve(tokens)
        self.accrued += reserved
        self.generations += 1
        self.attribute_generations += int(attribute)
        record |= {"reservation_usd": str(reserved)}
        self._finish(directory, record | {"status": "generation_pending"})
        start = monotonic()
        try:
            response = generate(request.wire)
            (directory / "provider-response.bin").write_bytes(response)
            raw = json.loads(response, object_pairs_hook=unique_keys)
        except Exception as exc:
            return self._finish(
                directory,
                record
                | {
                    "status": "generation_transport_error",
                    "error_type": type(exc).__name__,
                    "latency_ms": (monotonic() - start) * 1000,
                },
            )
        latency = (monotonic() - start) * 1000
        if not isinstance(raw, dict):
            return self._finish(
                directory, record | {"status": "invalid_provider_envelope", "latency_ms": latency}
            )
        usage = raw.get("usage")
        settled = None
        if isinstance(usage, dict):
            inputs, outputs = usage.get("input_tokens"), usage.get("output_tokens")
            if (
                type(inputs) is int
                and type(outputs) is int
                and 0 <= inputs <= tokens
                and 0 <= outputs <= SUPPLEMENT_PROFILE.output_limit
            ):
                settled = Decimal(str(REVIEW_PROFILE.cost(inputs, outputs)))
                self.accrued += settled - reserved
            elif type(inputs) is int and type(outputs) is int and inputs >= 0 and outputs >= 0:
                settled = Decimal(str(REVIEW_PROFILE.cost(inputs, outputs)))
                self.accrued += settled - reserved
                record["reservation_exceeded"] = True
        outcome = admit(raw, latency)
        publish(directory / "admission.json", outcome)
        return self._finish(
            directory,
            record
            | {
                "status": outcome["status"],
                "latency_ms": latency,
                "response_sha256": sha(response),
                "admission_sha256": identity_hash(outcome),
                "usage": usage,
                "settled_usd": str(settled) if settled is not None else None,
            },
        )

    @staticmethod
    def _finish(directory, record):
        publish(directory / "attempt.json", record)
        return record


def admit_review(manifest, raw, latency):
    # Keep H.1's pinned contract. Reject a nonfinal message before allowing routing.
    if raw.get("status") == "completed":
        output = raw.get("output")
        if not isinstance(output, list) or any(
            not isinstance(item, dict)
            or (
                item.get("type") == "message"
                and (item.get("role"), item.get("status")) != ("assistant", "completed")
            )
            for item in output
        ):
            return {"status": "invalid", "proposal": None, "problem": "invalid_provider_message"}
    return admit_response(
        manifest,
        {"request_identity": manifest["request_identity"], "response": raw, "latency_ms": latency},
    )


def run_corpus(previews, output, budget, count, generate):
    """Transport is injected after approval. Both callbacks must use zero retries."""
    output = private_destination(output)
    if (
        not 0 < budget.maximum_generations <= MAX_REQUESTS
        or not 0 < budget.maximum_counts <= MAX_REQUESTS
        or not 0 < budget.ceiling <= PROPOSED_CEILING
    ):
        raise ValueError("Budget exceeds the H.4 execution envelope")
    results = []
    with locked_run(output):
        if (output / "started.json").exists():
            raise ValueError("This evaluation directory has already been used")
        corpus = read_json(previews / "corpus.json")
        rows = corpus["documents"]
        if corpus["binding"] != identity_hash(rows) or [row["document"] for row in rows] != list(
            DOCUMENTS
        ):
            raise ValueError("Unexpected preflight corpus binding")
        for row in rows:
            if "blocked_capacity" not in row:
                manifest = verify_preflight(previews / row["document"])
                if any(row.get(key) != value for key, value in manifest.items()):
                    raise ValueError("Pinned review manifest mismatch")
        publish(output / "started.json", {"preflight_binding": corpus["binding"]})
        fatal = {"count_failed", "generation_transport_error", "invalid_provider_envelope"}
        stop = False
        for row in rows:
            name = row["document"]
            result = {"document": name, "extractions": []}
            results.append(result)
            if stop or "blocked_capacity" in row:
                result["review"] = {"status": "batch_stopped" if stop else "request_capacity"}
                continue
            target = output / name
            review = Request(
                (previews / name / "request.json").read_bytes(), review_input_gate(name)
            )
            attempt = budget.dispatch(
                target / "review",
                review,
                count,
                generate,
                lambda raw, latency, row=row: admit_review(row, raw, latency),
            )
            result["review"] = attempt
            stop = attempt["status"] in fatal or attempt.get("reservation_exceeded", False)
            if attempt["status"] != "completed" or stop:
                continue
            admission = read_json(target / "review" / "admission.json")
            for index, (subject, pages, status, request) in enumerate(
                extraction_requests(review, row, admission), 1
            ):
                trial = {"subject": subject, "pages": pages, "status": status}
                result["extractions"].append(trial)
                if request is None:
                    continue
                if stop:
                    trial["status"] = "batch_stopped"
                    continue
                attempt = budget.dispatch(
                    target / f"attribute-{index:03}",
                    request,
                    count,
                    generate,
                    lambda raw, _latency, subject=subject, pages=pages: admit_provider_response(
                        raw, REVIEW_PROFILE.model, subject, set(pages)
                    ),
                    attribute=True,
                )
                trial.update(attempt)
                stop = attempt["status"] in fatal or attempt.get("reservation_exceeded", False)
        publish(output / "results.json", results)
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    prepare_corpus(args.source, args.output)


if __name__ == "__main__":
    main()
