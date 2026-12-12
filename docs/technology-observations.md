# Shared passive technology observations (#91)

First WordPress-focused vertical slice, not a complete general detector.
The local read-only endpoint GET /api/snapshots/{snapshot_id}/technology-observations
uses exact retained HTML and an optional original scan-owned browser observation.
It checks current public assessment exclusions, completed Scan/active Page
association, URL scope, exact byte hash and decoding before projecting.
The original render's target/snapshot/resource ownership and exact document
must agree. Missing, excessive or inconsistent network evidence remains
unavailable; a subsequent rerender is never substituted.

The detector combines generator declarations, theme classes, first-party
script/stylesheet/image references, and eligible script/stylesheet/image/font
network rows. It preserves declared version vs cache hint and distinguishes
reference, blocked/attempted and response-observed states. A response status
is not proof of execution, active configuration, or installed version.
The output retains structural marker locators, network row IDs, path hashes,
source and decoded input hashes, and bounded network input digest. Raw
query values, headers and network error text are not emitted. Asset families
(e.g. LiteSpeed generated CSS/JS) do not identify origin hosting or the
constituent plugins. Unknown directory identities remain unresolved.

Reuse: the small dated catalogue and structural vocabulary follow the
Artsen-owned Market Atlas wordpress_components and wordpress_metadata
modules at e7979fefecbe30863d541c2c3887f3796b604c4b, with two additional
publisher/asset-family sources checked 2026-12-12. No external fingerprint
engine or catalogue was copied. HTTPArchive Wappalyzer reuse and its
engine/data licensing remain a separate evaluated option. Public directory
refresh, broad platform/headers coverage, resource-occurrence intake,
history and Atlas consumption are not yet implemented.

Executed: seven focused pytest methods on exact published detector/test
blobs, and private archived evidence example replay. Verified 77 archive
payloads; six selected desktop document bindings and eight retained
network examples included, nine examples outside the selected scope
excluded. Recognized WordPress, Divi, WooCommerce, Site Kit, Gravity Forms,
Business Reviews Bundle and LiteSpeed asset family. The last two matched
two and three selected documents respectively in these bounded examples.
This is a reconstruction of supplied declaration strings and retained
asset examples, NOT an original HTML/network replay or recall measurement.
No actual private case data committed.

Required: full repository Ruff, mypy and backend regression checks, actual
API test, mixed/failed/deleted render evidence cases, and local retained
Fahrhall/Sweet Revenge comparison. The full checkout is not available in
the selected-module test environment; the API adapter and its fixture have
not yet been executed. Preserve existing Atlas fallback until the shared
contract passes. No new website requests, database migration, paid calls,
report changes or live collection authorization.

    python -m pytest -q tests/test_technology_observations.py tests/test_technology_observations_api.py
