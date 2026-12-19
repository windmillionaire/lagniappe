# Web Application

`lagniappe/web/` is the Flask boundary between backend entities and browser
surfaces. It owns application startup, blueprints, route handlers, Jinja,
sessions, security headers, and response conventions.

Read [BACKEND_WEB_PERMISSIONS.md](BACKEND_WEB_PERMISSIONS.md) before changing
permission decorators, route fetch scopes, ETags, or polling authorization.

## Application startup

The Flask application is created in `lagniappe/web/__init__.py`.
`web/start/initialize_app()` initializes, in order:

1. cache and database services;
2. AI services and the entity registry;
3. Jinja configuration and error handlers;
4. blueprints; and
5. Flask-Login.

Production error reporting starts only when `CAPTURE_ERRORS` is enabled. Both
server and browser reporting apply final sanitization to request and context
data; see [the privacy contract](../ERROR_REPORTING_PRIVACY.md).

Global application behavior includes:

- Flask-WTF CSRF protection with an explicit, rationale-bearing allowlist for
  non-cookie-authenticated callbacks and APIs;
- Secure, HttpOnly, SameSite=Lax session cookies;
- HSTS, frame, content-type, referrer, and CSP headers;
- ETag emission when a route sets `g.fingerprint`;
- `X-Lagniappe-Invalidate-Cache` for an already-loaded signed-in user whose
  cache must be cleared; and
- the versioned `/l/poll` state endpoint.

The CSP allows stylesheet elements from the same origin and the Google
Identity Services `/gsi/style` URL. Login responses that load GIS also generate
a fresh `g.google_style_nonce`, place it on the GIS script, and authorize it
in `style-src` and `style-src-elem`. GIS copies that nonce onto its injected
button stylesheet; it does not grant permission to arbitrary inline scripts.
Only `style-src-attr` permits
`'unsafe-inline'`, for style attributes in rendered content. Table column
visibility uses a constructed `CSSStyleSheet` adopted by the document and
removes it when the view is destroyed. Tiptap's runtime CSS injection is
disabled; its base rules and the debug error-page styles live in the compiled
stylesheet. When upgrading Tiptap, check its `src/style.ts` against the copied
base rules in `src/style/editor.css`. The service worker's self-contained outage
page uses style attributes so it also works when it inherits the application CSP.

Flask-Login resolves a session email to a `User` entity. Jinja receives the
lazy `current_user` global from `web/start/jinja.py`, avoiding an eager user
load on static and health-check requests.

## Blueprints

Blueprint registration lives in `web/start/blueprints.py`.

| Blueprint | Prefix | Responsibility |
| --- | --- | --- |
| `home` | `/` | Home, site settings, search, sync, and shared activity. |
| `internal` | `/l` | Private browser support endpoints. |
| `projects` | `/projects` | Projects and model tasks. |
| `files` | `/files` | Files, uploads, and ingress. |
| `categories` | `/categories` | Category index and management. |
| `forms` | `/forms` | Form index, builder, and schema operations. |
| `users` | `/users` | Login, users, groups, and permissions. |
| `pages` | `/pages` | Page views and notes. |
| `tasks` | `/tasks` | Task index and task operations. |
| `tools` | `/tools` | AI tools, reports, and review surfaces. |
| `process` | `/process` | Authenticated background callbacks. |
| `manual` | `/manual` | User manual. |
| `reference` | `/reference` | Help fragments loaded into modals. |
| `help` | `/help` | Authenticated articles from the shared reference corpus. |
| `filters` | `/filters` | Filter management. |
| `assets` | `/assets` | Documents, images, and form submissions. |
| `testing` | `/testing` | Test-environment routes. |
| `messages` | `/messages` | User-facing message views. |
| `message_internal` | `/l/messages` | Private message update endpoints. |
| `webhooks` | `/webhooks` | Signed external provider callbacks. |
| `api_family` | `/api` | Bearer-authenticated API discovery. |
| `api` | `/api/v1` | Versioned bearer-authenticated API resources. |
| `analytics` | `/analytics` | Conditional analytics and AI-observability views. |

Blueprint registration and CSRF policy are executable data in
`web/start/blueprints.py`. Registrations default to CSRF-protected. Exactly five
whole blueprints are exempt because they replace cookie trust with another
boundary: `process` uses Google service-account OIDC, `testing` uses the hosted
E2E OIDC/session gate, `webhooks` verifies provider signatures, and
`api_family` plus `api` require bearer credentials.

The `users` blueprint remains protected. Startup exempts only its
`users.login_google` view because Google Identity Services posts its own
cookie/body double-submit token; that route must call `verify_google_csrf`
before provider authentication. Adding an exemption requires an explicit
human-readable rationale in the startup policy.

Private asset responses support one `Range: bytes=...` request and return `206
Partial Content`, allowing PDF preview code to stream data through Flask.

## Anonymous public pages

The services in `lagniappe/core/tools/site/` divide this work by responsibility.
`public_pages.py` builds the directory, feed and sitemap from discovery
settings and public URLs. `public_documents.py` compiles sanitized page HTML
and identifies embedded images. `public_files.py` handles file preview uploads,
selection and metadata. It asks the document service for images from the
owning page. The routes check current access before serving any of these
resources.

Anonymous requests to `/` take a session-only fast path to `/public/`; they do
not construct the authenticated Home or load an entity. Authenticated requests
continue to use `/` as Home. The public directory always offers a sign-in link
when rendered. If it has no public pages or enabled public manual, anonymous
visitors are redirected to login; signed-in visitors can still see its empty
state.

The directory is a server-rendered, JavaScript-free set of collapsed native
`details` groups. Discoverable Pages appear only when site discovery is on and
the Page is active, public, and has not opted out. A Page may explicitly select
one of its attached Categories for grouping; otherwise it appears under
`Public Pages`. This opt-in prevents unrelated internal Category names from
becoming public. The optional public manual appears as one separate group in
its authored section order.

Directory cards use only the public ID, optional public title and description,
and explicitly selected Category label. They never load or excerpt document
content. Category and Page labels are sorted case-insensitively. The canonical
directory is indexable only when site discovery is on and it has public
content; otherwise it emits `noindex, follow` in both HTML and the
`X-Robots-Tag` header.

`/pages/public/<public_id>` is a dedicated server-rendered document surface.
It publishes a trusted canonical URL, robots policy, description, Open Graph,
and Twitter card metadata without exposing the Page's internal description or
photo. The public title/description override is optional; otherwise the page
name and a document excerpt are used. A selected sharing image must be a
page-owned image that is currently embedded in the document. The same image is
already visible in document layout, so public rendering does not add a second
hero image.

Embedded private images are rewritten to the anonymous, revocable
`/pages/public/<public_id>/images/<asset>` route. That route serves only image
assets still referenced by a currently public document. Unpublishing the page
or removing the image reference makes the URL return 404.

Public rendering indexes page-owned image URLs by authority and path.
The first matching asset supplies the image, and the first occurrence sets
its preview text. The sanitizer rewrites each allowed occurrence separately.
When a file uses an embedded image for its preview, a cached list of image
names can rule out a missing image. Otherwise one document scan verifies
that the current image is embedded and supplies its alt text.
One compiled document supplies the HTML, table of contents and excerpt for
a request, even when it exceeds the cache limit. The in-process cache keys
on the page, public ID, document revision, origin and image descriptors.
Visibility and publishing settings are checked on each request.

Anonymous document rendering is deliberately narrower than the private TipTap
schema. It keeps semantic text, headings, emphasis, quotes, code, links, task
lists, tables, and page-owned images with canonical bounded layout. Mentions
become inert display text. External/data/blob images, arbitrary styles and
classes, controls, SVG/MathML, scripts, embeds, frames, and media are removed.
The policy runs on presentation; existing collaborative storage and history
are not rewritten.

`/robots.txt` always blocks the private application and explicitly allows the
public directory, public page, and static asset families. When live site discovery is enabled it
also advertises `/sitemap.xml`; the sitemap otherwise returns 404. Public page
responses use both an HTML robots tag and `X-Robots-Tag`, combining the site
switch with the page opt-out. These controls affect crawler guidance, not
whether a public link can be opened or shared.

The public navbar initializes a small dynamic sharing module. It uses the Web
Share API where available, then the Clipboard API, a synchronous copy fallback,
and finally a selectable URL. It does not load the authenticated lifecycle or
a third-party sharing library.

## Jinja environment

### Canonical application help

`lagniappe/reference/<topic_id>.md` is the authored source for contextual reference
modals, help articles, search, and AI help. Filenames are stable
lowercase snake_case IDs. There are no aliases: `create_form` is canonical and
`form_creation` no longer resolves. Update callers directly when removing a topic.

Each file starts with YAML front matter containing `title` and optional `related`
(canonical IDs). Begin
the body with a standalone summary paragraph, then use level-two (`##`) section
headings and level-three (`###`) in-card subheadings rather than label-only
parent bullets. Indent genuine nested sub-lists with **4 spaces** (Python-Markdown
flattens 1–3 space nested lists). Prefer compact Markdown tables for lookup
matrices and GFM callouts (`> [!NOTE]`, `> [!TIP]`, `> [!WARNING]`) for
high-signal caveats. Describe what the user does, what happens next, and how the interface
shows it. Name the actual button, message, badge, or disabled state. Avoid vague
instructions such as "make sure it saved" or "check completion" without saying
where and what to look for. Explain automatic behavior directly instead of asking
users to oversee it. Verify control names and behavior against the implementation.
Use `/help/<topic_id>` links for related guidance. The loader validates metadata
and help/manual links; Jinja and live installation values do not belong in bodies.

`reference.topics()` loads an immutable source catalog without Flask or Redis.
`topic_html()` uses the existing Markdown/SafeHTML policies and adjusts headings
(`h2`→`h3`, `h3`→`h4`, …) when embedded in a modal. Related help links retain
their `/help/` URLs. `topic_sections()` and `topic_section_blocks()` group that
body into sanitized introduction and detail fragments (splitting only on top-level
section headings so `###` subheadings stay inside their card, with deterministic
section anchors powering full-page `/help/<topic_id>` jump pills); those visual
wrappers are never included in search or AI Markdown.

The manual is authored independently in `web/templates/manual/content/`. It
introduces the product with explanations, examples, a Quickstart tour, and
longer installation/client procedures. Keep it readable without opening reference
articles. There is no topic-to-chapter mapping, automatic embedding, or requirement
to add a manual entry when adding help. Update the manual's explanations when
product behavior changes; put control-specific procedures in reference topics.
Manual chapter URLs remain stable, but the former embedded reference-topic
fragment anchors are retired.

`/reference/section/<topic_id>` returns the shared modal; `/help/<topic_id>`
returns a signed-in article whose Close link returns Home. Both use exact IDs
and return 404 for unknown topics. General administrator guidance is readable
by every signed-in user. The dedicated Configuration viewer retains its
authorization and live payload; static explanations never include that payload.
`topic_context()` supplies configured email and permitted external
connection details at request time. The manual's own email and connection
explanations retain equivalent authentication and feature guards; anonymous
manual readers receive generic guidance without live account details.

Packaged Markdown is runtime data and must remain included in deployments.
Focused validation lives in `test_035_help.py` and `test_009e_help.py`; run normal
template and style contracts after rendering changes.

### Template configuration

`web/start/jinja.py` configures the template environment.

Custom tests:

- `datetime`
- `in_future`
- `in_past`

Formatting filters:

- `format_datetime`, `format_date`, and `format_time`
- `format_phone` and `format_number`
- `format_date_as_input_string`

Executable dynamic HTML uses the strict `safe_html` filter. It accepts only a
runtime `SafeHTML` value returned by a named final policy and rejects plain
strings, `Markup`, null, and undefined values without logging their content.
The built-in permissive `safe` filter is removed from the application Jinja
environment. Repository-authored manual fragments are included directly from
the validated manual-section catalog rather than rendered to strings and
reinserted.

Important globals include `VERSION`, `BUILD_ID`, `CAPTURE_ERRORS`, `TESTING`,
`render_icon`, `styles`, `is_starred`, `current_user`, `Action`, and `Resource`.
Semantic styles and icons come from generated maps described in
[INFRA_BUILD_STYLES.md](INFRA_BUILD_STYLES.md).

## Route conventions

Initial navigation renders a page template:

```python
@pages.route("<key>")
@permission(Resource.PAGE, Action.VIEW)
def view(key, **kwargs):
    return render_template("pages/page.html", page=kwargs["entity"])
```

Focused updates usually render one macro:

```python
@pages.route("<key>/tasks")
@permission(Resource.PAGE, Action.EDIT)
def tasks(key, **kwargs):
    return get_template_attribute("pages/tasks.html", "task_list")(
        kwargs["entity"]
    )
```

`get_template_attribute()` is the standard bridge between route handlers and
replaceable widgets. Templates define the DOM contract; frontend code fetches
the fragment and reinitializes its owning component. See
[FRONTEND_TEMPLATES_ATTRIBUTES.md](FRONTEND_TEMPLATES_ATTRIBUTES.md) and
[FRONTEND_VIEWS_LIFECYCLE.md](FRONTEND_VIEWS_LIFECYCLE.md).

Mutation routes return one of a small set of response shapes:

- JSON data for the owning component;
- an HTML fragment for replacement;
- `422` with a safe validation message;
- `{"reload": true}` for navigation-wide invalidation; or
- `{"modal": "..."}` for a server-rendered modal.

Use the narrowest response that represents the mutation. Deferred work returns
the operation envelope described in [BACKEND_JOBS.md](BACKEND_JOBS.md).

## Error handling

`web/start/errors.py` handles `GoogleAPIError`, `TemplateError`,
`HTTPException`, and uncaught exceptions. Authentication failures redirect as
appropriate; validation failures remain plain `422` responses; other failures
render the focused error template.

Local environments include traceback context. Production reporting keeps route
shape, endpoint, method, bounded content metadata, query-field structure, and
a short header allowlist while removing submitted values, identity data,
filenames, credentials, and payload-bearing context. Error responses include
`X-Lagniappe-Error` so the request wrapper can distinguish application errors
from ordinary HTML.

## Template organization

Templates live under `lagniappe/web/templates/`:

| Location | Responsibility |
| --- | --- |
| root macros | Common controls, navigation, tables, cells, badges, and filters. |
| `layouts/` | Base, login, error, and delete layouts. |
| entity folders | Page, project, file, form, user, category, and task surfaces. |
| `home/` | Home sections, notes, search entry, and ingress status. |
| `search/` | Search page and results. |
| `manual/`, `reference/` | User manual and help fragments. |
| `delete/`, `errors/` | Confirmation and failure surfaces. |
| `public/`, `testing/` | Public entity and test-only pages. |

Prefer a feature-local macro over route-assembled HTML. When a macro or its
required DOM changes, update template-contract evidence; see
[TESTING_TEMPLATE_CONTRACTS.md](TESTING_TEMPLATE_CONTRACTS.md).
