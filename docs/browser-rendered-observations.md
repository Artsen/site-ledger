# Browser-rendered observations

Browser rendering is a first-class durable evidence collector. A `RenderRun` freezes a bounded set
of `RenderRunTarget` Page identities and effective browser configuration before its asynchronous
job starts. Manual Site/Page Runs do not require a Scan or `ResourceSnapshot`; rerendering selected
targets creates a new Run and new observations without modifying prior evidence.

A Scan with rendering enabled deterministically selects eligible static observations, creates a
linked Render Run with snapshot provenance, and completes according to static crawl evidence.
Saved-Site Scan Runs are owned durably by the Site and survive source Scan deletion with Scan and
snapshot provenance detached. Ad-hoc Scan Runs have no Site owner, remain navigable through their
source Scan, and are deleted with that Scan using reference-aware artifact cleanup. Browser HTTP or
technical outcomes belong to the Render Run and do not change the Scan terminal result. Historical
Scan-bound observations remain readable without invented Run membership.

## Scan Render authority

Modern browser execution outcomes belong only to the original `trigger=scan` Render Run linked by
`source_scan_id`. The Scan retains `rendered_selected_count` as selection provenance; its other
persisted Render counters are historical compatibility fields and are not synchronized from modern
Runs. If anomalous historical data contains multiple scan-triggered Runs for one Scan, the earliest
Run by creation time and ID is selected deterministically. Manual Runs and rerenders never replace
that authority.

Scan API reads normalize this boundary as `render.authority`:

- `render_run` uses the exact linked Run's lifecycle, execution counters, and retained evidence;
- `legacy_scan` uses pre-RenderRun Scan counters and NULL-run observations tied to Scan snapshots;
- `none` means neither modern Run authority nor historical Scan-owned execution evidence exists.

For modern authority, the Scan Rendered view filters by the exact Render Run ID. For legacy
authority, it filters to NULL-run observations from that Scan's snapshots. Later rerenders are not
mixed into the original Scan result. Deleting a modern Run does not resurrect unused Scan outcome
columns as current execution truth.

Static HTTP evidence remains authoritative. Each frozen target receives at most one immutable
RenderedObservation. Rendered DOM is not parsed into static metadata or links and does not
enter the graph. Browser technical success is distinct from requested-Page success: normal Page
screenshots and rendered DOM require a final artifact-eligible main-document HTTP 2xx response.
HTTP 204 and 205 responses retain their exact status but are no-content outcomes, not successful
rendered Pages, and receive no viewport screenshot, full-page screenshot, or rendered DOM. Final
non-followed 3xx responses and explicit HTTP 4xx/5xx responses likewise retain exact status and
bounded diagnostic, network, console, and Page-error evidence, but receive no normal Page
artifacts. HTTP 200 soft challenge or block documents are not heuristically classified yet.

A selected rerender is an explicit new Render Run. It never retries in place and never changes an
existing observation. Target membership is not re-derived from current SitePages when queued work
starts; removing or suppressing a Page workspace does not rewrite an existing Run.

Three consecutive explicit HTTP 429 outcomes open a render circuit for that requested host. Later
selected targets on that host are persisted as `skipped` with
`host_rate_limit_circuit_open`, no navigation status, network rows, or artifacts because Chromium
was not called. A successful or non-429 response resets the consecutive count, and other hosts are
independent. `Retry-After` is retained in the safe response-header evidence, parsed as a bounded
signal, but never causes a worker sleep. Repeated HTTP 503 responses open the circuit only when
each has a valid `Retry-After`; repeated 403, 404, or generic 5xx responses do not open it.

## Runtime

Install and verify Chromium explicitly:

```powershell
cd backend
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
python -m playwright install chromium
python -m app.browser_check
```

Run the bounded local fixture benchmark with `python -m app.render_benchmark`. It reports capture
duration, observed encoded network bytes, bounded event counts, and artifact bytes without contacting an
external website.

The worker reports package and Chromium availability in its capability metadata. API requests and
jobs never download a browser automatically. Rendering uses one Chromium process per Render Run
and a fresh non-persistent context for every Page.

## Security policy

- Request interception is installed before a Page exists and therefore before navigation.
- Only GET, HEAD, and OPTIONS are allowed.
- Every HTTP(S) request, including redirect hops and subresources, passes destination validation.
- Main-frame navigations must remain within the frozen Run scope.
- Private, loopback, link-local, reserved, and multicast destinations are blocked by default.
- Service workers, popups, downloads, WebSocket/EventSource constructors, and blocking dialogs are
  disabled or dismissed.
- No cookies, authorization values, request bodies, response bodies, or persistent browser profile
  are supplied or stored.
- Sensitive query values and credential-bearing headers are removed before event persistence.
- Chromium is launched without ambient proxy inheritance.

Resource and total network budgets use Chromium CDP observed encoded-byte events, not declared
`Content-Length`. At a crossing, later requests are blocked and active page loading is stopped.
Enforcement can overshoot by the bytes Chromium transfers before reporting the next event. The
wall-clock limit remains an independent hard worker bound.

Python validation does not pin Chromium's independently resolved connection. Browser capture retains
a documented DNS rebinding boundary; see [Network security](network-security.md).

## Evidence and retention

Rendered HTML is gzip-compressed; PNG is stored without additional compression. Both use SHA-256
content addressing, atomic writes, and reference-aware deletion. Artifact paths are derived only
from hashes. Rendered DOM is served as `text/plain` and displayed as escaped React text.

Capture states are `capturing`, `completed`, `completed_with_warnings`, `failed`, `skipped`,
`cancelled`, and `interrupted`. Run counters distinguish attempted, successful, failed, and skipped
targets. Worker cancellation and expired leases leave durable Run/observation terminal state.
Historical Scan counters and observations are not rewritten. The Rendered
workspace derives its outcome summary from retained observations, so legacy renderer-v1 rows such
as `completed` plus HTTP 429 are still presented truthfully.

Rendered operational summary buckets are mutually exclusive: successful render, no-content
response, HTTP redirect, HTTP error excluding 429, rate limited (HTTP 429), skipped after host
throttling, and technical failure. Artifact count is separate evidence-retention information and is
not an operational outcome. A final non-followed 3xx retains the row label `HTTP redirect` and is
not a technical browser failure.

Renderer version 2 names the response-first classification and artifact-eligibility semantics.
Browser policy remains version 2 because request interception and browser safety policy did not
change, and capture schema remains version 2 because persisted shapes did not change. Renderer-v1
observations remain readable and are never rewritten.

## Discoverability

The Site Rendered workspace provides Run creation, history, active progress, Run detail, bounded
server-side observation filtering/pagination, and selected rerender. Persistent Page detail exposes
bounded render history. Scan detail links to its associated Run when present; the historical Scan
Rendered tab remains readable. Rendered network and DOM evidence do not feed static Resource
Inventory; see [Resource Inventory](resource-inventory.md).

Deleting a source Scan preserves Site-owned Run evidence and nulls optional Scan/snapshot
provenance. Browser evidence also has an explicit independent deletion lifecycle:

- deleting an observation removes its network, console, Page-error, and artifact relationships;
- its frozen `RenderRunTarget` remains with `evidence_deleted_at`, presented as **Evidence deleted**;
- a target with no observation and no marker is **Not attempted**;
- queued/running Runs and Runs with active jobs reject target evidence deletion even when the
  selected targets currently have no observations;
- every retained observation remains inspectable even when response-first renderer semantics
  intentionally produced no viewport, full-page, or DOM Page artifacts, including HTTP errors;
- historical execution counters remain unchanged while retained counts are derived from current rows;
- rerendering a deleted or unattempted target creates a new Run and never restores old evidence;
- shared content-addressed `ArtifactBlob` records/files survive until their final reference is gone;
- database deletion commits before best-effort physical file removal.

The UI reports database deletion as successful even when post-commit physical file cleanup returns
warnings. Those cleanup warnings remain visible after observation or Run navigation and for legacy
bulk/Scan purge actions; they do not imply that committed evidence deletion rolled back.

Site purge removes Site-owned Runs and legacy Scan-bound browser evidence for that Site without
removing Pages, Scans, snapshots, Performance, Accessibility, notes, or categories. Scan purge
removes legacy observations and Site-less ad-hoc Runs owned by the Scan; linked Site-owned Runs
remain independent. Active affected Runs must finish or be cancelled before deletion.


## Experimental task probes (explicit single-Page Render Run)

Market Atlas requires observable customer-task states rather than inferring a working journey from a
static URL or screenshot. A manual Site/Page Render Run may request one allowlisted probe by
including a top-level "task_probe" field in its existing create payload, for example:

    {"resource_ids": [123], "task_probe": "native-disclosure-v1"}

The capabilities response advertises keyboard-focus-v1 and native-disclosure-v1. The first performs
Tab and Shift+Tab without activating a control. The second focuses the first eligible, visible,
initially closed native details/summary control outside a form and attempts to open and close it with
Enter. It samples at most twelve candidates. Neither probe submits a form, follows a link, fills
fields, creates an account, selects a product, or places an order. No arbitrary scripts or selectors
can be supplied through the API. An explicit single active Page is required, private-network scope
is refused, and known account and transaction paths and query URLs are excluded. Ordinary Scan
Runs, manual Runs without the option, and later rerenders do not execute a probe.

Normal Page artifacts are captured before simulated input. For the probe, the existing request
handler fences subsequent requests; Chromium is set offline, CDP blocks further URL requests and
stops active loading. Failure to establish these conditions prevents input. This is a bounded
offline observation, not a security isolation certification. The initial Page load still uses the
existing browser policy and has its documented limitations. A redirect away from the exact
requested URL prevents input. A changed document identity invalidates retained probe screenshots.
Probe route/console/error counts describe events actually observed during this phase, not a complete
count of all browser or network activity. The normal duration includes the probe; do not compare it
with ordinary Render durations as a performance metric.

The existing immutable RenderedObservation owns the distinct task_probe_manifest text artifact
and up to three task_probe_before, task_probe_action and task_probe_recovery PNGs. The manifest
records protocol, mode, observed state, outcome, stop reason, document identity digest, and each
step's state and image digest/size/dimensions. Missing images, incomplete recovery, blocked
collection or unavailable controls remain distinguishable. The ordinary viewport and full-page
artifacts are not replaced. Existing artifact retrieval and deletion apply; no new database tables
or collector queues. The 2 MB per probe image ceiling and 12-second action budget remain subordinate
to the existing Page duration limit. A completed Render Run refers to the baseline Page capture;
a missing or partial probe manifest does not establish interaction success.

These observations do not establish accessibility conformance, live checkout, online enquiry
completion or error recovery for a backend-dependent customer task. The next integration must bind
the separate manual Run, exact Page, observation and original image digests to the selected Market
Atlas assessment before using them in a report. Do not relabel a complete static journey or clear
a customer-task gap merely because this limited probe ran.

Task probe scope v1 is additionally frozen to the exact selected public HTTPS document's host and path prefix, with no subdomains or redirects. The selected Page must first be inside the saved Site scope. This does not loosen excluded hosts or paths, permit private networks, or replace browser destination checks. Both API capabilities and every compatible worker advertise `task_probe_scope_version=exact-public-document-v1` and the supported modes. Older or mixed worker pools must not be used for automatic Atlas dispatch. Normal Render Runs and their capability rules remain unchanged.

### Native product-option probe

An explicitly selected `native-variant-v1` Render Run exercises one visible native single-select with product-option markup hints after the same offline setup. It requires a nonempty initial choice and a distinct enabled alternative, rejects multiple selectors, personal-data forms and obvious shipping/account/payment fields, and uses the native selection API by index without submission. It records before/action/recovery evidence, stops on a replaced control, changed option identities or values, or document change. No option values, labels or user input are retained in the manifest. The state is a local native selection API observation, not proof of live availability, pricing, stock, pointer/keyboard usability or purchase behavior. The API and workers advertise the mode using the existing capabilities list. The controlled real-renderer network test now covers both disclosure and option selection; it must pass before live use. Existing modes and ordinary Runs are unchanged.

### Request fence lifetime

The task-probe renderer advertises `task_probe_fence_version=close-before-unroute-v1` in API and worker capabilities. It checks the monotonic fence both before asynchronous request metadata collection and immediately before admitting a request. Probe context closure keeps routes installed, including unsuccessful setup and teardown. New manifests report the fence version, whether context closure returned successfully, and route event counts after teardown. An unsuccessful close cannot be presented as a fully observed probe. These local controls and event counts are not proof of network isolation; the real-renderer fixture-server gate still must pass. Ordinary capture teardown remains unchanged.

### Frozen producer contract

New explicit probe Runs freeze `task_probe_fence_version=close-before-unroute-v1` in their server-generated configuration. The worker checks any frozen requirement before capture. Historical configurations without the marker remain readable and executable; an incompatible requirement or a marker on an ordinary Run is rejected. Ordinary rerenders strip both probe configuration fields. A client must not treat a manifest from a newly marked Run as compatible unless its recorded request-fence version satisfies that requirement. This is contract provenance, not a network-isolation test.
