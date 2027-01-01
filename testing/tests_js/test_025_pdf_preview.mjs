import assert from "node:assert/strict";
import { test } from "node:test";
import esmock from "esmock";
import { createBrowser } from "../utility/js/environment.mjs";

async function loadPreview(t, getDocument = t.mock.fn()) {
	class PDFDataRangeTransport {}
	return await esmock.strict("../../src/script/widgets/filePdfPreview.ts", {
		"pdfjs-dist": {
			getDocument,
			GlobalWorkerOptions: {},
			PDFDataRangeTransport,
		},
	});
}

test("test_pdf_preview_loading_does_not_block_widget_reconciliation", async (t) => {
	createBrowser(t, {
		html: `
			<section data-role="pdf-preview" data-url="/file.pdf" data-size="1024">
				<div data-role="pdf-status"></div>
			</section>
		`,
	});
	const pending = new Promise(() => {});
	const getDocument = t.mock.fn(() => ({ promise: pending }));
	const { PDFPreview } = await loadPreview(t, getDocument);
	const target = document.querySelector("[data-role='pdf-preview']");
	const preview = new PDFPreview({ target, visible: true });

	const result = preview.postreconcile();

	assert.equal(
		result,
		undefined,
		"PDF loading must not extend the view-transition callback",
	);
	assert.equal(preview._started, true, "PDF loading did not start");
	const status = target.querySelector("[data-role='pdf-status']");
	assert.equal(status.getAttribute("aria-label"), "Loading preview");
	assert.equal(status.dataset.visible, "true");
	assert.equal(target.getAttribute("aria-busy"), "true");
});

test("test_pdf_preview_revisit_does_not_await_pending_rasterization", async (t) => {
	createBrowser(t);
	const { PDFPreview } = await loadPreview(t);
	const preview = new PDFPreview({
		target: document.createElement("section"),
		visible: true,
	});
	preview._started = true;
	preview._pages.set(1, { renderedWidth: 0 });
	preview._renderQueue = new Promise(() => {});

	const result = preview.postreconcile();

	assert.equal(
		result,
		undefined,
		"Pending rasterization must not extend the view-transition callback",
	);
	assert.equal(
		preview._rendering.has(1),
		true,
		"Current-page rasterization was not scheduled",
	);
	assert.equal(preview._rendering.size, 1, "Expected one current-page render");
});

test("test_previsible_widget_reconciles_on_initial_load_and_pdf_toolbar_avoids_doubled_top_border", async (t) => {
	createBrowser(t, {
		html: `
			<div id="preview" lp-component data-visible="true">
				<div data-widget="PreVisibleStub" data-visible="true"></div>
				<div data-widget="PDFPreview" data-visible="true" data-url="/file.pdf" data-size="1024">
					<div data-role="pdf-status" data-visible="false"></div>
					<div data-role="pdf-pages" data-visible="false"></div>
				</div>
			</div>
		`,
	});

	const { loadWidget } = await import("../../src/script/widgets/loader.ts");
	const previewElt = document.getElementById("preview");
	let reconciles = 0;
	const widget = await loadWidget(
		{ elt: previewElt, view: {}, kind: "file", readonly: false },
		"PreVisibleStub",
	);
	widget.postreconcile = () => {
		reconciles += 1;
	};

	assert.equal(widget.visible, true);
	widget.enable();
	widget.reconcile();
	assert.equal(
		reconciles,
		1,
		"pre-visible widget must reconcile on initial enable()",
	);

	// Subsequent enable() while already visible should remain a no-op.
	widget.enable();
	widget.reconcile();
	assert.equal(reconciles, 1);

	const { PDFPreview } = await loadPreview(t);
	const pdfTarget = previewElt.querySelector("[data-widget='PDFPreview']");
	const pdf = new PDFPreview({ target: pdfTarget, visible: true });
	pdf.init();
	const toolbar = pdfTarget.querySelector("[data-role='toolbar']");
	assert.ok(toolbar, "expected PDF toolbar to be created");
	assert.equal(
		toolbar.classList.contains("sm:border-t"),
		false,
		"PDF toolbar must not add a second top border beneath the container border-t",
	);
	assert.equal(
		toolbar.classList.contains("border-t"),
		false,
		"PDF toolbar must not duplicate the container top border",
	);
});

test("test_pdf_preview_resize_only_rerenders_visible_pages_and_rerenders_on_entry", async (t) => {
	createBrowser(t, {
		html: `
			<section data-role="pdf-preview" data-url="/file.pdf" data-size="1024">
				<div data-role="pdf-pages" data-visible="true"></div>
			</section>
		`,
	});

	let resizeCallback = null;
	const browserWindow = window;
	const OriginalResizeObserver = globalThis.ResizeObserver;
	const OriginalWindowResizeObserver = browserWindow.ResizeObserver;
	class MockResizeObserver {
		constructor(cb) {
			resizeCallback = cb;
		}
		observe() {}
		disconnect() {}
	}
	globalThis.ResizeObserver = MockResizeObserver;
	browserWindow.ResizeObserver = MockResizeObserver;
	t.after(() => {
		globalThis.ResizeObserver = OriginalResizeObserver;
		browserWindow.ResizeObserver = OriginalWindowResizeObserver;
	});

	const { PDFPreview } = await loadPreview(t);
	const target = document.querySelector("[data-role='pdf-preview']");
	const preview = new PDFPreview({ target, visible: true });
	preview._renderObserver = { observe() {}, disconnect() {} };
	preview._currentPage = 1;

	const makePageEntry = (num, renderedWidth, clientWidth) => {
		const wrapper = document.createElement("div");
		wrapper.dataset.page = String(num);
		wrapper.dataset.rendered = "true";
		Object.defineProperty(wrapper, "clientWidth", {
			get: () => clientWidth,
			configurable: true,
		});
		return {
			canvas: document.createElement("canvas"),
			page: null,
			renderedWidth,
			viewport: { width: 600, height: 800 },
			wrapper,
		};
	};

	const p1 = makePageEntry(1, 600, 700);
	const p2 = makePageEntry(2, 600, 700);
	const p3 = makePageEntry(3, 600, 700);
	preview._pages.set(1, p1);
	preview._pages.set(2, p2);
	preview._pages.set(3, p3);
	preview._intersections.set(1, {
		target: p1.wrapper,
		isIntersecting: true,
		boundingClientRect: { top: 0, height: 400 },
	});

	const calls = [];
	preview._renderPage = async (num, opts) => {
		calls.push({ num, force: Boolean(opts?.force) });
		return null;
	};

	preview._observeResize();
	assert.ok(resizeCallback, "ResizeObserver callback should be registered");
	resizeCallback();
	await new Promise((resolve) => setTimeout(resolve, 180));

	assert.deepEqual(
		calls,
		[{ num: 1, force: true }],
		"resize should immediately re-render only visible pages",
	);
	assert.equal(p2.renderedWidth, 0);
	assert.equal(p2.wrapper.dataset.rendered, "false");
	assert.equal(p3.renderedWidth, 0);
	assert.equal(p3.wrapper.dataset.rendered, "false");

	// Scrolling an invalidated offscreen page back into view triggers lazy re-render
	preview._updateActivePage([
		{
			target: p2.wrapper,
			isIntersecting: true,
			boundingClientRect: { top: 100, height: 400 },
		},
	]);
	assert.deepEqual(calls, [
		{ num: 1, force: true },
		{ num: 2, force: false },
	]);
	preview.destroy();
});

test("test_pdf_preview_cleans_up_failed_tasks_aborts_head_and_guards_destroy", async (t) => {
	createBrowser(t, {
		html: `
			<section data-role="pdf-preview" data-url="/file.pdf" data-size="1024">
				<div data-role="pdf-status"></div>
				<div data-role="pdf-pages" data-visible="false"></div>
				<div data-role="pdf-fallback" data-visible="false"></div>
			</section>
		`,
	});

	// 1. Failed loadingTask is destroyed before retry
	const destroyedTasks = [];
	let attempts = 0;
	const fakePdf = { numPages: 1, getPage: async () => ({}) };
	const getDocumentRetry = t.mock.fn(() => {
		attempts += 1;
		const idx = attempts;
		return {
			promise:
				idx === 1
					? Promise.reject(new Error("transient network error"))
					: Promise.resolve(fakePdf),
			destroy: () => {
				destroyedTasks.push(idx);
				return Promise.resolve();
			},
		};
	});

	const { PDFPreview } = await loadPreview(t, getDocumentRetry);
	const target = document.querySelector("[data-role='pdf-preview']");
	const retryPreview = new PDFPreview({ target, visible: true });
	retryPreview._delay = async () => {};

	const loaded = await retryPreview._loadDocument();
	assert.equal(loaded, fakePdf);
	assert.equal(attempts, 2);
	assert.deepEqual(
		destroyedTasks,
		[1],
		"failed loadingTask must be destroyed before retrying",
	);
	retryPreview.destroy();

	// 2. destroy() aborts in-flight HEAD size fetch and never calls getDocument or _showFallback
	let capturedSignal = null;
	const originalFetch = globalThis.fetch;
	globalThis.fetch = (_url, init) => {
		capturedSignal = init?.signal ?? null;
		return new Promise((_resolve, reject) => {
			capturedSignal?.addEventListener("abort", () => {
				const err = new Error("aborted");
				err.name = "AbortError";
				reject(err);
			});
		});
	};
	t.after(() => {
		globalThis.fetch = originalFetch;
	});

	const getDocumentNever = t.mock.fn();
	const { PDFPreview: HeadPreview } = await loadPreview(t, getDocumentNever);
	document.body.innerHTML = `
		<section data-role="pdf-preview" data-url="/no-size.pdf">
			<div data-role="pdf-status"></div>
			<div data-role="pdf-pages" data-visible="false"></div>
			<div data-role="pdf-fallback" data-visible="false"></div>
		</section>
	`;
	const headTarget = document.querySelector("[data-role='pdf-preview']");
	const headPreview = new HeadPreview({ target: headTarget, visible: true });
	const renderPromise = headPreview._renderPreview();
	await Promise.resolve();
	assert.ok(capturedSignal, "HEAD fetch should receive AbortSignal");
	headPreview.destroy();
	assert.equal(capturedSignal.aborted, true, "destroy() must abort HEAD fetch");
	await renderPromise;
	assert.equal(
		getDocumentNever.mock.callCount(),
		0,
		"destroyed preview must never call pdfjs.getDocument()",
	);
	assert.equal(
		headTarget.querySelector("[data-role='pdf-fallback']").dataset.visible,
		"false",
		"destroyed preview must not show fallback UI",
	);

	// 3. destroy() mid-renderPageTask skips canvas painting and dataset updates
	let resolveRender = null;
	const canvas = document.createElement("canvas");
	let getContextCalled = false;
	canvas.getContext = () => {
		getContextCalled = true;
		return {
			clearRect() {},
		};
	};
	const wrapper = document.createElement("div");
	wrapper.dataset.rendered = "false";
	Object.defineProperty(wrapper, "clientWidth", {
		get: () => 500,
		configurable: true,
	});
	const pageEntry = {
		canvas,
		page: {
			getViewport: () => ({ width: 500, height: 700 }),
			render: () => ({
				promise: new Promise((resolve) => {
					resolveRender = resolve;
				}),
			}),
		},
		renderedWidth: 0,
		viewport: { width: 500, height: 700 },
		wrapper,
	};
	const taskPreview = new HeadPreview({
		target: document.createElement("section"),
		visible: true,
	});
	const taskPromise = taskPreview._renderPageTask(1, pageEntry, false);
	await new Promise((resolve) => setTimeout(resolve, 10));
	assert.equal(getContextCalled, true);
	taskPreview.destroy();
	resolveRender?.();
	await taskPromise;
	assert.equal(pageEntry.renderedWidth, 0);
	assert.equal(pageEntry.wrapper.dataset.rendered, "false");
});
