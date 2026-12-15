# Lagniappe

Lagniappe is a private web app for individuals and small organizations that supports collaborative documents, files, structured records, contextual tasks, permissions, and search. It runs in a Google Cloud project and connects to a Redis Cloud database, both controlled by the owner. Optional, user-invoked AI is limited to the invoking user's existing permissions.

[Public hub](https://lagniappe.site/public/) · [Tour](https://lagniappe.site/public/about-lagniappe) · [Everyday examples](https://lagniappe.site/public/what-for) · [Can I do this?](https://lagniappe.site/public/can-i-do) · [Manual](https://lagniappe.site/manual/) · [Install](https://lagniappe.site/manual/installation) · [Latest release](https://github.com/windmillionaire/lagniappe/releases/latest)

The public hub, tour, interactive guides, and manual are public. The live demo examples linked from the tour require signing in, with a read-only demo account available on the login screen.

## Contextual organization

The main unit of organization in Lagniappe is a page: a car, a job you're trying to get, an apartment you manage — anything, really. A page can have as much structure as you choose to give it, and its related tasks, files, images, and notes are attached directly to that page. Structure is defined by reusable forms that you build yourself or generate with AI and attach to pages or tasks. Because those forms provide structure without determining where something belongs, a page can cohesively organize many different kinds of information.

Rather than a folder containing a collection of files, a page represents a thing or a concept itself. Pieces of it can appear elsewhere — in search, filters, or project-tracked task lists — but they remain attached to that page. This fits the way I organize things in my own head, and it also happens to be convenient for AI features, because the relevant context is already bundled together.

![How Lagniappe Fits Together: Categories and Pages, auto-linked Contextual Tasks, and Projects with Model Tasks](https://storage.googleapis.com/public-6d87544dcf8564696514a9ca9/chart-how-lagniappe-fits-together.png?v=2.14.0)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://storage.googleapis.com/public-6d87544dcf8564696514a9ca9/ui-milo-page-dark.png?v=2.14.0">
  <img src="https://storage.googleapis.com/public-6d87544dcf8564696514a9ca9/ui-milo-page.png?v=2.14.0" alt="Milo's page in Lagniappe showing its cover photo, Document/Info/Tasks/Files tabs, and contextual tasks from Medical and Pet Adoption projects including an auto-linked Avery Chen page reference">
</picture>

*One page for Milo holds his photo, collaborative document, structured form record, supporting files, and tasks from multiple projects — including tasks automatically surfaced from linked pages like `Avery Chen`.*

## Permissions and who Lagniappe is for

Lagniappe is a great fit for an individual or organization that needs to be organized but has some trouble actually keeping things organized. If you're mildly technical and have a collection of side projects, clubs, or papers you don't want to lose — and you want to give a wide variety of people controlled access to selected material — you might like it.

It can also fit a small business or nonprofit that has to keep track of a lot, provide different views of that information to customers, vendors, employees, or others, and structure its data without having to type everything into a spreadsheet or pay per-seat fees for occasional collaborators.

![One Page, Three Views: Layered Permissions in Action across Staff, External Collaborators, and the Anonymous Public Web](https://storage.googleapis.com/public-6d87544dcf8564696514a9ca9/chart-layered-permissions.png?v=2.14.0)

If you don't like the idea of hosting your data in GCP, don't want to be technically involved, or would simply rather have someone else manage your software, Lagniappe probably isn't a great fit. Installation and maintenance aren't especially complicated (and a technical helper can set up a site for someone else and transfer ownership cleanly via `./setup.sh handoff`), but you are still the operator of your own deployment and Redis database, plus a domain registrar if you want a custom URL.

For concrete everyday scenarios and a candid, searchable guide to what Lagniappe can and cannot do (including clear boundaries where another tool fits better), see [What would I use Lagniappe for?](https://lagniappe.site/public/what-for) and [Can I do this with Lagniappe?](https://lagniappe.site/public/can-i-do) — both interactive HTML artifacts published directly from the demo instance.

## More of the system

- **Structured tables and saved filters:** Category and Project index tables support customizable columns, saved multi-condition filters, sorting, and desktop inline editing.
- **Rich collaborative documents and public publishing:** Live TipTap/Yjs editing with slash commands, callouts, collapsible toggles, syntax-highlighted code and prompt blocks, `@` mentions, named/pinned versions, optional public publishing (with a `/public/` directory homepage, custom slugs, and optional Atom feed), and cookie-free Site Activity reading analytics.
- **Files, OCR, and recurring task history:** Inline PDF preview, optional OCR and AI file summaries indexed in search, and immutable Task History snapshots whenever recurring tasks are completed and reopened.
- **Offline-capable PWA:** Previously viewed pages remain readable while offline or waking from sleep; Home quick notes, document edits, and supported forms queue locally and sync automatically on reconnect.
- **Import in and exit out:** Import spreadsheets via CSV/TSV (including a `Document` column and downloadable templates) or migrate from Notion, Obsidian, or Apple Notes over MCP; export permission-scoped CSV tables, Markdown/HTML documents, or a complete, full-text-searchable offline HTML and JSON archive (`./setup.sh archive`).

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://storage.googleapis.com/public-6d87544dcf8564696514a9ca9/ui-books-table-dark.png?v=2.14.0">
  <img src="https://storage.googleapis.com/public-6d87544dcf8564696514a9ca9/ui-books-table.png?v=2.14.0" alt="Books category index table showing cover thumbnails, descriptions, authors, read checkmarks, ratings, and filter controls">
</picture>

<details>
<summary>More UI screenshots: Form builder &amp; access restrictions, Project filtering, and Reviewable AI proposal</summary>

**Form builder with reusable components and access restrictions**

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://storage.googleapis.com/public-6d87544dcf8564696514a9ca9/07-form-builder-permissions-dark.png?v=2.8.0">
  <img src="https://storage.googleapis.com/public-6d87544dcf8564696514a9ca9/07-form-builder-permissions.png?v=2.8.0" alt="The form builder with reusable components and access restrictions">
</picture>

**Project task filter with conditional status messages**

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://storage.googleapis.com/public-6d87544dcf8564696514a9ca9/06-project-task-filter-dark.png?v=2.8.0">
  <img src="https://storage.googleapis.com/public-6d87544dcf8564696514a9ca9/06-project-task-filter.png?v=2.8.0" alt="A project filter with nested structured task results">
</picture>

**Reviewable AI proposal creating a structured book page and follow-up task**

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://storage.googleapis.com/public-6d87544dcf8564696514a9ca9/08-ai-report-dark.png?v=2.8.0">
  <img src="https://storage.googleapis.com/public-6d87544dcf8564696514a9ca9/08-ai-report.png?v=2.8.0" alt="A reviewable AI proposal creating a structured book page and follow-up task">
</picture>

</details>

See the [release history](documentation/releases/) for version notes.

## AI Integration

Built-in AI and external AI/MCP are independent toggles and can both be disabled at installation time — when disabled, AI options do not appear in the UI. When enabled, built-in AI runs inside the app and optionally over inbound email (via Resend), while external AI connects over remote OAuth MCP (ChatGPT, Codex CLI, Claude, Claude Code, Antigravity, and Pi) or as a client skill using a user-linked API key — so collaborators can bring their own model subscriptions even if owner-billed built-in AI is turned off.

In addition to workspace Q&A, file filing, form autofill, and document, image, or schema generation, Lagniappe supports **personal automations** (reusable one-tap runs with optional browser GPS, voice notes, photo/camera capture, or quick text, or daily/weekly/monthly schedules with quiet "only if something to report" delivery) and **interactive HTML artifacts** attached to pages and updatable in place (like [What would I use Lagniappe for?](https://lagniappe.site/public/what-for) and [Can I do this with Lagniappe?](https://lagniappe.site/public/can-i-do)).

Both on-site and email invocations use a Gemini model that you choose in Admin, while external clients use their own model. Since on-site and email usage are billed directly to the site owner, invited users must be explicitly granted access to those modes (default off for new users).

AI can only retrieve site data that the invoking user has permission to view, and model-facing tools are strictly read-only. By default, every proposed change pauses for explicit user review and execution in Lagniappe; installations can optionally allow users to opt into automatic execution for safe on-site, API, and MCP plans while keeping deletes, form schema changes, review items, published public HTML artifact updates, and all inbound email behind browser confirmation — with permissions rechecked on every action at execution time. Permitted context is still sent to the model provider, which is worth keeping in mind especially when enabling external MCP.

![AI Proposes, Users Dispose: five-step execution pipeline from user invocation and read-only context through schema validation, review gate, and execution-time permission re-check](https://storage.googleapis.com/public-6d87544dcf8564696514a9ca9/chart-ai-execution-pipeline.png?v=2.14.0)

<details>
<summary>How built-in Gemini, BYO-token MCP, and zero-AI teammates share one workspace</summary>

![Four Ways In, Two Billing Models, One Workspace: owner-billed built-in Gemini, BYO-token OAuth MCP clients, and zero-AI teammates sharing one permissioned workspace](https://storage.googleapis.com/public-6d87544dcf8564696514a9ca9/chart-ai-access-and-billing.png?v=2.14.0)

</details>

Read more in [AI inside Lagniappe](https://lagniappe.site/public/ai-inside-lagniappe), see client setup steps in the [External AI & MCP manual](https://lagniappe.site/manual/mcp), or follow the end-to-end walkthrough [Building an AI Book Recommender](https://lagniappe.site/public/ai-book-recommender).

## Installation

By far the easiest way to install Lagniappe into your own Google Cloud project is to download [Claude](https://claude.com/download), [ChatGPT](https://chatgpt.com/download) (with Codex), or [Antigravity](https://antigravity.google) and follow the [AI installation guide](documentation/INSTALL_WITH_AI.md). One copy-paste prompt walks through non-secret choices in chat while passwords and API keys stay out of chat, local YAML, and deploy bundles via a temporary one-shot `127.0.0.1` browser vault that writes straight to **GCP Secret Manager**.

If you prefer to run the interactive terminal installer directly, it supports Windows, macOS, and Linux (Python 3.15) and walks through the required accounts and tools, cloud services, authentication, Redis, optional features, and deployment. Fresh installations offer optional starter workspace templates so you do not have to begin from a blank site, and a technical helper can install a site for someone else and transfer ownership cleanly with `./setup.sh handoff`.

Follow the [installation guide](https://lagniappe.site/manual/installation) for current prerequisites, [delegated setup](https://lagniappe.site/manual/installation#delegated), recovery, repair, and [release updates/upgrades](https://lagniappe.site/manual/installation#maintenance). Custom domains, email senders, site branding, and the public homepage are covered in the [personalization guide](https://lagniappe.site/manual/personalization). For installer architecture and implementation details, see [INFRA_SETUP.md](documentation/INFRA_SETUP.md).

<details>
<summary>How keyless IAM boundaries and the AI-assisted installer vault work</summary>

![Keyless Trust Boundaries from Setup to Hosted CI, including the four-step AI-assisted installation flow into Secret Manager](https://storage.googleapis.com/public-6d87544dcf8564696514a9ca9/chart-keyless-trust-boundaries.png?v=2.14.0)

</details>

## Hosting, Data Ownership, and Support

Lagniappe deploys to Google App Engine Standard (`F2` automatic scaling) in your cloud project and connects to Redis Cloud (which offers a free 30 MB tier for getting started and testing; Redis TLS encryption requires a paid Redis Cloud plan). The default configuration scales to zero when idle (`min_instances: 0`, capped at `max_instances: 1` as a compute circuit breaker) — trading a brief cold start for minimal ongoing cost, with an optional always-warm configuration (`min_instances: 1`, roughly $30/month) if you prefer instant wakes. There is no Lagniappe control plane and no per-seat licensing: inviting collaborators adds only ordinary usage-based cloud cost.

![Why Lagniappe Actually Stays Asleep: 24-hour scale-to-zero lifecycle comparing naive setups against Lagniappe's F2 automatic scaling, edge bot shielding, and self-pausing background tasks](https://storage.googleapis.com/public-6d87544dcf8564696514a9ca9/chart-scale-to-zero.png?v=2.14.0)

For the full hosting rationale, cost breakdown, and App Engine vs. Cloud Run comparison, see [Why App Engine?](https://lagniappe.site/public/why-app-engine).

Your data and supporting services remain under your provider accounts, so the operator is responsible for monitoring, backups, provider retention settings, account security, and usage costs. The operator CLI supports point-in-time backups, restore dry runs, and exporting a self-contained, full-text-searchable, network-free HTML and JSON archive of your workspace (`./setup.sh archive`); see [Data & Backups](https://lagniappe.site/manual/data) for details.

Project support is best-effort through [GitHub issues](https://github.com/windmillionaire/lagniappe/issues). General questions may also be sent to [support@lagniappe.site](mailto:support@lagniappe.site). Optional reports sent to the maintainer are governed by the [error-reporting privacy notice](ERROR_REPORTING_PRIVACY.md).

## Development

Lagniappe is currently a sole-maintainer project and is not accepting external pull requests. Bug reports and focused feature suggestions are welcome through GitHub issues. This is not necessarily because I don't want collaborators, but because I don't want to read pull requests. If you are interested in contributing to the project, and you've looked at enough of the code to know how much work it might require to get familiar with it, I'd be happy to hear from you, just [email me](mailto:caleb@lagniappe.site).

To customize the code or work on Lagniappe itself, complete the ordinary guided installation and then run:

```bash
./setup.sh development
```

Development workflows support Linux, macOS, and WSL2; use WSL2 when developing on Windows. Start with the [development setup](documentation/INFRA_SETUP_DEVELOPMENT.md), [testing guide](documentation/TESTING.md), and the [documentation index](documentation/OVERVIEW.md).

Each checkout manages the installation selected by its untracked local settings. Keep separate settings for separate installations, and resolve cloud projects, app URLs, and optional modes from the checkout being used. See [Current installation](documentation/INFRA_CONFIG.md#current-installation).

The backend is Python 3.15 and Flask on Google Cloud Platform. The frontend is strict TypeScript modules bundled with Rollup and styled with Tailwind CSS — with no single-page-app framework (see [Why Not React?](https://lagniappe.site/public/why-not-react) for the story behind that choice) — backed by an automated unit, contract, and hosted Playwright end-to-end test suite.

## Security

Report suspected vulnerabilities privately as described in [SECURITY.md](SECURITY.md). Do not include vulnerability details in a public issue.

## License

Copyright (C) 2026 Caleb Wright. See [COPYRIGHT](COPYRIGHT).

Lagniappe is licensed under the [GNU Affero General Public License, version 3 or later](LICENSE). Third-party software, font, and icon notices are collected in [THIRD_PARTY_LICENSES](THIRD_PARTY_LICENSES/README.md).
