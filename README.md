# Lagniappe

Lagniappe is a private web app for individuals and small organizations that supports collaborative documents, files, structured records, contextual tasks, permissions, and search. It runs in a Google Cloud project and connects to a Redis Cloud database, both controlled by the owner. Optional, user-invoked AI is limited to the invoking user's existing permissions.

[Tour](https://lagniappe.site/pages/public/74faecaf) · [Compare alternatives](https://lagniappe.site/files/public/f6558b5e) · [Manual](https://lagniappe.site/manual/) · [Install](https://lagniappe.site/manual/installation) · [Approach to AI](https://lagniappe.site/pages/public/9a10ae4c) · [Latest release](https://github.com/windmillionaire/lagniappe/releases/latest)

The tour, alternatives comparison, and manual are public. The demo examples linked in the tour require signing in, with a read-only demo account available on the login screen.

## Contextual organization

The main unit of organization in Lagniappe is a page: a car, a job you're trying to get, an apartment you manage — anything, really. A page can have as much structure as you choose to give it, and its related tasks, files, images, and notes are attached directly to that page. Structure is defined by reusable forms that you build yourself or generate with AI and attach to pages or tasks. Because those forms provide structure without determining where something belongs, a page can cohesively organize many different kinds of information.

Rather than a folder containing a collection of files, a page represents a thing or a concept itself. Pieces of it can appear elsewhere — in search, filters, or project-tracked task lists — but they remain attached to that page. This fits the way I organize things in my own head, and it also happens to be convenient for AI features, because the relevant context is already bundled together.

| Structured information | Collaborative document |
|:---:|:---:|
| <picture><source media="(prefers-color-scheme: dark)" srcset="https://storage.googleapis.com/public-6d87544dcf8564696514a9ca9/01-milo-info-dark.png?v=2.8.0"><img src="https://storage.googleapis.com/public-6d87544dcf8564696514a9ca9/01-milo-info.png?v=2.8.0" alt="Milo's structured adoption record"></picture> | <picture><source media="(prefers-color-scheme: dark)" srcset="https://storage.googleapis.com/public-6d87544dcf8564696514a9ca9/02-milo-document-dark.png?v=2.8.0"><img src="https://storage.googleapis.com/public-6d87544dcf8564696514a9ca9/02-milo-document.png?v=2.8.0" alt="A collaborative document"></picture> |

| Contextual task | Attached files |
|:---:|:---:|
| <picture><source media="(prefers-color-scheme: dark)" srcset="https://storage.googleapis.com/public-6d87544dcf8564696514a9ca9/03-milo-task-detail-dark.png?v=2.8.0"><img src="https://storage.googleapis.com/public-6d87544dcf8564696514a9ca9/03-milo-task-detail.png?v=2.8.0" alt="A customizable task attached to Milo's page"></picture> | <picture><source media="(prefers-color-scheme: dark)" srcset="https://storage.googleapis.com/public-6d87544dcf8564696514a9ca9/04-milo-files-dark.png?v=2.8.0"><img src="https://storage.googleapis.com/public-6d87544dcf8564696514a9ca9/04-milo-files.png?v=2.8.0" alt="Two supporting PDF records attached to Milo's page"></picture> |

All four views belong to Milo's one page: structured information, a collaborative document, work to be done, and supporting records.

## Who Lagniappe is for

Lagniappe is a great fit for an individual or organization that needs to be organized but has some trouble actually keeping things organized. If you're mildly technical and have a collection of side projects, clubs, or papers you don't want to lose — and you want to give a wide variety of people controlled access to selected material — you might like it.

It can also fit a small business or nonprofit that has to keep track of a lot, provide different views of that information to customers, vendors, employees, or others, and structure its data without having to type everything into a spreadsheet.

If you don't like the idea of hosting your data in GCP, don't want to be technically involved, or would simply rather have someone else manage your software, Lagniappe probably isn't a great fit. Installation and maintenance aren't especially complicated, but you are still the operator of your own deployment and Redis database, plus a domain registrar if you want a custom URL.

For a candid side-by-side breakdown against Notion, Obsidian, Airtable, Nextcloud, Paperless-ngx, Google Drive, and other tools (including where something else fits better), see the [interactive alternatives comparison](https://lagniappe.site/files/public/f6558b5e) — itself an interactive HTML artifact published from the demo instance.

## More of the system

| Task history | Reviewable AI proposal |
|:---:|:---:|
| <picture><source media="(prefers-color-scheme: dark)" srcset="https://storage.googleapis.com/public-6d87544dcf8564696514a9ca9/05-task-history-dark.png?v=2.8.0"><img src="https://storage.googleapis.com/public-6d87544dcf8564696514a9ca9/05-task-history.png?v=2.8.0" alt="Structured completion history for a recurring relationship task"></picture> | <picture><source media="(prefers-color-scheme: dark)" srcset="https://storage.googleapis.com/public-6d87544dcf8564696514a9ca9/08-ai-report-dark.png?v=2.8.0"><img src="https://storage.googleapis.com/public-6d87544dcf8564696514a9ca9/08-ai-report.png?v=2.8.0" alt="A reviewable AI proposal creating a structured book page and follow-up task"></picture> |

| Form builder | Project filtering |
|:---:|:---:|
| <picture><source media="(prefers-color-scheme: dark)" srcset="https://storage.googleapis.com/public-6d87544dcf8564696514a9ca9/07-form-builder-permissions-dark.png?v=2.8.0"><img src="https://storage.googleapis.com/public-6d87544dcf8564696514a9ca9/07-form-builder-permissions.png?v=2.8.0" alt="The form builder with reusable components and access restrictions"></picture> | <picture><source media="(prefers-color-scheme: dark)" srcset="https://storage.googleapis.com/public-6d87544dcf8564696514a9ca9/06-project-task-filter-dark.png?v=2.8.0"><img src="https://storage.googleapis.com/public-6d87544dcf8564696514a9ca9/06-project-task-filter.png?v=2.8.0" alt="A project filter with nested structured task results"></picture> |

See the [release history](documentation/releases/) for version notes.

## AI Integration

AI integration can be fully disabled at installation time — when disabled, AI options do not appear in the UI. When enabled, it can be used inside the app itself, accessed via email when configured, and optionally connected over remote MCP with OAuth (ChatGPT, Codex CLI, Claude, Claude Code, Antigravity, and Pi) or as a client skill using a user-linked API key.

In addition to one-off questions, file filing, form autofill, and document or schema generation, Lagniappe supports **personal automations** (reusable one-tap runs with optional browser GPS, voice notes, or text, or daily/weekly/monthly schedules with quiet "only if something to report" delivery) and **interactive HTML artifacts** attached to pages (like the [alternatives comparison](https://lagniappe.site/files/public/f6558b5e)).

Both on-site and email invocations use a flavor of Gemini that you can specify, while external clients use their own model. Since on-site and email usage are billed directly to the site owner, invited users must be explicitly granted access to those modes (default off for new users).

AI is only able to retrieve site data that the invoking user can view. By default, proposed workspace changes pause for explicit user review and execution in Lagniappe; installations can optionally enable opt-in automatic execution for safe on-site, API, and MCP plans while keeping form schema changes, deletes, review items, and all inbound email behind browser review. Permitted context is still sent to the model provider, which is worth keeping in mind especially if you enable the MCP. More on how that all works [here](https://lagniappe.site/pages/public/9a10ae4c).

## Installation

By far the easiest way to install Lagniappe into your own Google Cloud project is to download [Claude](https://claude.com/download), [ChatGPT](https://chatgpt.com/download) (with Codex), or [Antigravity](https://antigravity.google) and follow the [AI installation guide](documentation/INSTALL_WITH_AI.md) (one copy-paste prompt — passwords and API keys stay out of chat via a local one-shot browser vault).

If you prefer to run the interactive terminal installer directly, it supports Windows, macOS, and Linux and walks through the required accounts and tools, cloud services, authentication, Redis, optional features, and deployment. Fresh installations also offer optional starter workspace templates so you do not have to begin from a blank site. Follow the [installation guide](https://lagniappe.site/manual/installation) for current prerequisites and platform-specific instructions, including recovery and repair. Updates and upgrades are covered in the manual's [personalization guide](https://lagniappe.site/manual/personalization). For installer architecture and implementation details, see [INFRA_SETUP.md](documentation/INFRA_SETUP.md).

## Hosting and Support

The app deploys to Google App Engine in your cloud project and connects to Redis Cloud (which offers a free tier). The default configuration scales to zero when idle — trading a brief cold start for minimal ongoing cost, with an optional always-warm configuration if you prefer instant wakes. There is no Lagniappe control plane and no per-seat licensing: inviting collaborators adds only ordinary usage-based cloud cost.

Your data and supporting services remain under your provider accounts, so the operator is responsible for monitoring, backups, provider retention settings, account security, and usage costs. The operator CLI supports point-in-time backups, restore dry runs, and exporting a self-contained, network-free HTML and JSON archive of your workspace (`./setup.sh archive`).

Project support is best-effort through [GitHub issues](https://github.com/windmillionaire/lagniappe/issues). General questions may also be sent to [support@lagniappe.site](mailto:support@lagniappe.site). Optional reports sent to the maintainer are governed by the [error-reporting privacy notice](ERROR_REPORTING_PRIVACY.md).

## Development

Lagniappe is currently a sole-maintainer project and is not accepting external pull requests. Bug reports and focused feature suggestions are welcome through GitHub issues. This is not necessarily because I don't want collaborators, but because I don't want to read pull requests. If you are interested in contributing to the project, and you've looked at enough of the code to know how much work it might require to get familiar with it, I'd be happy to hear from you, just [email me](mailto:caleb@lagniappe.site).

To customize the code or work on Lagniappe itself, complete the ordinary guided installation and then run:

```bash
./setup.sh development
```

Development workflows support Linux, macOS, and WSL2; use WSL2 when developing on Windows. Start with the [development setup](documentation/INFRA_SETUP_DEVELOPMENT.md), [testing guide](documentation/TESTING.md), and the [documentation index](documentation/OVERVIEW.md).

Each checkout manages the installation selected by its untracked local settings. Keep separate settings for separate installations, and resolve cloud projects, app URLs, and optional modes from the checkout being used. See [Current installation](documentation/INFRA_CONFIG.md#current-installation).

The backend is Flask on Google Cloud Platform. The frontend is strict TypeScript modules bundled with Rollup and styled with Tailwind CSS (with no single-page-app framework).

## Security

Report suspected vulnerabilities privately as described in [SECURITY.md](SECURITY.md). Do not include vulnerability details in a public issue.

## License

Copyright (C) 2026 Caleb Wright. See [COPYRIGHT](COPYRIGHT).

Lagniappe is licensed under the [GNU Affero General Public License, version 3 or later](LICENSE). Third-party software, font, and icon notices are collected in [THIRD_PARTY_LICENSES](THIRD_PARTY_LICENSES/README.md).
