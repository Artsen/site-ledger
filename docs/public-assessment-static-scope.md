# Frozen public-assessment collection (issue #84)

## Current browser contract

A new Scan or manual Render Run can request `public-assessment-browser-v2`.
The API freezes its contract into the Scan scope, Render Run configuration and queued job.
Static and browser collection apply the current billing-document and payment-query exclusions alongside the decoded segment and action-key rules at admission. Before following a redirect, both collectors check its Location.
A Scan's render summary returns the policy of its authoritative owned Run.

Chromium stays offline with service workers blocked and a non-routable proxy.
A DevTools Fetch session on the selected page sends each permitted HTTP GET through
Ledger's existing DNS-pinned transport. The broker checks the original and outgoing URL,
exact origin, configured scope and budgets. It returns one response at a time. For a
redirect, it checks Location and returns it to Chromium. The next browser request must
reference that admitted redirect and pass admission again. Anonymous request headers
are allowlisted. The broker seals and drains before simulated input and before context
closure on success, failure or cancellation.

Back up SQLite, drain frozen jobs, stop the API and workers, and apply Alembic
revision `202612120035`. Restart the API and compatible workers together.
The collection endpoint reports whether the database claim guard exists. The
rendering API and every online worker must advertise the same browser contract.
The worker checks Chromium's offline context and DevTools support at registration.
SQLite checks the actual claimant, including workers that join after dispatch.
A new rerender of historical unprotected evidence on a now-frozen Site is refused.
Its original Run remains readable. Select a new manual Run to freeze current Site
policy. Drain outstanding frozen jobs before downgrading. Ordinary collection and historical
static-v1/v2 records keep their existing semantics.

From `backend/`, run `python tests/run_public_assessment_browser_gate.py --policy public-assessment-browser-v2`.
The disposable server must see the permitted redirect chain, assets, iframe and data.
The browser must consume those responses. The gate records explicit attempts and
checks the server log independently for denied endpoints. It exercises offline
disclosure input and invokes the fixture's pagehide listener at the actual close
boundary during ordinary capture, probe, callback failure, cancellation, transport
cleanup error and lost context-close acknowledgement. A malformed starting URL
must release its newly allocated context as well. Chromium
can omit a pagehide event when automation closes a page.

**Limits.** Browser v1 covers anonymous same-origin GETs within the frozen path
scope. Cross-origin CDNs, documents requiring cookies, and targets without the
page's DevTools session can render incompletely. The probe's exact-document
scope can further restrict its assets. Streaming/media and additional main
navigations are restricted. The classifier recognizes named route and query
patterns. An apparently public GET can still have application-specific side
effects. Recorded tests cover a local Chromium build and trusted local Ledger
processes. Browser collection still requires separate operator authorization
for browser requests and robots handling.

## Earlier static-only candidates and validation history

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

## Static v2 candidate â€” December 11, 2026

Reproduced the six v1 classifier tests from exact Git blobs, then found
uncovered WordPress account endpoints and PHP-style action parameter aliases.
The v2 policy adds wp-login/wp-signup/wp-activate, admin-ajax/admin-post, REST
route and WooCommerce store API keys, bracket-array base keys, and dotted/
space-normalized query keys. The v1 behavior remains available for frozen v1
configuration. Scope, static admission, redirects and robots fetches select
the configured version rather than silently using the latest classifier.
Both versions remain internal/static-only; the public API still rejects them.
Ten isolated classifier tests passed (six existing and four new), including
explicit v1 replay checks and benign asset/search cases. The configuration
and transport integration regressions are added, not yet executed in a full
checkout. No public requests.

Playwright's routing documentation explicitly states that the route handler
sees only the original URL of a redirect chain:
https://playwright.dev/python/docs/api/class-page#page-route
See also https://playwright.dev/docs/network#redirects .
A response listener, a first-hop route check, or fulfilling a redirect
response is not proof of all-hop enforcement. The local Chromium loopback
experiment in the assistant runtime failed before any request reached the
fixture (ERR_BLOCKED_BY_ADMINISTRATOR). Do not interpret that as isolation
success. A real network boundary with redirect and teardown coverage remains
required before browser support or API capability advertisement.

## Browser release fixture

On a full checkout, after implementing a full browser policy, run:

    cd backend
    python tests/run_public_assessment_browser_gate.py --policy <actual-candidate-policy>

This direct-renderer gate uses a disposable loopback server. It requires a
successful page, actual permitted asset execution, first-hop script/data
redirect requests, a main navigation redirect, and an observed offline
disclosure probe before accepting zero excluded server requests. The
fixture also attempts a frame redirect, direct restricted resources and a
pagehide request; zero observed teardown requests alone does not prove
the pagehide callback ran. The current static-only versions must fail
configuration, and the gate cannot certify an implementation from a
blocked browser. Syntax checked locally; actual integrated browser
execution remains pending. API/worker version freezing, complete network
isolation coverage and full regression remain separate gates.

## Socket-level redirect regression â€” December 11, 2026

The static fetcher now explicitly disables HTTPX automatic redirects at each
stream request, rather than relying on the client's default setting. This
preserves the fetcher's own per-hop validation, including the no-redirect
budget for ordinary and both frozen static-policy versions. The existing
production crawler creates its client with redirects disabled; the reproduced
failure concerns a supplied client with automatic redirects enabled.

Run on the complete checkout:

    cd backend
    python -m pytest -q tests/test_public_assessment_wire.py

Executed a real disposable loopback HTTP server with the actual SafeHttpFetcher,
pinned HTTPX transport, destination validation and scope classifier. Before the
fix: two passed, two failed. The supplied redirect-following client reached a
restricted query destination, and the zero-hop budget was ignored. After the
fix: all four passed (no skips). Server-observed positive controls included a
permitted intermediate redirect and ordinary asset retrieval. The fixture also
checks default private-network denial and retention of the historical v1 path
vocabulary. Only fixture-specific requests enable private-network access.
HTTPX 0.28.1, httpcore 1.0.9. No public site was contacted.

Selected-module execution only: the baseline fetcher, scope classifier,
pinned transport, destination validator and settings source hashes matched
the pinned Git blobs. The resource classifier dependency was reconstructed
but not hash-matched; the executed full-body fetch path does not invoke it.
The changed fetcher and test must match the published Git blobs. Full crawler,
robots, API/worker integration, and full-checkout regressions remain open.
The local positive HTTP control returned 200; Chromium again failed with
ERR_BLOCKED_BY_ADMINISTRATOR before reaching the local fixture. The browser
release gate has not passed. This patch is not all-hop browser interception
or an authorization to release the assessment collection hold.

### Inherited client defaults

The same socket fixture exposed a second admission gap: HTTPX merges
client-level parameters and headers into the request after URL admission.
A client configured with an action query can therefore change the request
without changing the URL checked by the policy. Supplied client-level auth
or Host/cookie/authorization headers likewise conflict with the anonymous
collection contract. Reject these defaults immediately before every
outgoing stream request. Even benign default query parameters are rejected
rather than silently changing the authorized document identity. The
existing crawler uses a connection-pool client without these defaults.

Six new parameterized socket regressions failed before the change (the
fixture received a request in each case), then all ten wire cases passed
after the change. Check exact changed source/test blobs. No production
credentials or public traffic were used. Injected clients/transports and
their hooks remain trusted application code, not a sandbox for arbitrary
Python; this is not a general proof of credential-free browser traffic.
The browser/API release hold remains.


## Browser-v2 candidate after the held-out service-site pilot

Compound billing and payment document aliases (including pay-a-bill) and
related payment query keys are now excluded by public-assessment-browser-v2.
The old v1 classifier and receipt contract remain interpretable without
retroactively changing historical evidence. New API/worker dispatch and
browser execution require v2. Migration 202612120035 replaces the SQLite
claim boundary after all frozen jobs have drained; older workers and v1
jobs cannot claim under the new guard. Back up and stop all API/worker
processes before migrating; do not use a downgrade to resume collection.

Executed 32 focused classifier/contract cases and one SQLite trigger case
with seven actual claim attempts and historical preservation. Added positive
and denied billing paths to the real browser gate. Full API/worker, migration
upgrade/downgrade, socket/browser and cross-repository acceptance are still
required. Keep the next live pilot on hold until coordinated validation
and rollout. No public requests were made in this pass. The bounded alias
policy cannot guarantee that an arbitrary site-specific GET has no effect.
