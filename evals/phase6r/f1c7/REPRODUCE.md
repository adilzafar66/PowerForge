# Reproduce the F1-C7 offline probes

Use the retained private F1-C6 archive and the existing powerforge-b5-offline:local Linux image. Do not supply provider credentials. The first command writes source text and geometry to a private temporary file outside version control.

```sh
umask 077
probe_dir=$(mktemp -d)
docker run --rm --pull never --network none \
  -v "$PWD:/workspace:ro" \
  -v "$HOME/Downloads/equipment-drawings:/dev1:ro" \
  -v "$HOME/Downloads/Equipment Drawings:/dev2:ro" \
  -w /workspace --entrypoint sh powerforge-b5-offline:local -ec '
    export PYTHONPATH="$(find /workspace/packages /workspace/services -maxdepth 2 -name src | paste -sd :)"
    root=/workspace/evals/extraction/private/f1c6
    python evals/phase6r/f1c7/probe_sources.py "$root/live" /tmp/readings.json /dev1 /dev2 "$root" >&2
    cat /tmp/readings.json
  ' >"$probe_dir/readings.json"

archive=evals/extraction/private/f1c6/live
.venv/bin/python evals/phase6r/f1c7/measure_recoverability.py \
  "$archive" "$probe_dir/readings.json" >"$probe_dir/source-recoverability.json"
.venv/bin/python evals/phase6r/f1c7/replay_contract.py \
  "$archive" >"$probe_dir/admission-replay.json"
cmp "$probe_dir/source-recoverability.json" evals/phase6r/f1c7/source-recoverability.json
cmp "$probe_dir/admission-replay.json" evals/phase6r/f1c7/admission-replay.json
```

The admission replay in this document reproduces the F1-C6 policy using the runtime
at commit c07e5be. Use that checkout and its editable packages for the original
byte-for-byte comparison. F1-C7 deliberately changes the normalization result for
out-of-bounds ratios. The frozen F1-C6 outputs and scores remain authoritative for
that campaign.
