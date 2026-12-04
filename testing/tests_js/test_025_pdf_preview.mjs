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
