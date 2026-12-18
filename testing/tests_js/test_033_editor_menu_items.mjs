import assert from "node:assert/strict";
import { test } from "node:test";
import { Editor } from "@tiptap/core";
import { StarterKit } from "@tiptap/starter-kit";
import esmock from "esmock";
import {
	toggleCodeBlock,
	toggleUnderline,
} from "../../src/script/elements/editor/options/menuItems.ts";
import { createBrowser } from "../utility/js/environment.mjs";

test("test_editor_menu_item_serializes_current_active_state", (t) => {
	createBrowser(t);
	const item = new toggleUnderline({});
	item.init({
		icon: "underline",
		name: "underline",
		title: "Underline",
	});

	assert.match(item.html, /data-active="false"/);
	assert.doesNotMatch(item.html, /title="Underline"/);
	item.enable();
	assert.match(item.html, /data-active="true"/);
	item.disable();
	assert.match(item.html, /data-active="false"/);

	const renderedButton = document.createElement("button");
	renderedButton.dataset.active = "false";
	item.button = renderedButton;
	item.enable();
	assert.match(item.html, /data-active="true"/);
});

test("test_editor_inline_code_and_block_toggles_use_declarative_editor_state", async (t) => {
	createBrowser(t);
	const { TOOLBAR_MENUS } = await import(
		"../../src/script/elements/editor/config.ts"
	);
	const { createMenuItem } = await import(
		"../../src/script/elements/editor/options/menuItems.ts"
	);
	const { independentEditor } = await import(
		"../../src/script/elements/editor/editor.ts"
	);
	const { Toolbar } = await import(
		"../../src/script/elements/editor/toolbar.ts"
	);

	// 1. Declarative inline code descriptor derives live active state from editor.isActive
	// rather than stale local item.active and uses its declarative deactivate runner.
	const calls = [];
	let codeActive = false;
	const chain = {
		focus() {
			calls.push("focus");
			return this;
		},
		toggleCode() {
			calls.push("toggleCode");
			codeActive = true;
			return this;
		},
		unsetCode() {
			calls.push("unsetCode");
			codeActive = false;
			return this;
		},
		run() {
			calls.push("run");
			return true;
		},
	};
	const stubToolbar = {
		editor: {
			isDestroyed: false,
			isEmpty: false,
			isActive: (name) => name === "code" && codeActive,
			chain: () => chain,
		},
	};
	const codeConfig = TOOLBAR_MENUS.style.items.find(
		(entry) => entry.command === "toggleCode",
	);
	assert.ok(codeConfig);
	const codeItem = createMenuItem(stubToolbar, codeConfig);
	codeItem.init(codeConfig);

	// Even if local active was stale (true), live editor.isActive("code") is false so toggleCode runs.
	codeItem.enable();
	codeItem._onClick(codeItem.button);
	assert.deepEqual(calls, ["focus", "toggleCode", "run"]);
	assert.equal(codeItem.active, true);
	assert.equal(codeItem.button.dataset.active, "true");

	calls.length = 0;
	codeItem._onClick(codeItem.button);
	assert.deepEqual(calls, ["focus", "unsetCode", "run"]);
	assert.equal(codeItem.active, false);
	assert.equal(codeItem.button.dataset.active, "false");

	// 2. Block toggles (callout, details, blockquote, codeBlock, headings) sync active state
	// declaratively via Toolbar._editorState() and toggle on/off cleanly in a real Editor.
	const root = document.body.appendChild(document.createElement("div"));
	const editorHost = root.appendChild(document.createElement("div"));
	const editor = independentEditor(editorHost, "<p>Block sample</p>");
	const toolbar = new Toolbar({
		target: root,
		container: editorHost,
		editor,
		kind: "page",
		draftOnly: true,
	});
	toolbar.init();
	try {
		editor.commands.setTextSelection(3);

		const calloutOption = toolbar.options.callout;
		assert.ok(calloutOption);
		assert.equal(calloutOption.active, false);
		calloutOption.onClick(calloutOption.button);
		assert.equal(editor.isActive("callout"), true);
		toolbar._editorState();
		assert.equal(calloutOption.active, true);
		calloutOption.onClick(calloutOption.button);
		assert.equal(editor.isActive("callout"), false);
		toolbar._editorState();
		assert.equal(calloutOption.active, false);

		const detailsOption = toolbar.options.details;
		assert.ok(detailsOption);
		detailsOption.onClick(detailsOption.button);
		assert.equal(editor.isActive("details"), true);
		toolbar._editorState();
		assert.equal(detailsOption.active, true);
		detailsOption.onClick(detailsOption.button);
		assert.equal(editor.isActive("details"), false);

		const h2Option = toolbar.options["level:2"];
		assert.ok(h2Option);
		h2Option.onClick(h2Option.button);
		assert.equal(editor.isActive("heading", { level: 2 }), true);
		toolbar._editorState();
		assert.equal(h2Option.active, true);
		assert.equal(toolbar._menuButtons.headings.dataset.active, "true");
		h2Option.onClick(h2Option.button);
		assert.equal(editor.isActive("heading", { level: 2 }), false);
	} finally {
		toolbar.destroy();
		editor.destroy();
	}
});

test("test_editor_ui_extension_tears_down_controllers_on_editor_destroy_and_decouples_users", async (t) => {
	createBrowser(t, { url: "https://lagniappe.test/pages/page-1" });
	const prevRO = globalThis.ResizeObserver;
	globalThis.ResizeObserver = class {
		observe() {}
		unobserve() {}
		disconnect() {}
	};
	window.scrollBy = () => {};
	t.after(() => {
		globalThis.ResizeObserver = prevRO;
	});

	const { independentEditor } = await import(
		"../../src/script/elements/editor/editor.ts"
	);
	const { Toolbar } = await import(
		"../../src/script/elements/editor/toolbar.ts"
	);
	const { getEditorUIController } = await import(
		"../../src/script/elements/editor/extensions/ui.ts"
	);
	const { UserManager } = await import(
		"../../src/script/elements/editor/users.ts"
	);

	const root = document.body.appendChild(document.createElement("div"));
	const editorHost = root.appendChild(document.createElement("div"));
	const editor = independentEditor(editorHost, "<h1>Heading</h1><p>Body</p>");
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
		kind: "page",
		draftOnly: true,
	});
	toolbar.init();
	root.prepend(toolbar.element);

	// 1. Contextual controllers register inside EditorUI storage and Toolbar does not own UserManager.
	assert.equal("userManager" in toolbar, false);
	const bubble = toolbar.bubbleMenu;
	const slash = toolbar.slashCommands;
	const imagePopover = toolbar.imagePopover;
	const tablePopover = toolbar.tablePopover;
	const imageUpload = toolbar.imageUpload;
	const pastePrompt = toolbar.markdownPastePrompt;
	const aiStatus = toolbar.aiStatus;
	assert.equal(getEditorUIController(editor, "bubbleMenu"), bubble);
	assert.equal(getEditorUIController(editor, "slashCommands"), slash);
	assert.equal(getEditorUIController(editor, "imagePopover"), imagePopover);
	assert.equal(getEditorUIController(editor, "tablePopover"), tablePopover);
	assert.equal(getEditorUIController(editor, "imageUpload"), imageUpload);
	assert.equal(
		getEditorUIController(editor, "markdownPastePrompt"),
		pastePrompt,
	);
	assert.equal(getEditorUIController(editor, "aiStatus"), aiStatus);

	await toolbar.toggleOutline();
	const outline = toolbar.outline;
	assert.ok(outline);
	assert.equal(getEditorUIController(editor, "outline"), outline);

	// 2. Slash command Enter interception runs inside EditorUI's ProseMirror plugin pipeline
	// (no duplicate capture listeners needed) before StarterKit splits the paragraph.
	const uiStorage = editor.storage.editorUI;
	assert.ok(uiStorage.keydownHandlers.size >= 2);
	editor.commands.setContent("<p>/callout</p>");
	editor.commands.setTextSelection(editor.state.doc.content.size - 1);
	const enterEvent = new window.KeyboardEvent("keydown", {
		key: "Enter",
		bubbles: true,
		cancelable: true,
	});
	editor.view.dom.dispatchEvent(enterEvent);
	assert.equal(enterEvent.defaultPrevented, true);
	assert.equal(editor.isActive("callout"), true);

	// 3. Destroying the editor directly tears down every registered controller cleanly,
	// and subsequent toolbar.destroy() is idempotent without touching destroyed editor.view.
	editor.destroy();
	assert.equal(bubble._destroyed, true);
	assert.equal(slash._destroyed, true);
	assert.equal(imagePopover._destroyed, true);
	assert.equal(tablePopover._destroyed, true);
	assert.equal(imageUpload._destroyed, true);
	assert.equal(pastePrompt._destroyed, true);
	assert.equal(aiStatus._destroyed, true);
	assert.equal(outline._destroyed, true);
	assert.equal(uiStorage.controllers.size, 0);
	assert.equal(uiStorage.keydownHandlers.size, 0);
	assert.doesNotThrow(() => toolbar.destroy());

	// 4. UserManager works directly with an Editor (no Toolbar needed).
	const remoteStorage = { color: "", author: "" };
	const userManager = new UserManager({
		storage: { flashRemoteChanges: remoteStorage },
	});
	userManager.remoteUpdate("u-1", { hash: "u-1", name: "Alice" });
	assert.equal(remoteStorage.author, "Alice");
	assert.ok(remoteStorage.color.startsWith("rgba("));
	const aliceColor = remoteStorage.color;
	userManager.remoteUpdate("u-2", { hash: "u-2", name: "Bea" });
	assert.notEqual(remoteStorage.color, aliceColor);
	userManager.remoteUpdate("u-1", { hash: "u-1", name: "Alicia" });
	assert.equal(remoteStorage.color, aliceColor);
	assert.equal(remoteStorage.author, "Alicia");
	userManager.clearRemoteUpdate();
	assert.equal(remoteStorage.author, "");
	userManager.destroy();
});

test("test_editor_code_block_menu_item_restores_a_paragraph", (t) => {
	createBrowser(t);
	const editor = new Editor({
		element: document.body.appendChild(document.createElement("div")),
		extensions: [StarterKit],
		content: "<pre><code>example</code></pre>",
	});
	try {
		const item = new toggleCodeBlock({ editor });
		item.init({
			command: "toggleCodeBlock",
			title: "Code Block",
			icon: "code",
			name: "language:null",
		});
		assert.equal(editor.isActive("codeBlock"), true);
		item.enable();

		item.onClick(item.button);

		assert.equal(editor.getHTML(), "<p>example</p>");
		assert.equal(item.active, false);
	} finally {
		editor.destroy();
	}
});

test("test_editor_toolbar_form_switching_destroy_and_add_youtube_focus", async (t) => {
	createBrowser(t);
	const { TOOLBAR_MENUS } = await import(
		"../../src/script/elements/editor/config.ts"
	);
	const { Toolbar } = await import(
		"../../src/script/elements/editor/toolbar.ts"
	);
	const { addYouTube: AddYouTube } = await import(
		"../../src/script/elements/editor/options/addYouTube.ts"
	);

	// Insert menu codeBlock item uses active mark/node name "codeBlock".
	const codeBlockItem = TOOLBAR_MENUS.insert.items.find(
		(item) => item.command === "toggleCodeBlock",
	);
	assert.equal(codeBlockItem?.name, "codeBlock");

	// Toolbar._toggleForm deactivates and resets the previous open form when switching.
	const toolbar = Object.create(Toolbar.prototype);
	toolbar._destroyed = false;
	toolbar.element = document.createElement("div");
	toolbar.element.dataset.openForm = "false";
	const events = [];
	const formA = {
		active: false,
		reset() {
			events.push("resetA");
		},
		destroy() {
			events.push("destroyA");
		},
	};
	const formB = {
		active: false,
		destroy() {
			events.push("destroyB");
		},
	};
	toolbar.forms = { addLink: formA };
	toolbar.toggles = {
		addLink: {
			enable() {
				events.push("enableA");
			},
			disable() {
				events.push("disableA");
			},
		},
		addYouTube: {
			enable() {
				events.push("enableB");
			},
			disable() {
				events.push("disableB");
			},
		},
		documentHistory: {
			destroy() {
				events.push("destroyHistory");
			},
		},
	};
	toolbar.options = {};
	toolbar._dropdowns = [
		{
			destroy() {
				events.push("destroyDropdown");
			},
		},
	];
	toolbar._loadForm = async () => formB;
	toolbar.editorState = { cancel() {} };
	toolbar.toggleForm = { cancel() {} };
	toolbar.editor = { off() {} };

	await toolbar._toggleForm("addLink");
	assert.equal(formA.active, true);
	await toolbar._toggleForm("addYouTube");
	assert.equal(formA.active, false);
	assert.equal(formB.active, true);
	assert.equal(toolbar.element.dataset.openForm, "addYouTube");
	assert.ok(events.includes("disableA"));
	assert.ok(events.includes("resetA"));

	// Toolbar.destroy destroys dropdowns, toggles (DocumentHistoryButton), and forms.
	toolbar.destroy();
	assert.ok(events.includes("destroyDropdown"));
	assert.ok(events.includes("destroyHistory"));
	assert.ok(events.includes("destroyA"));
	assert.ok(events.includes("destroyB"));

	// AddYouTube only focuses link input when active=true and destroys FormController.
	const yt = new AddYouTube({ element: document.createElement("div") });
	let focuses = 0;
	let formDestroyed = 0;
	yt.link = {
		focus() {
			focuses += 1;
		},
	};
	yt.form = {
		destroy() {
			formDestroyed += 1;
		},
	};
	yt.active = false;
	assert.equal(focuses, 0);
	yt.active = true;
	assert.equal(focuses, 1);
	yt.destroy();
	assert.equal(formDestroyed, 1);
});

test("test_custom_image_node_view_and_link_popover_tracked_range", async (t) => {
	createBrowser(t);
	const prevIO = globalThis.IntersectionObserver;
	const prevRO = globalThis.ResizeObserver;
	class StubObserver {
		observe() {}
		disconnect() {}
	}
	globalThis.IntersectionObserver = StubObserver;
	globalThis.ResizeObserver = StubObserver;
	t.after(() => {
		globalThis.IntersectionObserver = prevIO;
		globalThis.ResizeObserver = prevRO;
	});
	const { CustomImage } = await import(
		"../../src/script/elements/editor/extensions/image.ts"
	);
	const { CustomLink } = await esmock.strict(
		"../../src/script/elements/editor/extensions/link.ts",
		{
			"@floating-ui/dom": {
				autoUpdate: () => () => {},
				computePosition: async () => ({ x: 0, y: 0 }),
				flip: () => ({}),
				offset: () => ({}),
				shift: () => ({}),
			},
			"../../src/script/shared/request.ts": {
				request: {
					get: async () => ({ ok: false }),
				},
			},
		},
	);
	const { TrackedRanges } = await import(
		"../../src/script/elements/editor/extensions/trackedRanges.ts"
	);

	// 1. CustomImage NodeView applies HTMLAttributes, clears title, and avoids redundant src writes.
	const editor = new Editor({
		element: document.body.appendChild(document.createElement("div")),
		extensions: [
			StarterKit.configure({ link: false }),
			TrackedRanges,
			CustomLink.configure({ openOnClick: false }),
			CustomImage.configure({ HTMLAttributes: { loading: "lazy" } }),
		],
		content:
			'<p>Hello <a href="https://example.com">link</a></p><img src="https://example.com/a.png" title="Old" />',
	});
	try {
		const img = editor.view.dom.querySelector("img");
		assert.ok(img);
		assert.equal(img.getAttribute("loading"), "lazy");
		assert.equal(img.title, "Old");

		let srcWrites = 0;
		const origSetAttr = img.setAttribute.bind(img);
		img.setAttribute = (name, value) => {
			if (name === "src") srcWrites += 1;
			return origSetAttr(name, value);
		};
		// Update width & clear title without changing src.
		let imagePos = -1;
		editor.state.doc.descendants((node, pos) => {
			if (node.type.name === "image") imagePos = pos;
		});
		assert.ok(imagePos >= 0);
		editor.view.dispatch(
			editor.state.tr.setNodeMarkup(imagePos, null, {
				...editor.state.doc.nodeAt(imagePos).attrs,
				title: null,
				width: "50%",
			}),
		);
		assert.equal(srcWrites, 0);
		assert.equal(img.hasAttribute("title"), false);
		assert.match(img.style.cssText, /width:\s*50%/);

		// 2. LinkPopover tracks shifted range via TrackedRanges after concurrent prefix edit.
		const anchor = editor.view.dom.querySelector("a");
		assert.ok(anchor);
		const clickEvent = new window.MouseEvent("click", {
			button: 0,
			bubbles: true,
			cancelable: true,
		});
		Object.defineProperty(clickEvent, "target", { value: anchor });
		editor.view.someProp("handleClick", (fn) => fn(editor.view, 8, clickEvent));
		const popover = editor.storage.link.popover;
		assert.ok(popover);
		// Insert "PREFIX " at start of paragraph (shifts link range by +7).
		editor.view.dispatch(editor.state.tr.insertText("PREFIX ", 1));
		popover._removeLink();
		assert.equal(editor.view.dom.querySelector("a"), null);
		assert.equal(editor.getText().trim(), "PREFIX Hello link");

		// 3. normalizeLinkMarks normalizes AddMarkStep links on changed ranges without walking untouched paragraphs.
		const linkType = editor.schema.marks.link;
		const internalHref = new URL("/pages/abc", window.location.href).href;
		editor.view.dispatch(
			editor.state.tr.addMark(
				1,
				7,
				linkType.create({
					href: internalHref,
					target: "_blank",
					rel: "noopener",
					class: "text-page custom-link",
				}),
			),
		);
		const normalized = editor.view.dom.querySelector("a");
		assert.ok(normalized);
		assert.equal(normalized.getAttribute("href"), "/pages/abc");
		assert.equal(normalized.getAttribute("target"), null);
		assert.equal(normalized.getAttribute("rel"), null);
		assert.equal(normalized.getAttribute("class"), "custom-link");
	} finally {
		editor.destroy();
	}
});

test("test_toolbar_toggle_form_is_instant_and_deduplicates_inflight_loads", async (t) => {
	createBrowser(t);
	const { Toolbar } = await esmock.strict(
		"../../src/script/elements/editor/toolbar.ts",
		{
			"../../src/script/shared/transitions.ts": {
				withTransition: async (commit) => commit(),
			},
			"../../src/script/elements/editor/aiStatus.ts": {
				DocumentAIStatus: class {
					init() {}
					destroy() {}
				},
			},
			"../../src/script/elements/editor/options/markdownPaste.ts": {
				MarkdownPastePrompt: class {
					init() {}
					destroy() {}
				},
			},
			"../../src/script/elements/editor/users.ts": {
				UserManager: class {
					destroy() {}
				},
			},
		},
	);
	let loadCalls = 0;
	let resolveLoad;
	const loadedForm = {
		active: false,
		init() {},
		reset() {},
		destroy() {},
	};
	const editor = {
		on() {},
		off() {},
		view: { dom: document.createElement("div") },
	};
	const toolbar = new Toolbar({
		editor,
		target: document.createElement("div"),
		container: document.createElement("div"),
		kind: "page",
	});
	toolbar.element = document.createElement("div");
	toolbar.element.dataset.openForm = "false";
	toolbar._loadForm = () => {
		if (!toolbar._loadingForms.addLink) {
			loadCalls += 1;
			toolbar._loadingForms.addLink = new Promise((resolve) => {
				resolveLoad = () => resolve(loadedForm);
			}).finally(() => {
				delete toolbar._loadingForms.addLink;
			});
		}
		return toolbar._loadingForms.addLink;
	};

	// Two rapid clicks share one load and settle immediately without a 100ms debounce wait.
	const first = toolbar.toggleForm("addLink");
	const second = toolbar.toggleForm("addLink");
	assert.equal(loadCalls, 1);
	resolveLoad();
	await Promise.all([first, second]);
	assert.equal(loadedForm.active, true);
	assert.equal(toolbar.element.dataset.openForm, "addLink");

	// Immediate second toggle closes synchronously inside withTransition (no timer).
	await toolbar.toggleForm("addLink");
	assert.equal(loadedForm.active, false);
	assert.equal(toolbar.element.dataset.openForm, "false");

	// Forms like setColor / setFontFamily set active=true inside init(); first toggle must still open them.
	const preActiveForm = {
		active: true,
		init() {},
		reset() {},
		destroy() {},
	};
	toolbar._loadForm = () => Promise.resolve(preActiveForm);
	await toolbar.toggleForm("setColor");
	assert.equal(preActiveForm.active, true);
	assert.equal(toolbar.element.dataset.openForm, "setColor");
	await toolbar.toggleForm("setColor");
	assert.equal(preActiveForm.active, false);
	assert.equal(toolbar.element.dataset.openForm, "false");
});

test("test_document_history_refresh_skips_closed_dropdown", async (t) => {
	createBrowser(t, { url: "https://lagniappe.test/pages/page-1" });
	let fetches = 0;
	let updatedWith = null;
	const dropdownState = {
		panelOpen: false,
		init() {},
		updateOptions(items) {
			updatedWith = items;
		},
		destroy() {},
	};
	const { documentHistory: DocumentHistoryButton } = await esmock.strict(
		"../../src/script/elements/editor/options/documentHistory.ts",
		{
			"../../src/script/shared/request.ts": {
				request: {
					get: async () => {
						fetches += 1;
						return { ok: true, entries: [], unpinned_count: 0 };
					},
					delete: async () => ({ ok: true }),
				},
			},
			"../../src/script/elements/combobox/dropdown.ts": {
				Dropdown: class {
					init(menu) {
						dropdownState.init(menu);
					}
					get panelOpen() {
						return dropdownState.panelOpen;
					}
					updateOptions(items) {
						dropdownState.updateOptions(items);
					}
					destroy() {
						dropdownState.destroy();
					}
				},
			},
		},
	);

	const button = new DocumentHistoryButton({
		endpoints: { history: "/documents/doc-1/history" },
		openForm() {},
		document: { versions: { preview() {}, notice() {} }, view: null },
	});
	button.init({
		command: "documentHistory",
		icon: "history",
		title: "History",
	});

	// Closed dropdown: refresh is a no-op with zero network requests.
	await button.refresh();
	assert.equal(fetches, 0);
	assert.equal(updatedWith, null);

	// Open dropdown: refresh fetches and updates menu options.
	dropdownState.panelOpen = true;
	await button.refresh();
	assert.equal(fetches, 1);
	assert.ok(Array.isArray(updatedWith) && updatedWith.length >= 2);
	button.destroy();
});

test("test_editor_toggle_pickers_preserve_open_classes_and_toggle_commands", async (t) => {
	createBrowser(t);
	const { setColor: ColorPicker } = await import(
		"../../src/script/elements/editor/options/setColor.ts"
	);
	const { setFontFamily: FontFamilyPicker } = await import(
		"../../src/script/elements/editor/options/setFontFamily.ts"
	);

	const calls = [];
	const chain = {
		focus() {
			calls.push("focus");
			return this;
		},
		setColor(value) {
			calls.push(["setColor", value]);
			return this;
		},
		unsetColor() {
			calls.push(["unsetColor"]);
			return this;
		},
		setFontFamily(value) {
			calls.push(["setFontFamily", value]);
			return this;
		},
		unsetFontFamily() {
			calls.push(["unsetFontFamily"]);
			return this;
		},
		run() {
			calls.push("run");
			return true;
		},
	};
	const toolbar = {
		element: document.body.appendChild(document.createElement("div")),
		editor: { chain: () => chain },
	};

	const colorPicker = new ColorPicker(toolbar);
	colorPicker.init();
	assert.equal(colorPicker.active, true);
	const colorWrap = toolbar.element.querySelector("[data-option='setColor']");
	assert.ok(colorWrap);
	assert.ok(
		colorWrap.className.includes(
			'group-data-[open-form="setColor"]/toolbar:flex',
		),
	);
	const [firstColor, secondColor] = Array.from(colorPicker.toggles.keys());
	colorPicker.setActiveColor(firstColor);
	assert.equal(
		colorPicker.toggles.get(firstColor).button.dataset.active,
		"true",
	);
	colorPicker.toggles.get(secondColor).button.click();
	assert.equal(
		colorPicker.toggles.get(firstColor).button.dataset.active,
		"false",
	);
	assert.equal(
		colorPicker.toggles.get(secondColor).button.dataset.active,
		"true",
	);
	assert.deepEqual(calls, ["focus", ["setColor", secondColor], "run"]);
	calls.length = 0;
	colorPicker.toggles.get(secondColor).button.click();
	assert.equal(
		colorPicker.toggles.get(secondColor).button.dataset.active,
		"false",
	);
	assert.deepEqual(calls, ["focus", ["unsetColor"], "run"]);

	calls.length = 0;
	const fontPicker = new FontFamilyPicker(toolbar);
	fontPicker.init();
	assert.equal(fontPicker.active, true);
	const fontWrap = toolbar.element.querySelector(
		"[data-option='setFontFamily']",
	);
	assert.ok(fontWrap);
	assert.ok(
		fontWrap.className.includes(
			'group-data-[open-form="setFontFamily"]/toolbar:flex',
		),
	);
	const [firstFont] = Array.from(fontPicker.toggles.keys());
	fontPicker.setActiveFontStyle(firstFont);
	assert.equal(fontPicker.toggles.get(firstFont).button.dataset.active, "true");
	fontPicker.toggles.get(firstFont).button.click();
	assert.equal(
		fontPicker.toggles.get(firstFont).button.dataset.active,
		"false",
	);
	assert.deepEqual(calls, ["focus", ["unsetFontFamily"], "run"]);
	calls.length = 0;
	fontPicker.toggles.get(firstFont).button.click();
	assert.equal(fontPicker.toggles.get(firstFont).button.dataset.active, "true");
	assert.deepEqual(calls, ["focus", ["setFontFamily", firstFont], "run"]);
});

test("test_add_link_search_result_extracts_clean_name_without_icon_glyph", async (t) => {
	createBrowser(t, {
		url: "https://lagniappe.test/pages/pg-1",
		html: `<div id="toolbar"><div data-option="addLink"></div></div>`,
	});

	const { addLink: AddLink } = await import(
		"../../src/script/elements/editor/options/addLink.ts"
	);
	const applied = [];
	const toolbar = {
		element: document.getElementById("toolbar"),
		editor: {
			state: {
				selection: { from: 0, to: 0, empty: true },
				schema: { marks: {} },
				doc: { content: { size: 0 } },
			},
			commands: {},
			on: () => {},
			off: () => {},
		},
		closeForm: async () => {},
	};
	const addLink = new AddLink(toolbar);
	addLink.init();
	addLink.applySearchResult = (url, title) => {
		applied.push({ url, title });
	};

	// Simulates a cached nav.html search option (no data-name, contains icon glyph + parent category)
	const option = document.createElement("div");
	option.dataset.url = "/pages/old-dock";
	option.dataset.result = JSON.stringify({ name: "Old Dock Meter House" });
	option.innerHTML = `<p><span class="text-kind-default"><span class="icon" aria-hidden="true"><span class="icon-glyph">draft</span></span></span><span><span>Wave 1 testing/</span><span>Old Dock Meter House</span></span></p>`;

	addLink.combobox.selectOption(option);
	assert.deepEqual(applied, [
		{ url: "/pages/old-dock", title: "Old Dock Meter House" },
	]);

	addLink.destroy();
});
