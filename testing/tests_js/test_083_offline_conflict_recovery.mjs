import assert from "node:assert/strict";
import { registerHooks } from "node:module";
import { test } from "node:test";
import esmock from "esmock";
import { createBrowser, installIndexedDB } from "../utility/js/environment.mjs";

registerHooks({
	load(url, context, nextLoad) {
		if (url.endsWith(".css")) {
			return { format: "module", source: "", shortCircuit: true };
		}
		return nextLoad(url, context);
	},
});

function setOfflineOwner(owner = "offline-conflict-owner") {
	const meta = document.createElement("meta");
	meta.name = "offline-owner";
	meta.content = owner;
	document.head.append(meta);
	return meta;
}

async function waitFor(predicate, timeoutMs = 500) {
	const deadline = Date.now() + timeoutMs;
	while (Date.now() < deadline) {
		if (await predicate()) return;
		await new Promise((r) => setTimeout(r, 5));
	}
	assert.ok(await predicate(), `Condition not met within ${timeoutMs}ms`);
}

test("test_core_offline_indicator_and_offline_modal_show_conflicts_retry_and_discard", async (t) => {
	const dom = createBrowser(t, {
		formData: "native",
		html: `
			<button type="button" data-role="offline" data-visible="false" aria-hidden="true" tabindex="-1">
				<span data-role="offline-badge" data-state="hidden"></span>
			</button>
			<div lp-view data-kind="home"></div>
		`,
	});
	installIndexedDB(t, dom.window);
	setOfflineOwner("modal-owner");

	const storage = await import("../../src/script/shared/offline.ts");
	await storage.setOfflineMutation({
		id: "m-conflict",
		kind: "page",
		action: "update",
		method: "PUT",
		route: "/pages/p1/form",
		target_key: "p1",
		label: "Pump Station A (update)",
		source_url: "/pages/p1",
		conflict_state: "conflict",
		conflict_message: "Changed on server.",
		created_at: Date.now() - 120_000,
		fields: [],
		files: [],
	});
	await storage.updateSyncRecord({
		sync_id: "page-hash:document",
		key: "p2",
		ydoc: "draft-bytes",
		source_url: "/pages/p2?tab=document",
		label: "Levee Notes",
		save: true,
	});

	// 1. Core._renderOfflineIndicator stays hidden when online & 0 work, shows conflict badge when conflicts > 0.
	const { default: Core } = await import("../../src/script/views/base/core.ts");
	const coreStub = Object.create(Core.prototype);
	coreStub.online = true;
	coreStub._destroyed = false;
	coreStub.elt = document.querySelector("[lp-view]");
	coreStub.offlineIndicator = document.querySelector("[data-role='offline']");
	coreStub._offlineSummary = {
		mutationCount: 0,
		conflictCount: 0,
		syncCount: 0,
	};
	coreStub._renderOfflineIndicator(false);
	assert.equal(coreStub.offlineIndicator.dataset.visible, "false");

	await coreStub.syncOfflineIndicator({
		mutationCount: 1,
		conflictCount: 1,
		syncCount: 1,
	});
	assert.equal(coreStub.offlineIndicator.dataset.visible, "true");
	const badge = coreStub.offlineIndicator.querySelector(
		"[data-role='offline-badge']",
	);
	assert.equal(badge.dataset.state, "conflict");
	assert.equal(badge.textContent, "1");

	// 2. OfflineModal lists both queued conflicts (with Open/Retry/Discard) and pending docs.
	const { OfflineModal } = await import("../../src/script/shared/modal.ts");
	let retriedId = null;
	let cancelledId = null;
	const fakeQueue = {
		records: await storage.getOfflineMutations(),
		async retryOne(id) {
			retriedId = id;
			return 0;
		},
		async cancel(id) {
			cancelledId = id;
			await storage.deleteOfflineMutations([id]);
			this.records = this.records.filter((r) => r.id !== id);
		},
	};
	const modal = new OfflineModal(
		{
			online: true,
			offlineQueue: fakeQueue,
			syncOfflineIndicator: () => coreStub.syncOfflineIndicator(),
		},
		coreStub.offlineIndicator,
	);
	await modal.attach();
	await waitFor(
		() =>
			modal.modal.querySelector("[data-role='offline-item-status']") !== null,
	);

	assert.equal(
		modal.modal.querySelector("[data-role='offline-item-status']")?.textContent,
		"Needs review",
	);
	assert.equal(
		modal.modal
			.querySelector("[data-role='offline-item-open']")
			?.getAttribute("href"),
		"/pages/p1",
	);
	assert.equal(
		modal.modal
			.querySelector("[data-role='offline-sync-open']")
			?.getAttribute("href"),
		"/pages/p2?tab=document",
	);

	modal.modal.querySelector("[data-role='offline-item-retry']").click();
	await waitFor(() => retriedId === "m-conflict");
	await waitFor(() => {
		const retryBtn = modal.modal.querySelector(
			"[data-role='offline-item-retry']",
		);
		return retryBtn !== null && !retryBtn.disabled;
	});
	assert.equal(retriedId, "m-conflict");

	modal.modal.querySelector("[data-role='offline-item-discard']").click();
	await waitFor(
		() =>
			cancelledId === "m-conflict" &&
			modal.modal.querySelector("[data-role='offline-mutation-item']") === null,
	);
	assert.equal(cancelledId, "m-conflict");
	assert.equal(
		modal.modal.querySelector("[data-role='offline-mutation-item']"),
		null,
	);

	// Discarding a pending document edit deletes the sync record and refreshes the modal.
	modal.modal.querySelector("[data-role='offline-sync-discard']").click();
	await waitFor(
		async () =>
			modal.modal.querySelector("[data-role='offline-sync-item']") === null &&
			(await storage.getAllSyncRecords()).length === 0,
	);
	assert.equal(
		modal.modal.querySelector("[data-role='offline-sync-item']"),
		null,
	);
	assert.equal((await storage.getAllSyncRecords()).length, 0);
	modal.destroy();
});

test("test_form_controller_queued_clears_unsaved_state_and_whole_form_modal_previews_description_diff", async (t) => {
	createBrowser(t, {
		html: `
			<form>
				<button type="submit"><span data-role="message">Save</span></button>
			</form>
			<div lp-edited-marker>
				<button type="button" data-role="edited-reset">Review</button>
			</div>
		`,
	});

	const { FormController } = await import(
		"../../src/script/forms/controller.ts"
	);
	const form = document.querySelector("form");
	const submitButton = form.querySelector("button[type='submit']");
	const widget = {
		target: form,
		submitButton,
		unsavedState: false,
		messages: { submit: "Save", queued: "Queued" },
		view: { elt: form, offline: true },
	};
	const controller = new FormController(widget);
	controller.markUnsavedState();
	assert.equal(widget.unsavedState, true);

	controller.queued();
	assert.equal(controller._queued, true);
	assert.equal(widget.unsavedState, false);

	controller.markUnsavedState();
	assert.equal(controller._queued, false);
	assert.equal(widget.unsavedState, true);
	controller.destroy();

	const { WholeFormRevisionModal } = await esmock.strict(
		"../../src/script/forms/revisions/modals.ts",
		{
			"../../src/script/shared/transitions.ts": {
				withTransition: (cb) => {
					cb();
					return Promise.resolve(true);
				},
			},
		},
	);
	const marker = document.querySelector("[lp-edited-marker]");
	const reconciler = {
		view: { kind: "page" },
		_state: () => ({
			record: {
				id: "update:page:p1",
				fields: [["description", "Offline edited description"]],
			},
			response: {
				meta: { description: "Server saved description" },
			},
		}),
		resolveRevision: async () => {},
	};
	const modal = new WholeFormRevisionModal(reconciler, marker, {
		kind: "page",
		target: form,
	});
	await modal.init();
	const dialog = document.querySelector("dialog#modal");
	assert.ok(dialog);
	assert.equal(
		dialog.querySelector("[data-preview-role='queued'] p")?.textContent,
		"Offline edited description",
	);
	assert.equal(
		dialog.querySelector("[data-preview-role='saved'] p")?.textContent,
		"Server saved description",
	);
	const buttons = Array.from(dialog.querySelectorAll("button")).filter(
		(btn) => btn.getAttribute("lp-control") !== "close",
	);
	assert.equal(buttons.length, 2);
	assert.equal(buttons[0].className.includes("size-6"), false);
	assert.equal(buttons[0].className.includes("action-button-secondary"), true);
	assert.equal(buttons[1].className.includes("action-button"), true);
	modal.destroy();
});

test("test_sync_manager_discard_local_draft_blocks_rewrites_and_flags_active_editor", async (t) => {
	const dom = createBrowser(t, { formData: "native" });
	installIndexedDB(t, dom.window);
	setOfflineOwner("sync-discard-owner");

	const storage = await import("../../src/script/shared/offline.ts");
	const { SyncManager } = await import("../../src/script/shared/sync.ts");

	await storage.updateSyncRecord({
		sync_id: "active-doc",
		key: "p1",
		ydoc: "local-bytes",
		save: true,
	});
	await storage.updateSyncRecord({
		sync_id: "other-doc",
		key: "p2",
		ydoc: "other-bytes",
		save: true,
	});

	let unsubscribed = 0;
	const activeWidget = {
		syncId: "active-doc",
		key: "p1",
		syncData: { ydoc: "local-bytes" },
		checkpoint: () => ({ status: "ready", payload: { ydoc: "local-bytes" } }),
	};
	const manager = new SyncManager({
		components: { doc: { widgets: { Document: activeWidget } } },
		PollingCoordinator: null,
	});
	manager._subscriptions.set("active-doc", () => {
		unsubscribed += 1;
	});

	assert.equal(await manager.discardLocalDraft("other-doc"), false);
	assert.equal(await storage.getSyncRecord("other-doc"), null);
	assert.ok(await storage.getSyncRecord("active-doc"));

	assert.equal(await manager.discardLocalDraft("active-doc"), true);
	assert.equal(unsubscribed, 1);
	assert.equal(await storage.getSyncRecord("active-doc"), null);
	await manager._writeSyncRecord({
		sync_id: "active-doc",
		key: "p1",
		ydoc: "should-not-rewrite",
		save: true,
	});
	assert.equal(await storage.getSyncRecord("active-doc"), null);
	assert.deepEqual(manager._collect(true), []);
	manager.destroy();
});

test("test_whole_form_retry_applies_queued_draft_and_preserves_lp_select_inputs", async (t) => {
	createBrowser(t, {
		formData: "native",
		html: `
			<form data-widget="PageInfo" data-description="Saved online">
				<textarea name="description">Saved online</textarea>
				<div data-role="categories" lp-select data-preload='[{"id":"cat-key-1","name":"Operations"}]'>
					<input name="category" data-index="category" data-multiple="true" />
				</div>
				<div lp-edited-marker></div>
			</form>
		`,
	});

	const { FormWidget } = await import(
		"../../src/script/widgets/base/formWidget.ts"
	);
	const form = document.querySelector("form[data-widget='PageInfo']");
	const widget = new FormWidget({
		target: form,
		name: "PageInfo",
		view: { elt: document.body, online: true },
	});

	let capturedNextTarget = null;
	widget.prepareMount = async ({ nextTarget }) => {
		capturedNextTarget = nextTarget;
		return { commit: () => true, discard: () => {} };
	};

	const serverHtml = new DOMParser().parseFromString(
		`<form data-widget="PageInfo" data-description="Saved online">
			<div data-role="categories" lp-select data-preload='[{"id":"cat-key-1","name":"Operations"}]'>
				<input name="category" data-index="category" data-multiple="true" />
			</div>
			<input type="text" name="custom_text" value="Server text" />
			<div lp-edited-marker></div>
		</form>`,
		"text/html",
	);
	const queuedRecord = {
		id: "update:page:p1",
		fields: [
			["description", "Queued offline description"],
			["category", "cat-key-queued-1"],
			["custom_text", "Queued text"],
		],
		form_controls: [
			{
				name: "category",
				options: [
					{
						id: "cat-key-queued-1",
						name: "Operations",
					},
				],
			},
		],
	};

	await widget.prepareLocalRevision(
		{ html: serverHtml, schema: null, submission: null },
		{ draft: queuedRecord },
	);

	assert.ok(capturedNextTarget);
	assert.equal(
		capturedNextTarget.dataset.description,
		"Queued offline description",
	);
	assert.equal(
		capturedNextTarget.querySelector("input[name='custom_text']")?.value,
		"Queued text",
	);
	const categoryInput = capturedNextTarget.querySelector(
		"input[name='category']",
	);
	assert.equal(categoryInput?.value, "");
	assert.equal(categoryInput?.getAttribute("value"), null);
	assert.deepEqual(
		JSON.parse(
			capturedNextTarget.querySelector("[data-role='categories']")?.dataset
				.preload || "[]",
		),
		[
			{
				id: "cat-key-queued-1",
				name: "Operations",
			},
		],
	);
});

test("test_resolve_revision_local_passes_draft_clears_conflict_before_replay_and_clears_queued_button", async (t) => {
	const dom = createBrowser(t, {
		formData: "native",
		html: `
			<div lp-entity data-key="page-1" data-fingerprint="fp-2">
				<form data-widget="PageInfo" lp-offline>
					<div lp-edited-marker data-visible="true">
						<span data-role="edited-message"></span>
						<button type="button" data-role="edited-reset">Review versions</button>
					</div>
				</form>
			</div>
		`,
	});
	installIndexedDB(t, dom.window);
	setOfflineOwner("reconcile-local-owner");

	const { EditReconciler } = await esmock.strict(
		"../../src/script/forms/revisions/reconciler.ts",
		{
			"../../src/script/shared/transitions.ts": {
				withTransition: (cb) => {
					cb();
					return Promise.resolve(true);
				},
			},
		},
	);
	const { OfflineQueue } = await esmock.strict(
		"../../src/script/shared/offlineQueue.ts",
		{
			"../../src/script/shared/request.ts": {
				request: {
					put: async () => ({ ok: true }),
				},
			},
		},
	);

	const form = document.querySelector("form[data-widget='PageInfo']");
	const marker = form.querySelector("[lp-edited-marker]");
	const queuedRecord = {
		id: "update:page:page-1",
		action: "update",
		kind: "page",
		method: "PUT",
		route: "/pages/page-1/info",
		target_key: "page-1",
		fingerprint: "fp-1",
		fields: [["description", "Queued offline"]],
		created_at: 1,
	};

	let receivedDraft = null;
	let conflictDuringRebase = "unset";
	let replayedCount = 0;
	let invalidatedKey = null;

	const widget = {
		key: "page-1",
		target: form,
		formData: new FormData(),
		form: { _queued: false },
		async prepareLocalRevision(_response, options) {
			receivedDraft = options.draft ?? null;
			return () => {};
		},
		handleOfflineQueue({ phase }) {
			if (phase === "queued") this.form._queued = true;
			if (phase === "replayed") {
				this.form._queued = false;
				replayedCount += 1;
			}
		},
	};
	form._lp_widget = widget;

	const view = {
		online: true,
		elt: document.body,
		components: { info: { widgets: { PageInfo: widget } } },
		EditWatcher: {
			invalidate: async (key) => {
				invalidatedKey = key;
			},
		},
	};
	const queue = new OfflineQueue(view);
	await queue.queue(queuedRecord);
	view.offlineQueue = queue;

	const reconciler = new EditReconciler(view);
	const origRebase = queue.rebaseSubmit.bind(queue);
	queue.rebaseSubmit = async (...args) => {
		conflictDuringRebase = reconciler._conflictFor(marker, widget);
		return origRebase(...args);
	};

	reconciler._setConflict(marker, widget, {
		kind: "whole-review",
		response: { meta: { description: "Saved online" } },
		fingerprint: "fp-2",
		modified: "2026-12-17T21:40:00+00:00",
		record: queue.records[0],
		remoteSnapshot: "snap-remote",
		schemaChanged: false,
		autofillOnly: false,
		message: "The saved form changed while this update was queued.",
	});

	await reconciler.resolveRevision(marker, "local");

	assert.equal(receivedDraft?.id, "update:page:page-1");
	assert.equal(conflictDuringRebase, null);
	assert.equal(invalidatedKey, "page-1");
	assert.equal(replayedCount, 1);
	assert.equal(widget.form._queued, false);
	assert.deepEqual(queue.records, []);
	queue.destroy();
	reconciler.destroy();
});
