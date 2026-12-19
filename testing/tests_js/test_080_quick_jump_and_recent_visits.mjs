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
					name: "Ops Directory",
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

	box.focusAndOpen();
	assert.equal(box.panelOpen, true);
	assert.ok(box.panel.textContent.includes("Recently viewed"));
	assert.ok(box.panel.textContent.includes("Pump Station Alpha"));
	assert.ok(box.panel.textContent.includes("Ops Directory"));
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
			<div lp-view data-kind="category" data-key="cat-1" data-name="Operations">
				<nav data-nav="view">
					<div>
						<span data-menu-anchor>
							<span data-role="title">Operations</span>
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
	assert.equal(catStored[0].details.name, "Operations");
	assert.equal(catStored[0].details.parent, undefined);
	catShell.destroy();

	// Page view still extracts its real parent category breadcrumb, ignoring title menu links.
	dom.reconfigure({ url: "https://lagniappe.test/pages/pg-9" });
	document.body.innerHTML = `
		<div lp-view data-kind="page" data-key="pg-9" data-name="Meter House">
			<nav data-nav="view">
				<div>
					<span>
						<a href="/categories/cat-1" data-kind="category">Operations</a> /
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
		name: "Operations",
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
