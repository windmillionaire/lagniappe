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

export function startPublicPage() {
	initializePublicSharing();
	if (
		typeof document !== "undefined" &&
		document.querySelector("[data-widget='PDFPreview']")
	) {
		void initializePublicPdfPreview(document);
	}
}

startPublicPage();
