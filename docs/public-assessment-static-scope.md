# Public assessment scope — static candidate (#84)

This draft implements an internal, frozen static-only configuration
`public_assessment_policy=public-assessment-static-v1`. It is deliberately
not a supported API parameter and is rejected by the public request schema
until API/worker compatibility and dispatch gates exist. No browser Run may
inherit this policy or advertise it as full public-assessment support.

Queue decisions inspect the original link or source URL before URL
normalization. Static page admission and the HTTP fetcher recheck each
request. The raw redirect destination is checked before custom normalization;
robots redirect requests use the same frozen fetch policy. The classifier
returns bounded reason codes. Ordinary scans omit the field and preserve their
existing behavior. Denied links remain recorded occurrences, but no
query-stripped resource identity is manufactured for an excluded action.

Known decoded segments and action keys are refused. Ambiguous encoding and
userinfo are refused. Ordinary asset filenames such as cart.js are not
blocked merely for containing a commerce word. Generic action-key filtering
can exclude harmless URLs, and unrecognized aliases, endpoint-specific GET
side effects and server rewrite semantics cannot be exhaustively identified.
This is not a proof of side-effect-free collection.

Six isolated classifier tests passed. Verify exact source hashes and run
`pytest tests/test_public_assessment_scope.py tests/test_public_assessment_scope_integration.py`
plus the existing static crawler/robots/scope/seed, API and render tests.
The integration tests are added but not executed in the full checkout.

Before enabling the policy through the API: require compatible static and
browser policy capabilities from the API and every eligible worker, bind the
version in scan/render/probe receipts, and verify rejection on actual fixture
server requests including redirects, resources and teardown. Browser route
handling must not rely on a handler that sees only the first redirect hop.
Do not authorize another live assessment from this partial change. No live
website requests, deployment, or hosted CI were used.
