import assert from "node:assert/strict";
import { test } from "node:test";
import { NodeSelection } from "@tiptap/pm/state";
import { CellSelection } from "@tiptap/pm/tables";
import esmock from "esmock";
import { createBrowser } from "../utility/js/environment.mjs";

function installDomStubs(t, { coarsePointer = false } = {}) {
	const prevIO = globalThis.IntersectionObserver;
	const prevRO = globalThis.ResizeObserver;
	const prevCreateObjectUrl = URL.createObjectURL;
	const prevRevokeObjectUrl = URL.revokeObjectURL;
	const createdUrls = [];
	const revokedUrls = [];

	class StubObserver {
		observe() {}
		unobserve() {}
		disconnect() {}
	}
	globalThis.IntersectionObserver = StubObserver;
	globalThis.ResizeObserver = StubObserver;
	URL.createObjectURL = () => {
		const url = `blob:test/${createdUrls.length + 1}`;
		createdUrls.push(url);
		return url;
	};
	URL.revokeObjectURL = (url) => {
		revokedUrls.push(url);
	};
	window.scrollBy = () => {};
	window.matchMedia = (query) => ({
		matches: coarsePointer && query.includes("coarse"),
		media: query,
		onchange: null,
		addEventListener() {},
		removeEventListener() {},
		addListener() {},
		removeListener() {},
		dispatchEvent: () => false,
	});
	t.after(() => {
		globalThis.IntersectionObserver = prevIO;
		globalThis.ResizeObserver = prevRO;
		URL.createObjectURL = prevCreateObjectUrl;
		URL.revokeObjectURL = prevRevokeObjectUrl;
	});
	return { createdUrls, revokedUrls };
}

test("test_direct_image_paste_drop_placeholder_and_rich_paste_guard", async (t) => {
	createBrowser(t, { url: "https://lagniappe.test/pages/page-1" });
	const { createdUrls, revokedUrls } = installDomStubs(t);

	const { Editor } = await import("@tiptap/core");
	const { StarterKit } = await import("@tiptap/starter-kit");
	const { CustomImage } = await import(
		"../../src/script/elements/editor/extensions/image.ts"
	);

	let directUploadShouldFail = false;
	let postResponse = { ok: true, src: "/assets/page-1/images/uploaded.png" };
	let releasePost = null;
	const postedForms = [];

	const {
		ImageUploadController,
		ImageUploadPlaceholder,
		IMAGE_UPLOAD_PLUGIN_KEY,
		extractPastedImageFiles,
	} = await esmock.strict(
		"../../src/script/elements/editor/extensions/imageUpload.ts",
		{
			"../../src/script/shared/directUpload.ts": {
				directUpload: {
					createSession: async () => {
						if (directUploadShouldFail) {
							throw new Error("direct upload unavailable");
						}
						return {
							session_url: "https://storage.test/upload",
							token: "tok-1",
							chunk_size: 1024,
						};
					},
					upload: async ({ onProgress }) => {
						onProgress?.(50, 100);
						return { generation: "1", name: "uploads/shot.png" };
					},
				},
			},
			"../../src/script/shared/request.ts": {
				request: {
					post: async (route, formData) => {
						postedForms.push({
							route,
							hasFile: formData.has("add-image"),
							hasDirect: formData.has("direct_uploads"),
						});
						if (releasePost) {
							await releasePost.promise;
						}
						return postResponse;
					},
				},
			},
		},
	);

	const png = new window.File([new Uint8Array([137, 80, 78, 71])], "shot.png", {
		type: "image/png",
	});

	// 1. Spreadsheet/rich-text paste with an attached preview PNG must NOT be hijacked as an image.
	const tableClipboard = {
		files: [png],
		getData: (type) =>
			type === "text/html"
				? "<table><tr><td>A</td><td>B</td></tr></table>"
				: "A\tB",
	};
	assert.equal(extractPastedImageFiles(tableClipboard).length, 0);

	// 2. Pure screenshot paste (or single-<img> clipboard HTML) IS extracted.
	const screenshotClipboard = {
		files: [png],
		getData: (type) =>
			type === "text/html"
				? '<meta charset="utf-8"><img src="https://example.com/a.png">'
				: "",
	};
	assert.equal(extractPastedImageFiles(screenshotClipboard).length, 1);

	const container = document.body.appendChild(document.createElement("div"));
	const toolbarEl = document.body.appendChild(document.createElement("div"));
	const editor = new Editor({
		element: container,
		extensions: [StarterKit, CustomImage, ImageUploadPlaceholder],
		content: "<p>Hello world</p>",
	});

	const toolbar = {
		editor,
		element: toolbarEl,
		publicLimited: false,
		endpoints: { addImage: "/assets/page-1/document/image" },
		document: { container },
	};
	const controller = new ImageUploadController(toolbar).init();

	try {
		// 3. Server upload inserts non-persisted decoration placeholder while uploading, then inserts <img>.
		releasePost = Promise.withResolvers();
		const beforeHtml = editor.getHTML();
		const uploadPromise = controller.uploadFile(png, 6);
		await new Promise((resolve) => setTimeout(resolve, 10));

		// Document HTML must remain untouched while placeholder decoration is active.
		assert.equal(editor.getHTML(), beforeHtml);
		const placeholderDecos = IMAGE_UPLOAD_PLUGIN_KEY.getState(editor.state);
		assert.equal(placeholderDecos?.find().length, 1);
		assert.ok(
			editor.view.dom.querySelector("[data-role='image-upload-placeholder']"),
		);

		releasePost.resolve();
		releasePost = null;
		await uploadPromise;

		assert.equal(
			IMAGE_UPLOAD_PLUGIN_KEY.getState(editor.state)?.find().length,
			0,
		);
		assert.equal(postedForms.length, 1);
		assert.equal(postedForms[0].hasDirect, true);
		assert.equal(postedForms[0].hasFile, false);
		const insertedImg = editor.view.dom.querySelector("img");
		assert.ok(insertedImg);
		assert.equal(
			insertedImg.getAttribute("src"),
			"/assets/page-1/images/uploaded.png",
		);
		assert.equal(revokedUrls.length, createdUrls.length);

		// 4. Direct upload failure falls back to multipart upload cleanly.
		directUploadShouldFail = true;
		postResponse = { ok: true, src: "/assets/page-1/images/fallback.png" };
		await controller.uploadFile(png, editor.state.doc.content.size - 1);
		assert.equal(postedForms.length, 2);
		assert.equal(postedForms[1].hasDirect, false);
		assert.equal(postedForms[1].hasFile, true);
		assert.ok(
			editor.view.dom.querySelector(
				'img[src="/assets/page-1/images/fallback.png"]',
			),
		);

		// 5. Server upload error clears placeholder and surfaces dismissible alert.
		postResponse = { ok: false, error: "Upload rejected" };
		await controller.uploadFile(png, editor.state.doc.content.size - 1);
		assert.equal(
			IMAGE_UPLOAD_PLUGIN_KEY.getState(editor.state)?.find().length,
			0,
		);
		const alert = toolbarEl.querySelector("[data-role='image-upload-error']");
		assert.ok(alert);
		assert.equal(alert.hidden, false);
		assert.match(alert.textContent || "", /Upload rejected/);

		// 6. Form Builder draft mode uses addDraftImage without network requests.
		const draftCalls = [];
		toolbar.document.addDraftImage = (file) => {
			draftCalls.push(file.name);
			return "blob:draft/img-1";
		};
		await controller.uploadFile(png, editor.state.doc.content.size - 1);
		assert.deepEqual(draftCalls, ["shot.png"]);
		assert.ok(editor.view.dom.querySelector('img[src="blob:draft/img-1"]'));
		assert.equal(postedForms.length, 3);

		// 7. Real DOM paste event ("Copy Image" with full <html><body><img> and URL in text/plain)
		// intercepts BEFORE ProseMirror's default HTML parser and uploads with preserved alt text.
		delete toolbar.document.addDraftImage;
		directUploadShouldFail = false;
		postResponse = { ok: true, src: "/assets/page-1/images/copied-dog.png" };
		const copyImageEvent = new window.Event("paste", {
			bubbles: true,
			cancelable: true,
		});
		Object.defineProperty(copyImageEvent, "clipboardData", {
			value: {
				files: [png],
				items: [],
				getData: (type) => {
					if (type === "text/html") {
						return '<html><body><!--StartFragment--><img src="https://external.example/dog.jpg" alt="The 50 Most Popular Dog Breeds in the U.S."/><!--EndFragment--></body></html>';
					}
					if (type === "text/plain") {
						return "https://external.example/dog.jpg";
					}
					return "";
				},
			},
		});
		editor.view.dom.dispatchEvent(copyImageEvent);
		assert.equal(copyImageEvent.defaultPrevented, true);
		await new Promise((resolve) => setTimeout(resolve, 25));
		assert.equal(
			editor.view.dom.querySelector(
				'img[src="https://external.example/dog.jpg"]',
			),
			null,
			"ProseMirror must not insert the raw external img URL when pasting a copied image",
		);
		const copiedImg = editor.view.dom.querySelector(
			'img[src="/assets/page-1/images/copied-dog.png"]',
		);
		assert.ok(copiedImg, "Copied web image should upload and insert owned URL");
		assert.equal(
			copiedImg.getAttribute("alt"),
			"The 50 Most Popular Dog Breeds in the U.S.",
		);

		// 8. Real DOM drop event with a data:image/png;base64 thumbnail decodes and uploads cleanly.
		postResponse = { ok: true, src: "/assets/page-1/images/dropped-data.png" };
		editor.view.posAtCoords = () => ({ pos: 1, inside: -1 });
		const dataDropEvent = new window.Event("drop", {
			bubbles: true,
			cancelable: true,
		});
		Object.defineProperty(dataDropEvent, "dataTransfer", {
			value: {
				files: [],
				items: [],
				types: ["text/html"],
				getData: (type) =>
					type === "text/html"
						? '<a href="https://example.test"><img src="data:image/png;base64,iVBORw0KGgo=" alt="Data thumb"/></a>'
						: "",
			},
		});
		editor.view.dom.dispatchEvent(dataDropEvent);
		assert.equal(dataDropEvent.defaultPrevented, true);
		await new Promise((resolve) => setTimeout(resolve, 25));
		const dataImg = editor.view.dom.querySelector(
			'img[src="/assets/page-1/images/dropped-data.png"]',
		);
		assert.ok(dataImg, "Dropped data:image thumbnail should decode and upload");
		assert.equal(dataImg.getAttribute("alt"), "Data thumb");

		// 9. Real DOM drop of a third-party external <img> (no file bytes) is blocked from inserting
		// a CSP-broken image and surfaces a helpful notice.
		const externalDropEvent = new window.Event("drop", {
			bubbles: true,
			cancelable: true,
		});
		Object.defineProperty(externalDropEvent, "dataTransfer", {
			value: {
				files: [],
				items: [],
				types: ["text/html", "text/uri-list"],
				getData: (type) =>
					type === "text/html"
						? '<img src="https://external.example/labrador.jpg" alt="Image of Labrador"/>'
						: "",
			},
		});
		editor.view.dom.dispatchEvent(externalDropEvent);
		assert.equal(externalDropEvent.defaultPrevented, true);
		assert.equal(
			editor.view.dom.querySelector(
				'img[src="https://external.example/labrador.jpg"]',
			),
			null,
			"External third-party img drop must not insert a CSP-broken URL",
		);
		const externalAlert = toolbarEl.querySelector(
			"[data-role='image-upload-error']",
		);
		assert.ok(externalAlert);
		assert.equal(externalAlert.hidden, false);
		assert.match(externalAlert.textContent || "", /Copy Image/i);

		// 10. Public-limited users cannot upload via paste/drop.
		toolbar.publicLimited = true;
		assert.equal(await controller.uploadFile(png, 1), null);
	} finally {
		controller.destroy();
		editor.destroy();
	}
});

test("test_image_popover_controls_alt_text_and_single_commit_drag_resize", async (t) => {
	createBrowser(t, { url: "https://lagniappe.test/pages/page-1" });
	installDomStubs(t);

	const { independentEditor } = await import(
		"../../src/script/elements/editor/editor.ts"
	);
	const { ImagePopover } = await import(
		"../../src/script/elements/editor/extensions/imagePopover.ts"
	);

	const container = document.body.appendChild(document.createElement("div"));
	const toolbarEl = document.body.appendChild(document.createElement("div"));
	toolbarEl.dataset.openForm = "false";

	const editor = independentEditor(
		container,
		'<p>Intro</p><img src="/assets/page-1/images/photo.png" alt="Initial alt" />',
	);

	const toolbar = { editor, element: toolbarEl, document: { container } };
	const popover = new ImagePopover(toolbar).init();

	try {
		// 1. Not visible when selection is regular text (zero hover UI).
		editor.commands.setTextSelection(2);
		popover.update();
		assert.equal(popover.visible, false);

		// 2. Selecting the image node shows floating toolbar and left/right resize handles.
		let imagePos = -1;
		editor.state.doc.descendants((node, pos) => {
			if (node.type.name === "image") imagePos = pos;
		});
		assert.ok(imagePos >= 0);

		const img = editor.view.dom.querySelector("img");
		assert.ok(img);
		Object.defineProperty(editor.view.dom, "clientWidth", {
			configurable: true,
			value: 800,
		});
		img.getBoundingClientRect = () => ({
			left: 100,
			top: 100,
			right: 900,
			bottom: 500,
			width: 800,
			height: 400,
			x: 100,
			y: 100,
			toJSON: () => ({}),
		});

		editor.view.dispatch(
			editor.state.tr.setSelection(
				NodeSelection.create(editor.state.doc, imagePos),
			),
		);
		popover.update();
		assert.equal(popover.visible, true);
		assert.ok(popover.leftHandle);
		assert.ok(popover.rightHandle);

		// 3. Width preset and alignment buttons update the image cleanly.
		popover.panel.querySelector("button[data-action='width-50']").click();
		assert.equal(editor.state.doc.nodeAt(imagePos)?.attrs.width, "50%");
		assert.equal(
			popover.panel.querySelector("button[data-action='width-50']")?.dataset
				.active,
			"true",
		);

		popover.panel.querySelector("button[data-action='align-left']").click();
		assert.equal(editor.state.doc.nodeAt(imagePos)?.attrs.alignment, "left");
		assert.equal(editor.state.doc.nodeAt(imagePos)?.attrs.float, "none");

		// 4. Inline Alt Text editor updates img.alt and closes on Enter.
		popover.panel.querySelector("button[data-action='alt']").click();
		assert.equal(popover.altOpen, true);
		assert.equal(popover.altInput.value, "Initial alt");
		popover.altInput.value = "Updated diagram description";
		popover.altInput.dispatchEvent(
			new window.KeyboardEvent("keydown", {
				key: "Enter",
				bubbles: true,
				cancelable: true,
			}),
		);
		assert.equal(popover.altOpen, false);
		assert.equal(
			editor.state.doc.nodeAt(imagePos)?.attrs.alt,
			"Updated diagram description",
		);
		assert.equal(img.alt, "Updated diagram description");

		// 5. Drag-to-resize previews live in 5% snaps and commits ONE transaction on release.
		img.getBoundingClientRect = () => ({
			left: 100,
			top: 100,
			right: 500,
			bottom: 300,
			width: 400, // 50% of 800px
			height: 200,
			x: 100,
			y: 100,
			toJSON: () => ({}),
		});
		let docChangeCount = 0;
		const onTx = ({ transaction }) => {
			if (transaction.docChanged) docChangeCount += 1;
		};
		editor.on("transaction", onTx);

		const pointerDown = new window.MouseEvent("pointerdown", {
			button: 0,
			clientX: 500,
			bubbles: true,
			cancelable: true,
		});
		popover.rightHandle.dispatchEvent(pointerDown);

		// Move +160px on left-aligned 800px container (+20% -> 70%).
		document.dispatchEvent(
			new window.MouseEvent("pointermove", { clientX: 580, bubbles: true }),
		);
		document.dispatchEvent(
			new window.MouseEvent("pointermove", { clientX: 660, bubbles: true }),
		);
		assert.equal(
			docChangeCount,
			0,
			"Dragging must preview CSS width without dispatching Yjs transactions mid-drag",
		);
		assert.equal(img.style.width, "70%");
		assert.equal(popover.resizeBadge.textContent, "70%");

		document.dispatchEvent(
			new window.MouseEvent("pointerup", { clientX: 660, bubbles: true }),
		);
		editor.off("transaction", onTx);
		assert.equal(docChangeCount, 1, "Releasing drag commits one transaction");
		assert.equal(editor.state.doc.nodeAt(imagePos)?.attrs.width, "70%");

		// 6. Keyboard arrow resize on focused handle adjusts by 5%.
		popover.rightHandle.dispatchEvent(
			new window.KeyboardEvent("keydown", {
				key: "ArrowRight",
				bubbles: true,
				cancelable: true,
			}),
		);
		assert.equal(editor.state.doc.nodeAt(imagePos)?.attrs.width, "75%");

		// 7. Delete button uses standard trash.inactive/trash.active icons and removes image cleanly.
		const deleteBtn = popover.panel.querySelector(
			"button[data-action='delete']",
		);
		assert.ok(deleteBtn?.querySelector("[data-icon='trash.inactive']"));
		assert.ok(deleteBtn?.querySelector("[data-icon='trash.active']"));
		deleteBtn.click();
		assert.equal(popover.visible, false);
		assert.equal(editor.view.dom.querySelector("img"), null);
		await new Promise((resolve) => setTimeout(resolve, 0));
	} finally {
		popover.destroy();
		editor.destroy();
	}
});

test("test_image_captions_serialize_parse_drag_resize_and_edit_via_popover_and_click", async (t) => {
	createBrowser(t, { url: "https://lagniappe.test/pages/page-1" });
	installDomStubs(t);

	const { independentEditor, previewEditor } = await import(
		"../../src/script/elements/editor/editor.ts"
	);
	const { ImagePopover } = await import(
		"../../src/script/elements/editor/extensions/imagePopover.ts"
	);

	const container = document.body.appendChild(document.createElement("div"));
	const toolbarEl = document.body.appendChild(document.createElement("div"));
	toolbarEl.dataset.openForm = "false";

	const editor = independentEditor(
		container,
		'<p>Intro</p><img src="/assets/page-1/images/chart.png" alt="Metrics" />',
	);
	const toolbar = { editor, element: toolbarEl, document: { container } };
	const popover = new ImagePopover(toolbar).init();

	try {
		let imagePos = -1;
		editor.state.doc.descendants((node, pos) => {
			if (node.type.name === "image") imagePos = pos;
		});
		assert.ok(imagePos >= 0);

		Object.defineProperty(editor.view.dom, "clientWidth", {
			configurable: true,
			value: 800,
		});
		const mockRect = (el, width) => {
			el.getBoundingClientRect = () => ({
				left: 100,
				top: 100,
				right: 100 + width,
				bottom: 400,
				width,
				height: 300,
				x: 100,
				y: 100,
				toJSON: () => ({}),
			});
		};
		const bareImg = editor.view.dom.querySelector("img");
		assert.ok(bareImg);
		mockRect(bareImg, 800);

		editor.view.dispatch(
			editor.state.tr.setSelection(
				NodeSelection.create(editor.state.doc, imagePos),
			),
		);
		popover.update();

		// 1. Uncaptioned image renders bare <img> without <figure>.
		assert.equal(editor.view.dom.querySelector("figure"), null);
		assert.equal(
			popover.panel.querySelector("button[data-action='caption']")?.dataset
				.active,
			"false",
		);

		// 2. Opening Caption closes Alt (mutual exclusion) and saves semantic <figure>.
		popover.panel.querySelector("button[data-action='alt']").click();
		assert.equal(popover.altOpen, true);
		popover.panel.querySelector("button[data-action='caption']").click();
		assert.equal(popover.altOpen, false);
		assert.equal(popover.captionOpen, true);

		popover.captionInput.value = "  Figure 1:   Quarterly metrics  ";
		popover.captionInput.dispatchEvent(
			new window.KeyboardEvent("keydown", {
				key: "Enter",
				bubbles: true,
				cancelable: true,
			}),
		);
		assert.equal(popover.captionOpen, false);
		assert.equal(
			editor.state.doc.nodeAt(imagePos)?.attrs.caption,
			"Figure 1: Quarterly metrics",
		);
		editor.commands.setImageCaption("Figure 1:\nQuarterly metrics");
		assert.equal(
			editor.state.doc.nodeAt(imagePos)?.attrs.caption,
			"Figure 1: Quarterly metrics",
		);

		const figure = editor.view.dom.querySelector("figure[data-type='image']");
		assert.ok(figure, "Captioned image should render inside <figure>");
		const figImg = figure.querySelector("img");
		const figcaption = figure.querySelector("figcaption");
		assert.ok(figImg);
		assert.equal(figcaption?.textContent, "Figure 1: Quarterly metrics");
		assert.equal(figImg.getAttribute("style"), null);
		assert.equal(
			popover.panel.querySelector("button[data-action='caption']")?.dataset
				.active,
			"true",
		);

		// 3. Exported HTML places layout styles on <figure> and plain text in <figcaption>.
		popover.panel.querySelector("button[data-action='width-50']").click();
		popover.panel.querySelector("button[data-action='float-left']").click();
		const exported = editor.getHTML();
		assert.match(
			exported,
			/<figure data-type="image" style="width: 50%;[^"]*float: left/,
		);
		assert.match(
			exported,
			/<figcaption>Figure 1: Quarterly metrics<\/figcaption><\/figure>/,
		);

		// 4. Drag-to-resize on a captioned figure previews width on <figure> with 1 commit.
		mockRect(figImg, 400);
		let docChanges = 0;
		const onTx = ({ transaction }) => {
			if (transaction.docChanged) docChanges += 1;
		};
		editor.on("transaction", onTx);
		popover.rightHandle.dispatchEvent(
			new window.MouseEvent("pointerdown", {
				button: 0,
				clientX: 500,
				bubbles: true,
				cancelable: true,
			}),
		);
		document.dispatchEvent(
			new window.MouseEvent("pointermove", { clientX: 660, bubbles: true }),
		);
		assert.equal(docChanges, 0);
		assert.equal(figure.style.width, "70%");
		assert.equal(figImg.style.width, "");
		document.dispatchEvent(
			new window.MouseEvent("pointerup", { clientX: 660, bubbles: true }),
		);
		editor.off("transaction", onTx);
		assert.equal(docChanges, 1);
		assert.equal(editor.state.doc.nodeAt(imagePos)?.attrs.width, "70%");

		// 5. Clicking directly on <figcaption> opens the Caption editor with current value.
		figcaption.dispatchEvent(new window.MouseEvent("click", { bubbles: true }));
		assert.equal(popover.captionOpen, true);
		assert.equal(popover.captionInput.value, "Figure 1: Quarterly metrics");

		// 6. Round-trip parsing in both editable and read-only preview editors preserves caption & layout.
		const savedHtml = editor.getHTML();
		const previewHost = document.body.appendChild(
			document.createElement("div"),
		);
		const preview = previewEditor(previewHost, savedHtml);
		try {
			const previewFig = preview.view.dom.querySelector(
				"figure[data-type='image']",
			);
			assert.ok(previewFig);
			assert.equal(previewFig.style.width, "70%");
			assert.equal(previewFig.style.float, "left");
			assert.equal(
				previewFig.querySelector("figcaption")?.textContent,
				"Figure 1: Quarterly metrics",
			);
			assert.equal(previewFig.querySelector("img")?.alt, "Metrics");
		} finally {
			preview.destroy();
		}

		// 7. Clearing caption reverts cleanly back to bare <img> with no <figure>.
		popover.captionInput.value = "   ";
		popover.panel.querySelector("button[data-action='save-caption']").click();
		assert.equal(popover.captionOpen, false);
		assert.equal(editor.state.doc.nodeAt(imagePos)?.attrs.caption, null);
		assert.equal(editor.view.dom.querySelector("figure"), null);
		assert.equal(editor.view.dom.querySelector("figcaption"), null);
		const restoredImg = editor.view.dom.querySelector("img");
		assert.ok(restoredImg);
		assert.equal(restoredImg.style.width, "70%");
		assert.equal(
			popover.panel.querySelector("button[data-action='caption']")?.dataset
				.active,
			"false",
		);
	} finally {
		popover.destroy();
		editor.destroy();
	}
});

test("test_table_popover_resizable_columns_merge_split_and_bubble_menu_coordination", async (t) => {
	createBrowser(t, { url: "https://lagniappe.test/pages/page-1" });
	installDomStubs(t);

	const { independentEditor, previewEditor } = await import(
		"../../src/script/elements/editor/editor.ts"
	);
	const { TOOLBAR_MENUS } = await import(
		"../../src/script/elements/editor/config.ts"
	);
	const { SelectionBubbleMenu } = await import(
		"../../src/script/elements/editor/extensions/bubbleMenu.ts"
	);
	const { TablePopover } = await import(
		"../../src/script/elements/editor/extensions/tablePopover.ts"
	);

	// 1. Table dropdown config includes Header Column, Merge Cells, Split Cell, and calm delete icons.
	const tableItems = new Map(
		TOOLBAR_MENUS.table.items.map((item) => [item.command, item]),
	);
	assert.equal(tableItems.get("toggleHeaderRow")?.icon, "tableHeader");
	assert.equal(tableItems.get("toggleHeaderColumn")?.icon, "tableHeaderColumn");
	assert.ok(tableItems.has("mergeCells"));
	assert.ok(tableItems.has("splitCell"));
	assert.equal(tableItems.get("deleteRow")?.icon, "minus");
	assert.equal(tableItems.get("deleteColumn")?.icon, "minus");
	assert.equal(tableItems.get("deleteTable")?.icon, "trash.inactive");

	const container = document.body.appendChild(document.createElement("div"));
	const toolbarEl = document.body.appendChild(document.createElement("div"));
	toolbarEl.dataset.openForm = "false";

	const editor = independentEditor(
		container,
		"<p>Outside</p><table><tbody><tr><th>H1</th><th>H2</th></tr><tr><td>A1</td><td>B1</td></tr></tbody></table>",
	);
	editor.view.hasFocus = () => true;
	editor.view.coordsAtPos = () => ({
		left: 40,
		right: 90,
		top: 60,
		bottom: 80,
	});

	// 2. Editable desktop editor registers columnResizing; preview and coarse-pointer editors omit it.
	const hasResizePlugin = (ed) =>
		ed.state.plugins.some((plugin) =>
			String(plugin.spec?.key?.key || "").includes("tableColumnResizing"),
		);
	assert.equal(hasResizePlugin(editor), true);
	const previewHost = document.body.appendChild(document.createElement("div"));
	const preview = previewEditor(previewHost, "<p>Preview</p>");
	try {
		assert.equal(hasResizePlugin(preview), false);
	} finally {
		preview.destroy();
	}

	const originalMatchMedia = window.matchMedia;
	const mobileHost = document.body.appendChild(document.createElement("div"));
	window.matchMedia = (query) => ({
		matches: query === "(pointer: coarse)",
		media: query,
		onchange: null,
		addListener() {},
		removeListener() {},
		addEventListener() {},
		removeEventListener() {},
		dispatchEvent() {
			return false;
		},
	});
	const mobileEditor = independentEditor(
		mobileHost,
		"<table><tbody><tr><th>H1</th><th>H2</th></tr><tr><td>A1</td><td>B1</td></tr></tbody></table>",
	);
	try {
		assert.equal(hasResizePlugin(mobileEditor), false);
		assert.ok(mobileEditor.view.dom.querySelector(".tableWrapper table"));
	} finally {
		mobileEditor.destroy();
		window.matchMedia = originalMatchMedia;
	}

	const toolbar = {
		editor,
		element: toolbarEl,
		aiCreate: false,
		document: { container },
		bubbleMenu: null,
		imagePopover: null,
		tablePopover: null,
	};
	const bubble = new SelectionBubbleMenu(toolbar).init();
	const tablePopover = new TablePopover(toolbar).init();
	toolbar.bubbleMenu = bubble;
	toolbar.tablePopover = tablePopover;

	try {
		// 3. Outside table: TablePopover stays hidden.
		editor.commands.setTextSelection(3);
		tablePopover.update();
		assert.equal(tablePopover.visible, false);

		// 4. Caret inside a table cell reveals TablePopover and shows header-row active state.
		const cellPositions = [];
		editor.state.doc.descendants((node, pos) => {
			if (node.type.name === "tableCell") cellPositions.push(pos);
		});
		assert.equal(cellPositions.length, 2);

		editor.commands.setTextSelection(cellPositions[0] + 2);
		tablePopover.update();
		assert.equal(tablePopover.visible, true);
		assert.equal(
			tablePopover.panel.querySelector("button[data-action='toggleHeaderRow']")
				?.dataset.active,
			"true",
		);
		assert.equal(
			tablePopover.panel.querySelector("button[data-action='mergeCells']")
				?.hidden,
			true,
		);
		assert.equal(
			tablePopover.panel.querySelector("button[data-action='splitCell']")
				?.hidden,
			true,
		);

		// 5. Highlighting text inside a cell shows BubbleMenu and hides TablePopover (no overlap).
		editor.commands.setTextSelection({
			from: cellPositions[0] + 2,
			to: cellPositions[0] + 4,
		});
		bubble.update();
		assert.equal(bubble.visible, true);
		assert.equal(tablePopover.visible, false);
		bubble.hide();

		// 6. Selecting multiple table cells keeps TablePopover open and reveals Merge -> Split.
		const cellSelection = CellSelection.create(
			editor.state.doc,
			cellPositions[0],
			cellPositions[1],
		);
		editor.view.dispatch(editor.state.tr.setSelection(cellSelection));
		tablePopover.update();
		assert.equal(tablePopover.visible, true);
		const mergeBtn = tablePopover.panel.querySelector(
			"button[data-action='mergeCells']",
		);
		const splitBtn = tablePopover.panel.querySelector(
			"button[data-action='splitCell']",
		);
		assert.equal(mergeBtn?.hidden, false);
		mergeBtn.click();
		tablePopover.update();
		assert.equal(editor.view.dom.querySelectorAll("td").length, 1);
		assert.equal(mergeBtn?.hidden, true);
		assert.equal(splitBtn?.hidden, false);

		splitBtn.click();
		tablePopover.update();
		assert.equal(editor.view.dom.querySelectorAll("td").length, 2);

		// 7. Add row below, standard trash icon, and Escape dismissal work cleanly.
		const deleteTableBtn = tablePopover.panel.querySelector(
			"button[data-action='deleteTable']",
		);
		assert.ok(deleteTableBtn?.querySelector("[data-icon='trash.inactive']"));
		assert.ok(deleteTableBtn?.querySelector("[data-icon='trash.active']"));
		tablePopover.panel
			.querySelector("button[data-action='addRowAfter']")
			.click();
		assert.equal(editor.view.dom.querySelectorAll("tr").length, 3);

		document.dispatchEvent(
			new window.KeyboardEvent("keydown", {
				key: "Escape",
				bubbles: true,
				cancelable: true,
			}),
		);
		assert.equal(tablePopover.visible, false);
		await new Promise((resolve) => setTimeout(resolve, 0));
	} finally {
		bubble.destroy();
		tablePopover.destroy();
		editor.destroy();
	}
});

test("test_image_popover_flips_below_sticky_toolbar_and_navbar", async (t) => {
	createBrowser(t, { url: "https://app.test/pages/p1" });
	installDomStubs(t);
	Object.defineProperty(window, "innerHeight", {
		configurable: true,
		value: 900,
	});
	Object.defineProperty(window, "innerWidth", {
		configurable: true,
		value: 1200,
	});
	Object.defineProperty(document.documentElement, "clientHeight", {
		configurable: true,
		value: 900,
	});
	Object.defineProperty(document.documentElement, "clientWidth", {
		configurable: true,
		value: 1200,
	});

	const { floatingViewportPadding } = await import(
		"../../src/script/shared/popover.ts"
	);
	const { independentEditor } = await import(
		"../../src/script/elements/editor/editor.ts"
	);
	const { ImagePopover } = await import(
		"../../src/script/elements/editor/extensions/imagePopover.ts"
	);

	const nav = document.createElement("nav");
	nav.className = "main-nav";
	nav.getBoundingClientRect = () => ({
		top: 0,
		bottom: 64,
		left: 0,
		right: 1200,
		width: 1200,
		height: 64,
		x: 0,
		y: 0,
		toJSON() {},
	});
	document.body.appendChild(nav);

	const container = document.createElement("div");
	const toolbarEl = document.createElement("div");
	toolbarEl.dataset.openForm = "false";
	toolbarEl.getBoundingClientRect = () => ({
		top: 64,
		bottom: 112,
		left: 100,
		right: 1100,
		width: 1000,
		height: 48,
		x: 100,
		y: 64,
		toJSON() {},
	});
	const editorHost = document.createElement("div");
	container.append(toolbarEl, editorHost);
	document.body.appendChild(container);

	assert.deepEqual(floatingViewportPadding(toolbarEl), {
		top: 120,
		right: 8,
		bottom: 8,
		left: 8,
	});

	const editor = independentEditor(
		editorHost,
		'<p>Intro</p><img src="/files/tall.png" style="width: 40%; display: block; float: left; margin: 0 1em 1em 0">',
	);
	const toolbar = {
		editor,
		element: toolbarEl,
		document: { container },
		bubbleMenu: null,
		tablePopover: null,
	};
	const popover = new ImagePopover(toolbar).init();

	try {
		const img = editor.view.dom.querySelector("img");
		assert.ok(img);
		// Tall image partially scrolled behind sticky toolbar (top=70 < toolbar bottom=112).
		img.getBoundingClientRect = () => ({
			top: 70,
			bottom: 680,
			left: 120,
			right: 480,
			width: 360,
			height: 610,
			x: 120,
			y: 70,
			toJSON() {},
		});
		popover.panel.getBoundingClientRect = () => ({
			top: 0,
			bottom: 40,
			left: 0,
			right: 440,
			width: 440,
			height: 40,
			x: 0,
			y: 0,
			toJSON() {},
		});

		let imagePos = null;
		editor.state.doc.descendants((node, pos) => {
			if (node.type.name === "image") imagePos = pos;
		});
		assert.notEqual(imagePos, null);
		editor.commands.setNodeSelection(imagePos);
		popover.update();
		await new Promise((resolve) => setTimeout(resolve, 20));

		assert.equal(popover.visible, true);
		const placedTop = Number.parseInt(popover.panel.style.top, 10);
		assert.ok(
			placedTop >= 680,
			`Expected popover to flip below tall image (>=680px) instead of overlapping navbar/toolbar, got ${placedTop}px`,
		);
	} finally {
		popover.destroy();
		editor.destroy();
		nav.remove();
		container.remove();
	}
});
