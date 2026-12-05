import assert from "node:assert/strict";
import { test } from "node:test";
import {
	createBrowser,
	mockFetch,
	useClock,
} from "../utility/js/environment.mjs";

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
		// Fullscreen focus button remains available on mobile and desktop.
		const focusBtn = toolbar.element.querySelector(
			"button[title='Toggle Focus']",
		);
		assert.ok(focusBtn, "Fullscreen button should exist on collaborative docs");
		assert.equal(focusBtn.classList.contains("hidden"), false);

		// Mount GenerateText form directly.
		const formWidget = new GenerateText(toolbar);
		formWidget.init();
		toolbar.forms.generateText = formWidget;
		toolbar.element.dataset.openForm = "generateText";
		formWidget.active = true;

		// No 6-radio legacy Insert Mode panel; only inline Append / Inline radios.
		assert.equal(
			formWidget.target.querySelector("[data-role='insert-mode']"),
			null,
		);
		const radios = Array.from(
			formWidget.target.querySelectorAll("input[name='mode']"),
		).map((el) => el.value);
		assert.deepEqual(radios, ["append", "replace"]);

		// Selection context chip is shown and auto-selects Inline ("replace").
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
			"Deferred feedback line should be visible",
		);
		assert.equal(badge.querySelector("[data-icon]"), null);
		assert.ok(badge.textContent.includes("Generating text"));
		const runningCancel = badge.querySelector(
			"[data-role='document-ai-cancel']",
		);
		assert.ok(runningCancel);
		assert.ok(runningCancel.className.includes("text-delete-default"));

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
		assert.equal(badge.querySelector("[data-icon]"), null);
		assert.equal(badge.textContent, "AI edit applied");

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

test("test_generate_forms_suppress_unsaved_icon_without_affecting_parent_forms", async (t) => {
	createBrowser(t, { url: "https://lagniappe.test/pages/page-1" });
	installMatchMedia();

	const { FormController } = await import(
		"../../src/script/forms/controller.ts"
	);
	const { Toolbar } = await import(
		"../../src/script/elements/editor/toolbar.ts"
	);
	const { generateText: GenerateText } = await import(
		"../../src/script/elements/editor/options/generateText.ts"
	);
	const { addImage: AddImage } = await import(
		"../../src/script/elements/editor/options/addImage.ts"
	);

	// 1) Editor GenerateText and AddImage generate subform never show builder.unsaved.
	const target = document.createElement("div");
	target.dataset.aiCreate = "true";
	const container = document.createElement("div");
	document.body.append(target, container);
	const toolbar = new Toolbar({
		editor: makeStubEditor(),
		container,
		kind: "page",
		target,
		endpoints: {
			generateText: "/assets/page-1/document/generate",
			uploadImage: "/assets/page-1/document/image",
		},
	});
	toolbar.init();
	try {
		const textWidget = new GenerateText(toolbar);
		textWidget.init();
		textWidget.prompt.value = "Draft a summary";
		textWidget.prompt.dispatchEvent(new Event("input", { bubbles: true }));
		assert.equal(
			textWidget.submitButton.querySelector("[data-icon='builder.unsaved']"),
			null,
			"GenerateText must not show the unsaved cloud icon",
		);

		const imageWidget = new AddImage(toolbar);
		await imageWidget.init();
		imageWidget.form.toggleSubForm(imageWidget.generate);
		const imagePrompt = imageWidget.generate.element.querySelector("textarea");
		imagePrompt.value = "A watercolor diagram";
		imagePrompt.dispatchEvent(new Event("input", { bubbles: true }));
		assert.equal(
			imageWidget.generate.submitButton.querySelector(
				"[data-icon='builder.unsaved']",
			),
			null,
			"Generate document image subform must not show the unsaved cloud icon",
		);
		assert.ok(
			imageWidget.generate.submitButton.querySelector("[data-icon='generate']"),
			"Generate document image subform should keep its generate icon",
		);
	} finally {
		toolbar.destroy();
	}

	// 2) A trackUnsavedState:false subform keeps its own icon on a dirty parent form,
	//    and restores the parent form's unsaved icon when closed.
	const formEl = document.createElement("form");
	const parentInput = document.createElement("input");
	parentInput.name = "title";
	const parentSubmit = document.createElement("button");
	parentSubmit.type = "submit";
	const subInput = document.createElement("textarea");
	subInput.name = "prompt";
	const subSubmit = document.createElement("button");
	subSubmit.type = "submit";
	const subGroup = document.createElement("div");
	subGroup.append(subSubmit);
	formEl.append(parentInput, parentSubmit, subInput, subGroup);
	document.body.append(formEl);

	const parentWidget = {
		target: formEl,
		submitButton: parentSubmit,
		messages: { submit: "Save", submitting: "Saving…" },
		unsavedState: false,
	};
	const controller = new FormController(parentWidget);
	await controller.init();
	try {
		parentInput.value = "Edited";
		parentInput.dispatchEvent(new Event("input", { bubbles: true }));
		assert.ok(
			parentSubmit.querySelector("[data-icon='builder.unsaved']"),
			"Parent data form should still display builder.unsaved when edited",
		);

		controller.toggleSubForm({
			submitGroup: subGroup,
			submitButton: subSubmit,
			messages: { submit: "Autofill Form", submitting: "Starting…" },
			icon: "generate",
			trackUnsavedState: false,
		});
		subInput.value = "Extract totals";
		subInput.dispatchEvent(new Event("input", { bubbles: true }));
		assert.equal(
			subSubmit.querySelector("[data-icon='builder.unsaved']"),
			null,
		);
		assert.ok(subSubmit.querySelector("[data-icon='generate']"));

		controller.toggleSubForm(null);
		assert.ok(
			parentSubmit.querySelector("[data-icon='builder.unsaved']"),
			"Closing subform should restore parent form's unsaved indicator",
		);
	} finally {
		controller.destroy();
	}
});

test("test_sync_manager_pull_updates_document_while_window_blurred_and_auto_hides_ai_status", async (t) => {
	createBrowser(t, { url: "https://lagniappe.test/pages/page-1" });
	const clock = useClock(t);
	const esmock = (await import("esmock")).default;

	const closed = [];
	let syncedPayload = null;
	const widget = {
		syncId: "page-1:document",
		key: "page-1",
		initialized: true,
		visible: true,
		remote: null,
		component: null,
		async sync() {
			syncedPayload = this.remote;
			return true;
		},
		readCache: {
			async accept() {},
		},
	};
	const component = {
		key: "page-1",
		visible: true,
		active: widget,
		widgets: { doc: widget },
	};
	widget.component = component;

	const { SyncManager } = await esmock.strict(
		"../../src/script/shared/sync.ts",
		{
			"../../src/script/shared/request.ts": {
				request: {
					post: async () => ({
						ok: true,
						results: [
							{
								id: "document:page-1:document",
								type: "document",
								status: "changed",
								revision: 9,
								payload: {
									generation: "gen-2",
									revision: 9,
									mode: "snapshot",
									ydoc: "eWRvYw==",
									fingerprint: "fp-2",
								},
							},
						],
					}),
				},
			},
			"../../src/script/shared/offline.ts": {
				deleteSyncRecord: async () => {},
				deleteSyncRecords: async () => {},
				getAllSyncRecords: async () => [],
				getSyncRecord: async () => null,
				updateSyncRecord: async () => {},
			},
		},
	);

	// Window is blurred (hidden: true), so SyncManager has no active subscription.
	const view = {
		online: true,
		hidden: true,
		components: { document: component },
		PollingCoordinator: {
			clientId: "client-blurred-1",
			get: () => null,
			update() {},
			subscribe: () => () => {},
			trigger: async () => [],
			closeDocuments: async (ids) => {
				closed.push(...ids);
			},
		},
	};
	const manager = new SyncManager(view);
	const pulled = await manager.pull("page-1:document");
	assert.equal(pulled, true);
	assert.equal(syncedPayload?.generation, "gen-2");
	assert.equal(syncedPayload?.revision, 9);
	assert.deepEqual(
		closed,
		["page-1:document"],
		"Blurred one-shot pull should release presence immediately",
	);
	assert.equal(manager._cursors.get("page-1:document")?.revision, 9);

	// AI status auto-hides quiet success text cleanly.
	const { DocumentAIStatus, AI_STATUS_AUTO_HIDE_MS } = await import(
		"../../src/script/elements/editor/aiStatus.ts"
	);
	const toolbarEl = document.createElement("div");
	document.body.append(toolbarEl);
	const statusWidget = new DocumentAIStatus({
		element: toolbarEl,
		document: {
			syncId: "page-1:document",
			target: document.createElement("div"),
			view: { SyncManager: { pull: async () => true } },
		},
		toggles: {},
	});
	statusWidget.init();
	try {
		statusWidget.track({
			key: "job-done",
			type: "document-ai",
			status: "succeeded",
			phase: "complete",
			phase_label: "Complete",
			revision: 1,
			terminal: true,
			elapsed_seconds: 3,
			source_widget: "document-ai:text",
		});
		await Promise.resolve();
		assert.equal(statusWidget.element.hidden, false);
		assert.equal(statusWidget.element.textContent, "AI edit applied");
		clock.tick(AI_STATUS_AUTO_HIDE_MS);
		assert.equal(statusWidget.element.hidden, true);
	} finally {
		statusWidget.destroy();
	}
});

test("test_document_ai_status_awaits_polling_coordinator_and_deferred_monitor_skips_badge", async (t) => {
	createBrowser(t, { url: "https://lagniappe.test/pages/page-1" });
	installMatchMedia();

	const { DocumentAIStatus } = await import(
		"../../src/script/elements/editor/aiStatus.ts"
	);
	const { DeferredOperationManager } = await import(
		"../../src/script/shared/deferredOperations.ts"
	);

	const subscribed = [];
	const pollHandlers = new Map();
	const polling = {
		subscribe(descriptor, handlers) {
			subscribed.push(descriptor.id);
			pollHandlers.set(descriptor.id, handlers);
			return () => pollHandlers.delete(descriptor.id);
		},
		trigger() {},
	};

	const target = document.createElement("div");
	target.dataset.documentAiOperation = JSON.stringify({
		key: "job-reload-1",
		type: "document-ai",
		status: "running",
		phase: "running",
		phase_label: "Generating",
		revision: 1,
		terminal: false,
		elapsed_seconds: 2,
		can_cancel: true,
		source_widget: "document-ai:text",
	});
	const toolbarEl = document.createElement("div");
	document.body.append(target, toolbarEl);

	let pullCount = 0;
	let resolvePolling;
	const pollingReady = new Promise((resolve) => {
		resolvePolling = resolve;
	});
	const view = {
		PollingCoordinator: null,
		ensurePollingCoordinator: async () => {
			const coordinator = await pollingReady;
			view.PollingCoordinator = coordinator;
			return coordinator;
		},
		SyncManager: {
			pull: async () => {
				pullCount += 1;
				return true;
			},
		},
	};

	const statusWidget = new DocumentAIStatus({
		element: toolbarEl,
		document: { syncId: "page-1:document", target, view },
		toggles: {},
	});
	statusWidget.init();

	try {
		// Status badge carries data-operation for markup discoverability,
		// but DeferredOperationManager must ignore document-ai-status nodes.
		assert.equal(statusWidget.element.dataset.role, "document-ai-status");
		assert.equal(statusWidget.element.dataset.operation, "job-reload-1");

		const manager = new DeferredOperationManager({
			PollingCoordinator: polling,
			online: true,
		});
		manager.scan(document);
		assert.equal(manager.operations.size, 0);
		assert.deepEqual(subscribed, []);
		manager.destroy();

		// Once PollingCoordinator mounts asynchronously, DocumentAIStatus subscribes
		// and applies the terminal completion status cleanly.
		resolvePolling(polling);
		await new Promise((resolve) => setTimeout(resolve, 0));
		assert.deepEqual(subscribed, ["operation:job-reload-1"]);

		pollHandlers.get("operation:job-reload-1").onResult({
			status: "changed",
			payload: {
				key: "job-reload-1",
				type: "document-ai",
				status: "succeeded",
				phase: "complete",
				phase_label: "Complete",
				revision: 2,
				terminal: true,
				elapsed_seconds: 5,
				source_widget: "document-ai:text",
			},
		});
		await new Promise((resolve) => setTimeout(resolve, 0));
		assert.equal(pullCount, 1);
		assert.equal(statusWidget.element.textContent, "AI edit applied");
	} finally {
		statusWidget.destroy();
	}
});
