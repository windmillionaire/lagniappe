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
	window.scrollTo = () => {};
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

const pressKey = (editor, key, options = {}) => {
	const event = new window.KeyboardEvent("keydown", {
		key,
		bubbles: true,
		cancelable: true,
		...options,
	});
	editor.view.dom.dispatchEvent(event);
};

test("test_callout_insert_cycle_kind_keyboard_exit_and_readonly_serialization", async (t) => {
	createBrowser(t, { url: "https://app.test/projects/p1" });
	installDomStubs(t);
	const { independentEditor, previewEditor } = await import(
		"../../src/script/elements/editor/editor.ts"
	);

	const host = document.body.appendChild(document.createElement("div"));
	const editor = independentEditor(host, "<p>Remember this</p>");
	editor.view.coordsAtPos = () => ({
		left: 40,
		right: 90,
		top: 60,
		bottom: 80,
	});

	try {
		// Wrap paragraph in a default Note callout.
		editor.commands.setTextSelection(3);
		assert.equal(editor.commands.setCallout(), true);
		assert.equal(editor.isActive("callout"), true);

		const aside = host.querySelector('aside[data-type="callout"]');
		assert.ok(aside, "Expected callout aside in editor DOM");
		assert.equal(aside.getAttribute("data-callout"), "note");
		assert.ok(
			editor
				.getHTML()
				.startsWith(
					'<aside data-callout="note" data-type="callout"><p>Remember this</p></aside>',
				),
		);

		// Clicking the inline badge cycles Note -> Tip -> Warning -> Note.
		const kindBtn = aside.querySelector(".editor-callout-kind");
		const kindLabel = aside.querySelector(".editor-callout-label");
		const kindIcon = aside.querySelector(".editor-callout-icon");
		assert.ok(kindBtn);
		assert.ok(kindIcon, "setIcon must preserve .editor-callout-icon class");
		assert.equal(kindIcon.getAttribute("data-fill"), "1");
		assert.equal(kindLabel.textContent.trim(), "Note");

		kindBtn.click();
		assert.equal(aside.getAttribute("data-callout"), "tip");
		assert.equal(kindLabel.textContent.trim(), "Tip");
		assert.ok(
			editor
				.getHTML()
				.startsWith(
					'<aside data-callout="tip" data-type="callout"><p>Remember this</p></aside>',
				),
		);

		kindBtn.click();
		assert.equal(aside.getAttribute("data-callout"), "warning");
		assert.equal(kindLabel.textContent.trim(), "Warning");

		kindBtn.click();
		assert.equal(aside.getAttribute("data-callout"), "note");

		// Double-Enter on an empty trailing paragraph exits cleanly without duplicate trailing paragraphs.
		editor.commands.setContent(
			'<aside data-type="callout" data-callout="tip"><p>First line</p><p></p></aside>',
		);
		let emptyInCalloutPos = null;
		editor.state.doc.descendants((node, pos, parent) => {
			if (
				parent?.type.name === "callout" &&
				node.type.name === "paragraph" &&
				node.content.size === 0
			) {
				emptyInCalloutPos = pos + 1;
				return false;
			}
			return true;
		});
		assert.notEqual(emptyInCalloutPos, null);
		editor.commands.setTextSelection(emptyInCalloutPos);
		assert.equal(editor.isActive("callout"), true);
		pressKey(editor, "Enter");
		assert.equal(editor.isActive("callout"), false);
		assert.equal(
			editor.getHTML(),
			'<aside data-callout="tip" data-type="callout"><p>First line</p></aside><p></p>',
		);

		// Backspace at the start of the first paragraph lifts/unwraps the callout.
		editor.commands.setContent(
			'<aside data-type="callout" data-callout="warning"><p>Lift me</p></aside>',
		);
		editor.commands.setTextSelection(2);
		pressKey(editor, "Backspace");
		assert.equal(editor.isActive("callout"), false);
		assert.ok(editor.getHTML().startsWith("<p>Lift me</p>"));

		// Read-only preview renders plain semantic <aside> without edit header button.
		const previewHost = document.body.appendChild(
			document.createElement("div"),
		);
		const preview = previewEditor(
			previewHost,
			'<aside data-type="callout" data-callout="warning"><p>Watch out</p></aside>',
		);
		try {
			const previewAside = previewHost.querySelector(
				'aside[data-type="callout"]',
			);
			assert.ok(previewAside);
			assert.equal(previewAside.getAttribute("data-callout"), "warning");
			assert.equal(previewAside.querySelector(".editor-callout-kind"), null);
		} finally {
			preview.destroy();
		}
	} finally {
		editor.destroy();
	}
});

test("test_details_toggle_editing_keyboard_ergonomics_auto_open_and_readonly", async (t) => {
	createBrowser(t, { url: "https://app.test/projects/p1" });
	installDomStubs(t);
	const { independentEditor, previewEditor } = await import(
		"../../src/script/elements/editor/editor.ts"
	);

	const host = document.body.appendChild(document.createElement("div"));
	const editor = independentEditor(host, "<p>Body detail</p>");
	editor.view.coordsAtPos = () => ({
		left: 40,
		right: 90,
		top: 60,
		bottom: 80,
	});

	try {
		// Insert a Toggle wrapping the paragraph; starts open with caret in summary.
		editor.commands.setTextSelection(2);
		assert.equal(editor.commands.setDetails(), true);
		assert.equal(editor.isActive("details"), true);
		assert.equal(
			editor.state.selection.$from.parent.type.name,
			"detailsSummary",
		);

		editor.commands.insertContent("FAQ heading");
		assert.ok(
			editor
				.getHTML()
				.startsWith(
					'<details open=""><summary>FAQ heading</summary><p>Body detail</p></details>',
				),
		);

		// Enter at the end of summary jumps caret to the first body block.
		pressKey(editor, "Enter");
		assert.equal(editor.state.selection.$from.parent.type.name, "paragraph");
		assert.equal(
			editor.state.selection.$from.parent.textContent,
			"Body detail",
		);

		// Clicking the chevron collapses the toggle and moves caret out of the hidden body to summary.
		const toggleWrapper = host.querySelector('[data-type="details"]');
		const toggleBtn = toggleWrapper.querySelector(".editor-details-toggle");
		const chevron = toggleBtn?.querySelector(".editor-details-chevron");
		assert.ok(toggleBtn);
		assert.ok(
			chevron,
			"setIcon must preserve .editor-details-chevron class for rotation",
		);
		assert.equal(toggleWrapper.dataset.open, "true");

		toggleBtn.click();
		assert.equal(toggleWrapper.dataset.open, "false");
		assert.equal(toggleBtn.getAttribute("aria-expanded"), "false");
		assert.ok(
			editor
				.getHTML()
				.startsWith(
					"<details><summary>FAQ heading</summary><p>Body detail</p></details>",
				),
		);
		assert.equal(
			editor.state.selection.$from.parent.type.name,
			"detailsSummary",
			"Collapsing while caret was in body should move caret to summary",
		);

		// Auto-open plugin expands collapsed toggle when selection moves into its body (e.g. Find & Replace).
		let bodyTextPos = null;
		editor.state.doc.descendants((node, pos) => {
			if (
				node.type.name === "paragraph" &&
				node.textContent === "Body detail"
			) {
				bodyTextPos = pos + 1;
				return false;
			}
			return true;
		});
		assert.notEqual(bodyTextPos, null);
		editor.commands.setTextSelection(bodyTextPos);
		assert.equal(
			toggleWrapper.dataset.open,
			"true",
			"Moving selection into collapsed body should auto-open toggle",
		);

		// Enter in the middle of summary splits trailing text into a new body paragraph.
		editor.commands.setContent(
			"<details><summary>Alpha Beta</summary><p>Existing</p></details>",
		);
		// Inside summary after "Alpha " (pos 2 = start of summary text, +6 = after "Alpha ").
		editor.commands.setTextSelection(8);
		pressKey(editor, "Enter");
		assert.ok(
			editor
				.getHTML()
				.startsWith(
					'<details open=""><summary>Alpha </summary><p>Beta</p><p>Existing</p></details>',
				),
		);

		// Double-Enter on empty trailing paragraph exits the toggle cleanly without duplicate trailing paragraphs.
		editor.commands.setContent(
			'<details open=""><summary>Header</summary><p>Keep</p><p></p></details>',
		);
		let emptyInDetailsPos = null;
		editor.state.doc.descendants((node, pos, parent) => {
			if (
				parent?.type.name === "details" &&
				node.type.name === "paragraph" &&
				node.content.size === 0
			) {
				emptyInDetailsPos = pos + 1;
				return false;
			}
			return true;
		});
		assert.notEqual(emptyInDetailsPos, null);
		editor.commands.setTextSelection(emptyInDetailsPos);
		assert.equal(editor.isActive("details"), true);
		pressKey(editor, "Enter");
		assert.equal(editor.isActive("details"), false);
		assert.equal(
			editor.getHTML(),
			'<details open=""><summary>Header</summary><p>Keep</p></details><p></p>',
		);

		// Backspace at start of summary unwraps the toggle cleanly.
		editor.commands.setContent(
			'<details open=""><summary>Title</summary><p>Body</p></details>',
		);
		editor.commands.setTextSelection(2);
		pressKey(editor, "Backspace");
		assert.equal(editor.isActive("details"), false);
		assert.ok(editor.getHTML().startsWith("<p>Title</p><p>Body</p>"));

		// Read-only preview renders real native <details><summary>.
		const previewHost = document.body.appendChild(
			document.createElement("div"),
		);
		const preview = previewEditor(
			previewHost,
			"<details><summary>Public FAQ</summary><p>Hidden initially</p></details>",
		);
		try {
			const nativeDetails = previewHost.querySelector("details");
			assert.ok(nativeDetails);
			assert.equal(nativeDetails.open, false);
			assert.equal(
				nativeDetails.querySelector("summary")?.textContent,
				"Public FAQ",
			);
			assert.equal(previewHost.querySelector(".editor-details-toggle"), null);
		} finally {
			preview.destroy();
		}
	} finally {
		editor.destroy();
	}
});

test("test_slash_commands_callout_toggle_and_outline_expands_collapsed_details", async (t) => {
	createBrowser(t, { url: "https://app.test/projects/p1" });
	installDomStubs(t);
	const { independentEditor } = await import(
		"../../src/script/elements/editor/editor.ts"
	);
	const { Toolbar } = await import(
		"../../src/script/elements/editor/toolbar.ts"
	);
	const { currentSlashQuery, filterSlashCommands } = await import(
		"../../src/script/elements/editor/extensions/slashCommands.ts"
	);

	const root = document.body.appendChild(document.createElement("div"));
	const editorHost = root.appendChild(document.createElement("div"));
	const editor = independentEditor(editorHost, "<p>/tip</p>");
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
	await new Promise((resolve) => setTimeout(resolve, 0));

	try {
		// /tip resolves Tip Callout and inserts a tip callout block.
		editor.commands.setTextSelection(5);
		const tipQuery = currentSlashQuery(editor);
		assert.equal(tipQuery?.query, "tip");
		const tipItems = filterSlashCommands("tip", editor, toolbar);
		assert.equal(tipItems[0]?.id, "calloutTip");
		tipItems[0].execute(editor, tipQuery, toolbar);
		assert.equal(editor.isActive("callout"), true);
		assert.equal(editor.getAttributes("callout").kind, "tip");

		// /toggle resolves Toggle and inserts a details node.
		editor.commands.setContent("<p>/toggle</p>");
		editor.commands.setTextSelection(8);
		const toggleQuery = currentSlashQuery(editor);
		assert.equal(toggleQuery?.query, "toggle");
		const toggleItems = filterSlashCommands("toggle", editor, toolbar);
		assert.equal(toggleItems[0]?.id, "details");
		toggleItems[0].execute(editor, toggleQuery, toolbar);
		assert.equal(editor.isActive("details"), true);
		assert.equal(
			editor.state.selection.$from.parent.type.name,
			"detailsSummary",
		);

		// Typing "/" inside detailsSummary must NOT trigger block slash commands.
		editor.commands.insertContent("/callout");
		assert.equal(currentSlashQuery(editor), null);

		// DocumentOutline.jumpTo auto-expands a collapsed details block containing a heading.
		editor.commands.setContent(
			"<details><summary>Hidden section</summary><h2>Nested Heading</h2><p>Body</p></details>",
		);
		let headingPos = null;
		editor.state.doc.descendants((node, pos) => {
			if (node.type.name === "heading") {
				headingPos = pos;
				return false;
			}
			return true;
		});
		assert.notEqual(headingPos, null);
		await toolbar.toggleOutline();
		assert.equal(editor.state.doc.firstChild.attrs.open, false);
		toolbar.outline.jumpTo(headingPos);
		assert.equal(
			editor.state.doc.firstChild.attrs.open,
			true,
			"Outline jumpTo should expand collapsed toggle containing target heading",
		);
	} finally {
		toolbar.destroy();
		editor.destroy();
	}
});
