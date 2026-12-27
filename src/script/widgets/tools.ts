import { BaseUpload } from "../elements/base/baseUpload.ts";
import { UploadMenu, uploadElement } from "../elements/upload.ts";
import type { FormSubmitOptions } from "../forms/controller.ts";

const MAX_REPORT_FILES = 12;
const AI_DROPZONE_TEXT = `Drop up to ${MAX_REPORT_FILES} files here, click to upload, or paste a screenshot.`;

export class CreateToolReport extends BaseUpload {
	declare messages: Record<string, string>;
	declare icon: string;
	declare header: HTMLElement | null;
	declare submitGroup: HTMLElement | null;
	declare submitButton: HTMLButtonElement | null;
	declare autoExecuteControl: HTMLLabelElement | null;
	declare context: ReturnType<typeof uploadElement.contextUpload>;
	declare dropzone: NonNullable<BaseUpload["dropzone"]> & { show(): void };
	declare menuOptions: string[];
	declare createdReport?: boolean;
	declare _submittedDraft?: { data: FormData; files: File[] };

	constructor(
		attributes: ConstructorParameters<typeof BaseUpload>[0] & {
			target: HTMLElement;
		},
	) {
		super(attributes);
		this.messages = {
			submit: "Start",
			submitting: "Starting",
			submitted: "Started",
		};
		this.icon = "generate";
		this.trackUnsavedState = false;
		this.uploadType = "file";
		this.inputName = "tool-files";
		this.multiple = true;
		this.maxFiles = MAX_REPORT_FILES;

		this.header = this.target.querySelector<HTMLElement>(
			"[data-role='header']",
		);
		this.submitGroup = this.target.querySelector<HTMLElement>(
			"[data-role='submit-group']",
		);
		this.submitButton = this.target.querySelector<HTMLButtonElement>(
			"[data-role='start-report']",
		);
		this.autoExecuteControl = this.target.querySelector<HTMLLabelElement>(
			"[data-role='auto-execute-control']",
		);
		this.context = uploadElement.contextUpload({
			text: AI_DROPZONE_TEXT,
			label: false,
			descriptionName: "instructions",
			descriptionPlaceholder: "Ask a question or describe what you want done…",
			descriptionRows: 5,
			stacked: true,
		});
		this.dropzone = this.context.dropzone;
		this.menuOptions = ["remove", "replace", "paste"];
		this.uploadMenu = new UploadMenu(this);
	}

	async init() {
		await super.init();
		this.context.description?.addEventListener("input", () => {
			this._showStartButton();
		});
		this.context.description?.addEventListener("keydown", (event) => {
			if (
				(event.metaKey || event.ctrlKey) &&
				!event.altKey &&
				event.key === "Enter"
			) {
				event.preventDefault();
				if (this.target instanceof HTMLFormElement) {
					this.target.requestSubmit();
				}
			}
		});
		this.dropzone?.show();
	}

	_showStartButton() {
		if (!this._submittedDraft) this.form?.showSubmitButton();
	}

	get html() {
		return [this.context.element, this.autoExecuteControl];
	}

	prefillPrompt(text: string) {
		const input = this.context?.description;
		if (!input) return;
		input.value = text;
		this._showStartButton();
		input.scrollIntoView?.({ block: "nearest", behavior: "smooth" });
		input.focus();
		const end = input.value.length;
		input.setSelectionRange?.(end, end);
	}

	async prefillShare({
		instructions = "",
		files = [],
	}: {
		instructions?: string;
		files?: File[];
	} = {}) {
		const input = this.context?.description;
		if (input && instructions) {
			input.value = instructions;
			this._showStartButton();
		}
		if (files.length > 0) {
			await this._processNewFiles(files, {
				source: "share-target",
				preserveExisting: false,
			});
		}
		if (input) {
			input.scrollIntoView?.({ block: "nearest", behavior: "smooth" });
			input.focus();
			const end = input.value.length;
			input.setSelectionRange?.(end, end);
		} else {
			this.target.scrollIntoView?.({ block: "nearest", behavior: "smooth" });
		}
	}

	applyDefaultAttachUI(
		_file: File,
		_context: Parameters<BaseUpload["applyDefaultAttachUI"]>[1],
	) {
		if (this.dropzone) this.dropzone.setText(this.fileLabel);
		this._showStartButton();
	}

	get formData() {
		return this._submittedDraft?.data ?? super.formData;
	}

	async prepareSubmit(options: FormSubmitOptions = {}) {
		if (!this.context.description?.value?.trim() && !this.fileAttached) {
			this.showError("Add files or instructions before creating a report.");
			return false;
		}
		// Upload preparation may yield before the request collects its FormData.
		const data = new FormData(this.target as HTMLFormElement);
		this._submittedDraft = {
			data,
			files: Array.from(this.fileInput.element.files ?? []),
		};
		if (!(await super.prepareSubmit(options))) return false;
		this.applyDirectUploads(data);
		return true;
	}

	onSubmitSettled() {
		this._submittedDraft = undefined;
	}

	_draftUnchanged() {
		const draft = this._submittedDraft;
		if (!draft) return false;
		const files = this.fileInput.element.files;
		return (
			this.context.description?.value === draft.data.get("instructions") &&
			Boolean(this.target.querySelector("[name='auto_execute']:checked")) ===
				draft.data.has("auto_execute") &&
			draft.files.length === (files?.length ?? 0) &&
			draft.files.every((file, i) => file === files?.[i])
		);
	}

	async created() {
		this.form.success();
		this.createdReport = true;
	}

	_resetUI() {
		this.context?.clear();
		this.dropzone?.show();
		const autoExecute = this.target.querySelector<HTMLInputElement>(
			"[name='auto_execute']",
		);
		if (autoExecute) {
			autoExecute.checked = autoExecute.dataset.defaultChecked === "true";
		}
		this.form?.hideSubmitButton();
	}

	reset() {
		super.reset();
		this._resetUI();
	}

	postreconcile() {
		if (this.createdReport) {
			if (this._draftUnchanged()) {
				this.reset();
			} else {
				// Keep the local files. The queued job consumes its temporary uploads.
				this.clearDirectUploads();
				this.form.showSubmitButton();
			}
			this.visible = false;
			this.target.dataset.visible = "false";
			this.createdReport = false;
		}
	}
}
