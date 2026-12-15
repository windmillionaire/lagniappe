"""Shared user-manual section catalog."""


MANUAL_SECTIONS = (
    {
        "key": "overview",
        "name": "Overview",
        "icon": "overview",
        "kind": "category",
        "description": "Learn how {app_name} organizes knowledge, checklists, forms, projects, and AI tools in one collaborative workspace.",
    },
    {
        "key": "quickstart",
        "name": "Quickstart",
        "icon": "launch",
        "kind": "page",
        "description": "Try a sample page, create your first page and task, and learn when documents and forms save your work.",
    },
    {
        "key": "documents",
        "name": "Notes & Documents",
        "icon": "document",
        "kind": "page",
        "description": "Compare quick notes, collaborative documents, and files, follow a PDF from upload to search, and publish pages or files publicly.",
    },
    {
        "key": "forms",
        "name": "Forms",
        "icon": "form",
        "kind": "form",
        "description": "Compare page and task forms, try a conditional question, and learn how to change a form that already has answers.",
    },
    {
        "key": "tasks",
        "name": "Tasks",
        "icon": "tasks",
        "kind": "task",
        "description": "Compare two repeat rules, set due dates, and see what happens to answers and files when a task reopens.",
    },
    {
        "key": "permissions",
        "name": "Permissions",
        "icon": "permissions",
        "kind": "user",
        "description": "See who can view or edit records when you assign a task, restrict a page, or publish a document.",
    },
    {
        "key": "search",
        "name": "Search & Filters",
        "icon": "search",
        "kind": "page",
        "description": "Narrow search results by type, combine filter conditions in a category or project, and save filters for later.",
    },
    {
        "key": "collaboration",
        "name": "Collaboration",
        "icon": "users",
        "kind": "user",
        "description": "Compare live edits with saved form changes, work through conflicts, and choose how to receive notifications.",
    },
    {
        "key": "installation",
        "name": "Installation",
        "icon": "installation",
        "kind": "task",
        "description": "Set up {app_name} on Windows, macOS, or Linux, work with an installer, recover an existing site, or check for problems.",
    },
    {
        "key": "security",
        "name": "Security",
        "icon": "security",
        "kind": "user",
        "description": "Understand {app_name}'s server-enforced permissions, Google Identity Platform sign-in, HTTP security headers, owner boundaries, and Secret Manager.",
    },
    {
        "key": "personalization",
        "name": "Personalization",
        "icon": "personalization",
        "kind": "project",
        "description": "Compare email options, choose page and site images, customize the public homepage, and apply changes to your installation.",
    },
    {
        "key": "data",
        "name": "Data & Backups",
        "icon": "database",
        "kind": "file",
        "description": "Import spreadsheets or migrate from another tool, export records, create backups and portable archives, and maintain your site.",
    },
    {
        "key": "ai",
        "name": "AI Integration",
        "icon": "generate",
        "kind": "form",
        "description": "Try a sample AI request, see when a plan needs review, and learn how to use automations and email on your site.",
    },
    {
        "key": "mcp",
        "name": "External AI & MCP",
        "icon": "integration",
        "kind": "form",
        "description": "Connect ChatGPT, Claude, Codex, Antigravity, or Pi to {app_name}, try a read-only request, and manage access.",
    },
    {
        "key": "under-the-hood",
        "name": "Under the Hood",
        "icon": "sitemap",
        "kind": "page",
        "description": "See what {app_name} is built with, which cloud services run a site, and what stays in your browser.",
    },
)

VALID_MANUAL_SECTIONS = frozenset(section["key"] for section in MANUAL_SECTIONS)
