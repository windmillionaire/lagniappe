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

test("test_automation_form_collects_bound_target_and_slug_preview", async (t) => {
	createBrowser(t, {
		html: `
			<form id="auto-form">
				<input data-role="edit-name" value="Morning Check" />
				<textarea data-role="edit-prompt">Review overdue tasks</textarea>
				<input type="radio" name="edit_trigger" data-role="edit-trigger" value="daily" checked />
				<select data-role="edit-time"><option value="08:00" selected>8:00 AM</option></select>
				<select data-role="edit-day"><option value="1" selected>1st</option></select>
				<select data-role="edit-mode"><option value="review" selected>Review</option></select>
				<input type="checkbox" data-role="edit-delivery-notify" checked />
				<div data-role="edit-target-picker">
					<input type="hidden" data-role="edit-target-key" value="flt-1" data-target-name="Overdue (Ops)" />
					<input type="hidden" data-role="edit-target-kind" value="filter" />
					<div data-role="edit-target-pill-host"></div>
					<input type="text" data-role="edit-target-search" />
					<div data-role="edit-target-panel" hidden></div>
				</div>
				<input data-role="edit-slug" data-email-local="ai" data-email-domain="mail.example.test" value="Morning Check!" />
				<code data-role="edit-slug-preview"></code>
			</form>
		`,
	});

	const { collectAutomationPayload, syncAutomationSlugPreview } = await import(
		"../../src/script/shared/automationForm.ts"
	);
	const { setAutomationTargetValue } = await import(
		"../../src/script/shared/automationTargetPicker.ts"
	);

	const form = document.querySelector("#auto-form");
	setAutomationTargetValue(form, "edit-", {
		key: "flt-1",
		kind: "filter",
		name: "Overdue (Ops)",
	});
	const pill = form.querySelector("[data-role='edit-target-pill']");
	assert.ok(pill);
	assert.ok(pill.textContent.includes("Saved filter: Overdue (Ops)"));

	syncAutomationSlugPreview(form, "edit-");
	assert.equal(
		form.querySelector("[data-role='edit-slug-preview']").textContent,
		"ai+morning-check@mail.example.test",
	);

	const payload = collectAutomationPayload(form, "edit-");
	assert.equal(payload.target_kind, "filter");
	assert.equal(payload.target_key, "flt-1");
	assert.equal(payload.slug, "Morning Check!");

	// Clearing pill clears hidden inputs and resets payload target to null.
	form.querySelector("[data-role='edit-target-clear']").click();
	const cleared = collectAutomationPayload(form, "edit-");
	assert.equal(cleared.target_kind, null);
	assert.equal(cleared.target_key, null);
});

test("test_open_ask_ai_modal_submits_scope_calls_onSubmitted_and_allows_clearing_scope", async (t) => {
	createBrowser(t, {
		formData: "native",
		html: `<div id="app"></div>`,
	});
	if (!HTMLDialogElement.prototype.showModal) {
		HTMLDialogElement.prototype.showModal = function showModal() {
			this.open = true;
		};
		HTMLDialogElement.prototype.close = function close() {
			this.open = false;
			this.dispatchEvent(new Event("close"));
		};
	}

	const calls = [];
	const submittedUrls = [];
	const { openAskAiModal } = await esmock.strict(
		"../../src/script/shared/askAiModal.ts",
		{
			"../../src/script/shared/request.ts": {
				request: {
					post: async (route, body) => {
						calls.push({ route, entries: Object.fromEntries(body.entries()) });
						return { ok: true, report_url: "/tools/reports/rep-99" };
					},
				},
			},
		},
	);

	// 1. Submit with scope intact -> closes modal, calls onSubmitted, stays in place.
	const modal1 = openAskAiModal({
		route: "/tools/ai",
		scopeKey: "page-key-42",
		scopeKind: "page",
		scopeName: "Pump Station",
		canCreate: true,
		canAuto: true,
		autoDefault: true,
		onSubmitted: (url) => submittedUrls.push(url),
	});
	assert.ok(modal1.textContent.includes("Ask AI / Create Plan"));
	const pill1 = modal1.querySelector("[data-role='ask-ai-scope-pill']");
	assert.ok(pill1?.classList.contains("lp-filter-chip"));
	assert.ok(pill1?.textContent.includes("Page: Pump Station"));
	const textarea1 = modal1.querySelector("[data-role='ask-ai-instructions']");
	textarea1.value = "Summarize open work";
	modal1
		.querySelector("form")
		.dispatchEvent(new Event("submit", { cancelable: true }));
	await new Promise((resolve) => setTimeout(resolve, 10));
	assert.equal(calls.length, 1);
	assert.equal(calls[0].route, "/tools/ai");
	assert.equal(calls[0].entries.scope_key, "page-key-42");
	assert.equal(calls[0].entries.response_mode, "json");
	assert.equal(calls[0].entries.auto_execute, "true");
	assert.deepEqual(submittedUrls, ["/tools/reports/rep-99"]);
	assert.equal(modal1.isConnected, false);

	// 2. Clear scope pill before submitting -> omits scope_key.
	const modal2 = openAskAiModal({
		route: "/tools/ai",
		scopeKey: "page-key-42",
		scopeKind: "page",
		scopeName: "Pump Station",
		canCreate: false,
		canAuto: false,
		autoDefault: false,
		onSubmitted: (url) => submittedUrls.push(url),
	});
	modal2.querySelector("[data-role='ask-ai-clear-scope']").click();
	assert.equal(modal2.querySelector("[data-role='ask-ai-scope-pill']"), null);
	modal2.querySelector("[data-role='ask-ai-instructions']").value =
		"Global question";
	modal2
		.querySelector("form")
		.dispatchEvent(new Event("submit", { cancelable: true }));
	await new Promise((resolve) => setTimeout(resolve, 10));
	assert.equal(calls.length, 2);
	assert.equal("scope_key" in calls[1].entries, false);
	assert.equal(submittedUrls.length, 2);
});
