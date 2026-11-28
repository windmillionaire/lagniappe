import assert from "node:assert/strict";
import { test } from "node:test";
import { createBrowser } from "../utility/js/environment.mjs";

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
		(btn) => btn.textContent === "Run",
	);
	assert.ok(runBtn);
	runBtn.click();
	await new Promise((resolve) => setTimeout(resolve, 10));

	assert.deepEqual(submitted, { quick_text: "short cozy sci-fi" });
	assert.equal(cancelled, false);
	assert.equal(container.hidden, true);
});
