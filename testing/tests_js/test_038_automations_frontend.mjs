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

test("test_voice_capture_mime_normalization_and_timer_formatting", async (t) => {
	createBrowser(t);
	const { canonicalAudioMimeType, formatRecordingDuration } = await import(
		"../../src/script/shared/voiceCapture.ts"
	);

	assert.deepEqual(canonicalAudioMimeType("audio/webm;codecs=opus"), {
		mimeType: "audio/webm",
		extension: "webm",
	});
	assert.deepEqual(canonicalAudioMimeType("audio/mp4"), {
		mimeType: "audio/mp4",
		extension: "m4a",
	});
	assert.deepEqual(canonicalAudioMimeType("audio/ogg;codecs=opus"), {
		mimeType: "audio/ogg",
		extension: "ogg",
	});

	assert.equal(formatRecordingDuration(0), "0:00");
	assert.equal(formatRecordingDuration(9), "0:09");
	assert.equal(formatRecordingDuration(75), "1:15");
	assert.equal(formatRecordingDuration(-5), "0:00");
});

test("test_inline_quick_text_capture_submits_and_cleans_up", async (t) => {
	createBrowser(t);
	const { openInlineCapture } = await import(
		"../../src/script/shared/automationCapture.ts"
	);

	const container = document.createElement("div");
	container.hidden = true;
	document.body.appendChild(container);

	let submitted = null;
	let cancelled = false;
	openInlineCapture({
		container,
		inputs: ["text"],
		textPlaceholder: "Genre or mood (optional)",
		nearbyRoute: "/automations/nearby-places",
		directUploadRoute: "/automations/direct-upload",
		onSubmit: async (payload) => {
			submitted = payload;
		},
		onCancel: () => {
			cancelled = true;
		},
	});

	assert.equal(container.hidden, false);
	const input = container.querySelector("input");
	assert.ok(input);
	assert.equal(input.placeholder, "Genre or mood (optional)");
	input.value = "short cozy sci-fi";

	const runBtn = [...container.querySelectorAll("button")].find(
		(btn) =>
			(btn.querySelector("[data-role='text']")?.textContent ??
				btn.textContent) === "Run",
	);
	assert.ok(runBtn);
	runBtn.click();
	await new Promise((resolve) => setTimeout(resolve, 10));

	assert.deepEqual(submitted, { quick_text: "short cozy sci-fi" });
	assert.equal(cancelled, false);
	assert.equal(container.hidden, true);
});

test("test_automation_list_stays_visible_when_empty", async (t) => {
	createBrowser(t, {
		html: `<div id="automations" lp-component>
			<div lp-load data-widget="AutomationList" data-route="/l/get/automations" data-visible="false"></div>
		</div>`,
	});
	const { AutomationList } = await import(
		"../../src/script/widgets/automations.ts"
	);
	const componentElt = document.querySelector("#automations");
	const target = componentElt.querySelector("[data-widget='AutomationList']");
	const component = { elt: componentElt, name: "automations", active: null };
	const list = new AutomationList({
		target,
		name: "AutomationList",
		component,
		view: { addFlash() {} },
	});
	component.active = list;
	await list.init();

	const responseDoc = new DOMParser().parseFromString(
		`<div data-widget="AutomationList" data-visible="false">
			<ul data-role="automation-items">
				<li data-role="empty">No automations yet — use + to create one.</li>
			</ul>
		</div>`,
		"text/html",
	);
	list.updated({ html: responseDoc });
	list.postreconcile();

	assert.equal(list.itemCount, 0);
	assert.equal(list.target.dataset.visible, "true");
	assert.match(list.target.textContent || "", /No automations yet/);
	list.destroy();
});

test("test_automation_form_selects_and_busy_button_preserve_styling", async (t) => {
	createBrowser(t, {
		html: `<form>
			<div data-role="automation-select" lp-select>
				<select name="schedule_time" data-kind="default" data-multiple="false" data-placeholder="Choose time">
					<option value="08:00" selected>8:00 AM</option>
					<option value="09:00">9:00 AM</option>
				</select>
			</div>
			<button type="button" data-role="draft-btn">
				<span data-role="icon" data-visible="true"></span>
				<span data-role="text">Draft Automation</span>
			</button>
		</form>`,
	});
	window.matchMedia = () => ({
		matches: false,
		addEventListener() {},
		removeEventListener() {},
	});
	globalThis.IntersectionObserver = class {
		observe() {}
		disconnect() {}
	};
	const { setActionButtonBusy, syncAutomationSelect } = await import(
		"../../src/script/shared/automationForm.ts"
	);
	const { initAutomationSelects } = await import(
		"../../src/script/shared/automationSelects.ts"
	);

	const form = document.querySelector("form");
	const selects = initAutomationSelects(form);
	assert.equal(selects.length, 1);

	const selectEl = form.querySelector("select");
	const comboInput = form.querySelector("input[role='combobox']");
	assert.ok(comboInput);
	assert.equal(comboInput.placeholder, "8:00 AM");

	syncAutomationSelect(selectEl, "07:15", { formatAsTime: true });
	assert.equal(selectEl.value, "07:15");
	assert.equal(comboInput.placeholder, "7:15 AM");

	const btn = form.querySelector("[data-role='draft-btn']");
	setActionButtonBusy(btn, true, {
		busyText: "Drafting…",
		idleText: "Draft Automation",
		idleIcon: "generate",
	});
	assert.equal(btn.disabled, false);
	assert.equal(btn.getAttribute("aria-busy"), "true");
	assert.equal(
		btn.querySelector("[data-role='text']").textContent,
		"Drafting…",
	);

	setActionButtonBusy(btn, false, {
		busyText: "Drafting…",
		idleText: "Draft Automation",
		idleIcon: "generate",
	});
	assert.equal(btn.disabled, false);
	assert.equal(btn.getAttribute("aria-busy"), "false");
	assert.equal(
		btn.querySelector("[data-role='text']").textContent,
		"Draft Automation",
	);

	for (const box of selects) box.destroy();
});

test("test_location_precision_classification_and_distance_formatting", async (t) => {
	createBrowser(t);
	const { classifyLocationPrecision, formatDistanceMeters } = await import(
		"../../src/script/shared/locationCapture.ts"
	);

	assert.equal(classifyLocationPrecision(12), "precise");
	assert.equal(classifyLocationPrecision(100), "precise");
	assert.equal(classifyLocationPrecision(101), "approximate");
	assert.equal(classifyLocationPrecision(3500), "approximate");
	assert.equal(classifyLocationPrecision(null), "approximate");

	assert.equal(formatDistanceMeters(32), "32 m");
	assert.equal(formatDistanceMeters(999), "999 m");
	assert.equal(formatDistanceMeters(1000), "1.0 km");
	assert.equal(formatDistanceMeters(2450), "2.5 km");
	assert.equal(formatDistanceMeters(15200), "15 km");
	assert.equal(formatDistanceMeters(null), "");
});

test("test_direct_upload_route_does_not_double_suffix", async (t) => {
	createBrowser(t);
	const { directUpload } = await import(
		"../../src/script/shared/directUpload.ts"
	);

	assert.equal(
		directUpload.route("/automations/direct-upload"),
		"/automations/direct-upload",
	);
	assert.equal(
		directUpload.route("/automations"),
		"/automations/direct-upload",
	);
	assert.equal(
		directUpload.route("/tools/ai/direct-upload"),
		"/tools/ai/direct-upload",
	);
});

test("test_nearby_place_picker_refine_search_requeries_with_hint", async (t) => {
	createBrowser(t, { html: '<div id="capture" hidden></div>' });
	const queries = [];
	const { openInlineCapture } = await esmock.strict(
		"../../src/script/shared/automationCapture.ts",
		{
			"../../src/script/shared/locationCapture.ts": {
				captureHighAccuracyLocation: async () => ({
					latitude: 37.8044,
					longitude: -122.2712,
					accuracy: 25,
				}),
				classifyLocationPrecision: () => "precise",
				formatDistanceMeters: (m) => (m == null ? "" : `${Math.round(m)} m`),
				fetchNearbyPlaces: async (_route, _coords, query) => {
					queries.push(query ?? null);
					if (query === "market") {
						return [
							{
								id: "p-2",
								name: "Howden Market",
								address: "1701 Webster St, Oakland, CA",
								primary_type: "Grocery Store",
								distance_m: 18,
								website: "",
								latitude: 37.8045,
								longitude: -122.2711,
							},
						];
					}
					return [
						{
							id: "p-1",
							name: "Wrong Spot A",
							address: "1411 Webster St, Oakland, CA",
							primary_type: "Cafe",
							distance_m: 12,
							website: "",
							latitude: 37.8044,
							longitude: -122.2712,
						},
						{
							id: "p-3",
							name: "Wrong Spot B",
							address: "1415 Webster St, Oakland, CA",
							primary_type: "Restaurant",
							distance_m: 15,
							website: "",
							latitude: 37.8044,
							longitude: -122.2712,
						},
					];
				},
			},
		},
	);

	const container = document.getElementById("capture");
	let submitted = null;
	const handle = openInlineCapture({
		container,
		inputs: ["location"],
		textPlaceholder: "",
		nearbyRoute: "/automations/nearby-places",
		directUploadRoute: "/automations/direct-upload",
		onSubmit: async (payload) => {
			submitted = payload;
		},
		onCancel: () => {},
	});
	t.after(() => handle.cancel());

	await new Promise((resolve) => setTimeout(resolve, 10));
	assert.deepEqual(queries, [null]);

	const toggle = container.querySelector(
		"[data-role='location-search-toggle']",
	);
	assert.ok(toggle);
	toggle.click();

	const input = container.querySelector("[data-role='location-search-input']");
	const form = container.querySelector("[data-role='location-search-form']");
	assert.ok(input && form);
	input.value = "market";
	form.dispatchEvent(new window.Event("submit", { cancelable: true }));

	await new Promise((resolve) => setTimeout(resolve, 10));
	assert.deepEqual(queries, [null, "market"]);
	const refinedBtn = Array.from(container.querySelectorAll("button")).find(
		(btn) => btn.textContent?.includes("Howden Market"),
	);
	assert.ok(refinedBtn);
	refinedBtn.click();

	await new Promise((resolve) => setTimeout(resolve, 10));
	assert.equal(submitted?.place?.name, "Howden Market");
});

test("test_automation_poll_retries_transient_failures_instead_of_reloading_or_leaking", async (t) => {
	createBrowser(t, {
		html: `
			<div id="list">
				<article data-automation-key="auto-1" data-status-route="/automations/auto-1/status" data-status="running">
					<button type="button" data-role="automation-play" aria-busy="true" class="pointer-events-none opacity-50">Run</button>
					<div data-role="automation-header"><span data-role="automation-title">Digest</span></div>
				</article>
			</div>
		`,
	});
	const scheduledCallbacks = [];
	const origSetTimeout = globalThis.setTimeout;
	const origClearTimeout = globalThis.clearTimeout;
	let nextTimerId = 1;
	globalThis.setTimeout = (fn) => {
		const id = nextTimerId++;
		scheduledCallbacks.push({ id, fn });
		return id;
	};
	globalThis.clearTimeout = () => {};
	t.after(() => {
		globalThis.setTimeout = origSetTimeout;
		globalThis.clearTimeout = origClearTimeout;
	});

	let calls = 0;
	const { AutomationList } = await esmock.strict(
		"../../src/script/widgets/automations.ts",
		{
			"../../src/script/shared/request.ts": {
				request: {
					get: async () => {
						calls += 1;
						if (calls === 1) return null;
						return {
							ok: true,
							automation: {
								last_status: "executed",
								last_summary: "Finished after retry",
								enabled: true,
								url: "/reports/r1",
							},
						};
					},
				},
			},
		},
	);

	const widget = Object.create(AutomationList.prototype);
	widget._pollTimers = new Map();
	widget._elapsedTimers = new Map();
	widget._elapsedStarts = new Map();
	const progressStates = [];
	widget._setRowProgress = (_row, running) => {
		progressStates.push(running);
	};
	widget._stopElapsedTimer = () => {};
	widget._renderStatusPill = () => {};
	let feedback = null;
	widget._showRowFeedback = (_row, msg) => {
		feedback = msg;
	};

	const row = document.querySelector("article");
	widget._pollStatus(row);
	assert.equal(scheduledCallbacks.length, 1);

	// First poll gets transient null — schedules retry instead of stalling/leaking.
	await scheduledCallbacks.shift().fn();
	assert.equal(scheduledCallbacks.length, 1);
	assert.equal(feedback, null);

	// Second poll succeeds and finishes cleanly.
	await scheduledCallbacks.shift().fn();
	assert.equal(scheduledCallbacks.length, 0);
	assert.equal(feedback, "Finished after retry");
	assert.equal(progressStates.at(-1), false);
});

test("test_automation_pollers_abort_and_discard_stale_responses_on_retrigger_and_destroy", async (t) => {
	createBrowser(t, {
		html: `
			<div id="automations" lp-component>
				<div data-widget="AutomationList">
					<article data-role="automation-item" data-automation-key="auto-1" data-status-route="/automations/auto-1/status" data-status="running">
						<button type="button" data-role="automation-play" aria-busy="true" class="pointer-events-none opacity-50">Run</button>
						<div data-role="automation-header"><span data-role="automation-title">Digest</span></div>
						<div data-role="automation-progress" hidden>
							<span data-role="automation-phase"></span>
							<span data-role="automation-elapsed"></span>
						</div>
						<div data-role="automation-feedback" hidden>
							<span data-role="automation-feedback-text"></span>
							<a data-role="automation-feedback-link" hidden></a>
						</div>
					</article>
				</div>
			</div>
			<section id="detail-view" data-automation-key="auto-detail" data-status-route="/automations/auto-detail/status" data-status="running">
				<div data-role="detail-error" hidden></div>
				<div data-role="detail-feedback" hidden><span data-role="detail-feedback-text"></span></div>
			</section>
		`,
	});

	const timers = new Map();
	let nextTimerId = 1;
	const origSetTimeout = globalThis.setTimeout;
	const origClearTimeout = globalThis.clearTimeout;
	const origSetInterval = globalThis.setInterval;
	const origClearInterval = globalThis.clearInterval;
	globalThis.setTimeout = (fn) => {
		const id = nextTimerId++;
		timers.set(id, fn);
		return id;
	};
	globalThis.clearTimeout = (id) => {
		timers.delete(id);
	};
	globalThis.setInterval = () => nextTimerId++;
	globalThis.clearInterval = () => {};
	t.after(() => {
		globalThis.setTimeout = origSetTimeout;
		globalThis.clearTimeout = origClearTimeout;
		globalThis.setInterval = origSetInterval;
		globalThis.clearInterval = origClearInterval;
	});

	const pendingRequests = [];
	const mockRequest = {
		get: (route, _params, options) => {
			let resolve;
			const promise = new Promise((done) => {
				resolve = done;
			});
			pendingRequests.push({ route, signal: options?.signal, resolve });
			return promise;
		},
	};

	const { AutomationList } = await esmock.strict(
		"../../src/script/widgets/automations.ts",
		{
			"../../src/script/shared/request.ts": { request: mockRequest },
		},
	);

	// 1) AutomationList._pollStatus invalidates on re-trigger and destroys cleanly.
	const componentElt = document.querySelector("#automations");
	const listTarget = componentElt.querySelector(
		"[data-widget='AutomationList']",
	);
	const list = new AutomationList({
		target: listTarget,
		name: "AutomationList",
		component: { elt: componentElt, name: "automations", active: null },
		view: { addFlash() {} },
	});
	const row = listTarget.querySelector("article");
	const feedbackEvents = [];
	list._showRowFeedback = (_row, msg) => feedbackEvents.push(msg);

	list._pollStatus(row);
	assert.equal(timers.size, 1);
	const [firstListTimerId, firstListTimerFn] = timers.entries().next().value;
	timers.delete(firstListTimerId);
	const firstListPoll = firstListTimerFn();
	assert.equal(pendingRequests.length, 1);
	const listReq1 = pendingRequests[0];
	assert.equal(listReq1.signal?.aborted, false);

	// Re-trigger polling for the same automation key while req 1 is still in flight.
	list._pollStatus(row);
	assert.equal(listReq1.signal?.aborted, true);
	assert.equal(timers.size, 1);

	// Stale response from req 1 must be discarded without updating row or clearing timer 2.
	listReq1.resolve({
		ok: true,
		automation: {
			last_status: "executed",
			last_summary: "Stale completion",
			enabled: true,
			url: "/reports/stale",
		},
	});
	await firstListPoll;
	assert.deepEqual(feedbackEvents, []);
	assert.equal(row.dataset.status, "running");
	assert.equal(timers.size, 1);

	// Start poll 2, then destroy() before req 2 settles.
	const [secondListTimerId, secondListTimerFn] = timers.entries().next().value;
	timers.delete(secondListTimerId);
	const secondListPoll = secondListTimerFn();
	assert.equal(pendingRequests.length, 2);
	const listReq2 = pendingRequests[1];
	assert.equal(listReq2.signal?.aborted, false);

	list.destroy();
	assert.equal(listReq2.signal?.aborted, true);
	assert.equal(list._pollLifecycles.size, 0);
	assert.equal(list._pollTimers.size, 0);

	listReq2.resolve({
		ok: true,
		automation: {
			last_status: "executed",
			last_summary: "Post-destroy completion",
			enabled: true,
			url: "/reports/after-destroy",
		},
	});
	await secondListPoll;
	assert.deepEqual(feedbackEvents, []);
	assert.equal(timers.size, 0);

	// 2) AutomationView._pollUntilSettled invalidates on re-trigger and destroys cleanly.
	class EntityStub {
		constructor(elt) {
			this.elt = elt;
			this._destroyed = false;
		}
		destroy() {
			this._destroyed = true;
		}
	}
	const { default: AutomationView } = await esmock.strict(
		"../../src/script/views/automation.ts",
		{
			"../../src/script/shared/request.ts": { request: mockRequest },
			"../../src/script/views/base/entity.ts": { default: EntityStub },
		},
	);

	const detailElt = document.querySelector("#detail-view");
	const view = new AutomationView(detailElt);
	const bannerCalls = [];
	view._showBanner = (kind, msg) => bannerCalls.push({ kind, msg });

	view._pollUntilSettled();
	assert.equal(timers.size, 1);
	const [firstViewTimerId, firstViewTimerFn] = timers.entries().next().value;
	timers.delete(firstViewTimerId);
	const firstViewPoll = firstViewTimerFn();
	assert.equal(pendingRequests.length, 3);
	const viewReq1 = pendingRequests[2];
	assert.equal(viewReq1.signal?.aborted, false);

	// Re-trigger invalidates and aborts the previous detail poll.
	view._pollUntilSettled();
	assert.equal(viewReq1.signal?.aborted, true);
	assert.equal(timers.size, 1);

	viewReq1.resolve({
		ok: true,
		automation: { last_status: "executed" },
		report_url: "/reports/stale-detail",
	});
	await firstViewPoll;
	assert.equal(sessionStorage.getItem("automation-just-ran:auto-detail"), null);
	assert.deepEqual(bannerCalls, []);
	assert.equal(timers.size, 1);

	// Start second detail poll, then destroy() before it resolves.
	const [secondViewTimerId, secondViewTimerFn] = timers.entries().next().value;
	timers.delete(secondViewTimerId);
	const secondViewPoll = secondViewTimerFn();
	assert.equal(pendingRequests.length, 4);
	const viewReq2 = pendingRequests[3];
	assert.equal(viewReq2.signal?.aborted, false);

	view.destroy();
	assert.equal(viewReq2.signal?.aborted, true);
	assert.equal(view._statusPoll.destroyed, true);
	assert.equal(view._pollTimer, null);

	viewReq2.resolve({
		ok: true,
		automation: { last_status: "failed" },
		report_url: "/reports/post-destroy-detail",
	});
	await secondViewPoll;
	assert.equal(sessionStorage.getItem("automation-just-ran:auto-detail"), null);
	assert.deepEqual(bannerCalls, []);
	assert.equal(timers.size, 0);
});

test("test_automation_form_helpers_support_both_warning_shapes_and_optional_extra_inputs", async (t) => {
	createBrowser(t, {
		html: `
			<div id="edit-form">
				<input data-role="edit-name" />
				<textarea data-role="edit-prompt"></textarea>
				<input type="radio" name="edit-trigger" data-role="edit-trigger" value="manual" checked />
				<input type="radio" name="edit-trigger" data-role="edit-trigger" value="weekly" />
				<input type="radio" name="edit-trigger" data-role="edit-trigger" value="monthly" />
				<div data-role="edit-schedule-fields"></div>
				<div data-role="edit-weekly-fields">
					<input type="checkbox" data-role="edit-weekday" value="1" />
					<input type="checkbox" data-role="edit-weekday" value="5" />
				</div>
				<div data-role="edit-monthly-fields">
					<div data-role="edit-monthly-day-wrap">
						<select data-role="edit-day"><option value="1">1</option><option value="15">15</option></select>
					</div>
					<input type="checkbox" data-role="edit-last-day" />
				</div>
				<select data-role="edit-time"><option value="08:00">8:00 AM</option></select>
				<select data-role="edit-mode"><option value="review">Review</option><option value="execute">Auto</option></select>
				<div data-role="edit-input-fields">
					<input type="checkbox" data-role="edit-input-location" />
					<div data-role="edit-location-note"></div>
					<input type="checkbox" data-role="edit-input-voice" />
					<input type="checkbox" data-role="edit-input-text" />
					<input type="checkbox" data-role="edit-input-image" />
					<input data-role="edit-placeholder" />
				</div>
				<input type="checkbox" data-role="edit-delivery-notify" />
				<input type="checkbox" data-role="edit-delivery-email" />
				<input type="checkbox" data-role="edit-delivery-skip" />
				<ul data-role="detail-revise-warnings" hidden></ul>
			</div>
			<div id="create-form">
				<input data-role="automation-field-name" />
				<textarea data-role="automation-field-prompt"></textarea>
				<input type="radio" name="c-trigger" data-role="automation-field-trigger" value="manual" checked />
				<input type="radio" name="c-trigger" data-role="automation-field-trigger" value="monthly" />
				<div data-role="automation-field-schedule-fields"></div>
				<div data-role="automation-field-weekly-fields"></div>
				<div data-role="automation-field-monthly-fields">
					<div data-role="automation-field-monthly-day-wrap">
						<select data-role="automation-field-day"><option value="1">1</option></select>
					</div>
					<input type="checkbox" data-role="automation-field-last-day" />
				</div>
				<select data-role="automation-field-time"><option value="08:00">8:00 AM</option></select>
				<select data-role="automation-field-mode"><option value="review">Review</option></select>
				<div data-role="automation-field-input-fields">
					<input type="checkbox" data-role="automation-field-input-location" />
					<div data-role="automation-field-location-note"></div>
					<input type="checkbox" data-role="automation-field-input-voice" />
					<input type="checkbox" data-role="automation-field-input-text" />
					<input type="checkbox" data-role="automation-field-input-image" />
					<input data-role="automation-field-placeholder" />
				</div>
				<input type="checkbox" data-role="automation-field-delivery-notify" />
				<input type="checkbox" data-role="automation-field-delivery-email" />
				<input type="checkbox" data-role="automation-field-delivery-skip" />
				<div data-role="automation-unsupported" hidden>
					<ul data-role="automation-unsupported-list"></ul>
				</div>
			</div>
		`,
	});

	const { applyAutomationDraft, collectAutomationPayload } = await import(
		"../../src/script/shared/automationForm.ts"
	);

	// 1. Detail edit shape: single warning list toggle, no keep_voice_file key.
	const editRoot = document.getElementById("edit-form");
	applyAutomationDraft(
		editRoot,
		"edit-",
		{
			name: "Weekly Review",
			prompt: "Summarize updates",
			trigger: "weekly",
			schedule: { time: "09:30", weekdays: [1, 5], day_of_month: 15 },
			inputs: { types: ["text"], text_placeholder: "Notes" },
			execution_mode: "execute",
			delivery: { notify: false, email_self: true, skip_if_empty: true },
			unsupported_requests: ["Slack integration"],
		},
		{ listRole: "detail-revise-warnings" },
	);
	assert.equal(
		editRoot.querySelector("[data-role='edit-weekly-fields']").hidden,
		false,
	);
	assert.equal(
		editRoot.querySelector("[data-role='edit-input-fields']").hidden,
		true,
	);
	const editWarnings = editRoot.querySelector(
		"[data-role='detail-revise-warnings']",
	);
	assert.equal(editWarnings.hidden, false);
	assert.equal(editWarnings.querySelectorAll("li").length, 1);

	const editPayload = collectAutomationPayload(editRoot, "edit-");
	assert.equal("keep_voice_file" in editPayload.inputs, false);
	assert.deepEqual(editPayload.schedule.weekdays, [1, 5]);
	assert.equal(editPayload.schedule.time, "09:30");
	assert.equal(editPayload.execution_mode, "execute");
	assert.deepEqual(editPayload.delivery, {
		notify: false,
		email_self: true,
		skip_if_empty: true,
	});

	// 2. Create shape: wrapper + list warning toggle and extraInputs keep_voice_file.
	const createRoot = document.getElementById("create-form");
	applyAutomationDraft(
		createRoot,
		"automation-field-",
		{
			name: "Field Voice Log",
			prompt: "Log observations",
			trigger: "manual",
			schedule: { last_day_of_month: true },
			inputs: {
				types: ["voice", "location", "image"],
				text_placeholder: "",
				keep_voice_file: true,
			},
			execution_mode: "review",
			delivery: { notify: true },
			unsupported_requests: ["SMS alerts"],
		},
		{
			wrapRole: "automation-unsupported",
			listRole: "automation-unsupported-list",
		},
	);
	assert.equal(
		createRoot.querySelector("[data-role='automation-unsupported']").hidden,
		false,
	);
	assert.equal(
		createRoot.querySelectorAll("[data-role='automation-unsupported-list'] li")
			.length,
		1,
	);
	assert.equal(
		createRoot.querySelector("[data-role='automation-field-location-note']")
			.hidden,
		false,
	);
	const createPayload = collectAutomationPayload(
		createRoot,
		"automation-field-",
		{ keep_voice_file: true },
	);
	assert.equal(createPayload.inputs.keep_voice_file, true);
	assert.deepEqual(createPayload.inputs.types, ["location", "voice", "image"]);
});

test("test_image_capture_helpers_validate_and_format_files", async (t) => {
	createBrowser(t);
	const {
		AUTOMATION_IMAGE_MAX_BYTES,
		formatImageFileSize,
		isImageFile,
		normalizeImageFile,
		validateAutomationImageFile,
	} = await import("../../src/script/shared/imageCapture.ts");

	const png = new window.File([new Uint8Array([1, 2, 3])], "shot.png", {
		type: "image/png",
	});
	assert.equal(isImageFile(png), true);
	assert.equal(validateAutomationImageFile(png), null);
	assert.equal(formatImageFileSize(512), "512 B");
	assert.equal(formatImageFileSize(2048), "2 KB");
	assert.equal(formatImageFileSize(2.5 * 1024 * 1024), "2.5 MB");

	const pdf = new window.File([new Uint8Array([1, 2])], "doc.pdf", {
		type: "application/pdf",
	});
	assert.equal(isImageFile(pdf), false);
	assert.match(validateAutomationImageFile(pdf) || "", /Only image files/);

	const emptyImg = new window.File([], "empty.png", { type: "image/png" });
	assert.match(validateAutomationImageFile(emptyImg) || "", /empty/);

	const hugeImg = {
		name: "huge.png",
		type: "image/png",
		size: AUTOMATION_IMAGE_MAX_BYTES + 1,
	};
	assert.match(validateAutomationImageFile(hugeImg) || "", /too large/);

	const unnamedBlob = new window.Blob([new Uint8Array([9, 8])], {
		type: "image/webp",
	});
	const normalized = normalizeImageFile(unnamedBlob, "image/webp");
	assert.match(normalized.name, /^image-\d+\.webp$/);
	assert.equal(normalized.type, "image/webp");
});

test("test_inline_image_capture_requires_image_supports_paste_and_uploads", async (t) => {
	createBrowser(t, { html: '<div id="capture" hidden></div>' });
	const uploadedFiles = [];
	const revokedUrls = [];
	const origCreateUrl = URL.createObjectURL;
	const origRevokeUrl = URL.revokeObjectURL;
	URL.createObjectURL = () => "blob:preview-1";
	URL.revokeObjectURL = (url) => {
		revokedUrls.push(url);
	};
	t.after(() => {
		URL.createObjectURL = origCreateUrl;
		URL.revokeObjectURL = origRevokeUrl;
	});

	const { openInlineCapture } = await esmock.strict(
		"../../src/script/shared/automationCapture.ts",
		{
			"../../src/script/shared/imageCapture.ts": {
				...(await import("../../src/script/shared/imageCapture.ts")),
				uploadAutomationImageFile: async (_route, file) => {
					uploadedFiles.push(file.name);
					return {
						token: "tok-img-1",
						input_name: "automation-image",
						filename: file.name,
						content_type: file.type,
						size: file.size,
					};
				},
			},
		},
	);

	const container = document.getElementById("capture");
	let submitted = null;
	const handle = openInlineCapture({
		container,
		inputs: ["image", "text"],
		textPlaceholder: "Task details",
		nearbyRoute: "/automations/nearby-places",
		directUploadRoute: "/automations/direct-upload",
		onSubmit: async (payload) => {
			submitted = payload;
		},
		onCancel: () => {},
	});
	t.after(() => handle.cancel());

	const runBtn = container.querySelector("[data-role='capture-run']");
	const cameraBtn = container.querySelector("[data-role='image-camera']");
	const chooseBtn = container.querySelector("[data-role='image-choose']");
	const pasteBtn = container.querySelector("[data-role='image-paste']");
	const fileInput = container.querySelector("[data-role='image-file-input']");
	const cameraInput = container.querySelector(
		"[data-role='image-camera-input']",
	);
	assert.ok(
		runBtn && cameraBtn && chooseBtn && pasteBtn && fileInput && cameraInput,
	);
	assert.equal(
		cameraBtn.querySelector(":scope > span:last-child")?.textContent,
		"Camera",
	);
	assert.equal(
		cameraBtn.querySelector(".icon-glyph")?.textContent,
		"photo_camera",
	);
	assert.equal(cameraBtn.classList.contains("hidden"), true);
	assert.equal(
		cameraBtn.classList.contains("pointer-coarse:inline-flex"),
		true,
	);
	assert.equal(
		chooseBtn.querySelector(":scope > span:last-child")?.textContent,
		"Choose",
	);
	assert.equal(
		pasteBtn.querySelector(":scope > span:last-child")?.textContent,
		"Paste",
	);
	assert.equal(fileInput.getAttribute("accept"), "image/*");
	assert.equal(fileInput.hasAttribute("capture"), false);
	assert.equal(cameraInput.getAttribute("accept"), "image/*");
	assert.equal(cameraInput.getAttribute("capture"), "environment");
	assert.equal(runBtn.disabled, true);

	// Camera button triggers the capture="environment" file input and applies the photo.
	let cameraInputClicks = 0;
	cameraInput.click = () => {
		cameraInputClicks += 1;
	};
	cameraBtn.click();
	assert.equal(cameraInputClicks, 1);

	const cameraPhoto = new window.File(
		[new Uint8Array([9, 8, 7])],
		"painting.jpg",
		{ type: "image/jpeg" },
	);
	Object.defineProperty(cameraInput, "files", {
		value: [cameraPhoto],
		configurable: true,
	});
	cameraInput.dispatchEvent(new window.Event("change"));
	assert.equal(runBtn.disabled, false);
	assert.equal(
		container.querySelector("[data-role='image-filename']")?.textContent,
		"painting.jpg",
	);
	container.querySelector("[data-role='image-remove']").click();
	assert.equal(runBtn.disabled, true);
	assert.deepEqual(revokedUrls, ["blob:preview-1"]);

	// Paste screenshot via document paste event.
	const screenshot = new window.File(
		[new Uint8Array([1, 2, 3, 4])],
		"bug.png",
		{
			type: "image/png",
		},
	);
	const pasteEvent = new window.Event("paste", {
		bubbles: true,
		cancelable: true,
	});
	Object.defineProperty(pasteEvent, "clipboardData", {
		value: { files: [screenshot], items: [] },
	});
	document.dispatchEvent(pasteEvent);

	assert.equal(pasteEvent.defaultPrevented, true);
	assert.equal(runBtn.disabled, false);
	assert.equal(
		container.querySelector("[data-role='image-filename']")?.textContent,
		"bug.png",
	);
	assert.equal(
		container.querySelector("[data-role='image-preview']")?.getAttribute("src"),
		"blob:preview-1",
	);

	// Removing image disables Run again and revokes preview URL.
	container.querySelector("[data-role='image-remove']").click();
	assert.equal(runBtn.disabled, true);
	assert.deepEqual(revokedUrls, ["blob:preview-1", "blob:preview-1"]);

	// Re-paste image, fill text, and submit.
	const pasteEvent2 = new window.Event("paste", {
		bubbles: true,
		cancelable: true,
	});
	Object.defineProperty(pasteEvent2, "clipboardData", {
		value: { files: [screenshot], items: [] },
	});
	document.dispatchEvent(pasteEvent2);
	const textInput = container.querySelector("input[type='text']");
	textInput.value = "Attach to header bug";

	runBtn.click();
	await new Promise((resolve) => setTimeout(resolve, 10));

	assert.deepEqual(uploadedFiles, ["bug.png"]);
	assert.equal(submitted?.quick_text, "Attach to header bug");
	assert.equal(submitted?.upload_manifest?.length, 1);
	assert.equal(submitted?.upload_manifest?.[0]?.input_name, "automation-image");
	assert.equal(container.hidden, true);
});

test("test_inline_image_plus_voice_uses_explicit_record_and_uploads_both", async (t) => {
	createBrowser(t, { html: '<div id="capture" hidden></div>' });
	let recordingStarts = 0;
	let stopCalls = 0;
	const voiceBlobFile = new window.File(
		[new Uint8Array([5, 6, 7])],
		"voice-note-1.webm",
		{ type: "audio/webm" },
	);

	const { openInlineCapture } = await esmock.strict(
		"../../src/script/shared/automationCapture.ts",
		{
			"../../src/script/shared/voiceCapture.ts": {
				formatRecordingDuration: (secs) => `0:${String(secs).padStart(2, "0")}`,
				startVoiceRecording: async ({ onTick }) => {
					recordingStarts += 1;
					onTick?.(4);
					return {
						stop: async () => {
							stopCalls += 1;
							return voiceBlobFile;
						},
						cancel: () => {},
					};
				},
				uploadVoiceFile: async (_route, file) => ({
					token: "tok-voice-1",
					input_name: "voice-note",
					filename: file.name,
					content_type: file.type,
					size: file.size,
				}),
			},
			"../../src/script/shared/imageCapture.ts": {
				...(await import("../../src/script/shared/imageCapture.ts")),
				uploadAutomationImageFile: async (_route, file) => ({
					token: "tok-img-2",
					input_name: "automation-image",
					filename: file.name,
					content_type: file.type,
					size: file.size,
				}),
			},
		},
	);

	const container = document.getElementById("capture");
	let submitted = null;
	const handle = openInlineCapture({
		container,
		inputs: ["image", "voice"],
		textPlaceholder: "",
		nearbyRoute: "/automations/nearby-places",
		directUploadRoute: "/automations/direct-upload",
		onSubmit: async (payload) => {
			submitted = payload;
		},
		onCancel: () => {},
	});
	t.after(() => handle.cancel());

	// Mic does NOT auto-start when Image is also enabled.
	assert.equal(recordingStarts, 0);
	const recordBtn = container.querySelector("[data-role='voice-record']");
	const runBtn = container.querySelector("[data-role='capture-run']");
	assert.ok(recordBtn && runBtn);
	assert.equal(runBtn.disabled, true);

	// Paste an image, then explicitly record and stop voice.
	const photo = new window.File([new Uint8Array([1, 2])], "museum.jpg", {
		type: "image/jpeg",
	});
	const pasteEvent = new window.Event("paste", {
		bubbles: true,
		cancelable: true,
	});
	Object.defineProperty(pasteEvent, "clipboardData", {
		value: { files: [photo], items: [] },
	});
	document.dispatchEvent(pasteEvent);
	assert.equal(runBtn.disabled, false);

	recordBtn.click();
	await new Promise((resolve) => setTimeout(resolve, 10));
	assert.equal(recordingStarts, 1);

	const stopBtn = container.querySelector("[data-role='voice-stop']");
	assert.ok(stopBtn);
	stopBtn.click();
	await new Promise((resolve) => setTimeout(resolve, 10));
	assert.equal(stopCalls, 1);
	assert.match(
		container.querySelector("[data-role='voice-recorded-label']")
			?.textContent || "",
		/Voice recorded/,
	);

	runBtn.click();
	await new Promise((resolve) => setTimeout(resolve, 10));

	assert.deepEqual(
		submitted?.upload_manifest?.map((item) => item.input_name),
		["voice-note", "automation-image"],
	);
});

test("test_automation_clear_history_modal_matches_delete_layout", async (t) => {
	createBrowser(t, { html: "<div></div>" });
	const { default: AutomationView } = await import(
		"../../src/script/views/automation.ts"
	);

	const view = Object.create(AutomationView.prototype);
	const modalPromise = view._confirmClearHistory();
	const dialog = document.querySelector(
		"dialog[data-role='confirm-clear-history']",
	);
	assert.ok(dialog);
	assert.ok(dialog.querySelector("h2 span[data-icon='error']"));
	const closeBtn = dialog.querySelector("button[lp-control='close']");
	assert.equal(closeBtn?.textContent, "Cancel");
	assert.ok(dialog.querySelector(".bg-delete-bg.border-delete-light"));
	const confirmBtn = dialog.querySelector(
		"button[data-role='confirm-clear-history-submit']",
	);
	assert.equal(confirmBtn?.dataset.kind, "delete");
	closeBtn.click();
	assert.equal(await modalPromise, false);
});

test("test_automation_polling_uses_polling_coordinator_and_updates_dom_without_reload", async (t) => {
	createBrowser(t, {
		html: `
			<div lp-view data-kind="automation" data-automation-key="auto-1"
			     data-update-route="/automations/auto-1"
			     data-history-route="/automations/auto-1/history"
			     data-status-route="/automations/auto-1/status"
			     data-enabled="true" data-status="running"
			     data-operation-key="op-99" data-operation-revision="2">
				<button type="button" data-automation-action="toggle-enabled">
					<span class="icon"></span><span>Pause schedule</span>
				</button>
				<span data-role="automation-enabled-pill">Active</span>
				<span data-role="detail-running" hidden><span data-role="detail-running-label">Running</span></span>
				<div data-role="detail-history-empty" hidden></div>
				<button type="button" data-role="detail-clear-history"><span data-role="clear-label">Clear run history</span></button>
				<ul data-role="detail-run-list">
					<li data-role="detail-run-item">Run 1</li>
				</ul>
			</div>
		`,
	});

	const postCalls = [];
	const deleteCalls = [];
	const subscriptions = [];
	let unsubscribed = 0;

	class FakeEntity {
		constructor(elt) {
			this.elt = elt;
			this._destroyed = false;
			this.PollingCoordinator = {
				subscribe: (descriptor, options) => {
					subscriptions.push({ descriptor, options });
					return () => {
						unsubscribed += 1;
					};
				},
			};
		}
		hasUnsavedChanges() {
			return false;
		}
		destroy() {
			this._destroyed = true;
		}
	}

	const { default: AutomationView } = await esmock.strict(
		"../../src/script/views/automation.ts",
		{
			"../../src/script/views/base/entity.ts": { default: FakeEntity },
			"../../src/script/shared/request.ts": {
				request: {
					post: async (route, payload) => {
						postCalls.push({ route, payload });
						return { ok: true, automation: { enabled: payload.enabled } };
					},
					delete: async (route) => {
						deleteCalls.push(route);
						return { ok: true };
					},
					get: async () => ({
						ok: true,
						automation: { last_status: "running" },
					}),
				},
			},
		},
	);

	const root = document.querySelector("[lp-view]");
	const view = new AutomationView(root);
	const toasts = [];
	view.showToast = (opts) => {
		toasts.push(opts);
		return Promise.resolve(null);
	};
	view._confirmClearHistory = async () => true;

	assert.equal(view.hasUnsavedChanges(), false);
	view._dirty = true;
	assert.equal(view.hasUnsavedChanges(), true);

	await view._toggleEnabled();
	assert.equal(postCalls.length, 1);
	assert.equal(root.dataset.enabled, "false");
	assert.equal(
		root.querySelector("[data-role='automation-enabled-pill']").textContent,
		"Paused",
	);
	assert.equal(
		root.querySelector(
			"[data-automation-action='toggle-enabled'] > span:last-child",
		).textContent,
		"Resume schedule",
	);
	assert.equal(toasts.at(-1).message, "Schedule paused.");

	await view._clearHistory();
	assert.equal(deleteCalls.length, 1);
	assert.equal(
		root.querySelectorAll("[data-role='detail-run-item']").length,
		0,
	);
	assert.equal(
		root.querySelector("[data-role='detail-history-empty']").hidden,
		false,
	);
	assert.equal(
		root.querySelector("[data-role='detail-clear-history']").hidden,
		true,
	);
	assert.equal(toasts.at(-1).message, "Run history cleared.");

	view._pollUntilSettled();
	assert.equal(subscriptions.length, 1);
	assert.deepEqual(subscriptions[0].descriptor, {
		id: "automation-op:op-99",
		type: "operation",
		key: "op-99",
		revision: 2,
	});
	await subscriptions[0].options.onResult({
		status: "changed",
		payload: { phase_label: "Drafting summary", elapsed_seconds: 12 },
	});
	assert.ok(
		root
			.querySelector("[data-role='detail-running-label']")
			.textContent.includes("Drafting summary"),
	);
	view.destroy();
	assert.equal(unsubscribed, 1);
});

test("test_automation_list_subscribes_to_polling_coordinator_and_settles_in_place", async (t) => {
	createBrowser(t, {
		html: `
			<div id="automations">
				<div data-widget="AutomationList">
					<ul data-role="automation-items">
						<li data-role="automation-item"
						    data-automation-key="auto-2"
						    data-status="running"
						    data-operation-key="op-22"
						    data-operation-revision="1"
						    data-status-route="/automations/auto-2/status">
							<div data-role="automation-header">
								<span data-role="automation-status-pill">Running</span>
							</div>
							<button type="button" data-role="automation-play" aria-busy="true"></button>
							<div data-role="automation-progress">
								<span data-role="automation-phase"></span>
								<span data-role="automation-elapsed"></span>
							</div>
							<div data-role="automation-feedback" hidden>
								<span data-role="automation-feedback-text"></span>
								<a data-role="automation-feedback-link"></a>
							</div>
						</li>
					</ul>
				</div>
			</div>
		`,
	});

	const subscriptions = [];
	let unsubscribed = 0;
	const statusGets = [];

	const { AutomationList } = await esmock.strict(
		"../../src/script/widgets/automations.ts",
		{
			"../../src/script/shared/request.ts": {
				request: {
					get: async (route) => {
						statusGets.push(route);
						return {
							ok: true,
							report_url: "/reports/r-22",
							automation: {
								key: "auto-2",
								name: "Daily digest",
								last_status: "executed",
								last_summary: "Digest complete.",
								enabled: true,
								url: "/automations/auto-2",
							},
						};
					},
				},
			},
		},
	);

	const compElt = document.getElementById("automations");
	const list = new AutomationList({
		target: compElt.querySelector("[data-widget='AutomationList']"),
		name: "AutomationList",
		component: { elt: compElt, name: "automations", active: null },
		view: {
			addFlash() {},
			PollingCoordinator: {
				subscribe(descriptor, options) {
					subscriptions.push({ descriptor, options });
					return () => {
						unsubscribed += 1;
					};
				},
			},
		},
	});
	const row = compElt.querySelector("[data-role='automation-item']");
	list._pollStatus(row);

	assert.equal(subscriptions.length, 1);
	assert.deepEqual(subscriptions[0].descriptor, {
		id: "automation-op:op-22",
		type: "operation",
		key: "op-22",
		revision: 1,
	});

	await subscriptions[0].options.onResult({
		status: "changed",
		payload: { phase_label: "Collecting tasks", elapsed_seconds: 8 },
	});
	assert.equal(statusGets.length, 0);
	assert.equal(
		row.querySelector("[data-role='automation-phase']").textContent,
		"Collecting tasks",
	);

	await subscriptions[0].options.onResult({
		status: "changed",
		payload: { phase_label: "Done", terminal: true },
	});
	assert.equal(unsubscribed, 1);
	assert.deepEqual(statusGets, ["/automations/auto-2/status"]);
	assert.equal(row.dataset.status, "executed");
	assert.equal(
		row.querySelector("[data-role='automation-feedback-text']").textContent,
		"Digest complete.",
	);
	list.destroy();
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

	form.querySelector("[data-role='edit-target-clear']").click();
	const cleared = collectAutomationPayload(form, "edit-");
	assert.equal(cleared.target_kind, null);
	assert.equal(cleared.target_key, null);
});

test("test_automation_list_on_after_swap_cleans_timers_and_handles_404_delete_load", async (t) => {
	createBrowser(t, {
		html: `<div id="automations" lp-component>
			<div data-widget="AutomationList" data-route="/l/get/automations" data-visible="true">
				<ul data-role="automation-items">
					<li lp-entity data-kind="automation" data-key="auto-keep" data-role="automation-item" data-automation-key="auto-keep" data-status="idle"></li>
				</ul>
			</div>
		</div>`,
	});
	const { AutomationList } = await import(
		"../../src/script/widgets/automations.ts"
	);
	const compElt = document.querySelector("#automations");
	const target = compElt.querySelector("[data-widget='AutomationList']");
	let refreshCalls = 0;
	const component = { elt: compElt, name: "automations", active: null };
	const list = new AutomationList({
		target,
		name: "AutomationList",
		component,
		view: {
			addFlash() {},
			async _refreshHomeWidget() {
				refreshCalls += 1;
				return true;
			},
		},
	});
	component.active = list;

	let destroyedLifecycle = false;
	const clearedTimeouts = [];
	const clearedIntervals = [];
	const origClearTimeout = globalThis.clearTimeout;
	const origClearInterval = globalThis.clearInterval;
	globalThis.clearTimeout = (id) => clearedTimeouts.push(id);
	globalThis.clearInterval = (id) => clearedIntervals.push(id);
	t.after(() => {
		globalThis.clearTimeout = origClearTimeout;
		globalThis.clearInterval = origClearInterval;
	});

	list._pollTimers.set("auto-gone", 101);
	list._elapsedTimers.set("auto-gone", 202);
	list._pollLifecycles.set("auto-gone", {
		destroy() {
			destroyedLifecycle = true;
		},
	});
	list._runStartedAt.set("auto-gone", 1000);
	list._runStartedAt.set("auto-keep", 2000);
	list._recentFeedback.set("auto-gone", { text: "old" });
	list._recentFeedback.set("auto-keep", { text: "keep" });

	list.onAfterSwap();

	assert.deepEqual(clearedTimeouts, [101]);
	assert.deepEqual(clearedIntervals, [202]);
	assert.equal(destroyedLifecycle, true);
	assert.equal(list._pollTimers.size, 0);
	assert.equal(list._elapsedTimers.size, 0);
	assert.equal(list._pollLifecycles.size, 0);
	assert.equal(list._runStartedAt.has("auto-gone"), false);
	assert.equal(list._runStartedAt.has("auto-keep"), true);
	assert.equal(list._recentFeedback.has("auto-gone"), false);
	assert.equal(list._recentFeedback.has("auto-keep"), true);

	await list.onDeleteLoadError(500);
	assert.equal(refreshCalls, 0);
	await list.onDeleteLoadError(404);
	assert.equal(refreshCalls, 1);

	list.destroy();
});
