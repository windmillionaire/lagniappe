import assert from "node:assert/strict";
import { test } from "node:test";
import esmock from "esmock";
import { createBrowser } from "../utility/js/environment.mjs";

function replaceGlobal(t, name, value) {
	const descriptor = Object.getOwnPropertyDescriptor(globalThis, name);
	Object.defineProperty(globalThis, name, {
		configurable: true,
		writable: true,
		value,
	});
	t.after(() => {
		if (descriptor) Object.defineProperty(globalThis, name, descriptor);
		else delete globalThis[name];
	});
}

test("test_file_info_extract_completion_requests_one_reload_notice", async (t) => {
	const events = [];
	let hasTextTab = false;
	class FormWidget {
		updated() {
			events.push("base-updated");
		}
		async postreconcile() {
			events.push("base-postreconcile");
		}
		setEntityMetadata() {
			events.push("metadata");
		}
	}
	replaceGlobal(t, "document", {
		getElementById: (id) => (id === "text" && hasTextTab ? {} : null),
	});
	const { FileInfo } = await esmock.strict(
		"../../src/script/widgets/fileInfo.ts",
		{
			"../../src/script/elements/input.ts": { InputElement: class {} },
			"../../src/script/elements/primitives.ts": { primitives: {} },
			"../../src/script/elements/sectionToggle.ts": { SectionToggle: {} },
			"../../src/script/elements/textarea.ts": { TextareaElement: class {} },
			"../../src/script/generated/styles.mjs": {
				STYLES: { label: { default: "" } },
			},
			"../../src/script/shared/icons.ts": { setIcon() {} },
			"../../src/script/widgets/base/formWidget.ts": { FormWidget },
		},
	);
	let notices = 0;
	const info = Object.create(FileInfo.prototype);
	info._refreshExtractOnReconcile = false;
	info.view = {
		showExtractReloadNotice() {
			notices += 1;
		},
	};
	const response = {
		html: {
			querySelector: () => ({
				dataset: {
					options: JSON.stringify({
						extract: {
							complete: true,
							status: "Text extraction complete.",
						},
					}),
				},
			}),
		},
	};
	info.updated(response);
	assert.equal(info._refreshExtractOnReconcile, true);
	await info.postreconcile();
	await info.postreconcile();
	assert.equal(notices, 1);
	assert.equal(info._refreshExtractOnReconcile, false);
	hasTextTab = true;
	info.updated(response);
	await info.postreconcile();
	assert.equal(notices, 1, "mounted text tab does not request reload");
	hasTextTab = false;
	info.updated({ html: { querySelector: () => null } });
	await info.postreconcile();
	assert.equal(
		notices,
		1,
		"missing options do not reuse stale extraction state",
	);
	assert.equal(events.filter((event) => event === "base-updated").length, 3);
	assert.equal(
		events.filter((event) => event === "base-postreconcile").length,
		4,
	);
	assert.equal(events.filter((event) => event === "metadata").length, 4);
});

test("test_file_view_shows_extract_reload_only_for_matching_unmounted_text", async (t) => {
	let reloads = 0;
	replaceGlobal(t, "window", {
		location: {
			reload() {
				reloads += 1;
			},
		},
	});
	const { default: FileView } = await esmock.strict(
		"../../src/script/views/file.ts",
		{
			"../../src/script/views/base/entity.ts": { default: class {} },
		},
	);
	assert.equal(
		Object.hasOwn(FileView.prototype, "_handleClick"),
		false,
		"FileView must not shadow ShellView._handleClick and break tab switching",
	);
	const notice = { dataset: { visible: "false" } };
	const hasTextTab = false;
	const flashes = [];
	const view = Object.create(FileView.prototype);
	view.key = "file-key";
	view.elt = {
		querySelector(selector) {
			if (selector === "#text") return hasTextTab ? {} : null;
			if (selector === "[data-role='extract-reload']") return notice;
			return null;
		},
	};
	view.addFlash = (node) => flashes.push(node);
	assert.equal(
		Object.hasOwn(FileView.prototype, "afterReconcileChange"),
		false,
	);
	view.showExtractReloadNotice();
	assert.equal(notice.dataset.visible, "true");
	assert.equal(flashes[0], notice);
	view._reloadAfterExtract({ target: { closest: () => null } });
	view._reloadAfterExtract({ target: { closest: () => ({}) } });
	assert.equal(reloads, 1);
});

test("test_file_info_detects_processing_option_changes_and_boosts_entity_poll", async (t) => {
	createBrowser(t, {
		html: `<form data-widget="FileInfo" data-options='{"extract":{"enabled":true,"complete":false,"status":"Extracting text..."}}' data-has-text="false"></form>`,
	});
	const { FileInfo } = await import("../../src/script/widgets/fileInfo.ts");

	const boosts = [];
	let reloadNotices = 0;
	const target = document.querySelector("form[data-widget='FileInfo']");
	const info = Object.create(FileInfo.prototype);
	info.target = target;
	info._refreshExtractOnReconcile = false;
	info.options = {
		extract: { enabled: true, complete: false, status: "Extracting text..." },
	};
	info.view = {
		key: "file-123",
		PollingCoordinator: {
			boost(id, opts) {
				boosts.push({ id, opts });
				return true;
			},
		},
		showExtractReloadNotice() {
			reloadNotices += 1;
		},
	};

	info._boostProcessingPoll();
	assert.equal(boosts.length, 1);
	assert.equal(boosts[0].id, "view:entity:file-123");
	assert.equal(boosts[0].opts.pollAfterMs, 3000);

	// Completed remote options are flagged as metadata changes so reconciler applies them.
	const doc = document.implementation.createHTMLDocument("");
	doc.body.innerHTML = `<form data-widget="FileInfo" data-options='{"extract":{"enabled":true,"complete":true,"status":"Text extracted successfully."}}' data-has-text="true"></form>`;
	assert.equal(info.hasRemoteMetadataChange({ html: doc }), true);

	// Identical remote options return false so clean no-op polls stay skipped.
	const sameDoc = document.implementation.createHTMLDocument("");
	sameDoc.body.innerHTML = `<form data-widget="FileInfo" data-options='{"extract":{"enabled":true,"complete":false,"status":"Extracting text..."}}' data-has-text="false"></form>`;
	assert.equal(info.hasRemoteMetadataChange({ html: sameDoc }), false);

	// Reconciler commit mount triggers showExtractReloadNotice when extraction completes without a #text tab.
	const completedTarget = doc.querySelector("form[data-widget='FileInfo']");
	info.onAfterMountCommit({ target: completedTarget });
	assert.equal(reloadNotices, 1);
	assert.equal(boosts.length, 1);

	// Subsequent commits when extraction was already complete do not re-trigger reload notice.
	info.onAfterMountCommit({ target: completedTarget });
	assert.equal(reloadNotices, 1);

	// Extraction completing with empty text (data-has-text="false") does not prompt reload.
	info.options = {
		extract: { enabled: true, complete: false, status: "Extracting text..." },
	};
	const emptyDoc = document.implementation.createHTMLDocument("");
	emptyDoc.body.innerHTML = `<form data-widget="FileInfo" data-options='{"extract":{"enabled":true,"complete":true,"status":"No text found."}}' data-has-text="false"></form>`;
	info.onAfterMountCommit({
		target: emptyDoc.querySelector("form[data-widget='FileInfo']"),
	});
	assert.equal(reloadNotices, 1);
});
