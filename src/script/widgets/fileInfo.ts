import { InputElement } from "../elements/input.ts";
import { primitives } from "../elements/primitives.ts";
import { SectionToggle } from "../elements/sectionToggle.ts";
import { TextareaElement } from "../elements/textarea.ts";
import { extractPreloadIds } from "../forms/stateSnapshot.ts";
import { STYLES } from "../generated/styles.mjs";
import { setIcon } from "../shared/icons.ts";
import type { FormRevisionResponse } from "../types/forms";
import {
	FormWidget,
	type FormWidgetSettings,
	type MountedFormState,
} from "./base/formWidget.ts";

type FileTaskRole = "extract" | "summarize";
interface FileTaskSettings {
	role: FileTaskRole;
	action: string;
	title: string;
}
interface FileTaskStatus {
	enabled?: boolean;
	complete?: boolean;
	status?: string | null;
	error?: string | null;
}
type FileTaskOptions = Partial<Record<FileTaskRole, FileTaskStatus>>;

export class FileInfo extends FormWidget {
	declare aiCreate: boolean;
	declare options?: FileTaskOptions;
	declare _taskSettings: Record<FileTaskRole, FileTaskSettings>;
	declare _refreshExtractOnReconcile: boolean;
	declare view:
		| (FormWidget["view"] & {
				showExtractReloadNotice?(): void;
		  })
		| undefined;

	constructor(attributes: FormWidgetSettings) {
		super(attributes);
		this.aiCreate = this.target.dataset.aiCreate === "true";
		this.messages = {
			submit: "Update File",
			submitting: "Updating File",
			submitted: "File Updated",
		};
		this._taskSettings = {
			extract: {
				role: "extract",
				action: "Extract Text",
				title: "Text Extraction",
			},
			summarize: {
				role: "summarize",
				action: "Summarize File Content",
				title: "Content Summarization",
			},
		};
		this._refreshExtractOnReconcile = false;
	}

	buildHtml(mount: MountedFormState = this._ensureMount()) {
		const status = document.createElement("div");
		status.className = "flex flex-col gap-2";
		status.append(
			...[
				this._taskStatus(this._taskSettings.extract, mount),
				this._taskStatus(this._taskSettings.summarize, mount),
			].filter((element) => element !== null),
		);
		return [
			this._buildFilenameElement(mount),
			this._buildNameElement(mount),
			this._buildMimetypeElement(mount),
			status,
			this._buildDescriptionElement(mount),
			this._buildPagesElement(mount),
			mount.target.querySelector<HTMLElement>("[data-role='access-summary']"),
		].filter((element): element is HTMLElement => element !== null);
	}

	async init() {
		await super.init();
		const options = this.target?.dataset?.options;
		if (options) {
			try {
				this.options = JSON.parse(options) as FileTaskOptions;
			} catch {
				// Keep existing options if dataset JSON is malformed.
			}
		}
		this._boostProcessingPoll();
	}

	_buildNameElement(mount: MountedFormState) {
		return new InputElement(
			{ kind: "file", readonly: this._isMountReadonly(mount) },
			{
				input: "text",
				id: "name",
				title: "Display Name",
				placeholder: "name this file...",
			},
			mount.target.dataset.name || "",
		).elt;
	}

	_buildDescriptionElement(mount: MountedFormState) {
		return new TextareaElement(
			{ kind: "file", readonly: this._isMountReadonly(mount) },
			{
				input: "textarea",
				id: "description",
				title: "Description",
				placeholder: "describe this file...",
			},
			mount.target.dataset.description || "",
		).elt;
	}

	_buildFilenameElement(mount: MountedFormState) {
		const wrapper = document.createElement("div");
		wrapper.className = "flex flex-col gap-1";

		const label = wrapper.appendChild(document.createElement("h3"));
		label.className = STYLES.label.default;
		label.textContent = "File Name";

		const value = wrapper.appendChild(document.createElement("p"));
		value.className =
			"min-h-10 flex items-center rounded-md border border-base-light/35 bg-surface/80 px-3 py-2 sm:text-sm text-base-dark break-all";
		value.textContent = mount.target.dataset.filename ?? "";

		return wrapper;
	}

	_buildMimetypeElement(mount: MountedFormState) {
		const mimetype = mount.target.dataset.mimetype;
		if (!mimetype) return null;

		const wrapper = document.createElement("div");
		wrapper.className = "flex flex-col gap-1";

		const label = wrapper.appendChild(document.createElement("h3"));
		label.className = STYLES.label.default;
		label.textContent = "File Type";

		const value = wrapper.appendChild(document.createElement("p"));
		value.className =
			"min-h-10 flex items-center rounded-md border border-base-light/35 bg-surface/80 px-3 py-2 sm:text-sm text-base-dark break-all";
		const encoding = mount.target.dataset.encoding;
		value.textContent = encoding ? `${mimetype} (${encoding})` : mimetype;

		return wrapper;
	}

	_buildPagesElement(mount: MountedFormState) {
		return this._facetElement(mount, '[data-role="owner"]');
	}

	extractRemoteFields(target: HTMLElement): Record<string, string[]> {
		const fields: Record<string, string[]> = {
			name: [target.dataset.name || ""],
			description: [target.dataset.description || ""],
		};
		const owner = target.querySelector<HTMLElement>('[data-role="owner"]');
		if (owner) {
			if (owner.querySelector('input[name="owner-control"]')) {
				fields["owner-control"] = ["true"];
			}
			if (this.readonly || owner.dataset.readonly !== "true") {
				const ownerIds = extractPreloadIds(owner);
				if (ownerIds.length) fields["owner-key"] = ownerIds;
			}
		}
		return fields;
	}

	hasRemoteMetadataChange(response: FormRevisionResponse): boolean {
		const remoteTarget = (response.html || null)?.querySelector<HTMLElement>(
			"[data-widget='FileInfo']",
		);
		if (!remoteTarget) return false;
		return (
			(remoteTarget.dataset.options || "") !==
				(this.target?.dataset?.options || "") ||
			(remoteTarget.dataset.hasText || "") !==
				(this.target?.dataset?.hasText || "")
		);
	}

	_hasActiveProcessing(options = this.options): boolean {
		return Boolean(
			(options?.extract?.enabled &&
				!options.extract.complete &&
				!options.extract.error) ||
				(options?.summarize?.enabled &&
					!options.summarize.complete &&
					!options.summarize.error),
		);
	}

	_boostProcessingPoll() {
		const key = this.view?.key;
		if (!key || !this._hasActiveProcessing()) return;
		this.view?.PollingCoordinator?.boost?.(`view:entity:${key}`, {
			durationMs: 120_000,
			pollAfterMs: 3_000,
		});
	}

	_facetElement(mount: MountedFormState, selector: string) {
		const target = mount.target.querySelector<HTMLElement>(selector);
		if (!target) return null;

		const control = SectionToggle.facet(this, target);
		control.init();
		mount.destroyables.push(control);
		return control.elt;
	}

	_taskStatus(taskSettings: FileTaskSettings, mount?: MountedFormState) {
		const target = mount?.target ?? this.target;
		const readonly = mount ? this._isMountReadonly(mount) : this.readonly;
		let currentOptions = this.options;
		const datasetOptions = target?.dataset?.options;
		if (datasetOptions) {
			try {
				currentOptions = JSON.parse(datasetOptions) as FileTaskOptions;
			} catch {
				// Fall back to cached options.
			}
		}
		const taskOptions = currentOptions?.[taskSettings.role];
		if (
			taskSettings.role === "summarize" &&
			!this.aiCreate &&
			!taskOptions?.enabled
		) {
			return null;
		}

		const status = document.createElement("div");
		status.dataset.role = taskSettings.role;

		if (!taskOptions?.enabled) {
			if (readonly) return null;
			if (
				taskSettings.role === "extract" &&
				(target.dataset.extractable === "false" ||
					target.dataset.hasText === "true")
			) {
				return null;
			}
			status.appendChild(
				primitives.checkbox({
					name: `enable-${taskSettings.role}`,
					label: taskSettings.action,
					checked: taskOptions?.enabled || false,
				}),
			);
		} else {
			const header = status.appendChild(document.createElement("h3"));
			header.className = STYLES.label.default;
			header.textContent = taskSettings.title;
			const statusText = status.appendChild(document.createElement("p"));
			statusText.className = "sm:text-sm text-base-dark italic";

			if (!taskOptions.complete && taskOptions.status) {
				const spinner = statusText.appendChild(document.createElement("span"));
				setIcon(spinner, "spinner", "mr-2");
				const text = statusText.appendChild(document.createElement("span"));
				text.textContent = taskOptions.status;
			} else if (!taskOptions.complete && taskOptions.error) {
				statusText.className = "sm:text-sm text-delete-default italic";
				statusText.textContent = taskOptions.error;
				if (!readonly) {
					status.appendChild(
						primitives.checkbox({
							name: `retry-${taskSettings.role}`,
							label: `Retry ${taskSettings.action.toLowerCase()}`,
							checked: false,
						}),
					);
				}
			} else if (taskOptions.complete && taskOptions.status) {
				statusText.textContent = taskOptions.status;
			}
		}

		return status;
	}

	updated(response: FormRevisionResponse) {
		super.updated(response);

		const target = (response.html || null)?.querySelector<HTMLElement>(
			"[data-widget='FileInfo']",
		);
		const options = target?.dataset.options;
		if (!options) {
			this._refreshExtractOnReconcile = false;
			return;
		}

		const fileOptions: FileTaskOptions = JSON.parse(options);
		this.options = fileOptions;
		const hasTextTab = Boolean(document.getElementById("text"));
		this._refreshExtractOnReconcile =
			fileOptions.extract?.complete === true && !hasTextTab;
	}

	onAfterMountCommit(mount: MountedFormState) {
		const previousExtractComplete = this.options?.extract?.complete === true;
		const options = mount.target?.dataset?.options;
		if (options) {
			try {
				this.options = JSON.parse(options) as FileTaskOptions;
			} catch {
				// Keep existing options if dataset JSON is malformed.
			}
		}
		this.setEntityMetadata();
		const hasTextTab = Boolean(document.getElementById("text"));
		const extractComplete = this.options?.extract?.complete === true;
		const hasText = mount.target?.dataset?.hasText !== "false";
		if (
			extractComplete &&
			hasText &&
			!hasTextTab &&
			(!previousExtractComplete || this._refreshExtractOnReconcile)
		) {
			this._refreshExtractOnReconcile = false;
			this.view?.showExtractReloadNotice?.();
		}
		this._boostProcessingPoll();
	}

	postreconcile() {
		super.postreconcile();
		this.setEntityMetadata();
		if (this._refreshExtractOnReconcile) {
			this._refreshExtractOnReconcile = false;
			this.view?.showExtractReloadNotice?.();
		}
		this._boostProcessingPoll();
	}

	destroy() {
		super.destroy();
	}
}
