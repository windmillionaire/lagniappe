import assert from "node:assert/strict";
import { test } from "node:test";
import { createBrowser } from "../utility/js/environment.mjs";

const installDomStubs = (t) => {
	const prevIO = globalThis.IntersectionObserver;
	const prevRO = globalThis.ResizeObserver;
	globalThis.IntersectionObserver = class {
		observe() {}
		unobserve() {}
		disconnect() {}
	};
	globalThis.ResizeObserver = class {
		observe() {}
		unobserve() {}
		disconnect() {}
	};
	window.scrollBy = () => {};
	window.matchMedia = (query) => ({
		matches: false,
		media: query,
		onchange: null,
		addListener() {},
		removeListener() {},
		addEventListener() {},
		removeEventListener() {},
		dispatchEvent() {
			return false;
		},
	});
	t.after(() => {
		globalThis.IntersectionObserver = prevIO;
		globalThis.ResizeObserver = prevRO;
	});
};

const setViewportWidth = (width) => {
	Object.defineProperty(window, "innerWidth", {
		configurable: true,
		writable: true,
		value: width,
	});
};

test("test_find_replace_matches_across_marks_steps_replaces_and_undoes_atomically", async (t) => {
	createBrowser(t, { url: "https://app.test/projects/p1" });
	installDomStubs(t);
	const { independentEditor } = await import(
		"../../src/script/elements/editor/editor.ts"
	);
	const { Toolbar } = await import(
		"../../src/script/elements/editor/toolbar.ts"
	);
	const { findMatchesInDoc } = await import(
		"../../src/script/elements/editor/options/findReplace.ts"
	);

	const root = document.body.appendChild(document.createElement("div"));
	const editorHost = root.appendChild(document.createElement("div"));
	const editor = independentEditor(
		editorHost,
		"<p>Alpha <strong>beta</strong>gamma and Beta.</p><p>beta again</p>",
	);
	editor.view.coordsAtPos = () => ({
		left: 40,
		right: 90,
		top: 60,
		bottom: 80,
	});
	const toolbar = new Toolbar({
		target: root,
		container: editorHost,
		editor,
		kind: "project",
	});
	toolbar.init();
	root.prepend(toolbar.element);
	await new Promise((resolve) => setTimeout(resolve, 0));

	try {
		// 1. Lazy plugin is not registered until Find & Replace is opened.
		const hasFindPlugin = () =>
			editor.state.plugins.some((plugin) =>
				String(plugin.spec?.key?.key || "").includes("editorFindReplace"),
			);
		assert.equal(hasFindPlugin(), false);

		// 2. findMatchesInDoc matches across bold mark boundaries, respects case, and never crosses paragraphs.
		assert.equal(
			findMatchesInDoc(editor.state.doc, "betagamma", false).length,
			1,
		);
		assert.equal(findMatchesInDoc(editor.state.doc, "beta", false).length, 3);
		assert.equal(findMatchesInDoc(editor.state.doc, "Beta", true).length, 1);
		assert.equal(findMatchesInDoc(editor.state.doc, ".beta", false).length, 0);

		// 3. Selecting text and pressing Ctrl+F opens Find & Replace prefilled with selection.
		editor.commands.setTextSelection({ from: 7, to: 11 }); // "beta"
		editor.view.dom.dispatchEvent(
			new window.KeyboardEvent("keydown", {
				key: "f",
				ctrlKey: true,
				bubbles: true,
				cancelable: true,
			}),
		);
		await new Promise((resolve) => setTimeout(resolve, 20));

		assert.equal(toolbar.element.dataset.openForm, "findReplace");
		assert.equal(hasFindPlugin(), true);
		const findBtn = toolbar.element.querySelector(
			"button[data-action='findReplace']",
		);
		assert.equal(findBtn?.dataset.active, "true");

		const panel = toolbar.element.querySelector(
			"[data-role='editor-find-replace']",
		);
		const findInput = panel.querySelector("[data-role='find-input']");
		const statusEl = panel.querySelector("[data-role='find-status']");
		assert.equal(findInput.value, "beta");
		assert.equal(statusEl.textContent, "1 / 3");
		assert.equal(
			editor.view.dom.querySelectorAll(".editor-find-match").length,
			3,
		);
		assert.equal(
			editor.view.dom.querySelectorAll(".editor-find-match-active").length,
			1,
		);

		// 4. Enter steps forward with wrap-around; Shift+Enter steps backward.
		findInput.dispatchEvent(
			new window.KeyboardEvent("keydown", {
				key: "Enter",
				bubbles: true,
				cancelable: true,
			}),
		);
		assert.equal(statusEl.textContent, "2 / 3");
		findInput.dispatchEvent(
			new window.KeyboardEvent("keydown", {
				key: "Enter",
				bubbles: true,
				cancelable: true,
			}),
		);
		assert.equal(statusEl.textContent, "3 / 3");
		findInput.dispatchEvent(
			new window.KeyboardEvent("keydown", {
				key: "Enter",
				bubbles: true,
				cancelable: true,
			}),
		);
		assert.equal(statusEl.textContent, "1 / 3");
		findInput.dispatchEvent(
			new window.KeyboardEvent("keydown", {
				key: "Enter",
				shiftKey: true,
				bubbles: true,
				cancelable: true,
			}),
		);
		assert.equal(statusEl.textContent, "3 / 3");

		// 5. Case-sensitive toggle narrows matches to exact case (excludes "Beta").
		const caseBtn = panel.querySelector("button[data-action='toggle-case']");
		caseBtn.click();
		assert.equal(caseBtn.dataset.active, "true");
		assert.equal(statusEl.textContent, "1 / 2");
		caseBtn.click();
		assert.equal(statusEl.textContent, "1 / 3");

		// 6. Ctrl+H expands Replace row; single replace preserves <strong> mark on first match.
		findInput.dispatchEvent(
			new window.KeyboardEvent("keydown", {
				key: "h",
				ctrlKey: true,
				bubbles: true,
				cancelable: true,
			}),
		);
		const replaceRow = panel.querySelector("[data-role='replace-row']");
		const replaceInput = panel.querySelector("[data-role='replace-input']");
		assert.equal(replaceRow.classList.contains("hidden"), false);

		replaceInput.value = "delta";
		panel.querySelector("button[data-action='replace-one']").click();
		assert.ok(editor.getHTML().includes("<strong>delta</strong>gamma"));
		assert.equal(statusEl.textContent, "1 / 2");

		// 7. Replace all replaces all remaining matches in one atomic Undo step and keeps focus in the bar.
		const beforeReplaceAll = editor.getHTML();
		const replaceAllBtn = panel.querySelector(
			"button[data-action='replace-all']",
		);
		replaceAllBtn.focus();
		replaceAllBtn.click();
		assert.equal(statusEl.textContent, "Replaced 2");
		assert.equal(replaceAllBtn.disabled, true);
		assert.equal(document.activeElement, replaceInput);
		assert.equal(findMatchesInDoc(editor.state.doc, "beta", false).length, 0);
		assert.equal(findMatchesInDoc(editor.state.doc, "delta", false).length, 3);

		editor.commands.undo();
		assert.equal(editor.getHTML(), beforeReplaceAll);

		// 8. Escape closes Find & Replace even from document level, clears highlights, and places a collapsed caret (no Bubble Menu).
		editor.commands.setTextSelection(1);
		document.body.focus();
		document.dispatchEvent(
			new window.KeyboardEvent("keydown", {
				key: "Escape",
				bubbles: true,
				cancelable: true,
			}),
		);
		await new Promise((resolve) => setTimeout(resolve, 20));
		assert.equal(toolbar.element.dataset.openForm, "false");
		assert.equal(findBtn?.dataset.active, "false");
		assert.equal(editor.state.selection.empty, true);
		assert.equal(toolbar.bubbleMenu?.visible, false);
		assert.equal(
			editor.view.dom.querySelectorAll(".editor-find-match").length,
			0,
		);
	} finally {
		toolbar.destroy();
		editor.destroy();
	}
});

/* @style editor.toolbar.utilities */
test("test_document_outline_visibility_navigation_and_focus_mode_docking", async (t) => {
	createBrowser(t, { url: "https://app.test/projects/p1" });
	installDomStubs(t);
	setViewportWidth(1280);
	const { independentEditor } = await import(
		"../../src/script/elements/editor/editor.ts"
	);
	const { Toolbar } = await import(
		"../../src/script/elements/editor/toolbar.ts"
	);

	const widget = document.body.appendChild(document.createElement("div"));
	widget.dataset.widget = "Document";
	widget.dataset.fullscreen = "false";
	const editorHost = widget.appendChild(document.createElement("div"));
	const editor = independentEditor(editorHost, "<p>Plain paragraph only.</p>");
	editor.view.coordsAtPos = () => ({
		left: 40,
		right: 90,
		top: 60,
		bottom: 80,
	});
	const toolbar = new Toolbar({
		target: widget,
		container: editorHost,
		editor,
		kind: "project",
	});
	toolbar.init();
	widget.prepend(toolbar.element);
	await new Promise((resolve) => setTimeout(resolve, 0));

	try {
		// 0. Formatting row uses container-width alignment so utility buttons wrap left-aligned on narrower cards (e.g., pages with an image).
		const { STYLES } = await import("../../src/script/generated/styles.mjs");
		const toolRow = toolbar.element.querySelector("[role='toolbar']");
		const utilityGroup = toolbar.element.querySelector(
			"[data-role='toolbar-utilities']",
		);
		assert.ok(toolRow);
		assert.ok(utilityGroup);
		assert.equal(toolRow.classList.contains("@container/toolbar-row"), true);
		assert.equal(utilityGroup.className, STYLES.editor.toolbar.utilities);
		assert.equal(utilityGroup.classList.contains("lg:ml-auto"), false);

		// Trailing utility group orders Outline, Find, and Toggle Focus together at the end.
		const utilityTitles = Array.from(
			toolbar.element.querySelectorAll(
				"[data-role='toolbar-utilities'] > button",
			),
		).map((btn) => btn.title);
		assert.deepEqual(utilityTitles, [
			"Document Outline",
			"Find & Replace",
			"Toggle Focus",
		]);

		const outlineBtn = toolbar.element.querySelector(
			"button[data-action='documentOutline']",
		);
		assert.ok(outlineBtn);
		// 1. Hidden when document has no headings; module not loaded yet.
		assert.equal(outlineBtn.hidden, true);
		assert.equal(toolbar.outline, null);

		// 2. Adding headings reveals the outline toggle automatically.
		editor.commands.setContent(
			"<h1>Overview</h1><p>Intro text</p><h2>Architecture</h2><p>Details</p><h3>Storage</h3><p>More</p>",
		);
		await toolbar._editorState();
		assert.equal(outlineBtn.hidden, false);

		// 3. Clicking the button lazily loads and opens the outline popover.
		outlineBtn.click();
		await new Promise((resolve) => setTimeout(resolve, 20));
		assert.ok(toolbar.outline);
		assert.equal(toolbar.outline.visible, true);
		assert.equal(toolbar.outline.docked, false);

		const panel = toolbar.outline.panel;
		assert.equal(panel.dataset.docked, "false");
		const items = Array.from(
			panel.querySelectorAll("button[data-heading-pos]"),
		);
		assert.deepEqual(
			items.map((btn) => [btn.textContent, btn.dataset.level]),
			[
				["Overview", "1"],
				["Architecture", "2"],
				["Storage", "3"],
			],
		);

		// 4. Clicking a heading scrolls below the sticky toolbar, keeps active state locked, and does NOT move the caret.
		editor.commands.setTextSelection(3); // Inside "Overview"
		const caretBeforeJump = editor.state.selection.from;
		let scrolledTo = null;
		window.scrollTo = (opts) => {
			scrolledTo = opts;
		};
		toolbar.element.getBoundingClientRect = () => ({
			top: 64,
			bottom: 128,
			height: 64,
			left: 0,
			right: 1280,
			width: 1280,
			x: 0,
			y: 64,
			toJSON() {},
		});
		const h2El = editor.view.dom.querySelector("h2");
		h2El.getBoundingClientRect = () => ({
			top: 520,
			bottom: 552,
			height: 32,
			left: 0,
			right: 800,
			width: 800,
			x: 0,
			y: 520,
			toJSON() {},
		});
		items[1].click();
		assert.ok(scrolledTo);
		// 520 - 128 (toolbar bottom) - 16 (gap) = 376
		assert.equal(scrolledTo.top, 376);
		assert.equal(items[1].getAttribute("aria-current"), "true");
		assert.equal(items[1].dataset.active, "true");
		assert.equal(items[0].getAttribute("aria-current"), null);
		assert.equal(editor.state.selection.from, caretBeforeJump);
		// Programmatic scroll events while settling must not revert the clicked heading.
		toolbar.outline._syncActiveFromScroll();
		assert.equal(items[1].getAttribute("aria-current"), "true");

		// 5. Wide Focus Mode docks the outline into the left gutter and keeps it open on editor clicks.
		setViewportWidth(1600);
		widget.dataset.fullscreen = "true";
		toolbar.element.dispatchEvent(
			new window.CustomEvent("editor-fullscreen-change", {
				detail: { active: true },
			}),
		);
		assert.equal(toolbar.outline.docked, true);
		assert.equal(panel.dataset.docked, "true");

		editor.view.dom.dispatchEvent(
			new window.Event("pointerdown", { bubbles: true }),
		);
		assert.equal(toolbar.outline.visible, true);

		// 6. Exiting Focus Mode returns outline to floating popover and Escape dismisses it.
		widget.dataset.fullscreen = "false";
		toolbar.element.dispatchEvent(
			new window.CustomEvent("editor-fullscreen-change", {
				detail: { active: false },
			}),
		);
		assert.equal(toolbar.outline.docked, false);

		document.dispatchEvent(
			new window.KeyboardEvent("keydown", {
				key: "Escape",
				bubbles: true,
				cancelable: true,
			}),
		);
		assert.equal(toolbar.outline.visible, false);
		assert.equal(outlineBtn.dataset.active, "false");
	} finally {
		toolbar.destroy();
		editor.destroy();
	}
});

test("test_readonly_document_toolbar_shows_only_utility_tools_and_find_without_replace", async (t) => {
	createBrowser(t, { html: "<div></div>" });
	const { independentEditor } = await import(
		"../../src/script/elements/editor/editor.ts"
	);
	const { Toolbar } = await import(
		"../../src/script/elements/editor/toolbar.ts"
	);

	const tabWrapper = document.body.appendChild(document.createElement("div"));
	tabWrapper.dataset.visible = "true";
	const widget = tabWrapper.appendChild(document.createElement("div"));
	const editorHost = widget.appendChild(document.createElement("div"));
	const editor = independentEditor(
		editorHost,
		"<h1>Overview</h1><p>Findable phrase here.</p><h2>Details</h2><p>More text.</p>",
		{ editable: false },
	);
	const toolbar = new Toolbar({
		target: widget,
		container: editorHost,
		editor,
		kind: "page",
		readonly: true,
	});
	toolbar.init();
	widget.prepend(toolbar.element);

	try {
		assert.equal(toolbar.element.dataset.readonly, "true");
		assert.equal(
			toolbar.element.querySelector("[data-role='toolbar-menus']"),
			null,
		);
		assert.equal(
			toolbar.element.querySelector("[data-role='save-status']"),
			null,
		);
		const utilityButtons = Array.from(
			toolbar.element.querySelectorAll(
				"[data-role='toolbar-utilities'] > button",
			),
		).map((btn) => btn.title);
		assert.deepEqual(utilityButtons, [
			"Document Outline",
			"Find in document",
			"Toggle Focus",
		]);
		const outlineBtn = toolbar.element.querySelector(
			"button[data-action='documentOutline']",
		);
		assert.equal(outlineBtn.hidden, false);

		// Cmd/Ctrl+F at document level opens Find-only bar on read-only docs (where editor DOM cannot focus).
		const findShortcut = new window.KeyboardEvent("keydown", {
			key: "f",
			ctrlKey: true,
			bubbles: true,
			cancelable: true,
		});
		document.dispatchEvent(findShortcut);
		assert.equal(findShortcut.defaultPrevented, true);
		await new Promise((resolve) => setTimeout(resolve, 20));
		const findPanel = toolbar.element.querySelector(
			"[data-role='editor-find-replace']",
		);
		assert.ok(findPanel);
		assert.equal(toolbar.element.dataset.openForm, "findReplace");
		assert.equal(
			findPanel.querySelector("button[data-action='toggle-replace']").hidden,
			true,
		);
		assert.equal(
			findPanel.querySelector("[data-role='replace-row']").hidden,
			true,
		);

		// Hidden Document tab must not hijack Cmd/Ctrl+F.
		await toolbar.closeForm("findReplace");
		tabWrapper.dataset.visible = "false";
		const hiddenShortcut = new window.KeyboardEvent("keydown", {
			key: "f",
			ctrlKey: true,
			bubbles: true,
			cancelable: true,
		});
		document.dispatchEvent(hiddenShortcut);
		assert.equal(hiddenShortcut.defaultPrevented, false);
		tabWrapper.dataset.visible = "true";

		// Outline jump uses sticky resting top + height instead of unstuck rect.bottom.
		outlineBtn.click();
		await new Promise((resolve) => setTimeout(resolve, 20));
		assert.ok(toolbar.outline?.visible);
		let scrolledTo = null;
		window.scrollTo = (opts) => {
			scrolledTo = opts;
		};
		toolbar.element.style.position = "sticky";
		toolbar.element.style.top = "64px";
		toolbar.element.getBoundingClientRect = () => ({
			top: 240,
			bottom: 304,
			height: 64,
			left: 0,
			right: 1280,
			width: 1280,
			x: 0,
			y: 240,
			toJSON() {},
		});
		const h2El = editor.view.dom.querySelector("h2");
		h2El.getBoundingClientRect = () => ({
			top: 900,
			bottom: 932,
			height: 32,
			left: 0,
			right: 800,
			width: 800,
			x: 0,
			y: 900,
			toJSON() {},
		});
		const items = Array.from(
			toolbar.outline.panel.querySelectorAll("button[data-heading-pos]"),
		);
		items[1].click();
		// 900 - (64 sticky top + 64 height) - 16 gap = 756 (not 900 - 304 - 16 = 580)
		assert.equal(scrolledTo?.top, 756);
	} finally {
		toolbar.destroy();
		editor.destroy();
	}
});
