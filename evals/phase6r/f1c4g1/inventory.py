"""Offline-only Global Stage 1 request and page handoff feasibility prototype."""

from base64 import b64decode

from preflight import array, body, digest, encoded, enum, schema
from replay_admission import alternative

VERSION = "global-inventory-experiment-v1"
MAX_PAGES = 4
MAX_SUBJECTS = 256
MAX_BODY_BYTES = 4 * 1024 * 1024
OUTPUT_TOKENS = 16384


def recognition_body(
    pages, images, *, global_scope, max_pages=MAX_PAGES, max_body_bytes=MAX_BODY_BYTES
):
    pages = tuple(pages)
    if (
        not 1 <= len(pages) <= max_pages
        or len(pages) != len(set(pages))
        or (not global_scope and len(pages) != 1)
    ):
        raise ValueError("Unsupported page scope")
    request = body("recognition", pages, images)
    request["max_output_tokens"] = OUTPUT_TOKENS
    if global_scope:
        request["text"]["format"]["name"] = "f1c4_global_inventory"
        equipment = request["text"]["format"]["schema"]["properties"]["equipment"]["items"]
        equipment["properties"]["relevant_pages"] = array(enum(*pages))
        equipment["required"].append("relevant_pages")
        # P2's multi-page instruction already requires a single occurrence per physical subject.
        request["instructions"] += (
            " Return relevant_pages in every subject. Include all pages with information "
            "applicable to that subject, even without a depiction or tag on that page, including "
            "shared data, schedules and complementary specifications. Favor recall where source "
            "context supports applicability. Relevant pages need no recognition locator. "
            "Use only the supplied page IDs."
        )
    if len(encoded(request)) > max_body_bytes:
        raise ValueError("Recognition request exceeds evaluation byte limit")
    return request


def admit_inventory(raw, manifest, *, max_pages=MAX_PAGES):
    pages = tuple(manifest)
    if not 1 <= len(pages) <= max_pages:
        raise ValueError("Unsupported document size")
    if not isinstance(raw, dict) or raw.keys() != {"equipment"}:
        raise ValueError("Invalid inventory envelope")
    subjects = raw["equipment"]
    if not isinstance(subjects, list) or len(subjects) > MAX_SUBJECTS:
        raise ValueError("Inventory capacity exceeded")
    page_sets = []
    for row in subjects:
        if not isinstance(row, dict):
            raise ValueError("Invalid subject")
        selected = row.get("relevant_pages")
        if (
            not isinstance(selected, list)
            or not 1 <= len(selected) <= len(pages)
            or any(type(page) is not str or page not in manifest for page in selected)
            or len(set(selected)) != len(selected)
        ):
            raise ValueError("Invalid subject page association")
        page_sets.append([page for page in pages if page in selected])

    result, diagnostics, _ = alternative(
        {
            "equipment": [
                {k: v for k, v in row.items() if k != "relevant_pages"} for row in subjects
            ]
        },
        schema("recognition", pages),
        pages,
        [],
    )
    for eq, original, selected in zip(result["equipment"], subjects, page_sets, strict=True):
        eq["relevant_pages"] = selected
        ordinal = int(eq["ref"].split("-")[-1])
        for role in ("type_locations", "tag_locations"):
            excluded = (
                [
                    n
                    for n, loc in enumerate(original[role], 1)
                    if isinstance(loc, dict) and loc in eq[role] and loc["page"] not in selected
                ]
                if isinstance(original.get(role), list)
                else []
            )
            diagnostics.extend(
                {"path": ["equipment", ordinal, role, n], "reason": "Page not associated"}
                for n in excluded
            )
            if role == "tag_locations" and eq["tag"] is None and eq[role]:
                diagnostics.extend(
                    {"path": ["equipment", ordinal, role, n], "reason": "Null tag"}
                    for n, loc in enumerate(original.get(role) or [], 1)
                    if loc in eq[role] and loc["page"] in selected
                )
                eq[role] = []
            else:
                eq[role] = [loc for loc in eq[role] if loc["page"] in selected]
            if (role == "type_locations" or eq["tag"] is not None) and not eq[role]:
                diagnostics.append(
                    {"path": ["equipment", ordinal, role], "reason": "No eligible locator"}
                )
    return {
        "version": VERSION,
        "pages": list(manifest.items()),
        "equipment": result["equipment"],
        "diagnostics": diagnostics,
    }


def page_parent(inventory, page):
    if page not in dict(inventory["pages"]):
        raise ValueError("Foreign projection page")
    return [
        {
            "ref": subject["ref"],
            "type": subject["type"],
            "tag": subject["tag"],
            **{
                role: [loc for loc in subject[role] if loc["page"] == page]
                for role in ("type_locations", "tag_locations")
            },
        }
        for subject in inventory["equipment"]
        if page in subject["relevant_pages"]
    ]


def page_request(inventory, page, image):
    parent = page_parent(inventory, page)
    receipt = {
        "inventory_hash": digest(encoded(inventory)),
        "image_sha256": dict(inventory["pages"])[page],
        "projection_hash": digest(encoded(parent)),
    }
    if (
        not image.startswith("data:image/png;base64,")
        or digest(b64decode(image.split(",", 1)[1], validate=True)) != receipt["image_sha256"]
    ):
        raise ValueError("Image differs from pinned page")
    if not parent:
        return receipt, None
    request = body("attributes", (page,), {page: image}, parent)
    if len(encoded(request)) > MAX_BODY_BYTES:
        raise ValueError("Attribute request exceeds evaluation byte limit")
    return receipt, request
