# Testing Writing Tests

For native Node cases, shared fixtures, and troubleshooting, see
[TESTING_JAVASCRIPT.md](TESTING_JAVASCRIPT.md).

Use this guide when adding, reshaping, or reviewing tests.
Commands and suite setup live in [TESTING.md](TESTING.md).

## Basic Test Review Checklist

Use these questions before adding a test and when reviewing an existing one.
They adapt [Software Engineering at Google, chapter 12](https://abseil.io/resources/swe-book/html/ch12.html).

- Does the test protect a meaningful behavior or policy worth maintaining?
- Does the test name a behavior and the outcome that matters?
- Does it exercise a stable entry point with the owned logic intact?
- Does it check results, with a reason for any interaction requirements?
- Are the relevant setup, action, and expectation apparent?
- Are expected values independent of the implementation's calculations?
- Do helpers remove distraction without hiding the scenario or its outcome?

Name a plausible wrong result that should fail the test. A type check, import,
nonempty result, or call count is sufficient only when that is the contract.
Check the particular output being claimed: a correct stored date does not prove
its filter timestamp or displayed date is correct. Do not derive an expected
value from the production property whose output is under review.

Keep useful data tables, focused assertion helpers, and multiple assertions
that describe one behavior. Retry limits, transaction ordering, forbidden I/O,
and command arguments can make interactions meaningful. A private function can
be the appropriate boundary for a reusable utility. Avoid mechanical rules
such as one assertion per test, no mocks, no loops, or no source-reading tests.

For tooling, source files may be the actual input to a parser or architecture
guard. Identify the policy first; exercise a prohibited example and a harmless
example when the matching behavior needs verification. Preserve deliberate
security allowlists and scope restrictions. Incidental source spelling or an
unexplained repository-wide count usually needs a more precise contract.

Keep good tests unchanged. Remove a test when it provides no meaningful
behavioral or policy protection; explain why no replacement is needed. When
deleting or combining useful coverage, identify the surviving assertions and
scenarios, or establish that the contract is no longer supported. Matching tags
or executed lines do not prove redundancy. Preserve meaningful distinctions
such as absent versus empty data and allowed versus denied access.

Incidental source spelling, entire warning sentences, and internal call
sequences need an explicit contract to justify exact assertions. Protocol
fields, command arguments, security allowlists, and essential diagnostic
information can require precision. Do not turn a low-value check into a more
elaborate test without first establishing what useful failure it detects.

When a test exposes a possible product or tooling bug, record the scenario,
expected and actual behavior, evidence, and uncertainty in the task's review
record. Do not change expectations, weaken assertions, or remove meaningful
coverage to fit suspected faulty behavior. Defer the dependent change when the
contract is unclear; keep unrelated improvement work moving.

Control time and other nondeterministic inputs at their boundary. Read the
contract before choosing exact expectations: two input paths may intentionally
normalize dates differently. Keep the conversion logic real and specify the
expected instant, display value, and filter value independently where claimed.

## Start With the Smallest Faithful Layer

Read the source owner, nearby tests, and relevant architecture documentation
before writing a test. Then choose the cheapest layer that can faithfully prove
the behavior.

| Layer | Use it for |
| --- | --- |
| Unit | Deterministic backend entities, properties, permissions, validation, retries, and service logic without Flask or a live app server. |
| HTTP | Offline Flask `test_client()` contracts for non-UI and negative route paths: auth/403s, CSRF exemptions, security headers/CSP, OIDC/webhook gates, and API envelopes (no browser, no live cloud I/O). |
| JavaScript | Frontend module behavior in Node, including jsdom DOM operations and simulated persistence; no live browser/server. |
| E2E | User workflows, happy paths, or browser lifecycle behavior that requires a real browser/server boundary, DOM, routing, storage, rendering, or multi-user interaction. |
| Tooling | Setup/config smoke tests, repository health, reporters, and runner behavior. Tooling tests must not import `lagniappe.core` or `lagniappe.web`, or execute Node. |

Do not keep procedural coverage in E2E merely because an E2E test can reach it.
Parsing, ordering, idempotence, queue deletion, retry classification, and
similar mechanics normally belong in unit or JavaScript tests. Let E2E prove
the visible or persisted result that depends on those mechanics.

## Write a Thin E2E Story

An E2E test should read as one user story:

1. Arrange only the state needed by the story.
2. Perform the real user action.
3. Observe the exact causal boundary when one is needed.
4. Assert the final visible or persisted outcome.

Prefer durable accessible roles, labels, and `data-role` or `data-widget`
contracts. For overlays, popovers, and modals, assert visibility via
`role="dialog"`, `role="listbox"`, `role="menu"`, `to_be_visible()`, and
`to_be_hidden()` rather than transport/layout internals (`data-positioned`,
`data-visible`, inline `style.left/top`, or `not_to_be_attached()` on modals).
Avoid generated IDs, transient child nodes, CSS decoration, private
component fields, and unqualified `first` or `last` locators.

Use `User.go()` for ordinary setup navigation. It checks the navigation status,
resets offline/mobile state, and waits for an initialized authenticated view
when the resource requires one. Navigate by a real link, history action, or
native browser control only when that navigation behavior is part of the story.

`User.go()` permits one reload when a same-origin startup script or stylesheet
returns an unmarked HTTP 503. The reload must fetch the failed assets
successfully and initialize the view. Recovered resource errors remain in the
browser diagnostics and are logged; other browser errors still fail. Document
errors, application requests, missing assets, and failed assertions without a
matching static 503 are not retried. Direct navigation, reloads, and later test
actions retain their ordinary behavior.

Keep helpers at the lowest reusable level:

| Scope | Location |
| --- | --- |
| One story | The test function |
| One file or feature | The test module or its definition helper |
| Reusable UI operation | `testing/elements/` or `testing/resources/` |
| Reusable E2E protocol/lifecycle boundary | `testing/utility/` |

Do not hide the outcome assertion inside a broad helper. A reader should be
able to see what behavior makes the test pass.

E2E sessions share a managed server and fixed test namespace. Never run E2E
pytest, `test-server`, or `browser-review` sessions in parallel. Put multiple
focused nodeids in one pytest invocation.

## Synchronize on the Cause, Assert the Outcome

Playwright locator assertions retry, so a visible-state expectation is usually
the best final assertion. It is not always a sufficient synchronization
boundary.

Retain the exact response, poll, replay, replacement, transition, or service
worker acknowledgement when either of these is true:

- the pre-action DOM could already satisfy the final visual assertion; or
- the action replaces or reconciles the nodes being observed.

For a normal mutation, match the request narrowly and then assert the UI:

```python
with expect_successful_response(
    user.page,
    method="POST",
    path="/l/pages/update",
    entity_key=page.key,
):
    update_button.click()

expect(user.locate("[data-role='saved-status']")).to_have_text("Saved")
```

The response is a transport boundary, not proof that DOM reconciliation has
finished. When an action replaces a widget, re-locate it from a durable root
after the boundary before asserting or interacting again:

```python
with expect_successful_response(user.page, method="POST", path="/l/update"):
    old_form.get_by_role("button", name="Save").click()

current_form = user.locate("[data-role='editor']")
expect(current_form.get_by_label("Status")).to_have_value("Complete")
```

For an ordinary same-page transition where old DOM cannot falsely satisfy the
assertion, use a locator expectation directly. Do not add background waits as a
ritual.

### Cross-document interaction readiness

`SiteResource.wait_for_interaction_readiness()` is a targeted boundary for an
authenticated, same-origin cross-document navigation whose startup transition
or deferred services can temporarily block pointer input. Call it after the
native link or history navigation and before the first interaction:

```python
link.click()
destination.wait_for_interaction_readiness()
user.locate("[data-role='action']").click()
```

It is intentionally not part of `User.go()`. Most direct setup navigations need
only view initialization, later same-page transitions should use their own
visible/workflow boundary, and public pages do not load the authenticated
bundle or its readiness markers. Never call this helper on a public page.
Its complete readiness/transition boundary is one navigation-aware Playwright
wait, so cache-driven document replacements do not exhaust a one-reload retry.

Some cold-loaded controls expose their portal before asynchronous activation
has finished replacing its options. If the component publishes `aria-busy`,
wait for that public contract to clear and then re-query the option or control.

### Polling, offline replay, and service workers

Use `expect_poll_result()` to observe a natural `/l/poll` result for one exact
subscription. Do not inspect private manager state or poll application entities
from Python while waiting for a browser workflow.

The next poll may legitimately report `unchanged` when it overlaps a mutation.
For a reconciliation story, prefer the published DOM revision or another
completion marker that proves reconciliation finished; do not require the
mutation to finish before the first observed poll.

Use `expect_offline_sync_replay()` when reconnect/reload must replay a specific
persisted mutation. Match the sync identity and request content, then assert the
fresh visible or persisted result. Queue internals and replay idempotence belong
in JavaScript tests unless the browser lifecycle is the behavior under test.

When user/session changes set `invalidate_cache`, arm a `page.context` response
wait for the service worker's exact `POST /l/validate-user` acknowledgement
before the navigation that consumes it. Assert `cacheCleared` before checking
that the persisted flag is false. A page-scoped wait can be lost across the new
document that performs this acknowledgement.

Use `acknowledge_user_cache_invalidation()` for permission setup. It accepts an
already-completed worker acknowledgement and waits for successful application
destinations to become interaction-ready before returning. Intentional error
destinations still require acknowledgement but have no application readiness
markers. Do not require the transient invalidation flag to
still be true after a mutation: the active worker may already have consumed it.
The server matches the acknowledged invalidation revision and clears only that
field transactionally, preserving newer permission changes.

Header-search assertions wait for the exact query response and the input's
`aria-busy="false"` publication boundary. An absent result or hidden empty panel
alone can pass before a debounced query has even started.

### Time and browser conditions

Use Playwright expectations and product-visible readiness contracts. Do not use
`time.sleep()`, `page.wait_for_timeout()`, arbitrary cooldowns, or enlarged
timeouts to cover an unexplained race. A longer timeout is appropriate only
when the product operation itself has a known longer budget, such as a real
provider call.

The shared pytest configuration prints thread stacks after a test runs for
three minutes. This is diagnostic only; it does not stop the test or change its
outcome. Keep browser waits bounded, and prefer visible-result assertions over
awaiting an internal render promise without a deadline.

Capture one-time values only after the relevant state has settled. Prefer
`expect(locator).to_have_text(...)` or `to_have_attribute(...)` to immediate
`inner_text()`, `is_visible()`, or attribute snapshots.

Use `user.offline`, the clock helpers, and real browser input capabilities to
create browser conditions. Changing viewport size does not create touch input;
request `get_user(..., has_touch=True)` and use `tap()` when touch behavior is
the story. Do not dispatch synthetic events as a substitute for user input.

## Own State and Cleanup

Each test must leave shared runtime state safe for the next sequential test.
Suite teardown is a final safety net, not a substitute for restoring state
before another test runs.

- Give created users, entities, files, tasks, provider resources, and other
  mutable objects unique identities.
- Make shared prerequisites idempotent; do not rely on a prior test having run.
- Do not assert collection-wide counts or ordering when the story only owns one
  item.
- Do not clear an entire datastore kind, cache, queue, bucket prefix, or browser
  store to remove one test's data.
- Restore global settings, provider configuration, roles, and identities in a
  `finally` block through the production mutation path where practical.
- Delete only the exact Redis/cache keys, Cloud Tasks, provider objects, or
  storage objects the test created.
- Use a dedicated identity for administrative, permission, or authentication
  mutation stories so restoration failures cannot weaken a common fixture.

If the visible workflow mutates browser storage, arrange and clean it through
the same UI or browser lifecycle. Use the existing narrowly scoped offline
helpers when storage itself is the lifecycle boundary; do not manipulate
`localStorage` or IndexedDB directly from an E2E story.

Direct backend writes are appropriate for arranging prerequisites that the
story does not claim to create. They are not appropriate when they bypass the
route, permission, validation, queue, or UI behavior named by the test.

## Network and Expected Browser Failures

Use `expect_successful_response()` for ordinary successful browser requests.
Match method, parsed path, entity/query identity, and request payload when
needed so unrelated background traffic cannot satisfy the wait. For an
intentional non-success contract, use a narrowly matched raw Playwright
response expectation and assert its exact status.

Use direct HTTP requests only when the protocol itself is under test, such as
forgery protection or malformed payload handling. Carry the browser's cookies
and CSRF token, use `manual_mutation_headers()` for same-origin `Origin` and
`Referer` headers required by HTTPS CSRF checks, set a finite timeout, and keep a
final user-visible assertion
when the test claims a browser story.

The E2E browser failure guard fails tests on unaccounted console errors,
`pageerror` events, and failed requests. If failure is intentional, scope its
exact method/path/message with `browser_failures.expect(...)` or use
`browser_failures.expect_offline(user)`. Never add a broad global ignore.

`expect_http_error()` allows the optional Chromium diagnostic for that exact
context, status and path. Assert the actual response status or final error UI;
console delivery and duplicate diagnostic counts are not application contracts.
Explicit counts remain available for tests whose subject is diagnostic delivery.

Use `scoped_browser_route()` for request interception. It always removes the
route in `finally`; an unscoped route can leak into later actions in the same
browser context. Playwright interception cannot observe a network request owned
by the registered service worker. For those paths, arrange a narrow real server
failure and recovery when practical so the test retains the production worker
boundary.

## Targeted Hosted Production Flows

Most E2E tests should remain deterministic and inexpensive. Add a small number
of hosted production-flow contracts when a local adapter cannot prove a
material boundary such as App Engine routing, Cloud Tasks OIDC delivery,
Identity Platform authentication, or a live AI provider response.

For deferred jobs, keep the same visible story in both environments. The local
path can use the deterministic adapter; a `CONFIG.hosted_e2e_runner` branch can
use `dispatch_hosted_deferred_job()` to send the persisted job through Cloud
Tasks and the deployed worker. The helper restores task-queue configuration and
deletes the exact tasks it created, but the test still owns its entity, setting,
provider, and user cleanup.

Mark live AI stories `@pytest.mark.ai`, keep prompts narrow, and require an
exactly verifiable visible result. Real calls and their cost are justified when
they prove provider/tool/context or deferred-delivery integration that mocks
cannot.

Live-model stories use `testing/utility/live_ai.py` for quota pressure: make the
real call, back off for 30 seconds after a positively identified provider quota
error, and allow one more live attempt. This is provider backoff, not a browser
synchronization delay. Do not retry assertions, invalid model output, permission
errors, ordinary HTTP 5xx responses, or failed workspace writes. Production
retry budgets are unchanged. Deferred work also honors its saved retry time.
Generation wrappers may retain quota as an `AIException`: recognize it only
with structured provider quota metadata. HTTP-only helpers remove the known
generation-error prefix before matching the canonical quota message. Forced
quota stories exercise both direct and wrapped errors; arbitrary messages
that merely mention a quota error still fail.

If both attempts hit quota, a test may use an explicit independent verification:
query the real workspace tools before publishing a known report answer, validate
a known builder proposal before testing save/reload, or exercise normal manual
creation and generated-markup insertion. Autofill keeps real attachment
preparation, authorization, form locks, and checkpoint publication. File-summary
retries reuse uploaded identities; if quota persists, verify the original stored
bytes and retained failure instead of fabricating completed summaries. The
runtime-IAM probe may accept an authenticated provider quota response as evidence
of access, while recording that text generation was unavailable.

Every attempt and fallback is recorded in the test's HTML report. A fallback
records `live_succeeded: false` and must never be described as successful live
generation. Keep the ordinary assertions for successful responses and run the
remaining persistence/UI checks after alternate verification. Tests without a
meaningful alternate verification must remain unavailable or fail explicitly.

Treat “Model returned no text content” as a diagnostic, not automatically as a
model failure. Inspect the provider attempt record, supplied context, tool
arguments/results, response format/schema, and raw safe diagnostics before
changing retries or timeouts. An empty response can expose a prompt, context,
tool, or response-parsing defect.

Hosted jobs must restore shared provider settings and delete created provider
resources in `finally`. On failure, retain privacy-bounded attempt diagnostics
and the exact App Engine version/time window so logs can distinguish provider
latency, worker rejection, and stale browser assertions.

See [TESTING_HOSTED_E2E.md](TESTING_HOSTED_E2E.md) for lifecycle and evidence
commands.

## Definitions, Resources, and Elements

- Definitions hold durable test data and expected values.
- Resources represent pages or domain objects and expose meaningful user
  operations.
- Elements wrap reusable DOM components and their public interaction contract.

Add an abstraction only when it names a stable concept or removes meaningful
duplication. Do not build a second testing API around a one-off selector.

### Coordinated E2E resources

The default hosted coordinator and local `run.py test --parallel` mode are described
in [TESTING_HOSTED_E2E.md](TESTING_HOSTED_E2E.md#coordinated-e2e-workers).
Use `get_admin()` for a broad-access browser story that does not require the
actual Owner. It reuses one Administrator per sequential worker, with explicit
CREATE AI entitlement, while `get_user` creates a fresh browser context for each
call. Keep permission/Owner-specific stories on their explicitly named actors.
An Administrator cannot edit another Administrator's personal Page or Tasks.
Create personal-task fixtures for the current actor instead of reusing a named
personal Task first created by another worker. UI creation stories should also
use fresh resources and unique names, leaving shared enum identities intact.

Use `@pytest.mark.e2e_group("owner")` for stories retaining the shared Owner
identity, including through a helper or fixture. Named groups are placed first
and kept together on one sequential worker; ordinary cases fill the remaining
capacity. Other groups may run concurrently. Group names describe a shared
constraint, not a worker number, and can be set at module scope when applicable.
An `e2e_serial` marker takes precedence when a story also needs whole-site quietness.

Use full enum members such as `Pages.test_page_loads.get(user)`, rather than
aliases for unrelated stories. Each test reserves direct named resources,
including references in local/imported test helpers, constants and collected fixtures. It does
not lock the whole dependency graph. A Page's Form or Category is shared normally
unless the test directly names that resource as part of its mutable assumptions.
Dynamic resource selection still needs explicit review; prefer named enum
members so the scheduler can see those conflicts. Reservations cover fixture
setup and teardown as well as the test body; shared-resource tests may be in
different workers and run sequentially only while their reservations overlap.

Mark stories that demonstrably require whole-site quietness, such as unchanged
global revision snapshots or deletion of all job/analytics records, with
`@pytest.mark.e2e_serial` (or
set it in module `pytestmark`). They run together sequentially after parallel
workers drain; still restore settings in `finally`. Using the Owner or changing
a setting does not by itself require an exclusive phase: identify the affected
consumers and trial ordinary resource reservations first. Adding a story to the
pilot's explicit selection does not require manually choosing a batch.
Keep short unchanged-global-revision assertions separate from long browser
stories; polling and editing a unique entity do not themselves require isolation.

Submit helpers click the button without asserting transient spinners or busy
text. Assert the story's saved result, final text or expected error instead;
a fast response may finish before any busy state can be observed.

Use `@pytest.mark.e2e_serial(phase="before")` for destructive environment-reset
checks that must finish before any story fixtures are created. For example,
cache/index recreation runs here so it cannot erase already-created fixtures.

Resource `.key` stays available across tests without reading Datastore. Cached
`.entity` snapshots are cleared between tests and re-fetched on demand. Within a
test, repeated `.entity` access retains the same object so intentional setup
edits can still be saved together. Use `refresh_entity(request=...)` when a
justified backend inspection needs a fresh or deeper relation fetch. Keep the
behavior under test in the browser and move procedural backend checks to unit
tests where appropriate.

The first published enum key is its stable identity for the coordinated run.
A UI creation story may inspect its newly created record locally, but teardown
must not replace an existing shared key: permission groups and other fixtures
may already reference it. The next enum lookup resolves the shared identity.

## Other Test Layers

Unit tests belong in `testing/tests_unit/` and should isolate only true external
boundaries. Prefer real domain objects over deep mocks. Use the project current-
user fixture rather than patching unrelated authentication internals.

HTTP tests belong in `testing/tests_http/` and exercise offline Flask
`test_client()` routes without browser helpers or live cloud I/O. Never mutate
`app.jinja_env.globals` in place—Jinja caches compiled template globals across
tests; stub the underlying module function or pass template kwargs instead.

JavaScript tests belong in `testing/tests_js/`. Use them for deterministic
frontend algorithms, serialization, sync/replay mechanics, and module behavior
that does not need a browser. If a behavior depends on layout, focus, selection,
history, storage lifecycle, or real DOM events, keep the corresponding story in
E2E.

Tooling tests belong in `testing/tests_tooling/`. They test the repository and
runner without importing `lagniappe.core` or `lagniappe.web` and without
executing Node.

## Template and style contracts

Identify the observable result each test proves, including relevant missing or
invalid input behavior. Use `@style semantic.id` when the test directly
exercises that style. The style checker also derives evidence from referenced
template macros.

Use `@template path.html::macro` when a template's DOM skeleton is part of the
test contract. Run the template-contract reporter after changing tagged UI
tests or their templates. Use
[TESTING_BROWSER_REVIEW.md](TESTING_BROWSER_REVIEW.md) when the story also needs
human/agent inspection of the rendered experience.

## Before Finishing

Start with a real focused pytest path or nodeid, then expand only as far as the
change warrants:

```bash
venv/bin/python run.py test testing/tests_e2e/003_forms/test_003b_form_builder.py::test_preview_panel
venv/bin/python run.py test testing/tests_e2e/003_forms/test_003b_form_builder.py
venv/bin/python run.py template-contracts --changed --check
```

Run broad E2E only when the change genuinely requires it. If commands, suite
layout, annotations, setup behavior, or test-writing workflow changed, update
the relevant documentation in the same change.
