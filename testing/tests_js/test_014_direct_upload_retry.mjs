import assert from "node:assert/strict";
import { test } from "node:test";
import esmock from "esmock";
import { createBrowser } from "../utility/js/environment.mjs";

test("test_dropzone_renders_file_labels_as_text", async (t) => {
	createBrowser(t);
	const { uploadElement } = await import("../../src/script/elements/upload.ts");
	const dropzone = uploadElement.dropzone({});
	const label = dropzone.element.querySelector("p");
	const filename = "Budget <draft> & notes.pdf";
	dropzone.setText(filename);
	assert.equal(label.textContent, filename);
	assert.equal(label.children.length, 0);
	const spinner = document.createElement("span");
	dropzone.setContent(spinner, " Uploading...");
	assert.equal(label.firstChild, spinner);
	assert.equal(label.textContent, " Uploading...");
});

const cloneHeaders = (headers) =>
	headers instanceof Headers
		? Object.fromEntries(headers.entries())
		: { ...(headers || {}) };

async function setupDirectUpload(t) {
	createBrowser(t, { formData: "native", url: "https://app.example.test/" });
	const fetchCalls = [];
	const progress = [];
	let post = async () => ({ ok: true });
	const fetchImpl = async (_url, config = {}) => {
		const headers = cloneHeaders(config.headers);
		fetchCalls.push({
			body: config.body,
			headers,
			method: config.method || "GET",
		});
		const contentRange = headers["Content-Range"];
		if (contentRange === "bytes 0-3/12") {
			return new Response("", {
				status: 308,
				headers: { Range: "bytes=0-3" },
			});
		}
		if (contentRange === "bytes 4-7/12") {
			throw new TypeError("connection termination");
		}
		if (contentRange === "bytes */12") {
			return new Response("", {
				status: 308,
				headers: { Range: "bytes=0-7" },
			});
		}
		if (contentRange === "bytes 8-11/12") {
			return new Response(
				JSON.stringify({ generation: "3", name: "tmp/uploads/file.txt" }),
				{
					status: 200,
					headers: { "Content-Type": "application/json" },
				},
			);
		}
		throw new Error(`Unexpected upload request: ${contentRange}`);
	};
	t.mock.method(globalThis, "fetch", fetchImpl);
	t.mock.method(window, "fetch", fetchImpl);
	const { directUpload } = await esmock.strict(
		"../../src/script/shared/directUpload.ts",
		{
			"../../src/script/shared/request.ts": {
				request: {
					post: (...args) => post(...args),
				},
			},
		},
	);
	return {
		directUpload,
		fetchCalls,
		progress,
		setPost(callback) {
			post = callback;
		},
	};
}

async function setupBaseUpload(t) {
	createBrowser(t, { formData: "native", url: "https://app.example.test/" });
	const errors = [];
	const directUpload = {};
	const { BaseUpload } = await esmock.strict(
		"../../src/script/elements/base/baseUpload.ts",
		{
			"../../src/script/forms/controller.ts": {
				FormController: class {},
			},
			"../../src/script/shared/directUpload.ts": { directUpload },
			"../../src/script/elements/upload.ts": { uploadElement: {} },
		},
	);
	return { BaseUpload, directUpload, errors };
}

test("test_direct_upload_resumes_after_network_reset", async (t) => {
	const context = await setupDirectUpload(t);
	const file = new File(["abcdefghijkl"], "file.txt", { type: "text/plain" });
	const metadata = await context.directUpload.upload({
		file,
		sessionUrl: "https://storage.example.test/session",
		chunkSize: 4,
		retryDelay: 0,
		onProgress: (loaded, total) => context.progress.push([loaded, total]),
	});
	assert.deepEqual(
		context.fetchCalls.map((call) => call.headers["Content-Range"]),
		["bytes 0-3/12", "bytes 4-7/12", "bytes */12", "bytes 8-11/12"],
	);
	assert.deepEqual(metadata, {
		generation: "3",
		name: "tmp/uploads/file.txt",
	});
	assert.deepEqual(
		context.progress.map(([loaded]) => loaded),
		[4, 8, 12],
	);
});

test("test_builder_direct_upload_failure_preserves_owner_page", async (t) => {
	const context = await setupDirectUpload(t);
	context.setPost(async (route, _body, options) => {
		assert.equal(route, "/forms/draft/update/direct-upload");
		assert.equal(options.replaceErrorPage, false);
		return { ok: false, error: "Editing permission changed" };
	});
	await assert.rejects(
		context.directUpload.createSession({
			route: "/forms/draft/update",
			inputName: "draft-image-local",
			replaceErrorPage: false,
			file: new File(["image"], "image.png", { type: "image/png" }),
		}),
		/Editing permission changed/,
	);
});

test("test_single_file_keeps_compatibility_multipart_fallback", async (t) => {
	const { BaseUpload, directUpload, errors } = await setupBaseUpload(t);
	const file = new File(["one"], "one.txt", { type: "text/plain" });
	const instance = new BaseUpload({});
	instance.inputName = "upload";
	instance.route = "/files/upload";
	instance.fileInput = { element: { files: [file] } };
	instance.showError = (message) => errors.push(message);
	directUpload.createSession = async () => {
		throw new Error("session unavailable");
	};
	assert.equal(await instance.prepareSubmit(), true);
	assert.deepEqual(errors, []);
	assert.deepEqual(instance.directUploads, []);
});

test("test_directory_drop_is_rejected_before_file_processing", async (t) => {
	const { BaseUpload, errors } = await setupBaseUpload(t);
	let dropHandler;
	const instance = new BaseUpload({});
	instance.dropzone = {
		element: {
			addEventListener(name, handler) {
				if (name === "drop") dropHandler = handler;
			},
		},
	};
	instance.showError = (message) => errors.push(message);
	let processed = false;
	instance._processNewFiles = async () => {
		processed = true;
	};
	instance._initDropZone();
	await dropHandler({
		preventDefault() {},
		dataTransfer: {
			files: [{ name: "documents", size: 0, type: "" }],
			items: [
				{
					kind: "file",
					webkitGetAsEntry: () => ({ isDirectory: true }),
				},
			],
		},
	});
	assert.equal(processed, false);
	assert.deepEqual(errors, ["Only individual files are supported"]);
});

test("test_file_drop_survives_async_directory_check", async (t) => {
	const { BaseUpload } = await setupBaseUpload(t);
	let dropHandler;
	const instance = new BaseUpload({});
	instance.dropzone = {
		element: {
			addEventListener(name, handler) {
				if (name === "drop") dropHandler = handler;
			},
		},
	};
	const received = [];
	instance._processNewFiles = async (files) => received.push(...files);
	instance._initDropZone();
	const file = new File(["evidence"], "evidence.txt", { type: "text/plain" });
	let reads = 0;
	await dropHandler({
		preventDefault() {},
		dataTransfer: {
			get files() {
				return reads++ === 0 ? [file] : [];
			},
			items: [
				{
					kind: "file",
					async getAsFileSystemHandle() {
						return { kind: "file" };
					},
				},
			],
		},
	});
	assert.deepEqual(received, [file]);
});

test("test_large_multi_file_retry_preserves_completed_direct_uploads", async (t) => {
	const { BaseUpload, directUpload, errors } = await setupBaseUpload(t);
	const files = Array.from(
		{ length: 6 },
		(_, index) =>
			new File([`file-${index}`], `file-${index}.txt`, {
				type: "text/plain",
				lastModified: index + 1,
			}),
	);
	const instance = new BaseUpload({});
	instance.inputName = "tool-files";
	instance.route = "/tools/organize";
	instance.fileInput = { element: { files } };
	instance.showError = (message) => errors.push(message);
	let sessionCalls = 0;
	let uploadCalls = 0;
	let failThird = true;
	directUpload.createSession = async ({ file }) => {
		sessionCalls += 1;
		return {
			chunk_size: 8,
			session_url: `https://storage.example.test/${file.name}`,
			token: `token:${file.name}`,
		};
	};
	directUpload.upload = async ({ file }) => {
		uploadCalls += 1;
		if (failThird && file.name === "file-2.txt") {
			throw new Error("temporary upload failure");
		}
		return {
			generation: `${uploadCalls}`,
			name: `tmp/uploads/${file.name}`,
		};
	};
	assert.equal(await instance.prepareSubmit(), false);
	assert.equal(instance.directUploads.length, 2);
	assert.match(errors[0], /file-2\.txt/);
	failThird = false;
	assert.equal(await instance.prepareSubmit(), true);
	assert.equal(instance.directUploads.length, 6);
	assert.equal(sessionCalls, 7);
	const submitted = new Map([["tool-files", "multipart"]]);
	const data = {
		delete: (key) => submitted.delete(key),
		set: (key, value) => submitted.set(key, value),
	};
	instance.applyDirectUploads(data);
	const records = JSON.parse(submitted.get("direct_uploads"));
	assert.equal(records.length, 6);
	assert.equal(
		records.some((record) => "_fileSignature" in record),
		false,
	);
	assert.equal(submitted.has("tool-files"), false);
});

test("test_max_files_limit_rejects_oversized_selection_and_append", async (t) => {
	const { BaseUpload, errors } = await setupBaseUpload(t);
	const makeFiles = (count, prefix = "doc") =>
		Array.from(
			{ length: count },
			(_, index) =>
				new File([`body-${index}`], `${prefix}-${index}.txt`, {
					type: "text/plain",
				}),
		);
	let clearedInput = 0;
	let clearedDropzone = 0;
	const instance = new BaseUpload({ multiple: true, maxFiles: 3 });
	instance.fileInput = {
		element: { files: [] },
		clear() {
			clearedInput += 1;
			this.element.files = [];
		},
	};
	instance.dropzone = {
		clear() {
			clearedDropzone += 1;
		},
	};
	instance.showError = (message) => errors.push(message);

	// Selecting more than maxFiles clears the input and reports the limit.
	await instance._processNewFiles(makeFiles(4), {
		source: "select",
		preserveExisting: false,
	});
	assert.equal(clearedInput, 1);
	assert.equal(clearedDropzone, 1);
	assert.deepEqual(errors, ["You can attach up to 3 files at once."]);

	// Dropping additional files beyond maxFiles keeps existing files intact.
	const existing = makeFiles(2, "kept");
	instance.fileInput.element.files = existing;
	await instance._processNewFiles(makeFiles(2, "extra"), { source: "drop" });
	assert.equal(instance.fileInput.element.files, existing);
	assert.equal(clearedInput, 1);
	assert.equal(errors.length, 2);

	// prepareSubmit also blocks if files somehow exceed maxFiles.
	instance.fileInput.element.files = makeFiles(4, "bypass");
	assert.equal(await instance.prepareSubmit(), false);
	assert.equal(errors.length, 3);
});

function installCanvasImageHarness({ width, height, failLoad = false }) {
	const prevImage = globalThis.Image;
	const prevCreateObjectUrl = URL.createObjectURL;
	const prevRevokeObjectUrl = URL.revokeObjectURL;
	const doc = document;
	const origCreateElement = doc.createElement.bind(doc);
	const createdCanvases = [];
	const revokedUrls = [];
	let imageLoads = 0;

	class MockImage {
		constructor() {
			this.width = 0;
			this.height = 0;
			this.naturalWidth = 0;
			this.naturalHeight = 0;
			this.onload = null;
			this.onerror = null;
		}
		set src(_value) {
			imageLoads += 1;
			queueMicrotask(() => {
				if (failLoad) {
					this.onerror?.({ message: "decode error" });
					return;
				}
				this.width = width;
				this.height = height;
				this.naturalWidth = width;
				this.naturalHeight = height;
				this.onload?.();
			});
		}
	}

	globalThis.Image = MockImage;
	URL.createObjectURL = () => `blob:resize/${imageLoads + 1}`;
	URL.revokeObjectURL = (url) => {
		revokedUrls.push(url);
	};
	doc.createElement = (tag, options) => {
		if (String(tag).toLowerCase() !== "canvas") {
			return origCreateElement(tag, options);
		}
		const record = {
			width: 0,
			height: 0,
			fillRectCalls: 0,
			fillStyles: [],
			drawCalls: [],
			smoothing: [],
			toBlobArgs: null,
		};
		createdCanvases.push(record);
		const ctx = {
			imageSmoothingEnabled: false,
			imageSmoothingQuality: "low",
			fillStyle: "",
			fillRect(x, y, w, h) {
				record.fillRectCalls += 1;
				record.fillStyles.push(this.fillStyle);
				record.fillRect = [x, y, w, h];
			},
			drawImage(_source, _x, _y, w, h) {
				record.smoothing.push({
					enabled: this.imageSmoothingEnabled,
					quality: this.imageSmoothingQuality,
				});
				record.drawCalls.push({ width: w, height: h });
			},
		};
		return {
			get width() {
				return record.width;
			},
			set width(val) {
				if (val > 0) {
					record.maxAssignedWidth = Math.max(record.maxAssignedWidth || 0, val);
				}
				record.width = val;
			},
			get height() {
				return record.height;
			},
			set height(val) {
				if (val > 0) {
					record.maxAssignedHeight = Math.max(
						record.maxAssignedHeight || 0,
						val,
					);
				}
				record.height = val;
			},
			getContext(kind) {
				return kind === "2d" ? ctx : null;
			},
			toBlob(cb, type, quality) {
				record.toBlobArgs = { type, quality };
				cb(new Blob(["resized"], { type: type || "image/png" }));
			},
		};
	};

	return {
		createdCanvases,
		revokedUrls,
		get imageLoads() {
			return imageLoads;
		},
		restore() {
			globalThis.Image = prevImage;
			URL.createObjectURL = prevCreateObjectUrl;
			URL.revokeObjectURL = prevRevokeObjectUrl;
			doc.createElement = origCreateElement;
		},
	};
}

test("test_image_resize_preserves_retina_diagrams_transparency_and_steps_down_huge_photos", async (t) => {
	const { BaseUpload } = await setupBaseUpload(t);
	const {
		DEFAULT_MAX_IMAGE_HEIGHT,
		DEFAULT_MAX_IMAGE_WIDTH,
		computeDownscaledDimensions,
		resizeImageFile,
	} = await import("../../src/script/shared/imageResize.ts");

	assert.equal(DEFAULT_MAX_IMAGE_WIDTH, 2560);
	assert.equal(DEFAULT_MAX_IMAGE_HEIGHT, 4096);

	// Retina diagrams, tall screenshots, and 1024px icons stay untouched.
	assert.deepEqual(computeDownscaledDimensions(2400, 1696), {
		width: 2400,
		height: 1696,
		scale: 1,
	});
	assert.deepEqual(computeDownscaledDimensions(1400, 3600), {
		width: 1400,
		height: 3600,
		scale: 1,
	});
	assert.deepEqual(computeDownscaledDimensions(4032, 3024), {
		width: 2560,
		height: 1920,
		scale: 2560 / 4032,
	});

	// 1. Retina diagram within 2560x4096 returns original File without touching canvas.
	{
		const harness = installCanvasImageHarness({ width: 2400, height: 1696 });
		try {
			const diagram = new File(["png-bytes"], "diagram.png", {
				type: "image/png",
			});
			const uploader = new BaseUpload({ uploadType: "image" });
			const result = await uploader._processImage(diagram);
			assert.equal(result, diagram);
			assert.equal(harness.createdCanvases.length, 0);
			assert.equal(harness.revokedUrls.length, 1);
		} finally {
			harness.restore();
		}
	}

	// 2. GIF and SVG bypass Image/canvas entirely.
	{
		const harness = installCanvasImageHarness({ width: 6000, height: 4000 });
		try {
			const gif = new File(["gif-bytes"], "anim.gif", { type: "image/gif" });
			const svg = new File(["<svg/>"], "chart.svg", {
				type: "image/svg+xml",
			});
			assert.equal(await resizeImageFile(gif), gif);
			assert.equal(await resizeImageFile(svg), svg);
			assert.equal(harness.imageLoads, 0);
			assert.equal(harness.createdCanvases.length, 0);
		} finally {
			harness.restore();
		}
	}

	// 3. Oversized PNG uses stepped high-quality downscaling and preserves transparency (no white fill).
	{
		const harness = installCanvasImageHarness({ width: 6000, height: 4000 });
		try {
			const hugePng = new File(["huge-png"], "poster.png", {
				type: "image/png",
			});
			const result = await resizeImageFile(hugePng);
			assert.notEqual(result, hugePng);
			assert.equal(result.type, "image/png");
			// Final destination canvas + 1 stepped intermediate canvas (6000 -> 3000 -> 2560)
			assert.equal(harness.createdCanvases.length, 2);
			const destCanvas = harness.createdCanvases[0];
			const stepCanvas = harness.createdCanvases[1];
			assert.equal(stepCanvas.maxAssignedWidth, 3000);
			assert.equal(stepCanvas.maxAssignedHeight, 2000);
			assert.equal(destCanvas.maxAssignedWidth, 2560);
			assert.equal(destCanvas.maxAssignedHeight, 1707);
			assert.equal(destCanvas.fillRectCalls, 0);
			assert.deepEqual(destCanvas.smoothing, [
				{ enabled: true, quality: "high" },
			]);
			assert.equal(destCanvas.toBlobArgs?.type, "image/png");
		} finally {
			harness.restore();
		}
	}

	// 4. Oversized JPEG fills white background before drawing.
	{
		const harness = installCanvasImageHarness({ width: 4032, height: 3024 });
		try {
			const photo = new File(["photo"], "camera.jpg", { type: "image/jpeg" });
			const uploader = new BaseUpload({ uploadType: "image" });
			const result = await uploader._processImage(photo);
			assert.notEqual(result, photo);
			assert.equal(result.type, "image/jpeg");
			assert.equal(harness.createdCanvases.length, 1);
			assert.equal(harness.createdCanvases[0].maxAssignedWidth, 2560);
			assert.equal(harness.createdCanvases[0].maxAssignedHeight, 1920);
			assert.equal(harness.createdCanvases[0].fillRectCalls, 1);
			assert.deepEqual(harness.createdCanvases[0].fillStyles, ["#FFFFFF"]);
		} finally {
			harness.restore();
		}
	}

	// 5. Load failures resolve original file when fallbackOnError is true and reject in BaseUpload.
	{
		const harness = installCanvasImageHarness({
			width: 0,
			height: 0,
			failLoad: true,
		});
		try {
			const broken = new File(["bad"], "broken.png", { type: "image/png" });
			assert.equal(
				await resizeImageFile(broken, { fallbackOnError: true }),
				broken,
			);
			const uploader = new BaseUpload({ uploadType: "image" });
			await assert.rejects(
				uploader._processImage(broken),
				/Failed to load image: decode error/,
			);
		} finally {
			harness.restore();
		}
	}
});

test("test_base_upload_prepare_submit_drops_stale_selection_and_destroyed_results", async (t) => {
	const { BaseUpload, directUpload, errors } = await setupBaseUpload(t);
	const fileA = new File(["aaaa"], "a.txt", {
		type: "text/plain",
		lastModified: 1,
	});
	const fileB = new File(["bbbb"], "b.txt", {
		type: "text/plain",
		lastModified: 2,
	});
	const firstSession = Promise.withResolvers();
	const secondSession = Promise.withResolvers();
	const sessions = [firstSession, secondSession];

	directUpload.createSession = async () => sessions.shift().promise;
	directUpload.upload = async ({ file }) => ({
		generation: "1",
		name: `tmp/${file.name}`,
	});

	const instance = new BaseUpload({});
	instance.inputName = "upload";
	instance.route = "/files/upload";
	instance.fileInput = { element: { files: [fileA] } };
	instance.showError = (message) => errors.push(message);

	// 1. Replacing selection during prepareSubmit drops stale directUploads metadata.
	const staleRun = instance.prepareSubmit();
	instance.fileInput.element.files = [fileB];
	instance.clearDirectUploads();
	firstSession.resolve({
		chunk_size: 8,
		session_url: "https://storage.example.test/a",
		token: "token:a",
	});
	assert.equal(await staleRun, false);
	assert.deepEqual(instance.directUploads, []);
	assert.equal(instance.directUploadSignature, null);
	assert.deepEqual(errors, []);

	// 2. Destroying during prepareSubmit drops completion without mutating state or showing errors.
	const destroyRun = instance.prepareSubmit();
	instance.destroy();
	secondSession.resolve({
		chunk_size: 8,
		session_url: "https://storage.example.test/b",
		token: "token:b",
	});
	assert.equal(await destroyRun, false);
	assert.deepEqual(instance.directUploads, []);
	assert.deepEqual(errors, []);
});

test("test_task_upload_skips_post_and_event_when_selection_changes_during_prepare", async (t) => {
	createBrowser(t, { formData: "native", url: "https://app.example.test/" });
	const postCalls = [];
	const prepare = Promise.withResolvers();
	const { TaskUpload } = await esmock.strict(
		"../../src/script/elements/taskUpload.ts",
		{
			"../../src/script/shared/index.ts": {
				ENDPOINTS: {
					TaskUpload: ({ key }) => ({
						upload: `/tasks/${key}/upload`,
						remove: (id) => `/tasks/${key}/files/${id}`,
					}),
				},
				request: {
					post: async (route, data) => {
						postCalls.push({ route, data });
						return { ok: true, assets: {} };
					},
				},
			},
			"../../src/script/shared/transitions.ts": {
				withTransition: (cb) => cb(),
			},
		},
	);
	const button = document.createElement("button");
	button.dataset.preload = "{}";
	document.body.append(button);
	const upload = new TaskUpload(button, { key: "t-1", readonly: false });
	upload.fileInput = {
		element: {
			files: [new File(["one"], "one.txt", { type: "text/plain" })],
		},
		clear() {
			this.element.files = [];
		},
	};
	upload.prepareSubmit = () => prepare.promise;
	let changedEvents = 0;
	upload.target.addEventListener("task-assets-changed", () => {
		changedEvents += 1;
	});

	const run = upload.uploadFile();
	upload.fileInput.element.files = [
		new File(["two"], "two.txt", { type: "text/plain" }),
	];
	upload.clearDirectUploads();
	prepare.resolve(true);
	await run;

	assert.equal(postCalls.length, 0);
	assert.equal(changedEvents, 0);
	upload.destroy();
});
