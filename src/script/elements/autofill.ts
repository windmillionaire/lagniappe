import type { FormController } from "../forms/controller.ts";
import { withTransition } from "../shared/transitions.ts";
import { BaseUpload } from "./base/baseUpload.ts";
import { UploadMenu, uploadElement } from "./upload.ts";

const AUTOFILL_DROPZONE_TEXT = "Click or drop to add a related image or PDF";

export interface AutofillParent {
	target: HTMLElement;
	form?: Pick<FormController, "toggleSubForm"> | null;
}

export class AutofillUpload extends BaseUpload {
	declare parent: AutofillParent;
	declare _listenerTarget: HTMLElement;
	declare name: "autofill";
	declare icon: string;
	declare deferred: boolean;
	declare messages: Record<string, string>;
	declare context: ReturnType<typeof uploadElement.contextUpload>;
	declare menuOptions: string[];
	declare _initialized: boolean;
	declare _keyboardInsetActive: boolean;

	constructor(attributes: {
		target: HTMLElement;
		parent: AutofillParent;
		listenerTarget?: HTMLElement;
	}) {
		super(attributes);
		this.parent = attributes.parent;
		this._listenerTarget = attributes.listenerTarget ?? this.parent.target;
		this.target = attributes.target;
		this.name = "autofill";
		this.icon = "generate";
		this.trackUnsavedState = false;
		this.uploadType = "file";
		this.deferred = true;

		this.messages = {
			submit: "Autofill Form",
			submitting: "Starting...",
			submitted: "Autofill queued",
		};

		this.context = uploadElement.contextUpload({
			text: AUTOFILL_DROPZONE_TEXT,
			descriptionPlaceholder: "Describe what to extract or fill in…",
		});
		this.context.element.dataset.role = "autofill-context";
		this.inputName = "autofill-file";
		this.dropzone = this.context.dropzone;
		this.menuOptions = ["remove", "replace", "paste"];
		this.uploadMenu = new UploadMenu(this);

		this._initialized = false;
		this._keyboardInsetActive = false;
		this._click = this._click.bind(this);
		this._syncKeyboardInset = this._syncKeyboardInset.bind(this);
	}

	async init() {
		this.disposables.listen(this._listenerTarget, "click", this._click);
	}

	get submitGroup() {
		return this.target.querySelector<HTMLElement>(
			"[data-role='autofill-submit-group']",
		);
	}

	get submitButton() {
		return (
			this.submitGroup?.querySelector<HTMLButtonElement>(
				"button[type='submit']",
			) ?? null
		);
	}

	_footer(): HTMLElement | null {
		return this.target.closest<HTMLElement>("[data-role='form-footer']");
	}

	_syncKeyboardInset() {
		const footer = this._footer();
		if (!footer) return;
		const vv = typeof window !== "undefined" ? window.visualViewport : null;
		if (!vv || this.target.dataset.visible !== "true") {
			footer.style.removeProperty("--autofill-keyboard-inset");
			return;
		}
		// Ignore pinch-zoom; only lift the sticky footer when an overlay keyboard
		// (e.g. iOS Safari) obscures the bottom of the layout viewport.
		const obscured =
			vv.scale <= 1.01
				? Math.max(
						0,
						Math.round(window.innerHeight - (vv.height + vv.offsetTop)),
					)
				: 0;
		if (obscured > 0) {
			footer.style.setProperty("--autofill-keyboard-inset", `${obscured}px`);
		} else {
			footer.style.removeProperty("--autofill-keyboard-inset");
		}
	}

	_bindKeyboardInset() {
		const vv = typeof window !== "undefined" ? window.visualViewport : null;
		if (vv && !this._keyboardInsetActive) {
			vv.addEventListener("resize", this._syncKeyboardInset);
			vv.addEventListener("scroll", this._syncKeyboardInset);
			this._keyboardInsetActive = true;
		}
		this._syncKeyboardInset();
	}

	_unbindKeyboardInset() {
		const vv = typeof window !== "undefined" ? window.visualViewport : null;
		if (vv && this._keyboardInsetActive) {
			vv.removeEventListener("resize", this._syncKeyboardInset);
			vv.removeEventListener("scroll", this._syncKeyboardInset);
			this._keyboardInsetActive = false;
		}
		this._footer()?.style.removeProperty("--autofill-keyboard-inset");
	}

	_canFallbackToMultipart() {
		return false;
	}

	async _click(e: Event) {
		const role =
			e.target instanceof Element
				? e.target.closest("button")?.dataset.role
				: undefined;
		if (role !== "cancel-autofill" && role !== "show-autofill") return;

		e.preventDefault();
		e.stopPropagation();

		if (!this._initialized) {
			await super.init();
			if (this.submitGroup) this.target.append(this.submitGroup);
			this._initialized = true;
		}

		await withTransition(
			() => {
				if (role === "show-autofill") {
					this.target.dataset.visible = "true";
					this.parent.form?.toggleSubForm(this);
					this._bindKeyboardInset();
					this.target.querySelector("textarea")?.focus({ preventScroll: true });
					this.target.scrollIntoView?.({ block: "nearest" });
				} else if (role === "cancel-autofill") {
					this.target.dataset.visible = "false";
					this._unbindKeyboardInset();
					this.parent.form?.toggleSubForm();
					this.reset();
					const textarea = this.target.querySelector("textarea");
					if (textarea) textarea.value = "";
				}
			},
			{ label: `autofill:${role}` },
		);
	}

	reset() {
		if (this.target.dataset.visible !== "true") {
			this._unbindKeyboardInset();
		}
		super.reset();
	}

	destroy() {
		this._unbindKeyboardInset();
		super.destroy();
	}

	get html() {
		return [this.context.element];
	}
}
