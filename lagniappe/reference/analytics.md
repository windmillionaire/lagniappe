---
title: Analytics
category: site_administration
keywords:
  - analytics
  - site activity
  - observability
  - ai observability
  - metrics
  - page views
  - logins
  - referrers
  - reading engagement
  - audience
  - recent runs
  - quota errors
  - tokens
  - in-flight ai
  - retention
  - activity records
  - delete ai generation records
related:
  - site_settings
  - ai_tools
  - site_maintenance
---
Monitor workspace usage, public-page engagement, and AI generation telemetry from the administrator Analytics dashboard.

Open **Navigation menu → Analytics** (available to Administrators and the Owner; hidden and returns `404` when both `ANALYTICS` and `AI_OBSERVABILITY` are disabled) and use the **Analytics period** switcher — **Today**, **Last 7 Days** (default), **Last 30 Days**, or **All Time** (UTC) — to inspect activity. When both features are enabled, switch between the **Site Activity** and **AI Observability** tabs. Note that both flags are deployment/setup settings (`ANALYTICS` defaults on; `AI_OBSERVABILITY` defaults off and is toggled via `./setup.sh ai` / `.\setup.cmd ai`), not Site Settings toggles. See [Data & Backups](/manual/data#maintenance).

## Site Activity

When `ANALYTICS` is enabled (queries sample the latest **1,000** events; **Administrator and Owner page views are excluded**, and internal API/MCP/analytics routes are never tracked), you can inspect:

- **Summary metrics (6 cards)**: **Total Events**, **Page Views**, **Public Views**, **Average Daily Unique Visitors** (cookie-free daily-rotating hash; unavailable when the period exceeds the 1,000-event sample), **Logins**, and **Known Users**.
- **Views Over Time**: Timeline bar chart with peak count across the selected timeframe.
- **Top Pages**: Top 8 most-visited pages (grouping published pages by stable `public_id` across slug or title changes and displaying the latest custom Public Title) with clickable rows, view counts, average daily unique visitors, median read time, and average scroll depth. The `/public/` directory hub also reports public views when Analytics is enabled, and published Page/File cards plus **Site Settings → Public Pages** include direct **Analytics** shortcuts.
- **Reading Engagement & Real-User Speed**: **Median Read**, **Avg Scroll**, **75%+ Read**, **Scroll Depth Funnel** (`25%` / `50%` / `75%` / `90%+`), Table of Contents and outbound link clicks, plus **TTFB (`p50` / `p95`)** and **LCP (`p50` / `p95`)**.
- **Top Referrers & Audience**: Top 8 referrers (`Direct`, `Internal`, domain, `utm_source`, `ref`), plus breakdowns by **Countries**, **Devices**, **Browsers**, and **Theme**.
- **Activity**: Expandable route-prefix groups showing **aggregated action/path counts** (top 50 per prefix with action label — `View`, `Public View`, `Login`, `Create`, `Update`, `Delete` — count, and top 4 visitors).
- **Delete Activity Records**: Prune records **Older Than 7 Days**, **Older Than 30 Days**, **Older Than 90 Days**, or **Delete All Records**.

## AI Observability

When `AI_OBSERVABILITY` is enabled (stores privacy-bounded summaries without prompts, outputs, or file contents; queries sample up to **1,000** summaries; 30-day automatic prune), Analytics tracks:

- **Summary cards (14 metrics)**: **Generations**, **Success Rate**, **Provider Requests**, **Tool Rounds / Calls**, **Total Tokens**, **Quota Errors**, **Requests / Generation**, **Calls / Round**, **Sequential Round Rate**, **Exact Cache Hits**, **Average Duration**, **Provider Result Chars**, **Validated Result Chars**, and **Original Files**.
- **In-flight AI Generations**: Live table with **Workflow / Stage**, **Job ID**, **Provider Stage**, **State** (**Active** or **Stale** after **120 seconds** without a heartbeat), **Model**, **Requests**, and **Last Update**.
- **Recent Runs & Breakdowns**: Up to **100** recent runs with expandable per-stage token/tool metrics (**Copy run JSON**, **View JSON**, **Open report** for your own reports, and **Cancel generation** for active runs), **Known Tool Usage**, and **6** breakdown tables (**By Workflow**, **By Stage**, **By Resolved Model**, **By Model Tier**, **By Service Tier**, **By Contract Version**).
- **Delete AI Generation Records**: Prune records **Older Than 7 Days**, **Older Than 30 Days**, **Older Than 90 Days**, or **Delete All Records** (also removes matching finished deferred jobs).

See [Site Settings](/help/site_settings) and [Create a Plan](/help/ai_tools) for administration and AI plan details.
