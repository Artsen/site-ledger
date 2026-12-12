# Retained WordPress object candidates

First vertical slice of #92. A read-only local API projection:

    GET /api/snapshots/{snapshot_id}/wordpress-objects

Requires an active Site/Page association, completed Scan, fetched HTML page,
supported successful HTTP response, explicit encoding/time and exact retained
blob digest. Current public assessment exclusions apply to source URLs,
including historically captured billing documents. The extractor never fetches
a target or follows references. Scope and site-root candidates are not verified
WordPress installation identities.

`wordpress-content-objects-v1` yields primary page/post candidates, parent
page references, theme/child theme/template/post-type clues, article IDs,
image attachment IDs, menu items, Gravity Forms IDs and Elementor document
IDs. Numeric IDs in different namespaces remain distinct. Markup is evidence,
not proof of live visibility, installation or admin configuration.
Explicit canonical, simple shortlink and standard WP pages/posts REST
representation links are reference-only. Query strings other than simple
numeric shortlinks, ambiguous bases and cross-origin references are omitted.
No arbitrary inline script, hidden field value or credential is exported.

The parser is bounded (2 MB raw and decoded HTML, 25,000 tags, 512 records,
64 link candidates). It recognizes a deliberately narrow structural subset
of public WordPress markup. It does not resolve multisite installations,
verify aliases, compare or merge Page identities, or enable REST collection.
Unknown/partial and conflicting identity states remain explicit. Raw and
decoded input hashes are separate; historical evidence is not modified.

Executed eight focused pytest methods against the exact extractor/test
blobs (generic fixtures only), including separate typed IDs, inert markup,
duplicates, scope, character encoding, digest mismatch and untrusted
reference limits. No original retained site HTML was available in this
environment; no actual Fahrhall or Sweet Revenge object identities claimed.
The new API persistence fixture is included but not executed on a complete
checkout here. Full lint/type/backend, actual local retained replay, and
Atlas consumption remain pending.

    python -m pytest -q tests/test_wordpress_objects.py tests/test_wordpress_objects_api.py

Coordinate #91 before expanding the shared technology detector; this slice
is a content-object projection, not a second fingerprint catalogue.
