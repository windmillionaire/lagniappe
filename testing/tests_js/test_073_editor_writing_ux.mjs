import assert from "node:assert/strict";
import { test } from "node:test";
import { Editor } from "@tiptap/core";
import { StarterKit } from "@tiptap/starter-kit";
import esmock from "esmock";
import { createBrowser } from "../utility/js/environment.mjs";

function installDomStubs(t, { coarsePointer = false } = {}) {
	const prevIO = globalThis.IntersectionObserver;
	const prevRO = globalThis.ResizeObserver;
	class StubObserver {
		observe() {}
		unobserve() {}
		disconnect() {}
	}
	globalThis.IntersectionObserver = StubObserver;
	globalThis.ResizeObserver = StubObserver;
	window.scrollBy = () => {};
	window.matchMedia = (query) => ({
		matches: coarsePointer && query.includes("coarse"),
		media: query,
		onchange: null,
		addEventListener() {},
		removeEventListener() {},
		addListener() {},
		removeListener() {},
		dispatchEvent: () => false,
	});
	t.after(() => {
		globalThis.IntersectionObserver = prevIO;
		globalThis.ResizeObserver = prevRO;
	});
}

test("test_markdown_paste_keep_as_text_unwraps_to_paragraphs_and_skips_code_blocks", async (t) => {
	createBrowser(t, { url: "https://lagniappe.test/pages/page-1" });
	installDomStubs(t);

	const { independentEditor } = await import(
		"../../src/script/elements/editor/editor.ts"
	);
	const { insertMarkdownSource } = await import(
		"../../src/script/elements/editor/extensions/paste.ts"
	);
	const { MarkdownPastePrompt } = await import(
		"../../src/script/elements/editor/options/markdownPaste.ts"
	);

	const host = document.body.appendChild(document.createElement("div"));
	const editor = independentEditor(host, "<p>Before</p>");
	const toolbarEl = document.body.appendChild(document.createElement("div"));
	const prompt = new MarkdownPastePrompt({ editor, element: toolbarEl });
	prompt.init();

	try {
		editor.commands.setTextSelection(editor.state.doc.content.size - 1);
		assert.equal(
			insertMarkdownSource(
				editor.view,
				"## Heading\nLine two\n\nSecond paragraph",
				"paste:1",
			),
			true,
		);
		prompt.open({ rangeKey: "paste:1" });
		assert.equal(prompt.target.dataset.active, "true");
		assert.ok(editor.view.dom.querySelector('pre[data-type="markdownSource"]'));

		// Clicking "Keep as text" unwraps into regular paragraphs (preserving hard breaks).
		prompt._keepAsPlainText();
		assert.equal(prompt.target.dataset.active, "false");
		assert.equal(
			editor.view.dom.querySelector('pre[data-type="markdownSource"]'),
			null,
		);
		const paragraphs = Array.from(editor.view.dom.querySelectorAll("p")).map(
			(p) => p.innerHTML,
		);
		assert.ok(
			paragraphs.some((html) => html.includes("## Heading<br>Line two")),
		);
		assert.ok(paragraphs.includes("Second paragraph"));

		// Pasting Markdown inside a codeBlock must not trigger EditorPaste interception.
		editor.commands.setContent("<pre><code>const x = 1;</code></pre>");
		editor.commands.setTextSelection(5);
		let prompted = false;
		editor.storage.editorPaste.confirm = () => {
			prompted = true;
		};
		const pasteEvent = new Event("paste", { bubbles: true, cancelable: true });
		Object.defineProperty(pasteEvent, "clipboardData", {
			value: {
				getData: (type) => (type === "text/plain" ? "# Heading" : ""),
			},
		});
		const handled = editor.view.someProp("handlePaste", (fn) =>
			fn(editor.view, pasteEvent, null),
		);
		assert.equal(Boolean(handled), false);
		assert.equal(prompted, false);
	} finally {
		prompt.destroy();
		editor.destroy();
	}
});

test("test_markdown_paste_convert_succeeds_on_subsequent_pastes_after_close", async (t) => {
	createBrowser(t, { url: "https://lagniappe.test/pages/page-1" });
	installDomStubs(t);

	const posts = [];
	const { independentEditor } = await import(
		"../../src/script/elements/editor/editor.ts"
	);
	const { insertMarkdownSource } = await import(
		"../../src/script/elements/editor/extensions/paste.ts"
	);
	const { MarkdownPastePrompt } = await esmock.strict(
		"../../src/script/elements/editor/options/markdownPaste.ts",
		{
			"../../src/script/shared/request.ts": {
				request: {
					post: async (endpoint, payload) => {
						posts.push({ endpoint, markdown: payload.markdown });
						if (payload.markdown.startsWith("## ")) {
							return {
								ok: true,
								markup: `<h2>${payload.markdown.slice(3)}</h2>`,
							};
						}
						return {
							ok: true,
							markup: `<p><strong>${payload.markdown.replaceAll("**", "")}</strong></p>`,
						};
					},
				},
			},
		},
	);

	const host = document.body.appendChild(document.createElement("div"));
	const editor = independentEditor(host, "<p>Start</p>");
	const toolbarEl = document.body.appendChild(document.createElement("div"));
	const prompt = new MarkdownPastePrompt({ editor, element: toolbarEl });
	prompt.init();

	try {
		// 1. First paste closed via "Keep as text" must not permanently destroy requestLifecycle.
		editor.commands.setTextSelection(editor.state.doc.content.size - 1);
		assert.equal(
			insertMarkdownSource(editor.view, "# First paste", "paste:1"),
			true,
		);
		prompt.open({ rangeKey: "paste:1" });
		prompt._keepAsPlainText();
		assert.equal(prompt.target.dataset.active, "false");
		assert.equal(prompt.requestLifecycle.destroyed, false);

		// 2. Second paste in the same session still converts cleanly.
		editor.commands.setTextSelection(editor.state.doc.content.size - 1);
		assert.equal(
			insertMarkdownSource(editor.view, "## Second paste", "paste:2"),
			true,
		);
		prompt.open({ rangeKey: "paste:2" });
		assert.equal(prompt.target.dataset.active, "true");
		await prompt._convert();

		assert.equal(posts.length, 1);
		assert.equal(posts[0].markdown, "## Second paste");
		assert.equal(prompt.target.dataset.active, "false");
		assert.equal(
			editor.view.dom.querySelector('pre[data-type="markdownSource"]'),
			null,
		);
		assert.equal(
			editor.view.dom.querySelector("h2")?.textContent,
			"Second paste",
		);

		// 3. Third paste after a Convert-driven close also converts cleanly.
		editor.commands.setTextSelection(editor.state.doc.content.size - 1);
		assert.equal(
			insertMarkdownSource(editor.view, "**Third paste**", "paste:3"),
			true,
		);
		prompt.open({ rangeKey: "paste:3" });
		await prompt._convert();

		assert.equal(posts.length, 2);
		assert.equal(posts[1].markdown, "**Third paste**");
		assert.equal(prompt.target.dataset.active, "false");
		assert.equal(
			editor.view.dom.querySelector("strong")?.textContent,
			"Third paste",
		);
	} finally {
		prompt.destroy();
		assert.equal(prompt.requestLifecycle.destroyed, true);
		editor.destroy();
	}
});

test("test_tab_character_indents_and_outdents_only_in_code_blocks", async (t) => {
	createBrowser(t);
	const { TabCharacter } = await import(
		"../../src/script/elements/editor/extensions/tab.ts"
	);
	const host = document.body.appendChild(document.createElement("div"));
	const editor = new Editor({
		element: host,
		extensions: [StarterKit, TabCharacter],
		content: "<p>Prose</p><pre><code>line one</code></pre>",
	});
	try {
		const shortcuts = TabCharacter.config.addKeyboardShortcuts.call({ editor });

		// Paragraph: Tab and Shift-Tab return false so native focus navigation works.
		editor.commands.setTextSelection(3);
		assert.equal(shortcuts.Tab(), false);
		assert.equal(shortcuts["Shift-Tab"](), false);

		// Code block: Tab inserts \t and Shift-Tab strips leading indentation.
		let codePos = -1;
		editor.state.doc.descendants((node, pos) => {
			if (node.type.name === "codeBlock") codePos = pos + 1;
		});
		assert.ok(codePos > 0);
		editor.commands.setTextSelection(codePos);
		assert.equal(shortcuts.Tab(), true);
		assert.equal(
			editor.state.doc.nodeAt(codePos - 1)?.textContent,
			"\tline one",
		);

		assert.equal(shortcuts["Shift-Tab"](), true);
		assert.equal(editor.state.doc.nodeAt(codePos - 1)?.textContent, "line one");
	} finally {
		editor.destroy();
	}
});

test("test_mentions_ignore_emails_support_bare_at_tab_accept_and_no_flicker", async (t) => {
	createBrowser(t, { url: "https://lagniappe.test/pages/page-1" });
	installDomStubs(t);

	const { independentEditor } = await import(
		"../../src/script/elements/editor/editor.ts"
	);
	const requests = [];
	const { MentionSuggestions } = await esmock.strict(
		"../../src/script/elements/editor/extensions/mention.ts",
		{
			"../../src/script/shared/request.ts": {
				request: {
					get: async (url, params) => {
						requests.push({ url, params: Object.fromEntries(params) });
						return {
							ok: true,
							results: `<button role="option" data-id="page-alice" data-name="Alice" data-details='{"recipient_key":"user-1"}'>Alice</button>`,
						};
					},
				},
			},
		},
	);

	const host = document.body.appendChild(document.createElement("div"));
	const editor = independentEditor(host, "<p>alice@example.com</p>");
	editor.view.coordsAtPos = () => ({
		left: 40,
		right: 80,
		top: 60,
		bottom: 80,
	});
	const inserted = [];
	const mentions = new MentionSuggestions(editor, {
		documentKey: "page-1",
		onInsert: (mention) => inserted.push(mention),
	}).init();

	try {
		// 1. Email address does not trigger mention search.
		editor.commands.setTextSelection(editor.state.doc.content.size - 1);
		await mentions.search();
		assert.equal(requests.length, 0);
		assert.equal(mentions.popup.dataset.visible, "false");

		// 2. Bare "@" triggers browse=true immediately.
		editor.commands.setContent("<p>Hi @</p>");
		editor.commands.setTextSelection(editor.state.doc.content.size - 1);
		await mentions.search();
		assert.equal(requests.length, 1);
		assert.equal(requests[0].params.q, "");
		assert.equal(requests[0].params.browse, "true");
		assert.equal(mentions.popup.dataset.visible, "true");

		// 3. Typing another character does not eagerly hide/flicker the open popup.
		editor.commands.insertContent("A");
		assert.equal(mentions.popup.dataset.visible, "true");

		// 4. Pressing Tab accepts the highlighted mention cleanly.
		const tabEvent = new window.KeyboardEvent("keydown", {
			key: "Tab",
			bubbles: true,
			cancelable: true,
		});
		editor.view.dom.dispatchEvent(tabEvent);
		assert.equal(tabEvent.defaultPrevented, true);
		assert.equal(inserted.length, 1);
		assert.equal(inserted[0].display_name, "Alice");
		assert.equal(mentions.popup.dataset.visible, "false");
		await new Promise((resolve) => setTimeout(resolve, 0));
	} finally {
		mentions.destroy();
		editor.destroy();
	}
});

test("test_add_link_inserts_without_selection_and_link_popover_supports_copy_and_mod_click", async (t) => {
	createBrowser(t, { url: "https://lagniappe.test/pages/page-1" });
	installDomStubs(t);

	const { independentEditor } = await import(
		"../../src/script/elements/editor/editor.ts"
	);
	const { addLink: AddLink } = await import(
		"../../src/script/elements/editor/options/addLink.ts"
	);
	const host = document.body.appendChild(document.createElement("div"));
	const editor = independentEditor(host, "<p>Start </p>");
	const toolbarEl = document.body.appendChild(document.createElement("div"));
	toolbarEl.dataset.openForm = "addLink";

	let closed = 0;
	const toolbar = {
		editor,
		element: toolbarEl,
		kind: "page",
		closeForm: async () => {
			closed += 1;
		},
	};
	const addLink = new AddLink(toolbar);
	addLink.init();

	try {
		// 1. Insert link at collapsed cursor using search result title.
		editor.commands.setTextSelection(editor.state.doc.content.size - 1);
		addLink.active = true;
		addLink.applySearchResult("/projects/q3", "Q3 Roadmap");
		assert.equal(closed, 1);
		const link = editor.view.dom.querySelector("a");
		assert.ok(link);
		assert.equal(link.getAttribute("href"), "/projects/q3");
		assert.equal(link.textContent, "Q3 Roadmap");

		// 2. Editing existing link shows Remove button and allows editing text.
		editor.commands.setTextSelection(9);
		addLink.active = true;
		assert.equal(addLink.removeButton.hidden, false);
		assert.equal(addLink.text.value, "Q3 Roadmap");
		addLink.text.value = "Updated Roadmap";
		addLink.submit();
		assert.equal(
			editor.view.dom.querySelector("a")?.textContent,
			"Updated Roadmap",
		);

		// 3. Remove button unlinks cleanly.
		editor.commands.setTextSelection(9);
		addLink.active = true;
		addLink.removeButton.click();
		assert.equal(editor.view.dom.querySelector("a"), null);
		assert.ok(editor.getText().includes("Updated Roadmap"));
	} finally {
		addLink.destroy();
		editor.destroy();
	}

	// 4. LinkPopover Copy action and Mod+Click direct open.
	const copied = [];
	const opened = [];
	Object.defineProperty(navigator, "clipboard", {
		configurable: true,
		value: {
			writeText: async (value) => {
				copied.push(value);
			},
		},
	});
	const origOpen = window.open;
	window.open = (url, target) => {
		opened.push({ url, target });
		return null;
	};
	t.after(() => {
		if (globalThis.window) window.open = origOpen;
	});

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
				request: { get: async () => ({ ok: false }) },
			},
		},
	);
	const linkHost = document.body.appendChild(document.createElement("div"));
	const linkEditor = new Editor({
		element: linkHost,
		extensions: [
			StarterKit.configure({ link: false }),
			CustomLink.configure({ openOnClick: false }),
		],
		content: '<p><a href="https://example.com/docs">Docs</a></p>',
	});
	try {
		const anchor = linkEditor.view.dom.querySelector("a");
		assert.ok(anchor);

		// Cmd/Ctrl+Click navigates directly without opening popover.
		const modClick = new window.MouseEvent("click", {
			button: 0,
			ctrlKey: true,
			bubbles: true,
			cancelable: true,
		});
		Object.defineProperty(modClick, "target", { value: anchor });
		linkEditor.view.someProp("handleClick", (fn) =>
			fn(linkEditor.view, 2, modClick),
		);
		assert.equal(opened.length, 1);
		assert.equal(opened[0].url, "https://example.com/docs");
		assert.equal(linkEditor.storage.link.popover, null);

		// Plain click opens popover with Copy button.
		const plainClick = new window.MouseEvent("click", {
			button: 0,
			bubbles: true,
			cancelable: true,
		});
		Object.defineProperty(plainClick, "target", { value: anchor });
		linkEditor.view.someProp("handleClick", (fn) =>
			fn(linkEditor.view, 2, plainClick),
		);
		const copyBtn = linkEditor.storage.link.popover.panel.querySelector(
			"button[data-action='copy']",
		);
		assert.ok(copyBtn);
		copyBtn.click();
		await new Promise((resolve) => setTimeout(resolve, 0));
		assert.deepEqual(copied, ["https://example.com/docs"]);
		assert.equal(copyBtn.textContent, "Copied");
	} finally {
		linkEditor.destroy();
	}
});

test("test_youtube_validation_set_image_resize_no_flicker_and_focus_escape", async (t) => {
	createBrowser(t, { url: "https://lagniappe.test/pages/page-1" });
	installDomStubs(t);

	const { independentEditor } = await import(
		"../../src/script/elements/editor/editor.ts"
	);
	const { addYouTube: AddYouTube } = await import(
		"../../src/script/elements/editor/options/addYouTube.ts"
	);
	const { setImage: ImageOptions } = await import(
		"../../src/script/elements/editor/options/setImage.ts"
	);
	const { toggleFocus } = await import(
		"../../src/script/elements/editor/options/toolbarButtons.ts"
	);

	const host = document.body.appendChild(document.createElement("div"));
	const editor = independentEditor(host, "<p>Hello</p>");
	const widgetEl = document.body.appendChild(document.createElement("div"));
	widgetEl.dataset.widget = "CollaborativeDocument";
	widgetEl.dataset.fullscreen = "false";
	const toolbarEl = widgetEl.appendChild(document.createElement("div"));
	toolbarEl.dataset.openForm = "addYouTube";

	let toggles = 0;
	const yt = new AddYouTube({
		editor,
		element: toolbarEl,
		endpoints: {},
		toggleForm: () => {
			toggles += 1;
		},
	});
	yt.init();

	try {
		// Invalid YouTube URL shows an error and keeps the form open.
		yt.link.value = "https://example.com/not-youtube";
		yt.submit();
		assert.equal(toggles, 0);
		assert.equal(yt.link.value, "https://example.com/not-youtube");

		// YouTube Shorts URL normalizes and embeds cleanly.
		yt.link.value = "https://www.youtube.com/shorts/nignmGXUr24";
		yt.submit();
		assert.equal(toggles, 1);
		assert.ok(editor.view.dom.querySelector("div[data-youtube-video] iframe"));

		// setImage size buttons do not flicker off active alignment button.
		const imageOptions = new ImageOptions({
			editor,
			element: toolbarEl,
			options: {},
		});
		imageOptions.init();
		const centerToggle = imageOptions.toggles["alignment:center"];
		centerToggle.enable();
		assert.equal(centerToggle.active, true);
		const sizeBtn = toolbarEl.querySelector("button[title='Increase size']");
		assert.ok(sizeBtn);
		sizeBtn.click();
		assert.equal(
			centerToggle.active,
			true,
			"Resizing image must not disable active alignment highlight",
		);

		// ToggleFocusButton toggles body.editor-focus-mode and exits on Escape.
		toolbarEl.dataset.openForm = "false";
		const focusBtn = new toggleFocus({ editor, element: toolbarEl });
		focusBtn.init({
			command: "toggleFocus",
			icon: "maximize",
			title: "Toggle Focus",
		});
		toolbarEl.appendChild(focusBtn.button);
		focusBtn.button.click();
		assert.equal(widgetEl.dataset.fullscreen, "true");
		assert.equal(document.body.classList.contains("editor-focus-mode"), true);
		assert.equal(focusBtn.button.getAttribute("aria-pressed"), "true");

		document.dispatchEvent(
			new window.KeyboardEvent("keydown", {
				key: "Escape",
				bubbles: true,
				cancelable: true,
			}),
		);
		assert.equal(widgetEl.dataset.fullscreen, "false");
		assert.equal(document.body.classList.contains("editor-focus-mode"), false);
		assert.equal(focusBtn.button.getAttribute("aria-pressed"), "false");
		focusBtn.destroy();
	} finally {
		yt.destroy();
		editor.destroy();
	}
});

test("test_bubble_menu_slash_commands_shortcut_hints_and_toolbar_state", async (t) => {
	createBrowser(t, { url: "https://lagniappe.test/pages/page-1" });
	installDomStubs(t);

	const { independentEditor } = await import(
		"../../src/script/elements/editor/editor.ts"
	);
	const { SelectionBubbleMenu } = await import(
		"../../src/script/elements/editor/extensions/bubbleMenu.ts"
	);
	const { currentSlashQuery, filterSlashCommands, SlashCommandMenu } =
		await import(
			"../../src/script/elements/editor/extensions/slashCommands.ts"
		);
	const { toggleUnderline } = await import(
		"../../src/script/elements/editor/options/menuItems.ts"
	);
	const { Toolbar } = await import(
		"../../src/script/elements/editor/toolbar.ts"
	);

	// 1. Menu item shortcut hint is aria-hidden so accessible name stays exact, and no checkmark gutter is rendered.
	const item = new toggleUnderline({});
	item.init({
		command: "toggleUnderline",
		icon: "underline",
		name: "underline",
		title: "Underline",
		shortcut: "Mod+U",
	});
	assert.match(item.html, /<kbd[^>]*aria-hidden="true"[^>]*>/);
	assert.doesNotMatch(item.html, /data-icon="check"/);

	const target = document.body.appendChild(document.createElement("div"));
	target.dataset.aiCreate = "true";
	const container = target.appendChild(document.createElement("div"));
	const editor = independentEditor(container, "<p>Hello world</p>");
	editor.view.hasFocus = () => true;
	editor.view.coordsAtPos = () => ({
		left: 40,
		right: 80,
		top: 60,
		bottom: 80,
	});

	const toolbar = new Toolbar({
		editor,
		container,
		target,
		kind: "page",
		draftOnly: true,
	});
	toolbar.init();
	target.appendChild(toolbar.element);
	await new Promise((resolve) => setTimeout(resolve, 25));

	try {
		// 2. Undo starts aria-disabled when history is empty, then enables after an edit.
		await toolbar._editorState();
		assert.equal(
			toolbar.toggles.undo.button.getAttribute("aria-disabled"),
			"true",
		);

		// 3. Heading dropdown button reflects active heading level.
		editor.chain().focus().toggleHeading({ level: 2 }).run();
		await toolbar._editorState();
		assert.equal(toolbar._menuButtons.headings.dataset.active, "true");
		assert.equal(
			toolbar._menuButtons.headings.querySelector("[data-role='menu-icon']")
				?.dataset.icon,
			"h2",
		);
		assert.equal(
			toolbar.toggles.undo.button.getAttribute("aria-disabled"),
			"false",
		);

		// 4. SelectionBubbleMenu appears on non-empty text selection and toggles bold.
		editor.commands.setTextSelection({ from: 1, to: 6 });
		const bubble = new SelectionBubbleMenu(toolbar).init();
		try {
			bubble.update();
			assert.equal(bubble.visible, true);
			assert.ok(
				bubble.panel.querySelector("button[data-action='generateText']"),
			);
			bubble.panel.querySelector("button[data-action='bold']").click();
			assert.equal(editor.isActive("bold"), true);

			// Selecting Edit with AI from the bubble menu opens GenerateText and focuses its prompt textarea.
			bubble.panel.querySelector("button[data-action='generateText']").click();
			await new Promise((resolve) => setTimeout(resolve, 25));
			assert.equal(bubble.visible, false);
			assert.equal(toolbar.element.dataset.openForm, "generateText");
			assert.ok(toolbar.forms.generateText?.prompt);
			assert.equal(
				document.activeElement,
				toolbar.forms.generateText.prompt,
				"Selecting AI from the bubble menu should focus the prompt textarea",
			);
			await toolbar.closeForm("generateText");

			// Re-show bubble menu and confirm Escape dismisses it for the current selection.
			editor.view.hasFocus = () => true;
			bubble.update();
			assert.equal(bubble.visible, true);
			document.dispatchEvent(
				new window.KeyboardEvent("keydown", {
					key: "Escape",
					bubbles: true,
					cancelable: true,
				}),
			);
			assert.equal(bubble.visible, false);
		} finally {
			bubble.destroy();
		}

		// 5. SlashCommandMenu parses "/", filters by alias, executes cleanly, and ignores URLs.
		editor.commands.setContent("<p>https://example.com/path</p>");
		editor.commands.setTextSelection(editor.state.doc.content.size - 1);
		assert.equal(currentSlashQuery(editor), null);

		editor.commands.setContent("<p>/todo</p>");
		editor.commands.setTextSelection(editor.state.doc.content.size - 1);
		const query = currentSlashQuery(editor);
		assert.equal(query?.query, "todo");
		const matches = filterSlashCommands("todo", editor, toolbar);
		assert.equal(matches[0]?.id, "taskList");

		const slash = new SlashCommandMenu(toolbar).init();
		try {
			slash._handleRefresh();
			assert.equal(slash.popup.dataset.visible, "true");
			const enterEvent = new window.KeyboardEvent("keydown", {
				key: "Enter",
				bubbles: true,
				cancelable: true,
			});
			editor.view.dom.dispatchEvent(enterEvent);
			assert.equal(enterEvent.defaultPrevented, true);
			assert.equal(editor.isActive("taskList"), true);
			assert.equal(editor.getText().trim(), "");
			await new Promise((resolve) => setTimeout(resolve, 0));
		} finally {
			slash.destroy();
		}
	} finally {
		toolbar.destroy();
		editor.destroy();
	}
});

test("test_collaborative_document_word_count_hides_empty_and_formats_reading_time", async (t) => {
	createBrowser(t, { url: "https://lagniappe.test/pages/page-1" });
	installDomStubs(t);

	const { CollaborativeDocument } = await import(
		"../../src/script/elements/editor/collaborative.ts"
	);
	const target = document.body.appendChild(document.createElement("div"));
	const doc = new CollaborativeDocument({
		target,
		key: "page-1",
		kind: "page",
		headless: false,
		readonly: false,
	});
	doc._initContainer();
	let words = 0;
	doc.editor = {
		isDestroyed: false,
		storage: {
			characterCount: {
				words: () => words,
			},
		},
		getText: () => "",
		destroy() {},
	};

	try {
		assert.ok(doc.wordCount);
		assert.equal(doc.wordCount.hidden, true);

		words = 1;
		doc._updateWordCount();
		assert.equal(doc.wordCount.hidden, false);
		assert.equal(doc.wordCount.textContent, "1 word");

		words = 42;
		doc._updateWordCount();
		assert.equal(doc.wordCount.textContent, "42 words");

		words = 450;
		doc._updateWordCount();
		assert.equal(doc.wordCount.textContent, "450 words · 2 min read");

		words = 0;
		doc._updateWordCount();
		assert.equal(doc.wordCount.hidden, true);
		assert.equal(doc.wordCount.textContent, "");
	} finally {
		doc.destroy();
	}
});
