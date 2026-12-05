import { STYLES } from "../generated/styles.mjs";
import { createIcon } from "../shared/icons.ts";
import { ENDPOINTS, Modal, request } from "../shared/index.ts";
import type { RequestResult } from "../types/api.d.ts";
import type { MessageSendResponse } from "../types/messaging.d.ts";
import { FacetsBox } from "./combobox/index.ts";

export type ComposerView = NonNullable<
	ConstructorParameters<typeof Modal>[0]
> & {
	operationId?(): string;
	MessageComposer?: MessageComposer | null;
};

export interface ComposerRecipient {
	id?: string | null;
	name?: string | null;
	available?: boolean;
}

interface ComposerOptions {
	onSent?: ((response: RequestResult<MessageSendResponse>) => unknown) | null;
}

class ComposerModal extends Modal {
	declare composer: MessageComposer;

	constructor(composer: MessageComposer, trigger: HTMLElement | null = null) {
		super(composer.view, trigger);
		this.composer = composer;
	}

	_detach(restoreFocus = true) {
		const hadModal = Boolean(this._modal);
		super._detach(restoreFocus);
		if (hadModal) this.composer._releaseModal(this);
	}

	destroy() {
		this.composer._releaseModal(this);
		super.destroy();
	}
}

/**
 * Shared modal used by the notification menu and messages page.
 *
 */
export class MessageComposer {
	declare view: ComposerView;
	declare onSent: ComposerOptions["onSent"];
	declare operationId: string | null;
	declare confirmation?: HTMLElement | null;
	declare confirmationTimer?: ReturnType<typeof setTimeout>;
	declare modalController?: ComposerModal | null;
	declare dialog?: HTMLDialogElement | null;
	declare form?: HTMLFormElement | null;
	declare input?: HTMLInputElement | null;
	declare body?: HTMLTextAreaElement | null;
	declare submit?: HTMLButtonElement | null;
	declare error?: HTMLElement | null;
	declare recipient?: FacetsBox | null;

	constructor(view: ComposerView, { onSent = null }: ComposerOptions = {}) {
		this.view = view;
		this.onSent = onSent;
		this.operationId = null;
		this._submit = this._submit.bind(this);
		this._recipientUpdated = this._recipientUpdated.bind(this);
	}

	init() {
		this.confirmation = document.querySelector(
			"[data-role='message-compose-confirmation']",
		);
		if (!this.confirmation) {
			this.confirmation = document.createElement("div");
			this.confirmation.dataset.role = "message-compose-confirmation";
			this.confirmation.setAttribute("role", "status");
			this.confirmation.className =
				"fixed bottom-4 right-4 z-50 hidden rounded-md bg-user-default px-4 py-3 font-medium text-white shadow-lg";
			document.body.appendChild(this.confirmation);
		}
		return this;
	}

	_buildModal() {
		const spinner = createIcon("spinner").outerHTML;
		const modal = document.createElement("dialog");
		modal.id = "modal";
		modal.setAttribute("closedby", "any");
		modal.dataset.role = "message-composer";
		modal.dataset.kind = "user";
		modal.className = STYLES.modal.wrapper;
		modal.setAttribute("aria-labelledby", "message-composer-title");
		modal.innerHTML = `
			<div id="modal-content" class="${STYLES.modal.content} w-[min(32rem,calc(100vw-2rem))]">
				<div class="${STYLES.modal.header}">
					<h2 id="message-composer-title" class="text-xl font-bold text-base-dark">New message</h2>
					<button type="button" lp-control="close" class="${STYLES.button.close}">Close</button>
				</div>
				<form data-role="message-compose-form" data-kind="user" class="space-y-4 p-5 sm:p-6 pb-6">
					<label class="block text-sm font-medium">To
						<input type="search" name="recipient" data-index="user" data-permission="message"
							data-kind="user"
							data-placeholder="Search managed users"
							class="${STYLES.input} mt-1">
					</label>
					<label class="block text-sm font-medium">Message
						<textarea name="body" data-kind="user" maxlength="1000" required rows="5"
							class="${STYLES.textarea} mt-1"></textarea>
					</label>
					<p data-role="message-compose-error" class="hidden text-sm text-delete-default"></p>
					<div class="${STYLES.modal.actions}">
						<button type="submit" data-kind="user" class="${STYLES.button.submit}">
							<span data-role="icon" data-visible="false" aria-hidden="true">${spinner}</span>
							<span data-role="text">Send</span>
						</button>
					</div>
				</form>
			</div>`;
		return modal;
	}

	async open(
		recipient: ComposerRecipient | null = null,
		trigger: HTMLElement | null = null,
	) {
		await this.close();
		const modal = this._buildModal();
		const controller = new ComposerModal(this, trigger);
		this.modalController = controller;
		await controller.attach(modal, this);
		this.dialog = modal;
		this.form = modal.querySelector<HTMLFormElement>(
			"[data-role='message-compose-form']",
		);
		this.input = this.form?.querySelector<HTMLInputElement>(
			"input[data-index='user']",
		);
		this.body = this.form?.querySelector<HTMLTextAreaElement>(
			"textarea[name='body']",
		);
		this.submit = this.form?.querySelector<HTMLButtonElement>(
			"button[type='submit']",
		);
		this.error = this.form?.querySelector<HTMLElement>(
			"[data-role='message-compose-error']",
		);
		if (!this.form || !this.input) return;
		this.recipient = new FacetsBox(this.input);
		this.recipient.init();
		this.input.addEventListener("updated", this._recipientUpdated);
		this.form.addEventListener("submit", this._submit);
		this._activate(recipient);
	}

	_recipientUpdated(event: Event) {
		if (!(event instanceof CustomEvent)) return;
		const detail: unknown = event.detail;
		if (
			detail &&
			typeof detail === "object" &&
			"options" in detail &&
			detail.options &&
			Object.keys(detail.options).length
		)
			this.body?.focus();
	}

	_setSubmitting(value: boolean) {
		if (!this.submit) return;
		this.submit.disabled = value;
		const icon = this.submit.querySelector<HTMLElement>("[data-role='icon']");
		if (icon) icon.dataset.visible = value ? "true" : "false";
	}

	_activate(recipient: ComposerRecipient | null = null) {
		if (!this.error || !this.recipient) return;
		this.operationId = this.view.operationId?.() || crypto.randomUUID();
		this.error.classList.add("hidden");
		this.error.textContent = "";
		this.recipient.clear({ notify: false });
		if (recipient?.id && recipient?.available !== false) {
			this.recipient.addOption(
				{
					id: recipient.id,
					name: recipient.name ?? undefined,
					kind: "user",
				},
				true,
			);
		}
		(recipient ? this.body : this.input)?.focus();
	}

	async close() {
		await this.modalController?.remove();
	}

	_releaseModal(controller: ComposerModal) {
		this.form?.removeEventListener("submit", this._submit);
		this.input?.removeEventListener("updated", this._recipientUpdated);
		this.recipient?.destroy?.();
		this.form = null;
		this.input = null;
		this.body = null;
		this.submit = null;
		this.error = null;
		this.recipient = null;
		this.dialog = null;
		if (this.modalController === controller) this.modalController = null;
	}

	async _submit(event: SubmitEvent) {
		event.preventDefault();
		const { error, input, form, body, recipient, confirmation } = this;
		if (!error || !input || !form || !body || !recipient || !confirmation)
			return;
		const selected = recipient.selectedOptions?.[0];
		const selectedKey =
			typeof selected?.recipient_key === "string"
				? selected.recipient_key
				: null;
		const recipientKey = selectedKey || selected?.id;
		if (!recipientKey) {
			error.textContent = "Choose a message recipient.";
			error.classList.remove("hidden");
			input.focus();
			return;
		}
		const data = new FormData(form);
		data.set("recipient", recipientKey);
		data.set("operation_id", this.operationId || crypto.randomUUID());
		this._setSubmitting(true);
		let response: RequestResult<MessageSendResponse> | undefined;
		try {
			response = await request.post<MessageSendResponse>(
				ENDPOINTS.messages.send,
				data,
			);
		} finally {
			this._setSubmitting(false);
		}
		if (!response?.ok) {
			error.textContent = response?.error || "Message could not be sent.";
			error.classList.remove("hidden");
			return;
		}
		body.value = "";
		recipient.clear({ notify: false });
		await this.close();
		confirmation.textContent = "Message sent.";
		confirmation.classList.remove("hidden");
		clearTimeout(this.confirmationTimer);
		this.confirmationTimer = setTimeout(
			() => confirmation.classList.add("hidden"),
			3000,
		);
		await this.onSent?.(response);
	}

	destroy() {
		clearTimeout(this.confirmationTimer);
		this.modalController?.destroy();
	}
}

export const ensureMessageComposer = (
	view: ComposerView,
	options: ComposerOptions = {},
) => {
	if (!view.MessageComposer) {
		view.MessageComposer = new MessageComposer(view, options).init();
	} else if (options.onSent) {
		view.MessageComposer.onSent = options.onSent;
	}
	return view.MessageComposer;
};
