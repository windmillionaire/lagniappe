import { STYLES } from "../generated/styles.mjs";
import { request } from "./request.ts";
import { withTransition } from "./transitions.ts";

export type NotePromoteKind = "task" | "page" | "ai";

export interface SplitNoteResult {
	title: string;
	description: string;
	fullText: string;
}

export function splitNoteForPromotion(raw: string): SplitNoteResult {
	const fullText = raw.trim();
	if (!fullText) return { title: "", description: "", fullText: "" };
	const lines = fullText.split(/\r?\n/);
	const firstLine = (lines[0] ?? "").trim();
	const rest = lines.slice(1).join("\n").trim();
	if (rest) {
		return {
			title: firstLine.slice(0, 120),
			description: rest,
			fullText,
		};
	}
	if (firstLine.length > 120) {
		return {
			title: firstLine.slice(0, 120).trimEnd(),
			description: firstLine,
			fullText,
		};
	}
	return { title: firstLine, description: "", fullText };
}

export interface InlineNoteEditorOptions {
	online: boolean;
	onSaved?: (nextItem: HTMLLIElement) => void;
}

export function openInlineNoteEditor(
	item: HTMLLIElement,
	options: InlineNoteEditorOptions,
): HTMLFormElement | null {
	if (item.dataset.editing === "true" || item.dataset.offline === "true") {
		return null;
	}
	const key = item.dataset.key;
	const route =
		item.dataset.editRoute ||
		(key ? `/l/notes/${encodeURIComponent(key)}` : "");
	if (!route) return null;

	const content = item.querySelector<HTMLElement>("[data-role='note-content']");
	const actions = item.querySelector<HTMLElement>("[data-role='note-actions']");
	const currentBody =
		item.querySelector<HTMLElement>("[data-role='note-body']")?.textContent ??
		"";
	const currentVisibility =
		item.dataset.visibility === "everyone" ? "everyone" : "private";
	const allowEveryone = item.dataset.allowEveryone === "true";
	const hasPhoto = item.dataset.hasPhoto === "true";

	item.dataset.editing = "true";
	if (content) content.hidden = true;
	if (actions) actions.hidden = true;

	const form = document.createElement("form");
	form.dataset.role = "note-edit-form";
	form.className = "flex min-w-0 flex-1 flex-col gap-3";

	const textarea = document.createElement("textarea");
	textarea.name = "body";
	textarea.rows = item.dataset.scope === "page" ? 4 : 3;
	textarea.value = currentBody;
	textarea.placeholder = "Write a note...";
	textarea.setAttribute("aria-label", "Edit note");
	textarea.className = `${STYLES.textarea} resize-y bg-surface/90`;
	form.append(textarea);

	const radioName = `note-visibility-${key || Math.random().toString(36).slice(2)}`;
	if (allowEveryone) {
		const visibilityRow = document.createElement("div");
		visibilityRow.className =
			"flex flex-wrap items-center gap-3 text-xs font-medium text-base-dark";
		for (const [value, label] of [
			["private", "Only me"],
			["everyone", "Everyone"],
		] as const) {
			const option = document.createElement("label");
			option.className = "inline-flex cursor-pointer items-center gap-1.5";
			const radio = document.createElement("input");
			radio.type = "radio";
			radio.name = radioName;
			radio.value = value;
			radio.checked = currentVisibility === value;
			radio.className = "accent-note-dark";
			const text = document.createElement("span");
			text.textContent = label;
			option.append(radio, text);
			visibilityRow.append(option);
		}
		form.append(visibilityRow);
	}

	const errorElt = document.createElement("p");
	errorElt.dataset.role = "note-edit-error";
	errorElt.setAttribute("role", "alert");
	errorElt.className = "text-xs font-medium text-delete-default";
	errorElt.hidden = true;
	form.append(errorElt);

	const controls = document.createElement("div");
	controls.className = "flex flex-wrap items-center gap-2";

	const saveBtn = document.createElement("button");
	saveBtn.type = "submit";
	saveBtn.dataset.role = "note-edit-save";
	saveBtn.className =
		"rounded-md bg-note-solid px-3 py-1 text-sm font-semibold text-white transition-opacity hover:opacity-90 disabled:opacity-50";
	saveBtn.textContent = "Save";

	const cancelBtn = document.createElement("button");
	cancelBtn.type = "button";
	cancelBtn.dataset.role = "note-edit-cancel";
	cancelBtn.className =
		"rounded-md border border-base-light bg-surface px-3 py-1 text-sm font-semibold text-base-dark transition-colors hover:bg-base-bg disabled:opacity-50";
	cancelBtn.textContent = "Cancel";

	const hint = document.createElement("span");
	hint.className = "ml-auto hidden text-xs text-base-medium sm:inline";
	hint.textContent = "Ctrl/⌘+Enter to save";

	controls.append(saveBtn, cancelBtn, hint);
	form.append(controls);
	item.append(form);

	const showError = (message: string) => {
		errorElt.textContent = message;
		errorElt.hidden = !message;
	};

	const closeEditor = (restoreFocus = true) => {
		form.remove();
		delete item.dataset.editing;
		if (content) content.hidden = false;
		if (actions) actions.hidden = false;
		if (restoreFocus) {
			item
				.querySelector<HTMLButtonElement>("[data-action='edit-note']")
				?.focus();
		}
	};

	cancelBtn.addEventListener("click", () => closeEditor(true));

	textarea.addEventListener("keydown", (event: KeyboardEvent) => {
		if (event.key === "Escape") {
			event.preventDefault();
			closeEditor(true);
			return;
		}
		if (
			(event.metaKey || event.ctrlKey) &&
			!event.altKey &&
			event.key === "Enter"
		) {
			event.preventDefault();
			form.requestSubmit();
		}
	});

	let saving = false;
	form.addEventListener("submit", (event: SubmitEvent) => {
		event.preventDefault();
		if (saving) return;
		if (!options.online) {
			showError("Connect to the server to edit notes.");
			return;
		}
		const body = textarea.value.trim();
		if (!body && !hasPhoto) {
			showError("Add a note before saving.");
			textarea.focus();
			return;
		}
		const selectedVisibility = allowEveryone
			? form.querySelector<HTMLInputElement>(
					`input[name='${radioName}']:checked`,
				)?.value || currentVisibility
			: currentVisibility;

		saving = true;
		saveBtn.disabled = true;
		cancelBtn.disabled = true;
		showError("");

		void (async () => {
			try {
				const response = await request.patch(route, {
					body,
					visibility: selectedVisibility,
				});
				if (!response?.ok || response.error || !response.html) {
					showError(
						response?.error || "Could not update note. Please try again.",
					);
					return;
				}
				const nextItem = response.html.querySelector<HTMLLIElement>(
					"li[data-kind='note']",
				);
				if (!nextItem) {
					showError("Could not update note. Please try again.");
					return;
				}
				await withTransition(
					() => {
						if (!item.isConnected) return;
						item.replaceWith(nextItem);
						options.onSaved?.(nextItem);
					},
					{ label: "note:edit-save" },
				);
				nextItem
					.querySelector<HTMLButtonElement>("[data-action='edit-note']")
					?.focus();
			} finally {
				saving = false;
				if (form.isConnected) {
					saveBtn.disabled = false;
					cancelBtn.disabled = false;
				}
			}
		})();
	});

	textarea.focus();
	const end = textarea.value.length;
	textarea.setSelectionRange?.(end, end);
	return form;
}
