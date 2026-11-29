from investigation_a import build_body
from investigation_c import build


def test_c1_and_c2_vary_only_instructions():
    baseline = build_body("A3", b"pinned")
    assert build(baseline, "C1") == baseline
    candidate = build(baseline, "C2")
    assert candidate["instructions"] != baseline["instructions"]
    assert candidate | {"instructions": baseline["instructions"]} == baseline


def test_evidence_arms_vary_only_supplement():
    baseline = build_body("A3", b"pinned")
    image_only = build(baseline, "C3")
    reading = {"type": "input_text", "text": 'q250 [0.1,0.2,0.1,0.1] "PS"'}
    hybrid = build(baseline, "C4", reading)
    assert hybrid["input"][0]["content"][0] == reading
    assert hybrid | {"input": image_only["input"]} == image_only
    fields = image_only["text"]["format"]["schema"]["properties"]["equipment"]["items"][
        "properties"
    ]
    assert set(fields) == {"type", "tag", "type_locations", "tag_locations"}
    assert "BUS" in fields["type"]["enum"]


def test_only_four_prompt_comparison_slots_are_dispatchable():
    import json

    from investigation_a import HERE
    from live_b import trial_slots

    manifest = json.loads((HERE / "c-preflight.json").read_bytes())
    trials = list(trial_slots(manifest))
    assert [slot.rsplit("/", 1)[1] for slot, _ in trials] == ["C1", "C2", "C2", "C1"]
    assert len({slot for slot, _ in trials}) == 4


def test_c_b_dispatch_has_only_the_approved_evidence_slots():
    import json

    from investigation_a import HERE
    from live_b import trial_slots

    manifest = json.loads((HERE / "c-b-preflight.json").read_bytes())
    trials = list(trial_slots(manifest))
    assert len(dict(trials)) == manifest["max_calls"] == 4
    assert [slot.rsplit("/", 1)[-1] for slot, _ in trials] == ["C3", "C4", "C4", "C3"]


def test_c_c_dispatch_pins_all_seven_pages_including_simson_continuation():
    import json

    from investigation_a import HERE
    from live_b import trial_slots

    manifest = json.loads((HERE / "c-c-preflight.json").read_bytes())
    slots = dict(trial_slots(manifest))
    assert len(slots) == manifest["max_calls"] == 7
    assert slots["simson-generator-drawing/1/C3"] != slots["simson-generator-drawing/2/C3"]
    previous = json.loads((HERE / "c-preflight.json").read_bytes())
    assert slots["schneider-panel-drawing/1/C3"] == previous["requests"]["C3"]["body_sha256"]
