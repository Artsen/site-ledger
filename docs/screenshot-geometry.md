# Screenshot geometry integrity (#88)

A full-page artifact's width and height describe actual PNG pixels, not CSS
viewport or pre-screenshot scroll height. Device scale remains in the owning
rendered observation. DOM geometry is a preflight budget only; a bounded layout
change is accepted with its actual captured dimensions. Preserve the original
PNG bytes. Historical mismatched metadata is not edited. No Atlas validation
relaxation.

New explicit ceilings: 3840 CSS px for full-page width and 50 million physical
pixels for each screenshot, in addition to existing height and byte limits.
Preflight and post-capture checks omit oversized images with reason codes;
viewport evidence remains independently available. PNG framing, chunk CRCs,
nonempty IDAT and IEND are checked; this is not a complete pixel decode or a
hard memory guarantee while Chromium is taking the screenshot.

Executed eight focused helper tests and three real offline Chromium helper
checks (scale 1, 1.25, 2; 57 CSS pixel layout shrink between preflight and
capture; correct physical geometry; zero requests). The new checker accepted
all 48 available PNGs in the private pilot export with original byte hashes
and indexed dimensions. That archive omits the rejected screenshot's original;
the specific original mismatch cannot be reproduced from its bytes here.
No case data is committed. No public requests.

Required on a complete checkout:

    python -m pytest -q tests/test_screenshot_geometry.py
    python tests/run_screenshot_geometry_gate.py
    python -m pytest -q

The real Chromium gate wraps BrowserRenderer._capture_artifacts itself; this
application-level gate, API persistence, consumer compatibility, Ruff and mypy
have not been run in the selected-module environment. Test scale-aware full
page capture and exact Atlas crop/export consumption before merging.

The new per-artifact marker is `metadata_json.screenshot_geometry =
physical-pixels-v1`. Older records have no marker and retain their historical
CSS metadata interpretation. Coordinate the Atlas reader change before release;
never infer the unit from the numeric values. Probe screenshot schema remains
unchanged. Ledger's 50 MP producer ceiling is distinct from Atlas's stricter
32 MP PDF/display ingestion cap.
