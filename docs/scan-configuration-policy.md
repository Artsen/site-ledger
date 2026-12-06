# Scan Configuration Policy

`backend/app/crawler/config.py` owns
`crawl-policy-v3-static-robots`, the authoritative static/general Scan configuration
bounds. `ScopeConfigPayload` applies that policy to API input and `ScopeConfig.from_dict()` applies
the same policy when persisted JSON or an internal caller enters runtime. Browser-specific limits
remain separately owned by `backend/app/browser/config.py`.

Bounds violations are rejected, never clamped. For accepted values, requested configuration equals
persisted configuration and executed configuration, apart from existing default population and
scope normalization. `request_timeout_seconds` is one aggregate wall-clock budget for a
`SafeHttpFetcher.get()` call, including redirect validation and response streaming. Its explicit
crawler failure classification is `request_timeout` and it remains eligible for bounded static
retry.

Execution validates the crawl policy, starting URL length, and browser policy before the static
crawler or browser renderer starts. Unsafe persisted configuration terminates the Scan as `failed`
with `stop_reason = invalid_scope_config` and does not create network or browser evidence.

Historical evidence is not revalidated on read. Completed Scans remain readable with their exact
stored configuration, and an unrelated Site update does not rewrite or revalidate omitted saved
scope configuration. Starting new work from explicitly submitted or persisted unsafe configuration
fails closed.

## Control Status

| Control | Status | Runtime contract |
| --- | --- | --- |
| `respect_robots_txt` | Enforced for static Scans | `true` checks initial Page URLs and every redirect; requires `render_mode=none`. `false` explicitly bypasses robots rules. |
| `concurrent_requests_per_host` | Compatibility-only | It sizes the HTTPX connection pool, but the current breadth-first crawl loop is serial and does not provide within-crawl concurrency. |
| `user_agent` | Enforced per Scan | The copied scope value is sent by static crawler requests. |
| `SCANNER_CRAWLER_USER_AGENT` | Inactive compatibility setting | The setting remains readable but is not the source of the per-Scan crawler user agent. |
| `SCANNER_JOB_GRACEFUL_SHUTDOWN_SECONDS` | Inactive | Validated by Settings but not consumed by the current worker shutdown path. |
| `SCANNER_JOB_PROGRESS_MIN_INTERVAL_SECONDS` | Inactive | Validated by Settings but not consumed by progress reporting. |
| `SCANNER_JOB_EVENT_LIMIT_PER_JOB` | Inactive | Validated by Settings but does not currently prune or cap persisted events. |

The typed API accepts `respect_robots_txt`; Site Ledger's own form does not yet expose that choice.
The existing default remains `false` for compatibility. Integrations such as Market Atlas may
default to respectful collection and expose an explicit override. The chosen boolean is copied into
the Scan's immutable effective scope, without changing older Scans.

## Static robots policy

`GET /api/collection/capabilities` advertises `robots_txt_enforced: true`,
`robots_txt_scope: "static_scan_requests"`, and `robots_policy_version: "robots-policy-v1-static"`.
This declaration covers only `StaticPageCrawler`. Browser Render Runs, Source refreshes, Performance
and Accessibility collection do not yet implement this policy. New configuration combining
`respect_robots_txt=true` and any `render_mode` other than `none` is rejected by the same validator
at the API and runtime boundaries. Historical configuration remains readable.

The crawler fetches `/robots.txt` at the target's exact scheme, hostname and port through
`SafeHttpFetcher`. Robots fetches retain pinned network safety, redirect validation, no ambient
proxies, no credentials, response streaming and the configured aggregate request timeout. A robots
lookup has its own timeout; robots checks performed during a Page redirect also consume that Page
request's existing aggregate deadline. Redirects of robots.txt may cross public origins, bounded
by the configured redirect limit, and their rules apply to the original origin. Page redirects
still have to remain within configured Scan scope before any destination robots lookup occurs.

Responses are limited to **500 KiB (512,000 bytes)** independently of the Page-body limit. No more
than 64 distinct origin policies are retained in one Scan. A new Scan has an empty cache; entries
expire after 24 hours within a longer Scan. A limit or access failure blocks collection instead of
silently disabling robots rules. A separate bounded client prevents a Page redirect from occupying
the only pooled connection while waiting for its destination's robots file. After a fresh robots
lookup, the configured request delay and cancellation checkpoint run before Page collection.

Matching follows the Allow/Disallow, wildcard, end-anchor and encoding rules in
[RFC 9309](https://www.rfc-editor.org/rfc/rfc9309.html). The crawler selects the first product name in
its configured HTTP User-Agent, before the version slash. It uses the most specific case-insensitive
matching robots product token, combines groups at that specificity, and uses `*` groups only when
there is no specific match. Paths and queries are case-sensitive; fragments are excluded. The
longest normalized matching rule wins and Allow wins ties. Percent-encoded unreserved characters
are compared equivalently without collapsing encoded reserved separators. Matching uses literal
segments rather than untrusted regular expressions. `Crawl-delay` is not interpreted; the configured
Scan delay remains authoritative. Unknown directives do not terminate a group.

| Robots result | Page collection |
| --- | --- |
| Complete 2xx except partial 206, valid UTF-8 | Apply parseable rules; empty/no matching rules allow collection. |
| 404 or 410 | Treat the policy as absent and allow collection. |
| 401, 403, 429, other non-success status, or partial 206 | `robots_unavailable`; do not request the Page. |
| Network error, timeout, unsafe redirect, redirect limit/loop, oversized body, invalid UTF-8 | `robots_unavailable`; do not request the Page. |
| Matching Disallow | `robots_denied`; do not request the Page. |
| `respect_robots_txt=false` | Do not fetch or interpret robots.txt; retain every other collection boundary. |

This access-failure policy is deliberately stricter than the RFC's optional allowance for all 4xx
responses. It does not claim full crawler-level RFC conformance: configured redirect limits can be
lower than the RFC's recommendation, and nonstandard scheduling directives are not interpreted.

An initial robots block retains a failed collection diagnostic with
`retrieval_method=robots_policy_not_requested`, no Page HTTP status, no Page body and no
`StaticFetchAttempt`. It never copies the robots response onto the Page. If an already-requested
Page redirects to a denied destination, the real preceding redirect status and chain remain as
evidence of that attempted Page request. Robots failures are not retried within the Scan and are
not classified as website fetch-failure Findings; downstream interpretation remains unknown.
Cancellation and lease-loss checkpoints run after robots I/O and before any subsequent Page
request. Existing transaction fencing still governs all persistence.

Robots policy requests are additional network overhead. Their response bytes and request count are
bounded independently and are not included in Page `StaticFetchAttempt` records or Page-transfer
counters. The policy cache is transient; exact robots response bodies are not retained as Page
evidence. A future policy-evidence feature would need its own provenance contract.

Future schedulers, agents, CLI commands, and internal Python callers must use the typed API schemas
or runtime `ScopeConfig` validation. They must not create an execution path that bypasses these
policies or present inactive compatibility fields as enforced controls.
