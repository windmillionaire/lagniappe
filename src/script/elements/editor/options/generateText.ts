import { FormController } from "../../../forms/controller.ts";
import { STYLES } from "../../../generated/styles.mjs";
import { createIcon } from "../../../shared/icons.ts";
import { request } from "../../../shared/request.ts";
import { buttons } from "../../buttons.ts";
import { primitives } from "../../primitives.ts";
import type { DocumentAIStartResponse } from "../aiStatus.ts";
import type { Toolbar } from "../toolbar.ts";

function newOperationId(): string {
	if (
		typeof crypto !== "undefined" &&
		typeof crypto.randomUUID === "function"
	) {
		return crypto.randomUUID().replace(/-/g, "");
	}
	return `${Date.now().toString(16)}${Math.random().toString(16).slice(2)}`;
}

class GenerateText {
	declare submitGroup: HTMLDivElement;
	declare submitButton: HTMLButtonElement;
	declare endpoints: Toolbar["endpoints"];
	declare editor: Toolbar["editor"];
	declare usedWithEditor: boolean;
	declare trackUnsavedState: boolean;
	declare _active: boolean;
	declare toolbar: Toolbar;
	declare name: "generateText";
	declare messages: Record<string, string>;
	declare target: HTMLFormElement;
	declare prompt: HTMLTextAreaElement;
	declare selectedTextInput: HTMLInputElement;
	declare selectionChip: HTMLDivElement;
	declare selectionChipText: HTMLSpanElement;
	declare appendRadio: HTMLInputElement | null;
	declare replaceRadio: HTMLInputElement | null;
	declare html: HTMLElement[];
	declare form: FormController;
	declare _onKeydown: (event: KeyboardEvent) => void;

	constructor(toolbar: Toolbar) {
		this.toolbar = toolbar;
		this.submit = this.submit.bind(this);
		this.editor = toolbar.editor;
		this.endpoints = toolbar.endpoints;
		this.name = "generateText" as const;
		this.messages = {
			prompt: "Please describe what you'd like AI to write or edit.",
			submit: "Generate",
			submitting: "Starting…",
			submitted: "Started",
		};
		this.submitButton = buttons.submit({
			kind: "editor",
		});

		this.usedWithEditor = false;
		this.trackUnsavedState = false;
		this._onKeydown = this._handleKeydown.bind(this);
		this._active = false;
		this.appendRadio = null;
		this.replaceRadio = null;
	}

	get active() {
		return this._active;
	}

	set active(value: boolean) {
		this._active = value;
		if (value) {
			this._captureSelection();
			this.focus();
		} else {
			this.toolbar.editor.commands.clearSelectionHighlight();
		}
	}

	focus() {
		this.prompt?.focus();
	}

	_editorHasContent(): boolean {
		return this.editor.getText().trim().length > 0;
	}

	_setMode(mode: "append" | "replace") {
		if (this.appendRadio) this.appendRadio.checked = mode === "append";
		if (this.replaceRadio) this.replaceRadio.checked = mode === "replace";
	}

	_clearSelectionContext() {
		this.selectedTextInput.value = "";
		this.selectionChip.hidden = true;
		this.selectionChipText.textContent = "";
		this.toolbar.editor.commands.clearSelectionHighlight();
		this.prompt.placeholder = this.toolbar.document.draftOnly
			? "Describe the HTML content to generate for this form..."
			: "Ask AI to write or edit...";
		if (!this.toolbar.document.draftOnly && this._editorHasContent()) {
			this._setMode("append");
		}
	}

	_captureSelection() {
		const { from, to } = this.editor.state.selection;
		const hasSelection = from !== to;

		if (hasSelection) {
			const selectedText = this.editor.state.doc
				.textBetween(from, to, " ")
				.trim();
			if (selectedText.length > 0) {
				this.toolbar.editor.commands.setSelectionHighlight();
				this.selectedTextInput.value = selectedText;
				const preview =
					selectedText.length > 60
						? `${selectedText.substring(0, 60)}…`
						: selectedText;
				this.selectionChipText.textContent = `Focusing on: "${preview}"`;
				this.selectionChip.hidden = false;
				this.prompt.placeholder = `Describe how to edit "${preview}"...`;
				this._setMode("replace");
				return;
			}
		}

		this._clearSelectionContext();
		if (!this.toolbar.document.draftOnly) {
			this._setMode(this._editorHasContent() ? "append" : "replace");
		}
	}

	init() {
		this.target = this.toolbar.element.appendChild(
			document.createElement("form"),
		);
		this.target.className = `mt-4 hidden flex-col gap-4 rounded-md border border-base-light/50 bg-surface p-4 group-data-[open-form="generateText"]/toolbar:flex`;
		this.target.dataset.option = this.name;

		// Optional selection context chip
		this.selectionChip = document.createElement("div");
		this.selectionChip.dataset.role = "selection-context";
		this.selectionChip.hidden = true;
		this.selectionChip.className =
			"flex items-center gap-2 rounded-md border border-base-light bg-surface px-2.5 py-1 text-xs text-base-dark";
		this.selectionChipText = document.createElement("span");
		this.selectionChipText.className = "min-w-0 flex-1 truncate";
		const clearSelectionBtn = document.createElement("button");
		clearSelectionBtn.type = "button";
		clearSelectionBtn.dataset.role = "clear-selection-context";
		clearSelectionBtn.setAttribute("aria-label", "Clear selection focus");
		clearSelectionBtn.title = "Clear selection focus";
		clearSelectionBtn.className =
			"inline-flex size-5 shrink-0 cursor-pointer items-center justify-center rounded hover:bg-base-bg";
		clearSelectionBtn.appendChild(createIcon("x", "icon-xs"));
		clearSelectionBtn.addEventListener("click", () => {
			this._clearSelectionContext();
			this.prompt.focus();
		});
		this.selectionChip.append(this.selectionChipText, clearSelectionBtn);

		// Prompt textarea
		this.prompt = primitives.textarea({
			name: "prompt",
			rows: 3,
			placeholder: this.toolbar.document.draftOnly
				? "Describe the HTML content to generate for this form..."
				: "Ask AI to write or edit...",
		});

		// Hidden input for selected text
		this.selectedTextInput = document.createElement("input");
		this.selectedTextInput.type = "hidden";
		this.selectedTextInput.name = "selected_text";
		this.selectedTextInput.value = "";

		// Standard form layout: inline Append / Inline radios + full-width submit
		const modeControl = this.toolbar.document.draftOnly
			? (() => {
					const hiddenMode = document.createElement("input");
					hiddenMode.type = "hidden";
					hiddenMode.name = "mode";
					hiddenMode.value = "replace";
					return hiddenMode;
				})()
			: this._createModeToggle();

		const submitGroup = document.createElement("div");
		submitGroup.dataset.role = "submit-group";
		submitGroup.className = "flex flex-col gap-2";
		submitGroup.appendChild(this.submitButton);
		this.submitGroup = submitGroup;

		this.html = [
			this.selectionChip,
			this.prompt,
			this.selectedTextInput,
			modeControl,
			submitGroup,
		];

		this.form = new FormController(this);
		this.form.init();
		this.target.addEventListener("keydown", this._onKeydown);
	}

	_createModeToggle() {
		const group = document.createElement("div");
		group.dataset.role = "edit-mode";
		group.setAttribute("role", "radiogroup");
		group.setAttribute("aria-label", "AI edit mode");
		group.className = STYLES.radio.fieldset.row;

		const options: Array<{ value: "append" | "replace"; label: string }> = [
			{ value: "append", label: "Append" },
			{ value: "replace", label: "Inline" },
		];

		for (const option of options) {
			const label = primitives.radio({
				name: "mode",
				value: option.value,
				label: option.label,
				checked: option.value === "append",
			});
			const input = label.querySelector<HTMLInputElement>(
				"input[type='radio']",
			);
			group.appendChild(label);

			if (option.value === "append") this.appendRadio = input;
			else this.replaceRadio = input;
		}

		return group;
	}

	_handleKeydown(event: KeyboardEvent) {
		if (event.key !== "Escape" || event.defaultPrevented || !this._active) {
			return;
		}
		event.preventDefault();
		event.stopPropagation();
		this.toolbar.toggleForm(this.name);
		this.editor.commands.focus();
	}

	async submit(submitter: HTMLButtonElement | HTMLInputElement | null) {
		const endpoint = this.endpoints?.generateText;
		if (!endpoint) return;
		if (!this.prompt.value.trim()) {
			this.form.showError(this.messages.prompt);
			return;
		}
		this.form.hideError();

		if (submitter) submitter.disabled = true;

		try {
			await this.toolbar.flushDocumentBeforeAI();

			const formData = new FormData(this.target);
			formData.set("role", submitter?.dataset?.role || "generate");
			formData.set("operation-id", newOperationId());
			if (this.toolbar.document.draftOnly) {
				formData.set("existing_content", this.editor.getHTML());
			}

			const response = await request.post<DocumentAIStartResponse>(
				endpoint,
				formData,
				{ replaceErrorPage: false },
			);

			if (
				(response?.ok && response.deferred) ||
				(response?.status === 409 && response.already_running)
			) {
				this.reset();
				await this.toolbar.closeForm(this.name);
				this.toolbar.aiStatus?.start(response, "text");
			} else if (response?.error) {
				this.form.showError(response.error);
			} else if (response?.message) {
				this.form.showError(response.message);
			}
		} finally {
			if (submitter) submitter.disabled = false;
			this.form.resetSubmitButton();
		}
	}

	reset() {
		this.prompt.value = "";
		this._clearSelectionContext();
		if (!this.toolbar.document.draftOnly) {
			this._setMode(this._editorHasContent() ? "append" : "replace");
		}
		this.form.resetSubmitButton();
	}

	destroy() {
		this.target?.removeEventListener("keydown", this._onKeydown);
		this.form?.destroy?.();
	}
}

export { GenerateText as generateText };
