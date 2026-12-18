import assert from "node:assert/strict";
import { registerHooks } from "node:module";
import { test } from "node:test";
import esmock from "esmock";
import { createBrowser } from "../utility/js/environment.mjs";

registerHooks({
	load(url, context, nextLoad) {
		if (url.endsWith(".css")) {
			return { format: "module", source: "", shortCircuit: true };
		}
		return nextLoad(url, context);
	},
});

test("test_record_recent_visit_dedupes_caps_normalizes_and_clears", async (t) => {
	createBrowser(t);
	const { recordRecentVisit, clearRecentSearchResults } = await import(
		"../../src/script/shared/storage.ts"
	);

	for (let i = 1; i <= 12; i += 1) {
		recordRecentVisit({
			id: `k-${i}`,
			name: `Page ${i}`,
			kind: i === 12 ? "builder" : "page",
			url: `/pages/k-${i}`,
		});
	}
	const stored = JSON.parse(localStorage.getItem("recent-search"));
	assert.equal(stored.length, 10);
	assert.equal(stored[0].id, "k-12");
	assert.equal(stored[0].details.kind, "form");
	assert.equal(stored[0].details.name, "Page 12");

	// Re-visiting an older item moves it to the top without duplicating.
	recordRecentVisit({
		id: "k-5",
		name: "Page 5 Updated",
		kind: "page",
		url: "/pages/k-5",
	});
	const updated = JSON.parse(localStorage.getItem("recent-search"));
	assert.equal(updated.length, 10);
	assert.equal(updated[0].id, "k-5");
	assert.equal(updated[0].details.name, "Page 5 Updated");
	assert.equal(updated.filter((item) => item.id === "k-5").length, 1);

	clearRecentSearchResults();
	assert.equal(localStorage.getItem("recent-search"), null);
});

test("test_search_box_zero_query_quick_jumps_local_filter_and_second_escape", async (t) => {
	const dom = createBrowser(t, {
		html: `
			<div id="nav-menu-panel" data-role="nav-menu-panel">
				<a href="/" role="menuitem" data-kind="page">
					<span class="icon" aria-hidden="true"><span class="icon-glyph">home</span></span>
					<span>Home</span>
				</a>
				<a href="/messages" role="menuitem" data-kind="user">
					<span class="icon" aria-hidden="true"><span class="icon-glyph">alternate_email</span></span>
					<span>Messages</span>
					<span data-role="messages-unread-dot" data-visible="false" aria-hidden="true"></span>
				</a>
				<a href="/tasks/index" role="menuitem" data-kind="task">
					<span class="icon" aria-hidden="true"><span class="icon-glyph">check_box</span></span>
					<span>Active Tasks</span>
				</a>
				<button type="button" role="menuitem" data-action="logout"><span>Sign out</span></button>
			</div>
			<form>
				<input type="search" lp-search data-route="/l/search" />
			</form>
		`,
	});
	// Seed a legacy corrupted category parent entry to verify automatic self-healing.
	localStorage.setItem(
		"recent-search",
		JSON.stringify([
			{
				id: "cat-old",
				url: "/categories/cat-old",
				details: {
					id: "cat-old",
					name: "Wave 1 testing",
					kind: "category",
					parent: { name: "cloud_download Export CSV", kind: "category" },
				},
			},
		]),
	);
	const { recordRecentVisit } = await import(
		"../../src/script/shared/storage.ts"
	);
	recordRecentVisit({
		id: "p-1",
		name: "Pump Station Alpha",
		kind: "page",
		url: "/pages/p-1",
	});

	const { SearchBox } = await esmock(
		"../../src/script/elements/combobox/search.ts",
		{
			"../../src/script/shared/index.ts": {
				request: {
					get: async () => ({
						ok: true,
						results: `<div role="option" data-name="Pump Log" data-url="/pages/p-2" data-result='{"id":"p-2","name":"Pump Log","kind":"page"}'>Pump Log</div>`,
					}),
				},
			},
		},
	);

	let navigatedTo = null;
	const input = document.querySelector("[lp-search]");
	const box = new SearchBox(input);
	box.init();
	box.navigate = (url) => {
		navigatedTo = url;
	};

	// Zero-query dropdown renders Recently viewed + Go to sections with real labels (never icon glyph names)
	// and automatically heals stale corrupted category parents.
	box.focusAndOpen();
	assert.equal(box.panelOpen, true);
	assert.ok(box.panel.textContent.includes("Recently viewed"));
	assert.ok(box.panel.textContent.includes("Pump Station Alpha"));
	assert.ok(box.panel.textContent.includes("Wave 1 testing"));
	assert.equal(box.panel.textContent.includes("cloud_download"), false);
	assert.ok(box.panel.textContent.includes("Go to"));
	const jumpNames = Array.from(
		box.panel.querySelectorAll("[role='option'][data-quick-jump='true']"),
	).map((el) => el.dataset.name);
	assert.deepEqual(jumpNames, ["Home", "Messages", "Active Tasks"]);
	assert.equal(box.panel.textContent.includes("Sign out"), false);

	// 1-char query filters locally without waiting on server.
	input.value = "m";
	await box._input({ target: input });
	assert.ok(box.panel.textContent.includes("Messages"));
	assert.equal(box.panel.textContent.includes("Active Tasks"), false);

	// Selecting a Go to jump closes panel without writing it into recent-search.
	const msgOption = box.panel.querySelector(
		"[role='option'][data-quick-jump='true'][data-url='/messages']",
	);
	assert.ok(msgOption);
	box.selectOption(msgOption);
	assert.equal(navigatedTo, "/messages");
	assert.equal(box.panelOpen, false);
	const storedAfterJump = JSON.parse(localStorage.getItem("recent-search"));
	assert.equal(storedAfterJump.length, 2);
	assert.equal(storedAfterJump[0].id, "p-1");
	assert.equal(storedAfterJump[1].id, "cat-old");
	assert.equal(storedAfterJump[1].details.parent, undefined);

	// Second Escape blurs input once panel is closed.
	input.focus();
	assert.equal(document.activeElement, input);
	box.showPanel();
	input.dispatchEvent(
		new dom.window.KeyboardEvent("keydown", { key: "Escape", bubbles: true }),
	);
	assert.equal(box.panelOpen, false);
	input.dispatchEvent(
		new dom.window.KeyboardEvent("keydown", { key: "Escape", bubbles: true }),
	);
	assert.notEqual(document.activeElement, input);
	box.destroy();
});

test("test_shell_global_quick_jump_shortcuts_respect_editor_and_inputs", async (t) => {
	const dom = createBrowser(t, {
		url: "https://lagniappe.test/pages/page-123",
		html: `
			<input type="search" lp-search />
			<input type="text" id="plain-input" />
			<div class="ProseMirror" contenteditable="true" id="editor"></div>
			<div lp-view data-kind="page" data-key="page-123" data-name="Field Manual"></div>
		`,
	});
	const { default: ShellView } = await import(
		"../../src/script/views/base/shell.ts"
	);
	const root = document.querySelector("[lp-view]");
	const shell = new ShellView(root);
	let opened = 0;
	shell.SearchBox = {
		focusAndOpen: () => {
			opened += 1;
		},
	};
	shell.ensureSearchBox = async () => shell.SearchBox;
	shell._installColdControlListeners();
	shell.publish();

	// publish() recorded the page visit into recent-search.
	const stored = JSON.parse(localStorage.getItem("recent-search"));
	assert.equal(stored[0].id, "page-123");
	assert.equal(stored[0].details.name, "Field Manual");
	assert.equal(stored[0].url, "/pages/page-123");

	// Ctrl+K on body triggers quick jump.
	document.body.dispatchEvent(
		new dom.window.KeyboardEvent("keydown", {
			key: "k",
			ctrlKey: true,
			bubbles: true,
			cancelable: true,
		}),
	);
	await new Promise((r) => setTimeout(r, 0));
	assert.equal(opened, 1);

	// Ctrl+K inside ProseMirror does NOT hijack Tiptap Insert Link.
	const editor = document.querySelector("#editor");
	editor.dispatchEvent(
		new dom.window.KeyboardEvent("keydown", {
			key: "k",
			ctrlKey: true,
			bubbles: true,
			cancelable: true,
		}),
	);
	await new Promise((r) => setTimeout(r, 0));
	assert.equal(opened, 1);

	// '/' inside plain input does NOT hijack typing.
	const plainInput = document.querySelector("#plain-input");
	plainInput.dispatchEvent(
		new dom.window.KeyboardEvent("keydown", {
			key: "/",
			bubbles: true,
			cancelable: true,
		}),
	);
	await new Promise((r) => setTimeout(r, 0));
	assert.equal(opened, 1);

	// '/' on body opens quick jump.
	document.body.dispatchEvent(
		new dom.window.KeyboardEvent("keydown", {
			key: "/",
			bubbles: true,
			cancelable: true,
		}),
	);
	await new Promise((r) => setTimeout(r, 0));
	assert.equal(opened, 2);

	shell.destroy();
});

test("test_recent_visit_ignores_menu_links_on_categories_and_supports_builder", async (t) => {
	const dom = createBrowser(t, {
		url: "https://lagniappe.test/categories/cat-1",
		html: `
			<form lp-search><input type="search" name="q" /></form>
			<div lp-view data-kind="category" data-key="cat-1" data-name="Wave 1 testing">
				<nav data-nav="view">
					<div>
						<span data-menu-anchor>
							<span data-role="title">Wave 1 testing</span>
							<div lp-menu role="menu">
								<a href="/categories/cat-1/csv" data-menu-item data-kind="category">
									<span class="icon"><span class="icon-glyph">cloud_download</span></span> Export CSV
								</a>
							</div>
						</span>
					</div>
				</nav>
			</div>
		`,
	});
	const { default: ShellView } = await import(
		"../../src/script/views/base/shell.ts"
	);
	const catShell = new ShellView(document.querySelector("[lp-view]"));
	catShell.publish();
	const catStored = JSON.parse(localStorage.getItem("recent-search"));
	assert.equal(catStored[0].id, "cat-1");
	assert.equal(catStored[0].details.kind, "category");
	assert.equal(catStored[0].details.name, "Wave 1 testing");
	assert.equal(catStored[0].details.parent, undefined);
	catShell.destroy();

	// Page view still extracts its real parent category breadcrumb, ignoring title menu links.
	dom.reconfigure({ url: "https://lagniappe.test/pages/pg-9" });
	document.body.innerHTML = `
		<div lp-view data-kind="page" data-key="pg-9" data-name="Meter House">
			<nav data-nav="view">
				<div>
					<span>
						<a href="/categories/cat-1" data-kind="category">Wave 1 testing</a> /
					</span>
					<span data-menu-anchor>
						<span data-role="title">Meter House</span>
						<div lp-menu role="menu">
							<a href="/pages/pg-9/export" data-menu-item data-kind="page">
								<span class="icon"><span class="icon-glyph">cloud_download</span></span> Download
							</a>
						</div>
					</span>
				</div>
			</nav>
		</div>
	`;
	const pageShell = new ShellView(document.querySelector("[lp-view]"));
	pageShell.publish();
	const pageStored = JSON.parse(localStorage.getItem("recent-search"));
	assert.equal(pageStored[0].id, "pg-9");
	assert.deepEqual(pageStored[0].details.parent, {
		name: "Wave 1 testing",
		kind: "category",
	});
	pageShell.destroy();

	// FormBuilder records form visit and handles Ctrl+K / '/' Quick-Jump shortcuts.
	dom.reconfigure({ url: "https://lagniappe.test/forms/form-77" });
	document.body.innerHTML = `
		<form lp-search><input type="search" name="q" /></form>
		<input type="text" id="builder-input" />
		<div class="ProseMirror" contenteditable="true" id="builder-editor"></div>
		<div lp-view data-kind="builder" data-key="form-77" data-name="Safety Checklist">
			<span id="form-name-display">Safety Checklist</span>
		</div>
	`;
	const { default: FormBuilder } = await import(
		"../../src/script/views/builder/builder.ts"
	);
	const builderStub = Object.create(FormBuilder.prototype);
	builderStub.elt = document.querySelector("[lp-view]");
	builderStub.key = "form-77";
	builderStub.header = {
		nameDisplay: document.getElementById("form-name-display"),
	};
	let builderSearchOpened = 0;
	builderStub.SearchBox = {
		focusAndOpen: () => {
			builderSearchOpened += 1;
		},
	};
	builderStub._recordRecentVisit();
	const formStored = JSON.parse(localStorage.getItem("recent-search"));
	assert.equal(formStored[0].id, "form-77");
	assert.equal(formStored[0].url, "/forms/form-77");
	assert.equal(formStored[0].details.kind, "form");
	assert.equal(formStored[0].details.name, "Safety Checklist");
	assert.equal(formStored[0].details.parent, undefined);

	// Ctrl+K on body opens quick jump; inside ProseMirror it leaves Insert Link alone.
	const kBody = new dom.window.KeyboardEvent("keydown", {
		key: "k",
		ctrlKey: true,
		bubbles: true,
		cancelable: true,
	});
	Object.defineProperty(kBody, "target", { value: document.body });
	builderStub._keydown(kBody);
	assert.equal(builderSearchOpened, 1);

	const kEditor = new dom.window.KeyboardEvent("keydown", {
		key: "k",
		ctrlKey: true,
		bubbles: true,
		cancelable: true,
	});
	Object.defineProperty(kEditor, "target", {
		value: document.getElementById("builder-editor"),
	});
	builderStub._keydown(kEditor);
	assert.equal(builderSearchOpened, 1);

	const slashInput = new dom.window.KeyboardEvent("keydown", {
		key: "/",
		bubbles: true,
		cancelable: true,
	});
	Object.defineProperty(slashInput, "target", {
		value: document.getElementById("builder-input"),
	});
	builderStub._keydown(slashInput);
	assert.equal(builderSearchOpened, 1);

	const slashBody = new dom.window.KeyboardEvent("keydown", {
		key: "/",
		bubbles: true,
		cancelable: true,
	});
	Object.defineProperty(slashBody, "target", { value: document.body });
	builderStub._keydown(slashBody);
	assert.equal(builderSearchOpened, 2);
});

test("test_base_list_paginate_steps_back_one_page_at_a_time", async (t) => {
	createBrowser(t, {
		html: `
			<div id="pages">
				<ul data-widget="HomePageList" data-route="/l/get/pages" data-visible="true">
					<li data-key="p1">Page 1</li>
					<button type="button" lp-control="next" data-route="/l/get/pages?cursor=c1">Next</button>
				</ul>
			</div>
		`,
	});
	const { BaseList } = await esmock(
		"../../src/script/elements/base/baseList.ts",
		{
			"../../src/script/shared/transitions.ts": {
				withTransition: async (cb) => cb(),
			},
		},
	);

	const pages = {
		"/l/get/pages": `<ul data-widget="HomePageList" data-route="/l/get/pages" data-visible="true"><li data-key="p1">Page 1</li><button type="button" lp-control="next" data-route="/l/get/pages?cursor=c1">Next</button></ul>`,
		"/l/get/pages?cursor=c1": `<ul data-widget="HomePageList" data-route="/l/get/pages" data-visible="true"><li data-key="p2">Page 2</li><button type="button" lp-control="previous" data-route="/l/get/pages">Prev</button><button type="button" lp-control="next" data-route="/l/get/pages?cursor=c2">Next</button></ul>`,
		"/l/get/pages?cursor=c2": `<ul data-widget="HomePageList" data-route="/l/get/pages" data-visible="true"><li data-key="p3">Page 3</li><button type="button" lp-control="previous" data-route="/l/get/pages">Prev</button></ul>`,
	};
	const loadedUrls = [];
	const loader = async (url) => {
		loadedUrls.push(url);
		const frag = document.createElement("div");
		frag.innerHTML = pages[url];
		return { ok: true, html: frag };
	};

	const target = document.querySelector("[data-widget='HomePageList']");
	const list = new BaseList({
		target,
		name: "HomePageList",
		component: { active: null },
		view: { addFlash() {} },
		visible: true,
	});

	// Page 1 -> Page 2 -> Page 3.
	await list.paginate("next", "/l/get/pages?cursor=c1", loader);
	assert.equal(list.target.querySelector("li").dataset.key, "p2");
	assert.equal(
		list.target.querySelector("[lp-control='previous']").dataset.route,
		"/l/get/pages",
	);

	await list.paginate("next", "/l/get/pages?cursor=c2", loader);
	assert.equal(list.target.querySelector("li").dataset.key, "p3");
	assert.equal(
		list.target.querySelector("[lp-control='previous']").dataset.route,
		"/l/get/pages?cursor=c1",
	);

	// Previous steps back to Page 2 (not Page 1!), then Page 1.
	await list.paginate("previous", "/l/get/pages", loader);
	assert.equal(list.target.querySelector("li").dataset.key, "p2");
	assert.equal(
		list.target.querySelector("[lp-control='previous']").dataset.route,
		"/l/get/pages",
	);

	await list.paginate("previous", "/l/get/pages", loader);
	assert.equal(list.target.querySelector("li").dataset.key, "p1");
	assert.equal(list.target.querySelector("[lp-control='previous']"), null);
	assert.deepEqual(loadedUrls, [
		"/l/get/pages?cursor=c1",
		"/l/get/pages?cursor=c2",
		"/l/get/pages?cursor=c1",
		"/l/get/pages",
	]);
});

test("test_home_task_list_scopes_persist_route_and_undated_headers", async (t) => {
	const dom = createBrowser(t, {
		html: `
			<div lp-view data-kind="home" data-user="u-scope">
				<div id="tasks" lp-component data-task-user="u-scope">
					<button type="button" lp-show="tasks:HomeTaskList" data-toggle="true">
						<div data-role="task-count">0</div>
					</button>
					<form data-widget="CreateUserTask">
						<input type="hidden" name="scope" value="due" data-role="task-scope-input">
					</form>
					<div data-widget="HomeTaskList" data-route="/l/get/tasks" data-scope="due" data-visible="true">
						<fieldset data-role="task-scope-bar">
							<label data-role="task-scope" data-scope="due" data-active="true"><input type="radio" name="home-task-scope" value="due" checked></label>
							<label data-role="task-scope" data-scope="all" data-active="false"><input type="radio" name="home-task-scope" value="all"></label>
							<label data-role="task-scope" data-scope="unscheduled" data-active="false"><input type="radio" name="home-task-scope" value="unscheduled"></label>
						</fieldset>
						<p data-role="task-empty" hidden></p>
						<ul data-role="task-items"></ul>
					</div>
				</div>
			</div>
		`,
	});

	const requestedRoutes = [];
	const { HomeTaskList } = await esmock(
		"../../src/script/widgets/home/tasks.ts",
		{
			"../../src/script/elements/combobox/index.ts": {
				Dropdown: class {
					init() {}
					destroy() {}
				},
			},
			"../../src/script/shared/transitions.ts": {
				withTransition: async (cb) => cb(),
			},
		},
	);

	const tasksElt = document.querySelector("#tasks");
	const target = tasksElt.querySelector("[data-widget='HomeTaskList']");
	const widget = new HomeTaskList({
		target,
		name: "HomeTaskList",
		component: { elt: tasksElt, active: null },
		view: {
			online: true,
			addFlash() {},
			syncHomeSectionState() {},
			async _refreshHomeWidget(_comp, w) {
				requestedRoutes.push(w.route);
				const frag = document.createElement("div");
				frag.innerHTML = `
					<div data-widget="HomeTaskList" data-route="/l/get/tasks" data-scope="${w.scope}" data-visible="true">
						<fieldset data-role="task-scope-bar">
							<label data-role="task-scope" data-scope="due" data-active="${w.scope === "due"}"><input type="radio" name="home-task-scope" value="due"></label>
							<label data-role="task-scope" data-scope="all" data-active="${w.scope === "all"}"><input type="radio" name="home-task-scope" value="all"></label>
							<label data-role="task-scope" data-scope="unscheduled" data-active="${w.scope === "unscheduled"}"><input type="radio" name="home-task-scope" value="unscheduled"></label>
						</fieldset>
						<p data-role="task-empty" hidden></p>
						<ul data-role="task-items">
							<li lp-entity data-key="t-dated" data-due-date="2026-12-20">Dated</li>
							<li lp-entity data-key="t-undated" data-due-date="">Undated</li>
						</ul>
					</div>
				`;
				w.refresh({ ok: true, html: frag });
				return true;
			},
		},
		endpoints: {
			completeTask: (k) => `/tasks/${k}/complete`,
			changeDueDate: (k) => `/tasks/${k}/due`,
		},
		visible: true,
	});
	widget.component.active = widget;
	widget.init();
	assert.equal(widget.route, "/l/get/tasks?scope=due");

	// Switch to All Mine via radio change.
	const allRadio = target.querySelector("input[value='all']");
	allRadio.checked = true;
	allRadio.dispatchEvent(new dom.window.Event("change", { bubbles: true }));
	await new Promise((r) => setTimeout(r, 0));

	assert.equal(widget.scope, "all");
	assert.deepEqual(requestedRoutes, ["/l/get/tasks?scope=all"]);
	assert.equal(
		JSON.parse(localStorage.getItem("home-task-scope:u-scope")),
		"all",
	);
	assert.equal(
		tasksElt.querySelector("[data-role='task-scope-input']").value,
		"all",
	);
	assert.equal(
		tasksElt.querySelector("[data-role='task-scope-input']").defaultValue,
		"all",
	);
	const headers = Array.from(
		widget.target.querySelectorAll("[data-role='date-header']"),
	).map((el) => el.textContent);
	assert.equal(headers.includes("No due date"), true);

	// CreateUserTask.formData always stamps the live active scope even when the hidden input was reset to "due".
	const { CreateUserTask } = await import(
		"../../src/script/widgets/taskSettings.ts"
	);
	const createForm = tasksElt.querySelector("[data-widget='CreateUserTask']");
	const hiddenScope = createForm.querySelector(
		"[data-role='task-scope-input']",
	);
	hiddenScope.value = "due";
	widget.scope = "unscheduled";
	const createStub = Object.create(CreateUserTask.prototype);
	createStub.target = createForm;
	createStub.form = { formData: new dom.window.FormData(createForm) };
	createStub.component = { elt: tasksElt, widgets: { HomeTaskList: widget } };
	assert.equal(createStub.formData.get("scope"), "unscheduled");

	widget.destroy();
});

test("test_inline_note_editor_and_home_note_promotion", async (t) => {
	const dom = createBrowser(t, {
		html: `
			<div lp-view data-kind="home" data-user="u-note">
				<div id="notes" lp-component>
					<ul data-widget="HomeActivityList">
						<li data-key="n-1" data-kind="note" data-scope="home" data-visibility="private"
						    data-has-photo="false" data-allow-everyone="true" data-edit-route="/l/notes/n-1">
							<div data-role="note-content">
								<p data-role="note-body">Fix generator relay\nInspect contacts and replace fuse</p>
							</div>
							<div data-role="note-actions">
								<button type="button" data-action="edit-note">Edit</button>
							</div>
						</li>
					</ul>
				</div>
				<div id="tasks" lp-component>
					<button type="button" lp-show="tasks:CreateUserTask">+</button>
					<form data-widget="CreateUserTask" data-visible="false">
						<input type="text" name="name" />
						<textarea name="description"></textarea>
					</form>
				</div>
				<div id="pages" lp-component>
					<button type="button" lp-show="pages:CreatePage">+</button>
					<form data-widget="CreatePage" data-visible="false">
						<input type="text" name="name" />
						<textarea name="description"></textarea>
					</form>
				</div>
				<div id="tools" lp-component>
					<button type="button" lp-show="tools:CreateToolReport">+</button>
					<form data-widget="CreateToolReport" data-visible="false">
						<textarea name="instructions"></textarea>
					</form>
				</div>
			</div>
		`,
	});

	const patchCalls = [];
	const { openInlineNoteEditor, splitNoteForPromotion } = await esmock(
		"../../src/script/shared/noteEditor.ts",
		{
			"../../src/script/shared/request.ts": {
				request: {
					patch: async (url, payload) => {
						patchCalls.push({ url, payload });
						const frag = document.createElement("div");
						frag.innerHTML = `<li data-key="n-1" data-kind="note" data-scope="home" data-visibility="${payload.visibility}" data-has-photo="false" data-allow-everyone="true"><div data-role="note-content"><p data-role="note-body">${payload.body}</p></div><div data-role="note-actions"><button type="button" data-action="edit-note">Edit</button></div></li>`;
						return { ok: true, html: frag };
					},
				},
			},
			"../../src/script/shared/transitions.ts": {
				withTransition: async (cb) => cb(),
			},
		},
	);

	// Test splitNoteForPromotion.
	const split = splitNoteForPromotion("First line\nSecond line\nThird line");
	assert.equal(split.title, "First line");
	assert.equal(split.description, "Second line\nThird line");

	// Inline editor opens, cancels cleanly on Escape, then saves on Ctrl+Enter.
	const item = document.querySelector("li[data-key='n-1']");
	const form1 = openInlineNoteEditor(item, { online: true });
	assert.ok(form1);
	assert.equal(item.dataset.editing, "true");
	form1
		.querySelector("textarea")
		.dispatchEvent(
			new dom.window.KeyboardEvent("keydown", { key: "Escape", bubbles: true }),
		);
	assert.equal(item.dataset.editing, undefined);

	let savedCalled = false;
	const form2 = openInlineNoteEditor(item, {
		online: true,
		onSaved: () => {
			savedCalled = true;
		},
	});
	form2.querySelector("textarea").value = "Updated relay note";
	form2.querySelector("input[value='everyone']").checked = true;
	form2.querySelector("textarea").dispatchEvent(
		new dom.window.KeyboardEvent("keydown", {
			key: "Enter",
			ctrlKey: true,
			bubbles: true,
		}),
	);
	await new Promise((r) => setTimeout(r, 0));
	assert.equal(patchCalls.length, 1);
	assert.deepEqual(patchCalls[0], {
		url: "/l/notes/n-1",
		payload: { body: "Updated relay note", visibility: "everyone" },
	});
	assert.equal(savedCalled, true);
	assert.equal(
		document.querySelector("li[data-key='n-1'] [data-role='note-body']")
			.textContent,
		"Updated relay note",
	);

	// Home.promoteNote prefills Task, Page, and AI Plan non-destructively.
	class FakeCore {
		constructor(elt) {
			this.elt = elt;
			this.components = {};
			this._destroyed = false;
		}
		getComponent(elt) {
			return elt ? { elt, name: elt.id, active: null, widgets: {} } : null;
		}
		async renderComponent() {}
		destroy() {}
	}
	const { default: Home } = await esmock("../../src/script/views/home.ts", {
		"../../src/script/views/base/core.ts": { default: FakeCore },
		"../../src/script/shared/transitions.ts": {
			withTransition: async (cb) => cb(),
		},
	});
	const home = new Home(document.querySelector("[lp-view]"));
	await home.promoteNote(
		"task",
		"Replace belt\nOrder 42-inch V-belt from supplier",
	);
	assert.equal(
		document.querySelector("#tasks input[name='name']").value,
		"Replace belt",
	);
	assert.equal(
		document.querySelector("#tasks textarea[name='description']").value,
		"Order 42-inch V-belt from supplier",
	);

	await home.promoteNote("page", "Boiler Room Checklist\nDaily startup steps");
	assert.equal(
		document.querySelector("#pages input[name='name']").value,
		"Boiler Room Checklist",
	);
	assert.equal(
		document.querySelector("#pages textarea[name='description']").value,
		"Daily startup steps",
	);

	await home.promoteNote("ai", "Summarize maintenance logs from this week");
	assert.equal(
		document.querySelector("#tools textarea[name='instructions']").value,
		"Summarize maintenance logs from this week",
	);
	// Original note remains intact.
	assert.ok(document.querySelector("li[data-key='n-1']"));
});

test("test_messages_header_peer_link_and_cmd_enter_submit", async (t) => {
	const dom = createBrowser(t, {
		html: `
			<div lp-view data-kind="messages">
				<div data-role="message-header"></div>
				<form data-role="message-reply">
					<textarea name="body">Hello!</textarea>
					<p data-role="message-reply-error" class="hidden"></p>
					<button type="submit"><span data-role="icon"></span></button>
				</form>
			</div>
		`,
	});
	const { default: Messages } = await import(
		"../../src/script/views/messages.ts"
	);
	const view = Object.create(Messages.prototype);
	view.header = document.querySelector("[data-role='message-header']");
	view.replyForm = document.querySelector("[data-role='message-reply']");
	view.replyTextarea = view.replyForm.querySelector("textarea");
	view.replyError = view.replyForm.querySelector(
		"[data-role='message-reply-error']",
	);
	view.replySubmit = view.replyForm.querySelector("button[type='submit']");
	view.replySpinner = view.replySubmit.querySelector("[data-role='icon']");

	// 1. Viewable peer renders clickable link.
	view.current = {
		id: "conv-1",
		peer: {
			id: "u-2",
			name: "Casey",
			available: true,
			replyable: true,
			deleted: false,
			page_url: "/pages/casey-key",
		},
		unread: 0,
		revision: 1,
	};
	view.renderHeader();
	const link = view.header.querySelector("a[data-role='message-peer-link']");
	assert.ok(link);
	assert.equal(link.getAttribute("href"), "/pages/casey-key");
	assert.equal(link.textContent, "Casey");

	// 2. Non-viewable peer renders plain text span (no anchor).
	view.current.peer.page_url = null;
	view.renderHeader();
	assert.equal(view.header.querySelector("a"), null);
	assert.equal(view.header.textContent, "Casey");

	// 3. Deleted peer renders plain text "(deleted)" even if page_url were set.
	view.current.peer.deleted = true;
	view.current.peer.page_url = "/pages/casey-key";
	view.renderHeader();
	assert.equal(view.header.querySelector("a"), null);
	assert.equal(view.header.textContent, "Casey (deleted)");

	// 4. CreateNote Cmd/Ctrl+Enter triggers form.requestSubmit().
	const noteForm = document.createElement("form");
	noteForm.innerHTML = `<textarea name="body">Quick note</textarea>`;
	document.body.append(noteForm);
	let submitted = 0;
	noteForm.requestSubmit = () => {
		submitted += 1;
	};
	const { CreateNote } = await import("../../src/script/widgets/note.ts");
	const noteWidget = Object.create(CreateNote.prototype);
	noteWidget.target = noteForm;
	noteWidget._keydown = CreateNote.prototype._keydown.bind(noteWidget);
	noteForm.addEventListener("keydown", noteWidget._keydown);
	noteForm.querySelector("textarea").dispatchEvent(
		new dom.window.KeyboardEvent("keydown", {
			key: "Enter",
			metaKey: true,
			bubbles: true,
		}),
	);
	assert.equal(submitted, 1);
});

test("test_nav_menu_lazy_unread_messages_dot_and_throttle", async (t) => {
	const dom = createBrowser(t, {
		html: `
			<div data-role="nav-menu">
				<button type="button" data-role="nav-menu-trigger" aria-expanded="false">Menu</button>
				<div id="nav-menu-panel" data-role="nav-menu-panel" popover="auto" role="menu">
					<a href="/messages" role="menuitem" data-role="nav-messages-link" data-unread-route="/l/messages/unread">
						<span>Messages</span>
						<span data-role="messages-unread-dot" data-visible="false"></span>
					</a>
				</div>
			</div>
		`,
	});

	let fetchCount = 0;
	let serverUnread = true;
	dom.window.fetch = async (url) => {
		if (url === "/l/messages/unread") {
			fetchCount += 1;
			return {
				ok: true,
				json: async () => ({
					has_unread: serverUnread,
					unread: serverUnread ? 2 : 0,
				}),
			};
		}
		return { ok: false };
	};
	globalThis.fetch = dom.window.fetch;

	window.__INITIALIZED__ = true;
	const { installNavMenu } = await esmock.strict("../../src/script/main.ts", {
		"../../src/script/shared/analytics.ts": {
			analytics: { view() {} },
		},
		"../../src/script/shared/connectivity.ts": {
			connectivity: {
				hidden: false,
				online: true,
				snapshot: () => ({
					browser: "online",
					server: "unknown",
					visibility: "visible",
					controller: "uncontrolled",
				}),
				transition() {
					return false;
				},
				update() {
					return false;
				},
			},
		},
		"../../src/script/shared/upstreamUnavailable.ts": {
			installUpstreamUnavailableBanner() {},
		},
		"../../src/script/shared/user.ts": {
			updateUserData() {},
		},
		"../../src/script/viewRegistry.ts": {
			loadView: async () => null,
		},
	});
	installNavMenu();

	const panel = document.querySelector("#nav-menu-panel");
	const link = panel.querySelector("[data-role='nav-messages-link']");
	const dot = panel.querySelector("[data-role='messages-unread-dot']");

	// Opening menu lazily checks unread and shows dot.
	const openEvent = new dom.window.Event("toggle", { bubbles: false });
	openEvent.newState = "open";
	panel.dispatchEvent(openEvent);
	await new Promise((r) => setTimeout(r, 10));
	assert.equal(fetchCount, 1);
	assert.equal(dot.dataset.visible, "true");
	assert.equal(link.getAttribute("aria-label"), "Messages (unread)");

	// Immediate second open is throttled (no duplicate fetch).
	panel.dispatchEvent(openEvent);
	await new Promise((r) => setTimeout(r, 10));
	assert.equal(fetchCount, 1);

	// Notification-state update invalidates throttle; next open refreshes to false.
	serverUnread = false;
	dom.window.dispatchEvent(new dom.window.CustomEvent("notification-state"));
	panel.dispatchEvent(openEvent);
	await new Promise((r) => setTimeout(r, 10));
	assert.equal(fetchCount, 2);
	assert.equal(dot.dataset.visible, "false");
	assert.equal(link.getAttribute("aria-label"), null);
});
