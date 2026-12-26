# Frontend Service Worker

The service worker (`src/script/sw.template.ts`) handles offline support,
caching, and connectivity state. It is a template file -- the build process
replaces `__BUILD_ID__` placeholders with the current build cache ID before
writing it to `lagniappe/web/static/sw.js`.

## Caching Strategy

The service worker owns four Cache API stores:

| Store | Name | Purpose |
|---|---|---|
| Cache | `static-cache` | Static assets (current JS chunks, CSS, fonts, static images) |
| Cache | `response-cache` | Cacheable dynamic API/page responses (HTML, JSON) |
| Cache | `asset-cache` | Cacheable private binary assets (`/assets/<key>/<name>` images) |
| Cache | `share-target-cache` | Short-lived staged Web Share Target payloads (`/__lp-share-target/<id>/*`) handed off to Home's AI composer |

The response itself is the single source of truth for its validator. Cached
responses retain their server-provided `ETag`, so there is no parallel
IndexedDB validator store to coordinate or invalidate.

### Request Classification

Cross-origin requests bypass the service worker so third-party scripts and
provider-owned telemetry keep their browser-defined request modes and redirect
handling. Every same-origin fetch is classified into one of three categories:

**Static** (`isStatic`) -- fonts, images, chunks, the offline page, and files
ending in `.css`, `.js`, `.mjs`, `.map`, `.json`, `.txt`, or `.ico`:

- Strategy: **cache-first**
- On hit: return cached response immediately
- On miss: fetch from network, cache if successful and storage is permitted,
  return response
- Static GETs retry network failures and unmarked 500/502/503/504 responses
  twice, after 250 ms and 750 ms (three attempts total). Retries bypass the HTTP
  cache and remove conditional validators while retaining the versioned URL,
  credentials, and other request settings.
- Aborted requests, non-GET requests, other HTTP errors (including 404), and
  responses marked `X-Lagniappe-Error` are not retried. Failed responses are never
  cached. Exhausted network failures return 503; exhausted HTTP failures follow
  the existing upstream-error handling.
- On service-worker activation: core shell, offline replay/sync, form, and
  primary-view JS chunk URLs (and their transitive static imports), including
  build-ID query strings, are warmed into `static-cache` from the build-injected
  precache allowlist using the same retry policy (`PRECACHE_CONCURRENCY = 4`).
  Heavy or specialized chunks (`document.js`, `filePdfPreview.js`, `builder.js`,
  `admin-tools.js`, `automations.js`, `ingress.js`, and cold views such as
  `views/public.js` and `views/analytics.js`) are cached on demand on first
  visit via the cache-first static handler. Warming remains best-effort: one
  exhausted asset does not prevent other assets from being cached. Successful
  `no-store` responses are not cached, including after recovery.

**Cacheable** -- all non-static GET requests:

- Strategy: **network-first with ETag validation**
- Stores `/assets/<key>/<name>` binary assets in `asset-cache` and all other
  cacheable GETs in `response-cache`
- Sends `If-None-Match` with the ETag on the cached response
- On 304: return the cached response with `X-Lagniappe-Updated: false`
- On 200: cache and return the response unless the response is
  `no-store`, redirected, or carries a cache-invalidation instruction
- On 401/403/404/410: discard any previously cached entry for that URL so
  removed images or revoked permissions cannot linger offline
- On network error: return a stale cached response if available; otherwise
  return the offline document for navigation or an explicit 503 for non-navigation
  requests

When a cached response exists and connectivity is not known to be offline, all
dynamic GETs wait for conditional network validation. The cached response is
used only after a 304 or an actual network failure. This prevents slow requests
from returning stale application state based on an arbitrary deadline while
preserving ETag storage and offline reuse.
`shared/request.ts` exposes the worker marker as `response.updated`; refresh
consumers skip DOM reconciliation when it is `false`.

`/l/token` is classified as network-only because returning a cached token would be
functionally incorrect. `/l/ping` bypasses the worker entirely. Neither caller
adds request-side `no-store` or `Cache-Control` directives: cacheability is
server-owned through `g.NO_CACHE` and the application `after_request` hook.

Permission-protected routes that require live content declare
`@permission(..., no_store=True)`. This establishes `Cache-Control: no-store`
before conditional request handling, prevents a server-side `304`, and makes
the worker discard any older response cached for that URL. Setting the policy
only inside the route handler is too late because the permission decorator may
complete a matching conditional request without invoking the handler.

Conditional requests are cloned from the original `FetchEvent` request so
navigation redirect handling is preserved. Redirected and `opaqueredirect`
responses are returned to the browser but discarded from the service-worker
cache.

**Everything else** (POST, PUT, DELETE):

- Strategy: **network-only**
- Passed straight to the network
- On network error: return 503 with error context sent to Sentry
- Unmarked upstream HTML 500/502/503/504 responses are never cached or passed
  to application rendering. Mutations receive the application JSON error
  envelope and are never replayed automatically.

### ETag Management

ETags travel with cached responses. The flow is:

1. Look up the cached response and read its `ETag` header
2. If found, add `If-None-Match: {etag}` to the request
3. If the server returns 304, serve the cached body with the unchanged marker
4. If the server returns 200, replace the cached response
5. If 304 arrives but no cached response exists (edge case), re-fetch without the ETag

Ordinary dynamic ETags include the App Engine deployment identity as well as
the frontend `BUILD_ID`. The deployment component invalidates server-rendered
HTML after backend or template-only deploys; `BUILD_ID` remains the identity of
the prebuilt frontend artifacts and service worker.

Private `ImageAsset` routes (`/assets/<key>/<name>`) instead use a
deploy-independent `ETag` (`asset_etag_fingerprint` in `lagniappe/web/auth.py`)
hashed from the stored blob identity (`path`, `generation`, MD5 `fingerprint`,
`visibility`) plus the viewer's identity and authorization fingerprint. Live
`Action.VIEW` permission checks still run before any `304`, so deploys, starring,
and unrelated Page edits return `304` without re-reading GCS, while replacing or
removing the image or changing permissions invalidates immediately.

## Cache Invalidation

Two invalidation mechanisms exist:

### ETag-Based Stale Response Cleanup

When a cacheable response arrives with a changed ETag on qualifying routes (`/`, `/get*`, `/categories/*`, `*/index`, `*/rows`), the service worker deletes sibling cached responses for the same URL path (different query params). This handles cases where index pages change their query parameters (pagination, filters) and old cached versions become stale.

Cursor-bearing row requests use the same cacheable GET path as any other row
request. Datastore/API errors are handled by the normal application error path;
the service worker does not transform cursor failures into frontend reload
messages.

### Server-Triggered Full Invalidation

If a response includes the `X-Lagniappe-Invalidate-Cache` header, both
`response-cache` and `asset-cache` are deleted. The service worker then fetches
a fresh CSRF token and validates the user session with confirmation that those
caches were cleared. This is used for events like logout, permission changes, or
site-wide updates that require a clean slate.

Invalidation-bearing responses use server-owned `Cache-Control: no-store` and
bypass conditional 304 responses. The browser HTTP cache is separate from Cache
Storage: deleting `response-cache` cannot remove HTTP-cache metadata, and a 304
can retain an older invalidation header. The worker also rejects flagged Cache
Storage entries and replaces them through an unconditional reload fetch. A new
deployment's existing deployment/build ETag components invalidate older HTTP
entries created before this policy.

Home ETags still include the user's modification timestamp and authorization
fingerprint, so permission edits require a fresh representation. A revision-
checked cache acknowledgement clears only its flag; it does not change the user
timestamp merely to break header replay. Dynamic invalidation responses wait
for the acknowledgement attempt before being returned to the application.

The server acknowledgement is complete only when the token response is OK and
nonempty and `POST /l/validate-user` returns an OK JSON response with
`cacheCleared: true`. Failures are reported with stage/status metadata only.
The worker does not spin a private retry loop: the server retains its
invalidation flag, so a later response repeats the header and starts another
coalesced acknowledgement attempt.

## Quota Management

`maybeEvictForQuota()` runs after each new cache entry, throttled to at most once
per 60 seconds. If storage usage exceeds 90% of quota, it deletes up to 200 of
the oldest cached entries across `response-cache` first and then `asset-cache`
(cache keys are in insertion order). The VM harness proves the
unavailable/failing estimate paths, throttle, threshold, and bounded oldest-first
batch.

## Lifecycle Events

### Install

Calls `skipWaiting()` to activate immediately rather than waiting for all tabs
to close.

### Activate

Refreshes application-owned cache state on activation:

1. Deletes obsolete `static-cache*` builds and `response-cache` (keeping
   `asset-cache` and unrelated origin caches intact so unchanged private images
   revalidate with `304` after a deploy)
2. Opens the static cache and caches `/offline`
3. Claims all clients
4. Warms the current dynamic JS chunk URLs into the static cache

This ensures a clean start after a service worker update. Main app chunks use
stable filenames on disk, but Rollup-generated imports and the service-worker
precache list use build-ID query strings such as
`/chunks/shared.js?v=b824d23e`. This binds an entrypoint to the matching chunk
generation instead of letting a cache-first response mix two builds. Activation
deletes prior static-cache entries and warms only the current build. Because the
query string is part of both the Cache API and HTTP-cache key, App Engine can
serve `/chunks/*.js` with a long-lived immutable policy. The layout templates
keep owning the versioned `/script.js?v=...` entrypoint. The `controllerchange`
listener in `main.ts` clears cached recent search results, publishes the
current connectivity state to the replacement controller, and runs
`syncView()` when the new service worker takes control.

Registration starts before view loading and does not block it. Public pages
skip the authenticated health-check and synchronization lifecycle.

Static retries apply only to worker-controlled requests and its own precache
fetches. Initial module preloads can start before a newly registered worker
controls the page, so this policy does not guarantee recovery of first-visit
bootstrap downloads. It does not reload the page or replay application writes.

`main.ts` sends the worker a versioned `connectivity-state` message with four
independent fields: browser link state, application-server reachability,
document visibility, and controller availability. The worker validates the
protocol/version and all four field values before using browser/server state to
choose network or cached behavior. `/l/ping` remains the authority for server
reachability; `navigator.onLine` remains a scheduling hint.

Every foreground sync publishes the document's current state before starting
view loading, then publishes the health-check result when it settles. A new
document starts with server reachability `unknown`. Publishing that initial
state matters: navigation can cancel the previous document's pending ping and
leave the shared worker with its `offline` result. The new view's lazy GETs must
perform normal network validation while its own health check is pending.

### Fetch

Routes requests through the classification logic above. Extension URLs (`extension://`) are ignored entirely.
Cross-origin URLs are also ignored and proceed through the browser's normal
network path.

### Web Share Target

The web app manifest (`config/constants.py`, synced by `runner/deploy.py` and `installer/config_builders.py`) registers `POST /tools/share-target` (`multipart/form-data`) as a PWA share target for shared text, links, and files (valid MIME categories/extensions only—Chromium rejects `*/*`).

1. The service worker intercepts `POST /tools/share-target`, parses the shared `title`, `text`, `url`, and up to 12 non-empty `files`, prunes expired (>15 min) or overflow (>5) entries in `share-target-cache`, stages the payload under `/__lp-share-target/<id>/`, and returns a `303 See Other` redirect to `/?share=<id>`.
2. `GET /?share=<id>` bypasses `response-cache` writes and root ETag validation while still falling back to cached `/` offline. Unauthenticated visits to `/?share=<id>` redirect to `/users/login?next=/?share=<id>` so the staged share survives sign-in.
3. On Home load (`src/script/views/home.ts`, `src/script/shared/shareTarget.ts`), the view strips `?share=` from the URL, consumes and deletes the single-use cache entry, opens `tools:CreateToolReport`, and pre-fills instructions and files for review without auto-submitting. Logout (`src/script/shared/logout.ts`) clears `share-target-cache`.
4. Direct `GET /tools/share-target` visits fall back to a `no-store` redirect to Home (or sign-in when unauthenticated).

## Connectivity Messages

The service worker receives the versioned `connectivity-state` message from the
active page. It uses that state to make cache/network decisions. When App
Engine or another upstream returns an unmarked HTML 5xx, the worker emits the
versioned `upstream-unavailable` message to controlled pages. The message
contains only bounded status, method, route class, server/trace presence, and
connectivity state; it contains no URL, query, response body, or entity data.

## Error Handling

The service worker has its own `captureError()` function (separate from the
app's `shared/errors.ts`). It forwards errors to Sentry when Sentry is
available.

Navigation errors use the cached offline document when no cached response is
available. AJAX GETs and mutation failures return a JSON 503 payload
(`{"ok": false, "error": "You are offline"}`); other non-navigation requests
receive a plain-text 503. This prevents token, fragment, script, or image
requests from treating the HTML offline page as a successful response.

An upstream 500/502/503/504 is distinct from offline state. If a dynamic GET
has a cached response, the worker returns it with explicit
`X-Lagniappe-Upstream-Unavailable` and `X-Lagniappe-Stale-Cache` markers. With
no cache it returns an application-owned 503 with `Retry-After: 5`. The shared
request wrapper retries safe GETs once after 500 ms, never injects raw upstream
HTML, and leaves mutation results visibly uncertain without replaying them.

## Template Variables

| Variable | Replaced With | Purpose |
|---|---|---|
| `__BUILD_ID__` | Build cache string | Embedded as `SW_VERSION` and recorded in `build.json` so the browser detects a new frontend generation |
| `/* __BROWSER_PROTOCOL__ */ null` | `config/browser_protocol.json` | Gives the standalone worker the same versioned message/event and connectivity-state vocabulary as the main bundle and Python message producers |
| `/* __PRECACHE_URLS__ */ []` | JSON array of versioned core/offline Rollup output chunk URLs | Lets activation warm the current build's core shell, offline sync/replay, form, and primary-view JS cache keys into `static-cache` without fetching cold-path chunks |

The `updateServiceWorker()` Rollup plugin in `build/utility.mjs` handles the replacements and writes the output to `lagniappe/web/static/sw.js`.
