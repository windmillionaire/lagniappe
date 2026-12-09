import { initializePublicSharing } from "./shared/publicShare.ts";

type PdfPreviewModule = typeof import("./widgets/filePdfPreview.ts");

export function initializePublicPdfPreview(
	root: ParentNode | null = typeof document !== "undefined" ? document : null,
	loadPreview: () => Promise<Pick<PdfPreviewModule, "PDFPreview">> = () =>
		import("./widgets/filePdfPreview.ts"),
): Promise<boolean> | false {
	const target = root?.querySelector<HTMLElement>("[data-widget='PDFPreview']");
	if (!target) return false;
	return loadPreview().then(({ PDFPreview }) => {
		const preview = new PDFPreview({ target, visible: true });
		preview.init();
		preview.postreconcile();
		return true;
	});
}

export function initializePublicCodeBlocks(
	root: ParentNode | null = typeof document !== "undefined" ? document : null,
	loadCodeBlocks: () => Promise<
		typeof import("./shared/publicCodeBlocks.ts")
	> = () => import("./shared/publicCodeBlocks.ts"),
): Promise<number> | false {
	const hasCodeBlock = Boolean(
		root?.querySelector(
			'.html-content pre:not(.markdown-source):not([data-type="markdownSource"]) > code',
		),
	);
	if (!hasCodeBlock) return false;
	return loadCodeBlocks().then(({ enhancePublicCodeBlocks }) =>
		enhancePublicCodeBlocks(root),
	);
}

export function initializePublicToc(
	root: ParentNode | null = typeof document !== "undefined" ? document : null,
	loadToc: () => Promise<typeof import("./shared/publicToc.ts")> = () =>
		import("./shared/publicToc.ts"),
): Promise<boolean> | false {
	if (!root?.querySelector('[data-role="public-toc"]')) return false;
	return loadToc().then(({ initializePublicToc: bootToc }) => {
		return bootToc(root) !== null;
	});
}

export function startPublicPage() {
	initializePublicSharing();
	if (typeof document !== "undefined") {
		if (document.querySelector("[data-widget='PDFPreview']")) {
			void initializePublicPdfPreview(document);
		}
		if (
			document.querySelector(
				'.html-content pre:not(.markdown-source):not([data-type="markdownSource"]) > code',
			)
		) {
			void initializePublicCodeBlocks(document);
		}
		if (document.querySelector('[data-role="public-toc"]')) {
			void initializePublicToc(document);
		}
	}
}

startPublicPage();
