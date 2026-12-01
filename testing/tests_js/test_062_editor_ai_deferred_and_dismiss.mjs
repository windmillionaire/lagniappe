import assert from "node:assert/strict";
import { test } from "node:test";
import { createBrowser, mockFetch } from "../utility/js/environment.mjs";

function installMatchMedia() {
	window.matchMedia = () => ({
		matches: false,
		media: "",
		onchange: null,
		addEventListener() {},
		removeEventListener() {},
		addListener() {},
		removeListener() {},
		dispatchEvent: () => false,
	});
	globalThis.IntersectionObserver = class {
		observe() {}
		unobserve() {}
		disconnect() {}
	};
}

function makeStubEditor({ text = "Existing doc text", selection = null } = {}) {
	const dom = document.createElement("div");
	let htmlContent = text ? `<p>${text}</p>` : "";
	let lastImageSrc = null;
	const sel = selection ?? { from: 1, to: 1 };
	const chainObj = {
		focus() {
			return chainObj;
		},
		setContent(nextHtml) {
			htmlContent = nextHtml;
			return chainObj;
		},
		setImage({ src }) {
			lastImageSrc = src;
			return chainObj;
		},
		run() {
			return true;
		},
	};
	return {
		isDestroyed: false,
		view: { dom },
		storage: { editorPaste: {} },
		on() {},
		off() {},
		getText: () => text,
		getHTML: () => htmlContent,
		getLastImageSrc: () => lastImageSrc,
		commands: {
			focus() {},
			setSelectionHighlight() {},
			clearSelectionHighlight() {},
		},
		chain: () => chainObj,
		state: {
			selection: {
				from: sel.from,
				to: sel.to,
				empty: sel.from === sel.to,
				$from: { marks: () => [], parent: { attrs: {} } },
			},
			doc: {
				textBetween: () => (sel.from !== sel.to ? text.slice(0, 12) : ""),
			},
			storedMarks: null,
		},
		getAttributes: () => ({}),
		isActive: () => false,
	};
}

test("test_generate_text_simplified_ui_click_outside_dismiss_and_deferred_badge", async (t) => {
	createBrowser(t, { url: "https://lagniappe.test/pages/page-1" });
	installMatchMedia();

	const network = mockFetch(t, ({ url, method }) => {
		if (
			method === "POST" &&
			url.pathname === "/assets/page-1/document/generate"
		) {
			return Response.json({
				deferred: true,
				kind: "text",
				operation: "job-1",
				revision: 0,
				status: {
					key: "job-1",
					type: "document-ai",
					status: "queued",
					phase: "queued",
					phase_label: "Waiting to start",
					revision: 0,
					terminal: false,
					elapsed_seconds: 0,
					can_cancel: true,
					operation_id: "op-1",
					source_widget: "document-ai:text",
				},
			});
		}
		if (method === "POST" && url.pathname === "/assets/page-1/document/image") {
			return Response.json({
				deferred: true,
				kind: "image",
				operation: "job-img-1",
				revision: 0,
				status: {
					key: "job-img-1",
					type: "document-ai",
					status: "queued",
					phase: "queued",
					phase_label: "Waiting to start",
					revision: 0,
					terminal: false,
					elapsed_seconds: 0,
					can_cancel: true,
					operation_id: "op-img-1",
					source_widget: "document-ai:image",
				},
			});
		}
		if (
			method === "POST" &&
			url.pathname === "/tools/operations/job-img-1/cancel"
		) {
			return Response.json({
				status: {
					key: "job-img-1",
					type: "document-ai",
					status: "cancelled",
					phase: "cancelled",
					phase_label: "Cancelled",
					revision: 2,
					terminal: true,
					elapsed_seconds: 1,
					source_widget: "document-ai:image",
				},
			});
		}
	});

	const { Toolbar } = await import(
		"../../src/script/elements/editor/toolbar.ts"
	);
	const { generateText: GenerateText } = await import(
		"../../src/script/elements/editor/options/generateText.ts"
	);
	const { addImage: AddImage } = await import(
		"../../src/script/elements/editor/options/addImage.ts"
	);

	const triggers = [];
	const pollHandlers = new Map();
	const polling = {
		subscribe(descriptor, handlers) {
			pollHandlers.set(descriptor.id, handlers);
			return () => pollHandlers.delete(descriptor.id);
		},
		trigger(id) {
			triggers.push(id);
		},
	};

	const target = document.createElement("div");
	target.dataset.aiCreate = "true";
	const container = document.createElement("div");
	const outsideHeader = document.createElement("header");
	document.body.append(outsideHeader, target, container);

	let flushCount = 0;
	const editor = makeStubEditor({
		text: "Hello selected world",
		selection: { from: 1, to: 13 },
	});
	const toolbar = new Toolbar({
		editor,
		container,
		kind: "page",
		target,
		syncId: "page-1:document",
		_dirty: true,
		endpoints: {
			generateText: "/assets/page-1/document/generate",
			addImage: "/assets/page-1/document/image",
		},
		view: {
			PollingCoordinator: polling,
			SyncManager: {
				state: async () => null,
				sendUpdates: async () => {
					flushCount += 1;
					return { ok: true };
				},
			},
		},
	});
	toolbar.init();
	await new Promise((resolve) => setTimeout(resolve, 25));

	try {
		// Fullscreen button is hidden on mobile (< sm).
		const focusBtn = toolbar.element.querySelector(
			"button[title='Toggle Focus']",
		);
		assert.ok(focusBtn, "Fullscreen button should exist on collaborative docs");
		assert.ok(focusBtn.classList.contains("hidden"));
		assert.ok(focusBtn.classList.contains("sm:grid"));

		// Mount GenerateText form directly.
		const formWidget = new GenerateText(toolbar);
		formWidget.init();
		toolbar.forms.generateText = formWidget;
		toolbar.element.dataset.openForm = "generateText";
		formWidget.active = true;

		// No 6-radio legacy Insert Mode panel; only 2-way Append / Edit document toggle.
		assert.equal(
			formWidget.target.querySelector("[data-role='insert-mode']"),
			null,
		);
		const radios = Array.from(
			formWidget.target.querySelectorAll("input[name='mode']"),
		).map((el) => el.value);
		assert.deepEqual(radios, ["append", "replace"]);

		// Selection context chip is shown and auto-selects Edit document ("replace").
		assert.equal(formWidget.selectionChip.hidden, false);
		assert.equal(formWidget.replaceRadio.checked, true);

		// Errors render above the footer row, never crammed inside it.
		formWidget.form.showError("Synthetic error");
		const errorEl = formWidget.target.querySelector("[data-role='error']");
		assert.ok(errorEl);
		assert.equal(
			formWidget.submitGroup.contains(errorEl),
			false,
			"Error banner must render outside the footer row",
		);
		assert.equal(errorEl.nextElementSibling, formWidget.submitGroup);
		formWidget.form.hideError();

		// Clicking completely outside toolbar & editor dismisses GenerateText.
		outsideHeader.dispatchEvent(new MouseEvent("click", { bubbles: true }));
		await new Promise((resolve) => setTimeout(resolve, 130));
		assert.equal(toolbar.element.dataset.openForm, "false");
		assert.equal(formWidget.active, false);

		// Re-open, submit prompt -> flushes doc, closes form, shows deferred badge.
		toolbar.element.dataset.openForm = "generateText";
		formWidget.active = true;
		formWidget.prompt.value = "Summarize this section";
		await formWidget.submit(formWidget.submitButton);

		assert.equal(
			flushCount,
			1,
			"Submitting AI edit should flush dirty doc first",
		);
		assert.equal(toolbar.element.dataset.openForm, "false");
		assert.equal(formWidget.prompt.value, "");
		assert.equal(
			network.calls[0].url.pathname,
			"/assets/page-1/document/generate",
		);

		const badge = toolbar.element.querySelector(
			"[data-role='document-ai-status']",
		);
		assert.ok(
			badge && !badge.hidden,
			"Deferred feedback badge should be visible",
		);
		assert.ok(badge.textContent.includes("Generating text"));
		assert.ok(badge.querySelector("[data-role='document-ai-cancel']"));

		// Simulate terminal succeeded poll -> triggers immediate collaborative doc sync.
		const handler = pollHandlers.get("operation:job-1");
		assert.ok(handler, "Polling subscription should be active");
		await handler.onResult({
			status: "changed",
			payload: {
				key: "job-1",
				type: "document-ai",
				status: "succeeded",
				phase: "complete",
				phase_label: "Complete",
				revision: 1,
				terminal: true,
				elapsed_seconds: 4,
				source_widget: "document-ai:text",
			},
		});
		assert.ok(
			triggers.includes("document:page-1:document"),
			"Completed collaborative AI job should trigger document sync poll",
		);
		assert.ok(badge.textContent.includes("AI edit applied"));

		// AI image generation also runs deferred, closes form, and supports Cancel.
		const imageWidget = new AddImage(toolbar);
		await imageWidget.init();
		toolbar.forms.addImage = imageWidget;
		toolbar.element.dataset.openForm = "addImage";
		imageWidget.active = true;
		const genBtn = imageWidget.generate.submitButton;
		await imageWidget.submit(genBtn);

		assert.equal(toolbar.element.dataset.openForm, "false");
		assert.ok(badge.textContent.includes("Generating image"));
		const cancelBtn = badge.querySelector("[data-role='document-ai-cancel']");
		assert.ok(cancelBtn);
		cancelBtn.click();
		await new Promise((resolve) => setTimeout(resolve, 25));
		assert.ok(badge.textContent.includes("AI generation cancelled"));
	} finally {
		toolbar.destroy();
	}
});

test("test_form_builder_draft_document_allows_generate_text_and_applies_result", async (t) => {
	createBrowser(t, { url: "https://lagniappe.test/forms/form-1" });
	installMatchMedia();

	mockFetch(t, ({ url, method }) => {
		if (
			method === "POST" &&
			url.pathname === "/assets/form-1/document/generate"
		) {
			return Response.json({
				deferred: true,
				kind: "text",
				operation: "job-form-1",
				revision: 0,
				result_url: "/assets/form-1/document/ai/job-form-1",
				status: {
					key: "job-form-1",
					type: "document-ai",
					status: "queued",
					phase: "queued",
					phase_label: "Waiting to start",
					revision: 0,
					terminal: false,
					elapsed_seconds: 0,
					source_widget: "document-ai:text:html_1",
				},
			});
		}
		if (
			method === "GET" &&
			url.pathname === "/assets/form-1/document/ai/job-form-1"
		) {
			return Response.json({
				result: {
					kind: "text",
					mode: "replace",
					field: "html_1",
					markup: "<p>Fill out every required field below.</p>",
					applied: false,
				},
			});
		}
	});

	const { Toolbar } = await import(
		"../../src/script/elements/editor/toolbar.ts"
	);
	const { generateText: GenerateText } = await import(
		"../../src/script/elements/editor/options/generateText.ts"
	);

	const pollHandlers = new Map();
	const polling = {
		subscribe(descriptor, handlers) {
			pollHandlers.set(descriptor.id, handlers);
			return () => pollHandlers.delete(descriptor.id);
		},
		trigger() {},
	};

	const target = document.createElement("div");
	target.dataset.aiCreate = "true";
	const container = document.createElement("div");
	document.body.append(target, container);

	const editor = makeStubEditor({ text: "Old instructions" });
	const toolbar = new Toolbar({
		editor,
		container,
		kind: "form",
		draftOnly: true,
		target,
		endpoints: {
			generateText: "/assets/form-1/document/generate?field=html_1",
			addImage: "/assets/form-1/document/image?field=html_1",
		},
		builder: {
			changeStatus: { polling },
		},
	});
	toolbar.init();
	await new Promise((resolve) => setTimeout(resolve, 25));

	try {
		assert.equal(
			toolbar._toolAllowed({
				command: "generateText",
				icon: "generate",
				title: "Generate Text",
			}),
			true,
			"Form Builder draft HTML editor should allow Generate Text when aiCreate is true",
		);

		const formWidget = new GenerateText(toolbar);
		formWidget.init();
		toolbar.forms.generateText = formWidget;
		toolbar.element.dataset.openForm = "generateText";
		formWidget.active = true;

		// Draft HTML editor always replaces; no mode toggle shown.
		assert.equal(
			formWidget.target.querySelector("[data-role='edit-mode']"),
			null,
		);
		assert.equal(
			formWidget.target.querySelector("input[name='mode']")?.value,
			"replace",
		);

		formWidget.prompt.value = "Write instructions for this form";
		await formWidget.submit(formWidget.submitButton);

		const handler = pollHandlers.get("operation:job-form-1");
		assert.ok(handler);
		await handler.onResult({
			status: "changed",
			payload: {
				key: "job-form-1",
				type: "document-ai",
				status: "succeeded",
				phase: "complete",
				phase_label: "Complete",
				revision: 1,
				terminal: true,
				elapsed_seconds: 2,
				source_widget: "document-ai:text:html_1",
			},
		});

		assert.equal(
			editor.getHTML(),
			"<p>Fill out every required field below.</p>",
		);
	} finally {
		toolbar.destroy();
	}
});
