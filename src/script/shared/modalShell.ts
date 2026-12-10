import { STYLES } from "../generated/styles.mjs";

export interface ModalDialogOptions {
	title: string;
	widthClass?: string;
	kind?: string | null;
	role?: string | null;
	bodyClass?: string;
	ariaLabel?: string | null;
	titleId?: string | null;
	titleClass?: string;
	contentTag?: "div" | "section";
	headerTag?: "div" | "header";
	omitBody?: boolean;
	contentHtml?: string;
}

export interface ModalDialogElements {
	modal: HTMLDialogElement;
	content: HTMLElement;
	header: HTMLElement;
	titleEl: HTMLHeadingElement;
	closeButton: HTMLButtonElement;
	body: HTMLDivElement;
}

export interface BodylessModalDialogElements {
	modal: HTMLDialogElement;
	content: HTMLElement | null;
	header: HTMLElement | null;
	titleEl: HTMLHeadingElement | null;
	closeButton: HTMLButtonElement | null;
	body: null;
}

const escapeHtml = (value: string) =>
	value
		.replaceAll("&", "&amp;")
		.replaceAll("<", "&lt;")
		.replaceAll(">", "&gt;")
		.replaceAll('"', "&quot;");

export function createModalDialog(
	options: ModalDialogOptions & { omitBody: true },
): BodylessModalDialogElements;
export function createModalDialog(
	options: ModalDialogOptions & { omitBody?: false },
): ModalDialogElements;
export function createModalDialog({
	title,
	widthClass = "",
	kind = null,
	role = null,
	bodyClass = "",
	ariaLabel = null,
	titleId,
	titleClass = "text-lg font-bold text-base-dark",
	contentTag = "div",
	headerTag = "div",
	omitBody = false,
	contentHtml,
}: ModalDialogOptions): ModalDialogElements | BodylessModalDialogElements {
	const resolvedTitleId =
		titleId === undefined ? (ariaLabel ? null : "modal-title") : titleId;
	const contentClass = widthClass
		? `${STYLES.modal.content} ${widthClass}`
		: STYLES.modal.content;

	const modal = document.createElement("dialog");
	modal.id = "modal";
	modal.setAttribute("closedby", "any");
	if (role) modal.dataset.role = role;
	if (kind) modal.dataset.kind = kind;
	modal.className = STYLES.modal.wrapper;
	if (ariaLabel) modal.setAttribute("aria-label", ariaLabel);
	else if (resolvedTitleId)
		modal.setAttribute("aria-labelledby", resolvedTitleId);

	if (contentHtml !== undefined) {
		const titleIdAttr = resolvedTitleId
			? ` id="${escapeHtml(resolvedTitleId)}"`
			: "";
		modal.innerHTML = `<${contentTag} id="modal-content" class="${contentClass}"><${headerTag} class="${STYLES.modal.header}"><h2${titleIdAttr} class="${titleClass}">${escapeHtml(title)}</h2><button type="button" lp-control="close" class="${STYLES.button.close}">Close</button></${headerTag}>${contentHtml}</${contentTag}>`;
		const content =
			modal.querySelector?.<HTMLElement>("#modal-content") ?? null;
		const header =
			(content?.firstElementChild as HTMLElement | null | undefined) ?? null;
		const titleEl = header?.querySelector?.<HTMLHeadingElement>("h2") ?? null;
		const closeButton =
			header?.querySelector?.<HTMLButtonElement>(
				"button[lp-control='close']",
			) ?? null;
		return { modal, content, header, titleEl, closeButton, body: null };
	}

	const content = modal.appendChild(document.createElement(contentTag));
	content.id = "modal-content";
	content.className = contentClass;

	const header = content.appendChild(document.createElement(headerTag));
	header.className = STYLES.modal.header;

	const titleEl = header.appendChild(document.createElement("h2"));
	if (resolvedTitleId) titleEl.id = resolvedTitleId;
	titleEl.className = titleClass;
	titleEl.textContent = title;

	const closeButton = header.appendChild(document.createElement("button"));
	closeButton.type = "button";
	closeButton.setAttribute("lp-control", "close");
	closeButton.className = STYLES.button.close;
	closeButton.textContent = "Close";

	if (omitBody) {
		return { modal, content, header, titleEl, closeButton, body: null };
	}

	const body = content.appendChild(document.createElement("div"));
	if (bodyClass) body.className = bodyClass;
	return { modal, content, header, titleEl, closeButton, body };
}
