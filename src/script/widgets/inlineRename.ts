import { STYLES } from "../generated/styles.mjs";

export type InlineRenameOutcome = "restore" | "keep-open" | "replaced";

export interface InlineRenameContext {
	titleSpan: HTMLElement;
	showError: (message: string | null) => void;
}

export interface InlineRenameOptions {
	anchor: HTMLElement | null | undefined;
	ariaLabel: string;
	originalName?: string;
	formClass?: string;
	inputClass?: string;
	maxLength?: number;
	normalize?: (value: string) => string;
	stopPropagation?: boolean;
	onSave: (
		nextName: string,
		context: InlineRenameContext,
	) =>
		| Promise<InlineRenameOutcome | undefined>
		| Promise<void>
		| InlineRenameOutcome
		| undefined;
}

export function startInlineRename(options: InlineRenameOptions) {
	const {
		anchor,
		ariaLabel,
		formClass = STYLES.page.rename.form,
		inputClass = STYLES.page.rename.input,
		maxLength,
		normalize = (value: string) => value.trim(),
		stopPropagation = false,
		onSave,
	} = options;
	const titleSpan = anchor?.querySelector<HTMLElement>("[data-role='title']");
	if (!anchor || !titleSpan) return;
	if (anchor.querySelector("[data-role='rename-form']")) return;

	const originalName =
		options.originalName ?? (titleSpan.textContent?.trim() || "");
	const menuWrap = anchor.querySelector<HTMLElement>("[lp-menu='title']");
	titleSpan.hidden = true;
	if (menuWrap) menuWrap.hidden = true;

	const form = document.createElement("form");
	form.dataset.role = "rename-form";
	form.className = formClass;

	const input = document.createElement("input");
	input.type = "text";
	input.name = "name";
	input.autocomplete = "off";
	input.setAttribute("data-1p-ignore", "");
	if (maxLength !== undefined) input.maxLength = maxLength;
	input.value = originalName;
	input.setAttribute("aria-label", ariaLabel);
	input.className = inputClass;
	form.appendChild(input);

	anchor.appendChild(form);
	input.focus({ preventScroll: true });
	input.select();

	let errorEl: HTMLParagraphElement | null = null;
	const showError = (message: string | null) => {
		if (!message) {
			errorEl?.remove();
			errorEl = null;
			return;
		}
		if (!errorEl) {
			errorEl = document.createElement("p");
			errorEl.dataset.role = "rename-error";
			errorEl.setAttribute("role", "alert");
			errorEl.className = "mt-1 text-sm font-medium text-delete-default";
			form.appendChild(errorEl);
		}
		errorEl.textContent = message;
	};

	let finished = false;
	const restore = () => {
		showError(null);
		form.remove();
		titleSpan.hidden = false;
		if (menuWrap) menuWrap.hidden = false;
	};

	const commit = async () => {
		if (finished) return;
		finished = true;
		const nextName = normalize(input.value);
		if (!nextName || nextName === originalName) {
			restore();
			return;
		}
		showError(null);
		input.disabled = true;
		let outcome: InlineRenameOutcome | undefined;
		try {
			outcome = (await onSave(nextName, { titleSpan, showError })) ?? undefined;
		} catch (error) {
			restore();
			throw error;
		}
		if (outcome === "keep-open") {
			finished = false;
			input.disabled = false;
			input.focus({ preventScroll: true });
			return;
		}
		if (outcome === "replaced") {
			return;
		}
		restore();
	};

	form.addEventListener("submit", (e) => {
		e.preventDefault();
		if (stopPropagation) e.stopPropagation();
		void commit();
	});
	input.addEventListener("input", () => {
		showError(null);
	});
	input.addEventListener("blur", () => {
		void commit();
	});
	input.addEventListener("keydown", (e) => {
		if (e.key !== "Escape") return;
		e.preventDefault();
		if (stopPropagation) e.stopPropagation();
		finished = true;
		restore();
	});
}
