import { primitives } from "../elements/primitives.ts";
import { STYLES } from "../generated/styles.mjs";
import { createIcon } from "../shared/icons.ts";
import { withTransition } from "../shared/transitions.ts";
import { showBriefly } from "../shared/utilities.ts";
import type { FormSchema, FormSubmission } from "../types/forms.d.ts";
import { initFormControls } from "./controls/loader.ts";
import { FormRenderer } from "./renderer.ts";

export type FormFragment = Node | string | false | null | undefined;
type FormMessages = Record<string, string>;
type SubmitButton = HTMLButtonElement & { __initialized?: boolean };
type ValidatableControl =
	HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement;

export interface FormControllerMountOptions {
	target?: HTMLElement;
	schema?: FormSchema | null;
	submission?: FormSubmission | null;
	html?: FormFragment[] | null;
	prepend?: FormFragment[] | null;
	append?: FormFragment[] | null;
	header?: HTMLElement | null;
	submitGroup?: HTMLElement | null;
	submitButton?: HTMLButtonElement | null;
	error?: HTMLElement | null;
}

const VALIDATABLE_CONTROL_SELECTOR =
	'input:not([type="hidden"]):not([type="submit"]):not([type="button"]):not([type="reset"]), select, textarea';

let formErrorIdCounter = 0;

const isValidatableControl = (
	node: EventTarget | null,
): node is ValidatableControl => {
	if (!node || typeof node !== "object" || !("matches" in node)) return false;
	const element = node as Element;
	return (
		typeof element.matches === "function" &&
		element.matches(VALIDATABLE_CONTROL_SELECTOR)
	);
};

const setDescribedByToken = (
	control: HTMLElement,
	token: string,
	enabled: boolean,
) => {
	const existing = (control.getAttribute("aria-describedby") || "")
		.split(/\s+/)
		.filter(Boolean);
	const next = enabled
		? existing.includes(token)
			? existing
			: [...existing, token]
		: existing.filter((id) => id !== token);
	if (next.length > 0) {
		control.setAttribute("aria-describedby", next.join(" "));
	} else {
		control.removeAttribute("aria-describedby");
	}
};

export interface FormSubmitOptions {
	route?: string | null;
	submitter?: HTMLElement | null;
}

interface FormControllerWidget {
	target: HTMLElement;
	key?: string | null;
	readonly?: boolean;
	showEmptyFields?: boolean;
	historyFillEnabled?: boolean;
	schema?: FormSchema | null;
	submission?: FormSubmission | null;
	htmlFields?: Record<string, string> | null;
	html?: FormFragment[] | null;
	prepend?: FormFragment[] | null;
	append?: FormFragment[] | null;
	submitGroup?: HTMLElement | null;
	submitButton?: HTMLButtonElement | null;
	header?: HTMLElement | null;
	messages?: FormMessages | null;
	icon?: string | null;
	error?: HTMLElement | null;
	view?: { elt?: EventTarget | null; offline?: boolean } | null;
	offline?: unknown;
	mountFooter?: boolean;
	trackUnsavedState?: boolean;
	unsavedState?: boolean;
	markUnsavedState?(): void;
	clearUnsavedState?(): void;
}

interface FormControllerSubForm {
	target?: HTMLElement | null;
	submitGroup: HTMLElement | null;
	submitButton: HTMLButtonElement | null;
	messages: FormMessages;
	icon?: string | null;
	deferred?: boolean;
	trackUnsavedState?: boolean;
	applyDirectUploads?(data: FormData): FormData;
	prepareSubmit?(options?: FormSubmitOptions): boolean | Promise<boolean>;
	reset?(): void;
}

interface SubmitButtonAttributes {
	message: string;
	icon?: string | null;
	disabled?: boolean;
	fade?: boolean;
}

const presentFragment = (fragment: FormFragment): fragment is Node | string =>
	Boolean(fragment);

export class FormController {
	declare private _widget: FormControllerWidget;
	declare private _mountTarget: HTMLElement | null;
	declare private _mountSchema?: FormSchema | null;
	declare private _mountSubmission?: FormSubmission | null;
	declare private _mountHtml?: FormFragment[] | null;
	declare private _mountPrepend?: FormFragment[] | null;
	declare private _mountAppend?: FormFragment[] | null;
	declare _destroyed: boolean;
	declare private _submitGroup: HTMLElement | null;
	declare private _submitButton: HTMLButtonElement | null;
	declare private _header: HTMLElement | null;
	declare private _messages: FormMessages;
	declare private _icon: string | null;
	declare private _error: HTMLElement | null;
	declare private _editedMarker: HTMLElement | null;
	declare _subForm: FormControllerSubForm | null;
	declare renderer: FormRenderer | null;
	declare destroyables: { destroy?(): void }[];
	declare private _offlineBlocked: boolean;
	declare private _offlineListener: EventListener | null;
	declare private _unsavedStateListener: EventListener | null;
	declare private _resetListener: EventListener | null;
	declare private _submitListenerTarget: HTMLElement | null;
	declare private _submitListenerEvent: "submit" | "click" | null;
	declare private _dirtyControls: WeakSet<ValidatableControl>;
	declare private _scriptFlaggedInvalid: WeakSet<ValidatableControl>;
	declare private _validationAbort: AbortController | null;
	declare _queued: boolean;

	constructor(
		widget: FormControllerWidget,
		options?: FormControllerMountOptions,
	) {
		this._widget = widget;
		this._mountTarget = options?.target ?? null;
		this._mountSchema = options?.schema;
		this._mountSubmission = options?.submission;
		this._mountHtml = options?.html;
		this._mountPrepend = options?.prepend;
		this._mountAppend = options?.append;
		this._destroyed = false;

		this._submitGroup =
			(options?.submitGroup !== undefined
				? options.submitGroup
				: widget.submitGroup) ?? null;
		this._submitButton =
			(options?.submitButton !== undefined
				? options.submitButton
				: widget.submitButton) ?? null;
		this._header =
			(options?.header !== undefined ? options.header : widget.header) ?? null;
		this._messages = widget.messages ?? {};
		this._icon = widget.icon ?? null;
		this._error =
			(options?.error !== undefined ? options.error : widget.error) ?? null;
		this._editedMarker =
			this.target?.querySelector<HTMLElement>("[lp-edited-marker]") ?? null;
		this._subForm = null;

		this.renderer = null;
		this.destroyables = [];
		this._offlineBlocked = false;
		this._offlineListener = null;
		this._unsavedStateListener = null;
		this._resetListener = null;
		this._submitListenerTarget = null;
		this._submitListenerEvent = null;
		this._dirtyControls = new WeakSet();
		this._scriptFlaggedInvalid = new WeakSet();
		this._validationAbort = null;
		this._queued = false;

		this.markUnsavedState = this.markUnsavedState.bind(this);
		this.clearUnsavedState = this.clearUnsavedState.bind(this);
		this.submitting = this.submitting.bind(this);
		this.syncOfflineState = this.syncOfflineState.bind(this);
	}

	releaseMountOverrides() {
		this._mountSchema = undefined;
		this._mountSubmission = undefined;
	}

	get target() {
		return this._mountTarget ?? this._widget.target;
	}

	get key() {
		return this._widget.key;
	}

	get html() {
		return this._mountHtml !== undefined ? this._mountHtml : this._widget.html;
	}

	get readonly() {
		return this._widget.readonly;
	}

	get showEmptyFields() {
		return this._widget.showEmptyFields;
	}

	get historyFillEnabled() {
		return this._widget.historyFillEnabled ?? false;
	}

	get submitGroup() {
		if (this.readonly) {
			return null;
		} else if (this._subForm) {
			return this._subForm.submitGroup;
		} else if (this._submitGroup) {
			return this._submitGroup;
		} else {
			return this.target.querySelector<HTMLElement>(
				"[data-role='submit-group']",
			);
		}
	}

	get submitButton(): SubmitButton | null {
		if (this.readonly) {
			return null;
		} else if (this._subForm) {
			return this._subForm.submitButton;
		} else if (this._submitButton) {
			return this._submitButton;
		} else if (this.submitGroup) {
			return this.submitGroup.querySelector<HTMLButtonElement>(
				"button[type='submit']",
			);
		} else {
			return this.target.querySelector<HTMLButtonElement>(
				"button[type='submit']",
			);
		}
	}

	get schema() {
		return this._mountSchema !== undefined
			? (this._mountSchema ?? [])
			: (this._widget.schema ?? []);
	}

	get submission() {
		return this._mountSubmission !== undefined
			? (this._mountSubmission ?? {})
			: (this._widget.submission ?? {});
	}

	get htmlFields() {
		return this._widget.htmlFields ?? {};
	}

	get messages() {
		if (this._subForm) {
			return this._subForm.messages;
		} else {
			return this._messages ?? {};
		}
	}

	get icon() {
		if (this._subForm) {
			return this._subForm.icon;
		} else {
			return this._icon ?? null;
		}
	}

	get error() {
		const error =
			this._error ??
			this.target.querySelector<HTMLElement>("[data-role='error']") ??
			primitives.error(undefined);

		if (
			typeof error.hasAttribute === "function" &&
			typeof error.setAttribute === "function"
		) {
			if (!error.hasAttribute("role")) error.setAttribute("role", "status");
			if (!error.hasAttribute("aria-live")) {
				error.setAttribute("aria-live", "polite");
			}
			if (!error.hasAttribute("aria-atomic")) {
				error.setAttribute("aria-atomic", "true");
			}
		}
		if (!error.id) {
			formErrorIdCounter += 1;
			error.id = `lp-form-error-${formErrorIdCounter}`;
		}
		if (!this.target.contains(error)) {
			const anchor = this.submitGroup || this.submitButton;
			anchor ? anchor.before(error) : this.target.prepend(error);
		}
		return error;
	}

	get canSubmitOffline() {
		if (this._subForm?.deferred) return false;
		return (
			this.target?.hasAttribute("lp-offline") &&
			typeof this._widget.offline === "function"
		);
	}

	async init() {
		try {
			await this._initialize();
		} catch (error) {
			this.destroy();
			throw error;
		}
	}

	async _initialize() {
		const prepend =
			this._mountPrepend !== undefined
				? this._mountPrepend
				: this._widget.prepend;
		const append =
			this._mountAppend !== undefined ? this._mountAppend : this._widget.append;
		const html = this.html ?? [];
		const schema = this.schema ?? [];

		try {
			if (schema.length > 0) {
				this.renderer = new FormRenderer(this);
				await this.renderer.render();
			} else if (html.length > 0) {
				this.target.replaceChildren(...html.filter(presentFragment));
			}

			this.target.setAttribute("autocomplete", "off");

			if (this._header && !this.target.contains(this._header)) {
				this.target.prepend(this._header);
			}

			if (Array.isArray(prepend)) {
				this.target.prepend(...prepend.filter(presentFragment));
			}

			const submitGroup = this.submitGroup ?? this.submitButton;
			if (Array.isArray(append)) {
				this.target.append(...append.filter(presentFragment));
				if (submitGroup) this.target.append(submitGroup);
			} else if (submitGroup && !this.target.contains(submitGroup)) {
				this.target.append(submitGroup);
			}

			if (this._editedMarker) {
				const autofillPanel = this.target.querySelector(
					"[data-role='autofill']",
				);
				if (autofillPanel) {
					autofillPanel.before(this._editedMarker);
				} else if (!this.target.contains(this._editedMarker)) {
					const markerAnchor = this.submitGroup ?? this.submitButton;
					if (markerAnchor) {
						markerAnchor.before(this._editedMarker);
					} else {
						this.target.append(this._editedMarker);
					}
				}
			}

			this._mountFooter();

			await initFormControls(this);
			if (this._destroyed) return;
			this._initSubmitButton();
			this._initOfflineState();
			this._initUnsavedState();
			this._initValidationState();

			this.target.setAttribute("rendered", "");
		} finally {
			this._mountHtml = undefined;
			this._mountPrepend = undefined;
			this._mountAppend = undefined;
		}
	}

	_mountFooter() {
		if (
			this._widget.mountFooter === false ||
			this.target.tagName !== "FORM" ||
			this.target.hasAttribute("data-option") ||
			this.target.closest("[data-role='form-footer']")
		) {
			return;
		}

		const autofillPanel = this.target.querySelector<HTMLElement>(
			"[data-role='autofill']",
		);
		const errorElement =
			this._error && this.target.contains(this._error)
				? this._error
				: this.target.querySelector<HTMLElement>("[data-role='error']");
		const submitAnchor = this.submitGroup ?? this.submitButton;
		const footerItems = [
			this._editedMarker && this.target.contains(this._editedMarker)
				? this._editedMarker
				: null,
			autofillPanel,
			errorElement && !autofillPanel?.contains(errorElement)
				? errorElement
				: null,
			submitAnchor && !autofillPanel?.contains(submitAnchor)
				? submitAnchor
				: null,
		].filter((item): item is HTMLElement => Boolean(item));

		if (!footerItems.length) return;

		let footer = this.target.querySelector<HTMLElement>(
			":scope > [data-role='form-footer']",
		);
		let inner = footer?.querySelector<HTMLElement>(".form-footer-inner");
		if (!footer || !inner) {
			footer = document.createElement("div");
			footer.dataset.role = "form-footer";
			footer.className = STYLES.form.footer.container;
			inner = document.createElement("div");
			inner.className = STYLES.form.footer.inner;
			footer.append(inner);
		}

		inner.append(...footerItems);
		this.target.append(footer);
	}

	_initOfflineState() {
		const viewElt = this._widget.view?.elt;
		if (viewElt && !this._offlineListener) {
			this._offlineListener = () => this.syncOfflineState();
			viewElt.addEventListener("offline-status", this._offlineListener);
		}

		this.syncOfflineState();
	}

	get tracksUnsavedState() {
		if (this._subForm && this._subForm.trackUnsavedState === false) {
			return false;
		}
		return this._widget.trackUnsavedState !== false;
	}

	_initUnsavedState() {
		if (
			this.readonly ||
			!this.submitButton ||
			this._unsavedStateListener ||
			this._widget.trackUnsavedState === false
		)
			return;

		this._unsavedStateListener = this.markUnsavedState;
		this._resetListener = () => queueMicrotask(this.clearUnsavedState);
		this.target.addEventListener("input", this._unsavedStateListener);
		this.target.addEventListener("change", this._unsavedStateListener);
		this.target.addEventListener("reset", this._resetListener);
		this.syncOfflineState();
	}

	_fieldErrorElement(control: ValidatableControl): HTMLElement | null {
		const explicitId = control.dataset.errorId;
		if (explicitId) {
			return document.getElementById(explicitId);
		}
		const field = control.closest(
			"[data-field-id], .form-field, [data-role='field']",
		);
		return (
			field?.querySelector<HTMLElement>("[data-role='field-error']") ?? null
		);
	}

	_syncControlValidity(
		control: ValidatableControl,
		{ fromEdit = false, force = false } = {},
	) {
		if (!control.willValidate || control.disabled) return;
		const serverInvalid =
			control.getAttribute("aria-invalid") === "true" &&
			!this._scriptFlaggedInvalid.has(control);
		if (serverInvalid && !fromEdit) return;
		if (
			!force &&
			!fromEdit &&
			!this._dirtyControls.has(control) &&
			control.getAttribute("aria-invalid") !== "true"
		) {
			return;
		}

		const isInvalid = !control.validity.valid;
		control.setAttribute("aria-invalid", isInvalid ? "true" : "false");
		if (isInvalid) {
			this._scriptFlaggedInvalid.add(control);
		} else {
			this._scriptFlaggedInvalid.delete(control);
		}

		const fieldError = this._fieldErrorElement(control);
		if (fieldError) {
			if (!fieldError.id) {
				formErrorIdCounter += 1;
				fieldError.id = `lp-field-error-${formErrorIdCounter}`;
			}
			setDescribedByToken(control, fieldError.id, isInvalid);
		}
	}

	_resetValidationState() {
		this._dirtyControls = new WeakSet();
		this._scriptFlaggedInvalid = new WeakSet();
		this.target
			.querySelectorAll<ValidatableControl>(VALIDATABLE_CONTROL_SELECTOR)
			.forEach((control) => {
				control.setAttribute("aria-invalid", "false");
				const fieldError = this._fieldErrorElement(control);
				if (fieldError?.id) {
					setDescribedByToken(control, fieldError.id, false);
				}
			});
	}

	_initValidationState() {
		if (this.readonly || !this.target || this._validationAbort) return;

		this.target
			.querySelectorAll<ValidatableControl>(VALIDATABLE_CONTROL_SELECTOR)
			.forEach((control) => {
				if (!control.hasAttribute("aria-invalid")) {
					control.setAttribute("aria-invalid", "false");
				}
			});

		const abort = new AbortController();
		this._validationAbort = abort;
		const options: AddEventListenerOptions = {
			capture: true,
			signal: abort.signal,
		};

		this.target.addEventListener(
			"invalid",
			(event) => {
				if (!isValidatableControl(event.target)) return;
				this._dirtyControls.add(event.target);
				this._syncControlValidity(event.target, { force: true });
			},
			options,
		);

		this.target.addEventListener(
			"blur",
			(event) => {
				if (!isValidatableControl(event.target)) return;
				this._syncControlValidity(event.target);
			},
			options,
		);

		this.target.addEventListener(
			"input",
			(event) => {
				if (!isValidatableControl(event.target)) return;
				this._dirtyControls.add(event.target);
				if (event.target.getAttribute("aria-invalid") === "true") {
					this._syncControlValidity(event.target, { fromEdit: true });
				}
			},
			options,
		);

		this.target.addEventListener(
			"change",
			(event) => {
				if (!isValidatableControl(event.target)) return;
				this._dirtyControls.add(event.target);
				this._syncControlValidity(event.target, { fromEdit: true });
			},
			options,
		);

		this.target.addEventListener(
			"reset",
			() => {
				queueMicrotask(() => {
					if (!this._destroyed) this._resetValidationState();
				});
			},
			options,
		);
	}

	markUnsavedState(event: Event | null = null) {
		if (!this.tracksUnsavedState) return;
		const control = event?.target;
		if (control) {
			const role =
				"dataset" in control &&
				control.dataset &&
				typeof control.dataset === "object" &&
				"role" in control.dataset
					? control.dataset.role
					: "getAttribute" in control &&
							typeof control.getAttribute === "function"
						? control.getAttribute("data-role")
						: undefined;
			if (
				!("matches" in control) ||
				typeof control.matches !== "function" ||
				!control.matches("input, select, textarea, [contenteditable='true']") ||
				role === "permission-picker" ||
				role === "restrict-group-input" ||
				("disabled" in control && control.disabled)
			) {
				return;
			}
		}

		this._queued = false;
		if (this._widget.markUnsavedState) {
			this._widget.markUnsavedState();
		} else {
			this._widget.unsavedState = true;
			this.syncOfflineState();
		}
	}

	clearUnsavedState() {
		if (this._widget.clearUnsavedState) {
			this._widget.clearUnsavedState();
		} else {
			this._widget.unsavedState = false;
		}
		if (!this._queued && !this._offlineBlocked && this.submitButton) {
			this.setSubmitButton({
				message: "submit",
				icon: this.icon,
				disabled: false,
			});
		}
	}

	success() {
		if (!this.submitButton) return;

		this._queued = false;
		this.clearUnsavedState();
		this.hideError();
		this.setSubmitButton({
			message: "submitted",
			icon: "check",
			fade: true,
			disabled: false,
		});
	}

	submitting() {
		if (!this.submitButton) return;
		if (this.syncOfflineState()) return;

		this._queued = false;
		this.setSubmitButton({
			message: "submitting",
			icon: "spinner",
			disabled: this.submitButton.disabled,
		});
		this.hideError();
	}

	setSubmitButton(attributes: SubmitButtonAttributes) {
		const { submitButton, submitGroup } = this;
		const { message, icon, disabled, fade = false } = attributes;
		if (!submitButton) return;
		let textElement = submitButton.querySelector<HTMLSpanElement>(
			"span[data-role='text']",
		);
		if (!textElement) {
			textElement = document.createElement("span");
			textElement.dataset.role = "text";
			submitButton.replaceChildren(textElement);
		}
		textElement.textContent = this.messages[message] ?? message ?? "";

		let iconWrapper = submitButton.querySelector<HTMLSpanElement>(
			"span[data-role='icon']",
		);
		if (icon) {
			if (!iconWrapper) {
				iconWrapper = document.createElement("span");
				iconWrapper.dataset.role = "icon";
				submitButton.prepend(iconWrapper);
			}
			const iconElement = createIcon(icon);
			iconWrapper.dataset.visible = "true";
			if (fade) {
				showBriefly(iconWrapper, iconElement);
			} else {
				iconWrapper.replaceChildren(iconElement);
			}
		} else if (iconWrapper) {
			iconWrapper.replaceChildren();
			iconWrapper.dataset.visible = "false";
		}

		submitButton.dataset.visible = "true";
		submitButton.classList.remove("hidden");
		submitButton.disabled = Boolean(disabled);
		submitButton.setAttribute("aria-disabled", disabled ? "true" : "false");
		submitButton.classList.toggle("opacity-75", Boolean(disabled));
		submitButton.classList.toggle("cursor-not-allowed", Boolean(disabled));
		submitButton.classList.toggle("pointer-events-none", Boolean(disabled));
		if (submitGroup) submitGroup.dataset.visible = "true";
	}

	queued() {
		if (!this.submitButton) return;

		this._queued = true;
		this.clearUnsavedState();
		this.hideError();
		this.setSubmitButton({
			message: "queued",
			icon: "offline",
			disabled: false,
		});
	}

	clearQueued() {
		if (!this._queued) return;
		this._queued = false;
		this.clearUnsavedState();
		this.syncOfflineState();
	}

	toggleSubForm(form?: FormControllerSubForm | null) {
		if (form) {
			this.hideSubmitGroup();
			this._subForm = form;
		} else {
			this._subForm = null;
			this.showSubmitGroup();
		}
		this._initSubmitButton();
		this.syncOfflineState();
	}

	_detachSubmitListener() {
		if (this._submitListenerTarget && this._submitListenerEvent) {
			this._submitListenerTarget.removeEventListener(
				this._submitListenerEvent,
				this.submitting,
			);
		}
		this._submitListenerTarget = null;
		this._submitListenerEvent = null;
	}

	_initSubmitButton() {
		const submitButton = this.submitButton;
		if (!this.messages?.submit || !submitButton) return;

		this.setSubmitButton({ message: "submit", icon: this.icon });
		this._detachSubmitListener();
		if (!this.messages?.submitting) return;

		const formTarget =
			submitButton.form ??
			(this.target.tagName === "FORM" ? this.target : null);
		if (formTarget) {
			this._submitListenerTarget = formTarget;
			this._submitListenerEvent = "submit";
			formTarget.addEventListener("submit", this.submitting);
		} else {
			this._submitListenerTarget = submitButton;
			this._submitListenerEvent = "click";
			submitButton.addEventListener("click", this.submitting);
		}
	}

	syncOfflineState() {
		if (!this.submitButton) return false;

		const blocked = Boolean(
			this._widget.view?.offline && !this.canSubmitOffline,
		);
		const wasBlocked = this._offlineBlocked;
		if (blocked) {
			this._offlineBlocked = true;
			this.hideError();
			this.setSubmitButton({
				message: "Server Offline",
				icon: "offline",
				disabled: true,
			});
			return true;
		}

		this._offlineBlocked = false;
		if (this._queued) return false;
		if (this.submitButton.disabled && !wasBlocked) return false;

		if (this.tracksUnsavedState && this._widget.unsavedState) {
			this.setSubmitButton({
				message: "submit",
				icon: "builder.unsaved",
				disabled: false,
			});
			return false;
		}

		if (wasBlocked) {
			this.setSubmitButton({
				message: "submit",
				icon: this.icon,
				disabled: false,
			});
		}
		return false;
	}

	showError(error: string) {
		const errorElement = this.error;
		if (!errorElement) return;

		withTransition(() => {
			errorElement.textContent = error;
			errorElement.dataset.visible = "true";
			this.setSubmitButton({
				message: "submit",
				icon: this.icon,
				disabled: false,
			});
			this.syncOfflineState();
		});
	}

	hideError() {
		if (!this.error) return;

		this.error.textContent = "";
		this.error.dataset.visible = "false";
	}

	showSubmitButton() {
		if (!this.submitButton) return;

		this.hideError();
		this.setSubmitButton({
			message: "submit",
			icon: this.icon,
			disabled: false,
		});
		this.syncOfflineState();
	}

	showSubmitGroup() {
		if (!this.submitGroup) return;

		this.hideError();
		this.setSubmitButton({
			message: "submit",
			icon: this.icon,
			disabled: false,
		});
		this.syncOfflineState();
	}

	hideSubmitGroup() {
		if (!this.submitGroup) return;

		this.hideError();
		this.submitGroup.dataset.visible = "false";
		const submitButton = this.submitButton;
		if (!submitButton) throw new TypeError("Submit group has no submit button");
		submitButton.disabled = true;
	}

	hideSubmitButton() {
		if (!this.submitButton) return;

		this.hideError();
		this.submitButton.dataset.visible = "false";
		this.submitButton.disabled = true;
	}

	resetSubmitButton() {
		this._queued = false;
		this.setSubmitButton({
			message: "submit",
			icon: this.icon,
			disabled: false,
		});
		this.hideError();
		this.syncOfflineState();
	}

	destroy() {
		if (this._destroyed) return;
		this._destroyed = true;
		this._detachSubmitListener();
		if (this._offlineListener) {
			this._widget.view?.elt?.removeEventListener(
				"offline-status",
				this._offlineListener,
			);
			this._offlineListener = null;
		}
		if (this._unsavedStateListener) {
			this.target?.removeEventListener("input", this._unsavedStateListener);
			this.target?.removeEventListener("change", this._unsavedStateListener);
			this._unsavedStateListener = null;
		}
		if (this._resetListener) {
			this.target?.removeEventListener("reset", this._resetListener);
			this._resetListener = null;
		}
		if (this._validationAbort) {
			this._validationAbort.abort();
			this._validationAbort = null;
		}
		if (this.renderer) this.renderer.destroy();
		this.destroyables.forEach((destroyable) => {
			if (destroyable.destroy) destroyable.destroy();
		});
		this.destroyables = [];
	}
}
