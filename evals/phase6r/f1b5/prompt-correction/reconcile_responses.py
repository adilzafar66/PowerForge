"""Check the private F1-B5 evidence chain and emit source-free counters."""

import argparse
import json
from collections import Counter
from decimal import Decimal
from hashlib import sha256
from pathlib import Path

CASES = ("H05-A", "H05-B", "H06-A", "H06-B", "H07-B", "H08-A", "H08-B", "H03-A", "H03-B", "D05")
KINDS = {"REGION": "VISUAL_REPORTED", "PAGE": "PAGE_REPORTED", "UNRESOLVED": "UNRESOLVED"}


def reconcile(root):
    report = {}
    for slot in CASES:
        raw = (root / f"{slot}.response").read_bytes()
        item = json.loads((root / f"{slot}.json").read_bytes())
        digest = sha256(raw).hexdigest()
        assert digest == item["audit_sha256"]
        original = json.loads(raw)["equipment"]
        admitted = item["result"]["equipment"]
        published = sorted(item["extraction_candidates"], key=lambda c: c["ordinal"])
        assert len(original) == len(admitted) == len(published)
        compared = Counter()
        for ordinal, (proposal, occurrence, row) in enumerate(
            zip(original, admitted, published, strict=True), 1
        ):
            assert occurrence["local_ref"] == row["local_ref"] == f"equipment-{ordinal}"
            assert proposal["type"] == occurrence["registry_type"] == row["registry_type"]
            assert proposal["tag"] == occurrence["tag"] == row["tag"]
            expected = [
                (role, locator)
                for key, role in (("type_locations", "EQUIPMENT"), ("tag_locations", "TAG"))
                for locator in proposal[key]
            ]
            for (role, locator), normalized in zip(expected, occurrence["evidence"], strict=True):
                assert (role, locator["kind"]) == (normalized["role"], normalized["kind"])
                if locator["kind"] == "REGION":
                    assert {k: Decimal(v) for k, v in locator["region"].items()} == {
                        k: Decimal(v) for k, v in normalized["region"].items()
                    }
                else:
                    assert locator["basis"] == normalized["basis"]
            fragments = sorted(
                (f for f in item["extraction_evidence"] if f["candidate_id"] == row["id"]),
                key=lambda f: f["ordinal"],
            )
            for locator, fragment in zip(occurrence["evidence"], fragments, strict=True):
                assert locator["role"] == fragment["role"]
                assert KINDS[locator["kind"]] == fragment["localization"]
                assert locator.get("region") == fragment["region"]
                assert locator.get("basis") == fragment["page_basis"]
                assert fragment["work_unit_id"] == row["work_unit_id"]
                assert fragment["document_page_id"] == row["document_page_id"]
                compared[fragment["localization"]] += 1
        report[slot] = {
            "audited_output_sha256": digest,
            "raw_admitted_published_count": len(original),
            "published_evidence": dict(compared),
        }
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("private_live_dir", type=Path)
    args = parser.parse_args()
    print(json.dumps(reconcile(args.private_live_dir), indent=2))
