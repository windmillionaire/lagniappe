# Frontend Overview

The frontend lives in `src/` and is split into two concerns: TypeScript application code (`src/script/`) and styles (`src/style/`). Rollup bundles everything into chunks that are served from `lagniappe/web/static/`.

## Entry Points

### `main.ts` (app and public pages)

The primary entry point for logged-in users, and for public pages that need
shared infrastructure such as analytics. On DOM ready it:

1. Sets test mode when the page is served in the testing environment.
2. Sends a fire-and-forget analytics view event when analytics metadata enables it.
3. Runs `syncView()` to initialize the current view and server-health state.
4. Registers global `error` and `unhandledrejection` listeners that route to Sentry via `captureError`.
5. Registers `visibilitychange`, `focus`/`blur`, `pagehide`/`pageshow`, and `online`/`offline` listeners for server health, view sync, and sync deregistration/registration. `ConnectivityState` retains separate browser, server, visibility, and service-worker-controller signals. Hiding a view suspends it directly without an unnecessary `/l/ping`; a visible tab in a blurred window may retain only rendered deferred-operation polling for up to ten minutes. Foreground transitions perform one health check and one polling catch-up.
6. Registers the service worker (`sw.js`) and publishes versioned connectivity state to its cache policy. The worker does not carry application update events.
7. Calls `updateUserData()` to sync the user's timezone, except when `<meta name="mode" content="public">` marks a public page. Browser geolocation remains untouched during ordinary startup. Initializing a `LocationBox` starts the separate location update, serialized after any in-flight timezone update, and its first Places query waits for that location update.

`getView()` finds the `[lp-view]` element, reads its `data-kind` attribute,
dynamically imports the matching view module from the `VIEWS` registry,
instantiates it, and calls `init()`. Search initialization happens during
`Core.init()`.

Re-initialization is handled on `pageshow` (bfcache) events, which re-check server
health and force view sync. `Core.sync()` schedules offline replay, re-registers
document/widget polling ownership, and runs one shared catch-up. Only changed
entity/collection results invoke their focused probe or refresh route.

### `login.ts` (unauthenticated)

A separate bundle for the login page. It initializes the focused Identity
Platform REST client, selects the server-rendered login form, and coordinates
form transitions through `login:show-*` events without loading a provider-owned
Auth SDK. The client/server trust boundary, Google button iframe and CSP,
verification delivery, account states, and recovery behavior are documented in
[AUTHENTICATION.md](AUTHENTICATION.md).

### `sentry.ts` (conditional production monitoring)

A separate local bundle for `@sentry/browser`. Production templates load it
only when error reporting is enabled and a browser DSN is configured. It loads
as an async, low-priority module so a slow or unavailable SDK cannot hold up
the app or login module. Reporting before the SDK is ready is best effort.
It initializes from the rendered
installation `SENTRY_JS_DSN`, explicitly disables default PII, and applies the
shared browser event sanitizer. Browser events can therefore use a separate
Sentry project from backend events.
The entry exposes only the five APIs used by the shared reporting helpers;
unused SDK exports can be removed by Rollup without changing default error
integrations or the sanitizer.

## View registry

`src/script/viewRegistry.ts` maps `data-kind` values to lazy-loaded view
modules:

```
project  → views/project    (extends Entity)
page     → views/page       (extends Entity)
home     → views/home       (extends Core)
manual   → views/manual     (extends Core)
results  → views/results    (extends Core)
builder  → views/builder    (extends Core)
user     → views/user       (extends EntityIndex)
form     → views/base/index (EntityIndex)
category → views/base/index (EntityIndex)
task     → views/base/index (EntityIndex)
file     → views/file       (extends Entity)
analytics → views/analytics (lazy dashboard accordion loader)
```

When `getView()` runs, it reads `data-kind` from the `[lp-view]` element,
dynamically imports the matching module, instantiates it with the DOM node, and
calls `init()`. The active view is stored for access by the health check and
sync systems.

The manual view delegates section navigation and command-copy actions from its
stable root, so AJAX section replacement does not discard its listeners.

## Shared Utilities (`shared/`)

Internal modules import shared helpers from their concrete owners. The
`shared/index.ts` facade still exposes other shared APIs for application
composition; transitions and recent-search cleanup use direct imports only.
Modules:

| Module | Purpose |
|---|---|
| `analytics.ts` | `analytics.tag()` and `analytics.view()` track page loads and public views using page metadata. The server records successful logins. |
| `connectivity.ts` | `ConnectivityState` and the shared `connectivity` instance -- explicit browser-link, server-reachability, visibility, and service-worker-controller state. |
| `endpoints.ts` | Public import for browser URLs generated from Flask. Widgets use helpers such as `ENDPOINTS.Filters(settings)`. The [frontend build guide](INFRA_BUILD.md#browser-endpoints) covers adding and refreshing bindings. |
| `polling.ts` | `PollingCoordinator` -- one adaptive, visibility-aware scheduler with periodic/foreground and immediate/scheduled subscription modes for entity, channel, document, operation, form-lock, and ingress state. Subscription-owned visible-blur eligibility lets rendered deferred operations retain their normal cadence for at most ten minutes without waking other work. Notification state piggybacks on any poll and uses one personal-state-only request after a cold `/l/ping` miss. |
| `notificationState.ts` | Parses `X-Lagniappe-Notification-State`, stores the latest generation/revision/count before the lazy menu loads, updates the badge, and publishes state changes to menu/coordinator consumers. |
| `deferredOperations.ts` | `DeferredOperationManager` -- owner-authorized operation subscriptions and revision-aware terminal destination reconciliation. |
| `errors.ts` | `captureError()`, `captureNetworkError()`, and `configureSentry()` -- collect DOM context from the nearest widget/component/view elements and forward to the configured local Sentry bundle + console. The client initializes only when an installation DSN is rendered. Its event processor removes SDK request payloads and identity context, applies the exact diagnostic-header allowlist, recursively redacts recognized credentials/payloads, and bounds nested context. |
| `request.ts` | `request.get/post/put/patch/delete` -- wraps `fetch` with CSRF token injection, targeted retry for responses explicitly identified as CSRF failures, 422 validation error handling, redirect following, and JSON/HTML content-type detection. A service-worker `X-Lagniappe-Updated: false` marker is exposed as `response.updated === false` so refresh consumers can skip unchanged DOM work. |
| `sync.ts` | `SyncManager` -- revisioned collaborative-document synchronization through `/l/sync` and shared document polling, including offline document-delta replay. See [SYNC_ARCHITECTURE.md](SYNC_ARCHITECTURE.md). |
| `modal.ts` | Native `<dialog>` modal system: `Modal` (base), `DeleteModal`, `HelpModal`, and `OfflineModal`. Uses `showModal()`, `closedby="any"` (with a Safari pointerdown/pointerup fallback), pure-CSS scroll containment, native focus trapping/inertness, and hidden-menu trigger focus restoration. |
| `popover.ts` | Native Popover API helpers (`isPopoverOpen`, `showPopover`, `hidePopover`, `overlayHostFor`, `createTriggerToggleGuard`, `positionFixedPopover`). Mounts nested overlays inside the nearest open `[popover]:popover-open` or `dialog[open]` so top-layer overlays stay interactive and dismiss LIFO. |
| `offline.ts` | IndexedDB primitives for document sync records and explicit offline mutation records. |
| `offlineQueue.ts` | `OfflineQueue` -- serializes explicit `lp-offline` mutation commands, restores optimistic overlays, replays commands, and hands conflicts to `EditWatcher`. |
| `protocol.ts` | Connectivity worker-message validation and construction. Server state does not cross the service-worker boundary. |
| `user.ts` | `updateUserData()` performs the retryable startup timezone update without browser geolocation. `updateUserLocation()` is started by `LocationBox`, requests geolocation on demand, and serializes its session write after the timezone update so client-side session-cookie responses cannot overwrite one another. |
| `transitions.ts` | `withTransition()` and its shared queue: batches same-turn DOM commits, joins nested calls, and resolves after the update without waiting for the animation. |
| `storage.ts` | Best-effort `localStore` and `sessionStore` adapters; `clearRecentSearchResults()` synchronously removes `recent-` keys from local storage and propagates storage errors. |
| `utilities.ts` | `debounce()`, `showBriefly()` (transient feedback using the shared transition scheduler), `waitForAttribute()` (MutationObserver-based attribute wait), `generateElementId()`, `areEqual()` (deep JSON comparison), `base64ToUint8Array()`, `uint8ArrayToBase64()`. |

## Forms (`forms/`)

FormController, FormRenderer, and reusable controls live in `forms/`.
`forms/revisions/` groups the lazy EditWatcher service, its reconciler, review
modals, and detached preview adapter. Pure representation comparisons and
migration notices are separate sibling modules. FormWidget retains the widget
and replacement lifecycle in `widgets/base/formWidget.ts`.
See [Frontend Forms](FRONTEND_FORMS.md) for ownership and service contracts.

## Frontend type checking

Run `npm run typecheck` with the Node version in `.nvmrc` after `npm ci`.
The compiler strictly checks native TypeScript in `src/script/` without emitting
files (`tsconfig.json` keeps `allowJs: true` solely for the generated registries
under `src/script/generated/`). All authored frontend modules use `.ts`, and
shared declarations live in `src/script/types/`.
Use explicit extensions on relative runtime imports and `import type` for
type-only imports. Keep syntax erasable so the repository's Node tests can
load TypeScript directly.

## Styles and build output

Authored styles live in `src/style/`. CSS files own layout and behavior;
`styles.yaml` and `icons.yaml` define semantic records shared by JavaScript and
Jinja. `pipeline.json` connects those inputs to Tailwind, Rollup, and the
generated Python maps.

### Automatic dark mode

Lagniappe follows the browser/OS color scheme automatically via
`<meta name="color-scheme" content="light dark">` in document templates and
`:root { color-scheme: light dark; }` in `src/style/main.css`—there is no
client-side toggle, cookie, or inline head script. Semantic surface tokens
(`--color-canvas`, `--color-surface`, `--color-surface-raised`, `--color-nav`,
`--color-nav-border`, `--color-code`, `--color-code-ink`) and all entity-kind
scales (`bg`, `light`, `default`, `dark`, plus `solid`/`solid-hover` fills for
white-ink buttons and checked controls) bind light/dark OKLCH primitives with
`light-dark()` and a `@media (prefers-color-scheme: dark)` fallback. Keep
`color-mix()` calls in `oklab` (never `oklch`, which mishandles low-chroma
neutrals in Chromium). Signature pads/images and PDF pages stay on light
paper (`color-scheme: light`). Public and signed-in HTML artifact iframes
inherit the site’s color scheme so the embedded document can respond to
`prefers-color-scheme`, and use semantic surface/canvas backdrops
(`--color-surface` / `--color-canvas`) so dark-mode loads and transparent
dark-scheme documents do not flash white; light-only documents without
`color-scheme` still receive an opaque white canvas from the browser’s
color-scheme mismatch rule.

Read [INFRA_BUILD_STYLES.md](INFRA_BUILD_STYLES.md) before changing shared
styles or icons. Read [INFRA_BUILD.md](INFRA_BUILD.md) for bundles, chunks,
service-worker generation, and release output.

## Directory Structure

```
src/
├── script/
│   ├── main.ts              # App entry point
│   ├── login.ts             # Login entry point
│   ├── sentry.ts            # Conditional local browser monitoring
│   ├── sw.template.ts        # Service worker template
│   ├── config/                # Editor configuration
│   ├── elements/              # Form elements (see FRONTEND_ELEMENTS.md)
│   ├── forms/                 # Form controllers, controls, and revisions (see FRONTEND_FORMS.md)
│   ├── login/                 # Login form classes
│   ├── shared/                # Shared utilities (above)
│   ├── views/                 # View classes (see FRONTEND_VIEWS.md)
│   └── widgets/               # Widget classes (see FRONTEND_VIEWS.md)
└── style/
    ├── main.css               # CSS entry point
    ├── base.css, interaction.css, media.css, motion.css, state.css
    ├── navigation.css, tables.css, forms.css
    ├── attributes.css, buttons.css, links.css, content.css
    ├── editor.css, fonts.css, kinds.css
    ├── styles.yaml            # Tailwind class definitions
    ├── icons.schema.json      # Material icon record contract
    └── icons.yaml             # Semantic glyph/fill definitions
```
