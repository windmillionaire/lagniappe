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

const flushMicrotasks = async (rounds = 8) => {
	for (let i = 0; i < rounds; i++) {
		await new Promise((resolve) => setTimeout(resolve, 10));
	}
};

test("test_code_block_lazy_syntax_highlighting_language_picker_and_copy", async (t) => {
	createBrowser(t, { url: "https://app.test/projects/p1" });
	installDomStubs(t);
	const copied = [];
	Object.defineProperty(navigator, "clipboard", {
		configurable: true,
		value: {
			async writeText(text) {
				copied.push(text);
			},
		},
	});

	const { independentEditor, previewEditor } = await import(
		"../../src/script/elements/editor/editor.ts"
	);
	const { CODE_SYNTAX_PLUGIN_KEY, isSyntaxHighlighterLoaded } = await import(
		"../../src/script/elements/editor/extensions/codeBlock.ts"
	);
	const {
		formatCodeLanguageLabel,
		isHighlightableLanguage,
		normalizeCodeLanguage,
	} = await import(
		"../../src/script/elements/editor/extensions/codeLanguages.ts"
	);

	assert.equal(normalizeCodeLanguage("prompt"), "prompt");
	assert.equal(normalizeCodeLanguage("prompts"), "prompt");
	assert.equal(formatCodeLanguageLabel("prompt"), "Prompt");
	assert.equal(isHighlightableLanguage("prompt"), false);

	// 1. Prose, plain-text, and Prompt code blocks MUST NOT load the lazy syntax highlighter chunk.
	const host = document.body.appendChild(document.createElement("div"));
	const editor = independentEditor(
		host,
		'<p>Plain prose</p><pre><code>plain text only</code></pre><pre><code class="language-prompt">Summarize the inspection findings.</code></pre>',
	);
	editor.view.coordsAtPos = () => ({
		left: 40,
		right: 90,
		top: 60,
		bottom: 80,
	});

	try {
		await flushMicrotasks(3);
		assert.equal(
			isSyntaxHighlighterLoaded(),
			false,
			"Syntax highlighter must stay unloaded for plain-text and prompt code blocks",
		);
		assert.equal(
			CODE_SYNTAX_PLUGIN_KEY.getState(editor.state)?.find().length,
			0,
		);

		const promptBlock = host.querySelector(
			'.editor-code-block[data-language="prompt"]',
		);
		assert.ok(promptBlock, "Expected prompt code block wrapper");
		assert.equal(
			promptBlock.querySelector("select.editor-code-language")?.value,
			"prompt",
		);
		assert.equal(
			promptBlock
				.querySelector("button.editor-code-copy")
				?.getAttribute("aria-label"),
			"Copy prompt",
		);
		assert.ok(
			editor
				.getHTML()
				.includes(
					'<pre><code class="language-prompt">Summarize the inspection findings.</code></pre>',
				),
		);

		const select = host.querySelector("select.editor-code-language");
		const copyBtn = host.querySelector("button.editor-code-copy");
		const copyIcon = copyBtn?.querySelector(".editor-code-copy-icon");
		assert.ok(select);
		assert.ok(copyBtn);
		assert.ok(copyIcon, "setIcon must preserve .editor-code-copy-icon");
		assert.equal(select.value, "");

		// 2. Copy button preserves editor focus on mousedown, stops click bubbling, and copies raw code text.
		const mouseDownEvent = new window.MouseEvent("mousedown", {
			bubbles: true,
			cancelable: true,
		});
		copyBtn.dispatchEvent(mouseDownEvent);
		assert.equal(mouseDownEvent.defaultPrevented, true);

		let clickBubbled = false;
		const bubbleListener = () => {
			clickBubbled = true;
		};
		host.addEventListener("click", bubbleListener);
		const clickEvent = new window.MouseEvent("click", {
			bubbles: true,
			cancelable: true,
		});
		copyBtn.dispatchEvent(clickEvent);
		host.removeEventListener("click", bubbleListener);
		assert.equal(clickEvent.defaultPrevented, true);
		assert.equal(clickBubbled, false);

		await flushMicrotasks(2);
		assert.deepEqual(copied, ["plain text only"]);
		assert.equal(copyBtn.dataset.copied, "true");
		assert.equal(
			copyBtn.querySelector(".editor-code-copy-label")?.textContent,
			"Copied",
		);

		// 3. Selecting a language updates node attrs, HTML serialization, and lazily loads highlighting.
		editor.commands.setContent(
			'<pre><code>def greet(name):\n    return "hi"</code></pre>',
		);
		const activeSelect = host.querySelector("select.editor-code-language");
		activeSelect.value = "python";
		activeSelect.dispatchEvent(new window.Event("change", { bubbles: true }));

		assert.ok(
			editor
				.getHTML()
				.startsWith(
					'<pre><code class="language-python">def greet(name):\n    return "hi"</code></pre>',
				),
		);

		await flushMicrotasks(8);
		assert.equal(isSyntaxHighlighterLoaded(), true);
		const decorations = CODE_SYNTAX_PLUGIN_KEY.getState(editor.state)?.find();
		assert.ok(
			decorations && decorations.length > 0,
			"Expected ProseMirror syntax highlight decorations after lazy load",
		);
		assert.ok(
			host.querySelector(".hljs-keyword"),
			"Expected .hljs-keyword decoration span in rendered DOM",
		);
		// Persisted HTML stays clean semantic <pre><code class="language-python"> without hljs spans.
		assert.equal(editor.getHTML().includes("hljs-"), false);

		// 4. Language aliases (e.g. py, ts) normalize to canonical slugs on parse.
		editor.commands.setContent(
			'<pre><code class="language-ts">const n: number = 42;</code></pre>',
		);
		assert.equal(
			host.querySelector("select.editor-code-language")?.value,
			"typescript",
		);
		assert.ok(editor.getHTML().includes('class="language-typescript"'));

		// 5. Read-only preview renders static language label (no <select>), copy button, and syntax spans.
		const previewHost = document.body.appendChild(
			document.createElement("div"),
		);
		const preview = previewEditor(
			previewHost,
			'<pre><code class="language-python">def run():\n    return True</code></pre>',
		);
		try {
			assert.equal(
				previewHost.querySelector("select.editor-code-language"),
				null,
			);
			assert.equal(
				previewHost.querySelector(".editor-code-language-label")?.textContent,
				"Python",
			);
			assert.ok(previewHost.querySelector(".hljs-keyword"));

			const previewCopy = previewHost.querySelector("button.editor-code-copy");
			assert.ok(previewCopy);
			previewCopy.click();
			await flushMicrotasks(2);
			assert.equal(copied.at(-1), "def run():\n    return True");
		} finally {
			preview.destroy();
		}
	} finally {
		editor.destroy();
	}
});

test("test_public_code_blocks_lazy_loader_enhances_safely_and_skips_prose", async (t) => {
	createBrowser(t, {
		html: '<main><div class="html-content"><p>Just prose</p></div></main>',
	});
	const { initializePublicCodeBlocks } = await import(
		"../../src/script/public.ts"
	);

	// 1. Prose-only public page skips dynamic import completely.
	let loadedCount = 0;
	const skipped = initializePublicCodeBlocks(document, async () => {
		loadedCount += 1;
		return import("../../src/script/shared/publicCodeBlocks.ts");
	});
	assert.equal(skipped, false);
	assert.equal(loadedCount, 0);

	// 2. Public page with code block loads enhancer, adds Copy + language label, and escapes HTML safely.
	const copied = [];
	Object.defineProperty(navigator, "clipboard", {
		configurable: true,
		value: {
			async writeText(text) {
				copied.push(text);
			},
		},
	});
	const container = document.querySelector(".html-content");
	container.innerHTML =
		'<pre><code class="language-html">&lt;script&gt;alert(1)&lt;/script&gt;</code></pre>' +
		'<pre><code class="language-prompt">Draft a status summary for `&lt;b&gt;team&lt;/b&gt;` using ```json``` fences.</code></pre>';

	const count = await initializePublicCodeBlocks(document, async () => {
		loadedCount += 1;
		return import("../../src/script/shared/publicCodeBlocks.ts");
	});
	assert.equal(loadedCount, 1);
	assert.equal(count, 2);
	assert.equal(document.querySelector("script"), null);
	assert.equal(document.querySelector("b"), null);
	assert.equal(
		document.querySelector(".editor-code-language-label")?.textContent,
		"HTML / XML",
	);
	assert.ok(document.querySelector(".hljs-tag"));
	assert.equal(
		document.querySelector("pre > code")?.textContent,
		"<script>alert(1)</script>",
	);

	const publicPrompt = document.querySelector(
		'.editor-code-block[data-language="prompt"]',
	);
	assert.ok(publicPrompt, "Expected enhanced public prompt block");
	assert.equal(
		publicPrompt.querySelector(".editor-code-language-label")?.textContent,
		"Prompt",
	);
	assert.equal(publicPrompt.querySelector("[class^='hljs-']"), null);
	const promptInlineSpans = publicPrompt.querySelectorAll(
		".prompt-inline-code",
	);
	assert.equal(promptInlineSpans.length, 1);
	assert.equal(promptInlineSpans[0].textContent, "<b>team</b>");
	assert.equal(
		publicPrompt.querySelectorAll(".prompt-inline-code-start").length,
		1,
	);
	assert.equal(
		publicPrompt.querySelectorAll(".prompt-inline-code-end").length,
		1,
	);
	assert.equal(
		publicPrompt
			.querySelector("button.editor-code-copy")
			?.getAttribute("aria-label"),
		"Copy prompt",
	);

	document.querySelector("button.editor-code-copy").click();
	await flushMicrotasks(2);
	assert.deepEqual(copied, ["<script>alert(1)</script>"]);
	publicPrompt.querySelector("button.editor-code-copy").click();
	await flushMicrotasks(2);
	assert.equal(
		copied.at(-1),
		"Draft a status summary for `<b>team</b>` using ```json``` fences.",
	);
});

test("test_prompt_inline_code_decorations_and_mod_e_shortcut", async (t) => {
	createBrowser(t, { url: "https://app.test/projects/p1" });
	installDomStubs(t);

	const { findPromptInlineCodeRanges } = await import(
		"../../src/script/elements/editor/extensions/codeLanguages.ts"
	);
	const { independentEditor } = await import(
		"../../src/script/elements/editor/editor.ts"
	);
	const { CODE_SYNTAX_PLUGIN_KEY } = await import(
		"../../src/script/elements/editor/extensions/codeBlock.ts"
	);

	assert.deepEqual(
		findPromptInlineCodeRanges(
			"Inspect `buttons.css` and ```json\n{}\n``` then `editor.css` plus `` and `unclosed\n`ok`",
		).map((r) =>
			"Inspect `buttons.css` and ```json\n{}\n``` then `editor.css` plus `` and `unclosed\n`ok`".slice(
				r.from,
				r.to,
			),
		),
		["`buttons.css`", "`editor.css`", "`ok`"],
	);

	const host = document.body.appendChild(document.createElement("div"));
	const editor = independentEditor(
		host,
		'<pre><code class="language-prompt">Inspect buttons.css for focus rings.</code></pre>',
	);
	editor.view.coordsAtPos = () => ({
		left: 40,
		right: 90,
		top: 60,
		bottom: 80,
	});

	const pressModE = () => {
		const event = new window.KeyboardEvent("keydown", {
			key: "e",
			ctrlKey: true,
			bubbles: true,
			cancelable: true,
		});
		editor.view.dom.dispatchEvent(event);
		return event;
	};

	try {
		// 1. Selecting text inside a Prompt block and pressing Ctrl+E wraps it in backticks and prevents browser search.
		const startPos = 1 + "Inspect ".length;
		const endPos = startPos + "buttons.css".length;
		editor.commands.setTextSelection({ from: startPos, to: endPos });
		const wrapEvent = pressModE();
		assert.equal(wrapEvent.defaultPrevented, true);
		assert.equal(
			editor.state.doc.textContent,
			"Inspect `buttons.css` for focus rings.",
		);
		assert.equal(
			host.querySelectorAll(".prompt-inline-code").length,
			1,
			"Expected inline code decoration in Prompt block",
		);
		assert.equal(
			host.querySelector(".prompt-inline-code")?.textContent,
			"buttons.css",
		);
		assert.equal(host.querySelectorAll(".prompt-inline-code-start").length, 1);
		assert.equal(host.querySelectorAll(".prompt-inline-code-end").length, 1);
		// Persisted HTML remains clean <pre><code class="language-prompt"> without decoration spans.
		assert.equal(editor.getHTML().includes("prompt-inline-code"), false);
		assert.equal(
			CODE_SYNTAX_PLUGIN_KEY.getState(editor.state)?.find().length,
			3,
		);

		// 2. Pressing Ctrl+E again toggles the surrounding backticks back off.
		const unwrapEvent = pressModE();
		assert.equal(unwrapEvent.defaultPrevented, true);
		assert.equal(
			editor.state.doc.textContent,
			"Inspect buttons.css for focus rings.",
		);
		assert.equal(host.querySelectorAll(".prompt-inline-code").length, 0);

		// 3. Collapsed caret + Ctrl+E inserts an empty backtick pair with caret centered, and Ctrl+E again removes it.
		editor.commands.setTextSelection(1);
		const insertEmpty = pressModE();
		assert.equal(insertEmpty.defaultPrevented, true);
		assert.ok(editor.state.doc.textContent.startsWith("``Inspect "));
		assert.equal(editor.state.selection.from, 2);

		const removeEmpty = pressModE();
		assert.equal(removeEmpty.defaultPrevented, true);
		assert.ok(editor.state.doc.textContent.startsWith("Inspect "));

		// 4. Inside a non-prompt code block, Ctrl+E still prevents browser hijack without altering code text.
		editor.commands.setContent(
			'<pre><code class="language-python">x = 1</code></pre>',
		);
		editor.commands.setTextSelection({ from: 1, to: 2 });
		const nonPromptEvent = pressModE();
		assert.equal(nonPromptEvent.defaultPrevented, true);
		assert.equal(editor.state.doc.textContent, "x = 1");
	} finally {
		editor.destroy();
	}
});

test("test_code_block_incremental_syntax_highlight_skips_untouched_blocks", async (t) => {
	createBrowser(t, { url: "https://app.test/projects/p1" });
	installDomStubs(t);
	const { default: hljs } = await import("highlight.js/lib/core");
	const highlighted = [];
	const originalHighlight = hljs.highlight.bind(hljs);
	t.mock.method(hljs, "highlight", (code, options) => {
		highlighted.push({ code, language: options?.language });
		return originalHighlight(code, options);
	});
	const { CustomCodeBlock, CODE_SYNTAX_PLUGIN_KEY } = await import(
		"../../src/script/elements/editor/extensions/codeBlock.ts"
	);
	const { Editor } = await import("@tiptap/core");
	const { StarterKit } = await import("@tiptap/starter-kit");

	const host = document.body.appendChild(document.createElement("div"));
	const editor = new Editor({
		element: host,
		injectCSS: false,
		extensions: [StarterKit.configure({ codeBlock: false }), CustomCodeBlock],
		content:
			'<p>Intro</p><pre><code class="language-python">def one():\n    return 1</code></pre><pre><code class="language-javascript">const two = 2;</code></pre>',
	});

	try {
		await flushMicrotasks(8);
		assert.equal(highlighted.length, 2);
		highlighted.length = 0;

		// 1. Typing in a plain paragraph outside code blocks must not re-highlight any code block
		//    and must keep existing decorations shifted accurately via mapping.
		const before = CODE_SYNTAX_PLUGIN_KEY.getState(editor.state)?.find();
		assert.ok(before && before.length > 0);
		editor.view.dispatch(editor.state.tr.insertText("XYZ ", 1));
		assert.deepEqual(highlighted, []);
		const after = CODE_SYNTAX_PLUGIN_KEY.getState(editor.state)?.find();
		assert.equal(after?.length, before.length);
		assert.equal(after[0].from, before[0].from + 4);

		// 2. Editing inside the first code block re-highlights only the first code block.
		let firstCodePos = -1;
		let secondCodePos = -1;
		editor.state.doc.descendants((node, pos) => {
			if (node.type.name === "codeBlock") {
				if (firstCodePos === -1) firstCodePos = pos;
				else secondCodePos = pos;
			}
		});
		editor.view.dispatch(
			editor.state.tr.insertText("# note\n", firstCodePos + 1),
		);
		assert.equal(highlighted.length, 1);
		assert.equal(highlighted[0].language, "python");
		highlighted.length = 0;

		// 3. Changing language on the second code block re-highlights only that block.
		secondCodePos = -1;
		editor.state.doc.descendants((node, pos) => {
			if (node.type.name === "codeBlock") secondCodePos = pos;
		});
		const secondNode = editor.state.doc.nodeAt(secondCodePos);
		editor.view.dispatch(
			editor.state.tr.setNodeMarkup(secondCodePos, undefined, {
				...secondNode.attrs,
				language: "typescript",
			}),
		);
		assert.equal(highlighted.length, 1);
		assert.equal(highlighted[0].language, "typescript");
		highlighted.length = 0;

		// 4. Converting a code block back to a paragraph clears its stale highlight decorations.
		const refreshedSecond = editor.state.doc.nodeAt(secondCodePos);
		editor.view.dispatch(
			editor.state.tr.setNodeMarkup(
				secondCodePos,
				editor.state.schema.nodes.paragraph,
				{},
			),
		);
		assert.equal(highlighted.length, 0);
		assert.ok(refreshedSecond);
		const remaining = CODE_SYNTAX_PLUGIN_KEY.getState(editor.state)?.find(
			secondCodePos,
			secondCodePos + editor.state.doc.nodeAt(secondCodePos).nodeSize,
		);
		assert.deepEqual(remaining, []);
	} finally {
		editor.destroy();
	}
});
