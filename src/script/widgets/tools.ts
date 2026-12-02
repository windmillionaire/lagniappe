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
	declare visible?: boolean;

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
			this.form?.showSubmitButton();
		});
		this.dropzone?.show();
	}

	get html() {
		return [this.context.element, this.autoExecuteControl];
	}

	prefillPrompt(text: string) {
		const input = this.context?.description;
		if (!input) return;
		input.value = text;
		this.form?.showSubmitButton();
		input.scrollIntoView?.({ block: "nearest", behavior: "smooth" });
		input.focus();
		const end = input.value.length;
		input.setSelectionRange?.(end, end);
	}

	applyDefaultAttachUI(
		_file: File,
		_context: Parameters<BaseUpload["applyDefaultAttachUI"]>[1],
	) {
		if (this.dropzone) this.dropzone.setText(this.fileLabel);
		this.form?.showSubmitButton();
	}

	async prepareSubmit(options: FormSubmitOptions = {}) {
		if (!this.context.description?.value?.trim() && !this.fileAttached) {
			this.showError("Add files or instructions before creating a report.");
			return false;
		}
		return super.prepareSubmit(options);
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
			this.reset();
			this.visible = false;
			this.target.dataset.visible = "false";
			this.createdReport = false;
		}
	}
}
