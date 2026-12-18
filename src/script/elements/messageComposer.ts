import { STYLES } from "../generated/styles.mjs";
import { createIcon } from "../shared/icons.ts";
import { ENDPOINTS, Modal, QueryLifecycle, request } from "../shared/index.ts";
import { createModalDialog } from "../shared/modalShell.ts";
import type { RequestResult } from "../types/api.d.ts";
import type {
	MessageLink,
	MessageLinkCheckResponse,
	MessageSendResponse,
} from "../types/messaging.d.ts";
import { FacetsBox } from "./combobox/index.ts";

export type ComposerView = NonNullable<
	ConstructorParameters<typeof Modal>[0]
> & {
	elt?: HTMLElement | null;
	operationId?(): string;
	MessageComposer?: MessageComposer | null;
};

export interface ComposerRecipient {
	id?: string | null;
	name?: string | null;
	available?: boolean;
}

export interface ComposerOpenOptions {
	includePageLinkOption?: boolean;
	defaultIncludePageLink?: boolean;
	pageLinkOverride?: string | null;
}

interface ComposerOptions {
	onSent?: ((response: RequestResult<MessageSendResponse>) => unknown) | null;
}

type LinkCheckState = "idle" | "checking" | "allowed" | "denied";

const UNSHAREABLE_PREFIXES = [
	"/messages",
	"/tools/reports",
	"/automations",
	"/tools/api-plan",
	"/users/login",
	"/users/agent-login",
	"/offline",
	"/privacy-policy",
	"/reporting_privacy",
	"/l",
	"/api",
	"/assets",
	"/public",
	"/oauth",
	"/process",
	"/testing",
	"/reference",
];

function isUnshareablePath(pathname: string): boolean {
	return UNSHAREABLE_PREFIXES.some(
		(prefix) => pathname === prefix || pathname.startsWith(`${prefix}/`),
	);
}

function findActiveTabId(root: ParentNode | null | undefined): string | null {
	if (!root || typeof root.querySelector !== "function") return null;
	const tabsContainer = root.querySelector("#tabs");
	const activeTab =
		tabsContainer?.querySelector<HTMLElement>(
			"[lp-component][data-tab='true'][data-visible='true']",
		) ||
		root.querySelector<HTMLElement>(
			"[lp-component][data-tab='true'][data-visible='true']",
		);
	const id = activeTab?.id?.trim();
	return id || null;
}

function findOpenTaskKey(root: ParentNode | null | undefined): string | null {
	if (!root || typeof root.querySelector !== "function") return null;
	const tasksTab = root.querySelector<HTMLElement>("#tasks");
	if (tasksTab?.dataset.visible !== "true") return null;
	const openRow =
		tasksTab.querySelector<HTMLElement>(
			"li[lp-component][data-kind='task'][data-open]:not([data-open='false'])",
		) ||
		tasksTab
			.querySelector<HTMLElement>(
				"[data-role='chip-drawer'][data-visible='true']",
			)
			?.closest?.<HTMLElement>("li[lp-component][data-kind='task']");
	const key = openRow?.dataset?.key?.trim();
	return key || null;
}

export function captureCurrentPageLink(
	view?: ComposerView | null,
): string | null {
	if (typeof window === "undefined" || !window.location) return null;
	const pathname = String(window.location.pathname || "/").trim();
	if (!pathname.startsWith("/") || pathname.startsWith("//")) return null;
	if (isUnshareablePath(pathname)) return null;

	const search = String(window.location.search || "");
	const root =
		view?.elt ||
		(typeof document !== "undefined"
			? document.querySelector<HTMLElement>("[lp-view]")
			: null);

	const openTaskKey = findOpenTaskKey(root);
	if (openTaskKey) return `/tasks/${openTaskKey}`;

	const activeTabId = findActiveTabId(root);
	if (
		pathname.startsWith("/tasks/") &&
		pathname !== "/tasks/index" &&
		activeTabId &&
		activeTabId !== "tasks" &&
		root?.dataset?.kind === "page" &&
		root.dataset.key
	) {
		const params = new URLSearchParams();
		params.set("tab", activeTabId);
		return `/pages/${root.dataset.key}?${params.toString()}`;
	}

	if (activeTabId) {
		const params = new URLSearchParams(search);
		params.set("tab", activeTabId);
		const query = params.toString();
		return query ? `${pathname}?${query}` : pathname;
	}

	return `${pathname}${search}`;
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
	declare includePageLink?: HTMLInputElement | null;
	declare linkPreview?: HTMLElement | null;
	declare linkError?: HTMLElement | null;
	declare pageLinkUrl?: string | null;
	declare verifiedLink?: MessageLink | null;
	declare linkState?: LinkCheckState;
	declare linkErrorMessage?: string | null;
	declare _submitting?: boolean;
	declare _linkCheckLifecycle?: QueryLifecycle | null;

	constructor(view: ComposerView, { onSent = null }: ComposerOptions = {}) {
		this.view = view;
		this.onSent = onSent;
		this.operationId = null;
		this._submitting = false;
		this.linkState = "idle";
		this.pageLinkUrl = null;
		this.verifiedLink = null;
		this.linkErrorMessage = null;
		this._linkCheckLifecycle = null;
		this._submit = this._submit.bind(this);
		this._bodyKeydown = this._bodyKeydown.bind(this);
		this._recipientUpdated = this._recipientUpdated.bind(this);
		this._linkToggleChanged = this._linkToggleChanged.bind(this);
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
				"fixed bottom-4 right-4 z-50 hidden rounded-md bg-user-solid px-4 py-3 font-medium text-white shadow-lg";
			document.body.appendChild(this.confirmation);
		}
		return this;
	}

	_buildModal({ showPageLinkOption = false } = {}) {
		const spinner = createIcon("spinner").outerHTML;
		const checkIcon = showPageLinkOption
			? createIcon("check", STYLES.checkbox.icon).outerHTML
			: "";
		const pageLinkMarkup = showPageLinkOption
			? `
					<div data-role="message-link-section" class="space-y-1.5">
						<label class="${STYLES.checkbox.label} cursor-pointer items-center font-medium">
							<span class="${STYLES.checkbox.container}">
								<input type="checkbox" data-role="include-page-link" data-kind="user"
									class="${STYLES.checkbox.default}">
								${checkIcon}
							</span>
							<span>Include a link to this page</span>
						</label>
						<p data-role="message-link-preview" class="hidden text-xs text-base-medium"></p>
						<p data-role="message-link-error" role="alert" class="hidden text-sm text-delete-default"></p>
					</div>`
			: "";
		const { modal } = createModalDialog({
			title: "New message",
			titleId: "message-composer-title",
			titleClass: "text-xl font-bold text-base-dark",
			widthClass: "w-[min(32rem,calc(100vw-2rem))]",
			kind: "user",
			role: "message-composer",
			omitBody: true,
			contentHtml: `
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
					</label>${pageLinkMarkup}
					<p data-role="message-compose-error" class="hidden text-sm text-delete-default"></p>
					<div class="${STYLES.modal.actions}">
						<button type="submit" data-kind="user" class="${STYLES.button.submit}">
							<span data-role="icon" data-visible="false" aria-hidden="true">${spinner}</span>
							<span data-role="text">Send</span>
						</button>
					</div>
				</form>`,
		});
		return modal;
	}

	async open(
		recipient: ComposerRecipient | null = null,
		trigger: HTMLElement | null = null,
		{
			includePageLinkOption = false,
			defaultIncludePageLink = false,
			pageLinkOverride = null,
		}: ComposerOpenOptions = {},
	) {
		await this.close();
		const capturedLink = includePageLinkOption
			? pageLinkOverride || captureCurrentPageLink(this.view)
			: null;
		this.pageLinkUrl = capturedLink;
		const modal = this._buildModal({
			showPageLinkOption: Boolean(capturedLink),
		});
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
		this.includePageLink = this.form?.querySelector<HTMLInputElement>(
			"[data-role='include-page-link']",
		);
		this.linkPreview = this.form?.querySelector<HTMLElement>(
			"[data-role='message-link-preview']",
		);
		this.linkError = this.form?.querySelector<HTMLElement>(
			"[data-role='message-link-error']",
		);
		if (!this.form || !this.input) return;
		this.recipient = new FacetsBox(this.input);
		this.recipient.init();
		this.input.addEventListener("updated", this._recipientUpdated);
		this.includePageLink?.addEventListener("change", this._linkToggleChanged);
		this.body?.addEventListener("keydown", this._bodyKeydown);
		this.form.addEventListener("submit", this._submit);
		this._activate(recipient);
		if (defaultIncludePageLink && this.includePageLink && capturedLink) {
			this.includePageLink.checked = true;
			void this._syncPageLinkCheck();
		}
	}

	_linkLifecycle(): QueryLifecycle | null {
		if (!this._linkCheckLifecycle && typeof QueryLifecycle === "function") {
			this._linkCheckLifecycle = new QueryLifecycle();
		}
		return this._linkCheckLifecycle ?? null;
	}

	_selectedRecipientKey(): string | null {
		const selected = this.recipient?.selectedOptions?.[0];
		const selectedKey =
			typeof selected?.recipient_key === "string"
				? selected.recipient_key
				: null;
		return selectedKey || selected?.id || null;
	}

	_renderLinkStatus() {
		const checked = Boolean(this.includePageLink?.checked);
		if (this.linkPreview) {
			if (checked && this.linkState === "checking") {
				this.linkPreview.textContent = "Checking access...";
				this.linkPreview.classList.remove("hidden");
			} else if (
				checked &&
				this.linkState === "allowed" &&
				this.verifiedLink?.label
			) {
				this.linkPreview.textContent = `Links to: ${this.verifiedLink.label}`;
				this.linkPreview.classList.remove("hidden");
			} else {
				this.linkPreview.textContent = "";
				this.linkPreview.classList.add("hidden");
			}
		}
		if (this.linkError) {
			if (checked && this.linkState === "denied" && this.linkErrorMessage) {
				this.linkError.textContent = this.linkErrorMessage;
				this.linkError.classList.remove("hidden");
			} else {
				this.linkError.textContent = "";
				this.linkError.classList.add("hidden");
			}
		}
		this._syncSubmitState();
	}

	_syncSubmitState() {
		if (!this.submit) return;
		const blockedByLink = Boolean(
			this.includePageLink?.checked &&
				(this.linkState === "checking" || this.linkState === "denied"),
		);
		this.submit.disabled = Boolean(this._submitting) || blockedByLink;
	}

	async _syncPageLinkCheck() {
		const lifecycle = this._linkLifecycle();
		if (!this.includePageLink?.checked || !this.pageLinkUrl) {
			lifecycle?.invalidate?.();
			this.linkState = "idle";
			this.verifiedLink = null;
			this.linkErrorMessage = null;
			this._renderLinkStatus();
			return;
		}
		const recipientKey = this._selectedRecipientKey();
		if (!recipientKey) {
			lifecycle?.invalidate?.();
			this.linkState = "idle";
			this.verifiedLink = null;
			this.linkErrorMessage = null;
			this._renderLinkStatus();
			return;
		}
		const token = lifecycle?.begin({ recipientKey, url: this.pageLinkUrl });
		if (lifecycle && !token) return;
		this.linkState = "checking";
		this.verifiedLink = null;
		this.linkErrorMessage = null;
		this._renderLinkStatus();
		const response = await request.get<MessageLinkCheckResponse>(
			ENDPOINTS.messages.checkLink,
			{
				recipient: recipientKey,
				url: this.pageLinkUrl,
			},
			token ? { signal: token.signal } : {},
		);
		if (lifecycle && token && !lifecycle.isCurrent(token)) return;
		if (!this.includePageLink?.checked) return;
		if (!response?.ok) {
			this.linkState = "denied";
			this.verifiedLink = null;
			this.linkErrorMessage =
				response?.error || "Could not verify link permissions.";
			this._renderLinkStatus();
			return;
		}
		if (response.allowed && response.link) {
			this.linkState = "allowed";
			this.verifiedLink = response.link;
			this.linkErrorMessage = null;
			this._renderLinkStatus();
			return;
		}
		this.linkState = "denied";
		this.verifiedLink = null;
		this.linkErrorMessage =
			response.error ||
			"This recipient does not have permission to view this page.";
		this._renderLinkStatus();
	}

	_linkToggleChanged() {
		if (!this.includePageLink?.checked && this.error) {
			this.error.classList.add("hidden");
			this.error.textContent = "";
		}
		void this._syncPageLinkCheck();
	}

	_recipientUpdated(event: Event) {
		if (event instanceof CustomEvent) {
			const detail: unknown = event.detail;
			if (
				detail &&
				typeof detail === "object" &&
				"options" in detail &&
				detail.options &&
				Object.keys(detail.options).length
			) {
				this.body?.focus();
			}
		}
		if (this.includePageLink?.checked) {
			void this._syncPageLinkCheck();
		}
	}

	_setSubmitting(value: boolean) {
		this._submitting = value;
		if (!this.submit) return;
		this._syncSubmitState();
		const icon = this.submit.querySelector<HTMLElement>("[data-role='icon']");
		if (icon) icon.dataset.visible = value ? "true" : "false";
	}

	_activate(recipient: ComposerRecipient | null = null) {
		if (!this.error || !this.recipient) return;
		this.operationId = this.view.operationId?.() || crypto.randomUUID();
		this.error.classList.add("hidden");
		this.error.textContent = "";
		this.linkState = "idle";
		this.verifiedLink = null;
		this.linkErrorMessage = null;
		if (this.includePageLink) this.includePageLink.checked = false;
		this._renderLinkStatus();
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

	_bodyKeydown(event: KeyboardEvent) {
		if (
			(event.metaKey || event.ctrlKey) &&
			!event.altKey &&
			event.key === "Enter"
		) {
			event.preventDefault();
			this.form?.requestSubmit();
		}
	}

	_releaseModal(controller: ComposerModal) {
		this._linkCheckLifecycle?.invalidate?.();
		this.form?.removeEventListener("submit", this._submit);
		this.body?.removeEventListener("keydown", this._bodyKeydown);
		this.input?.removeEventListener("updated", this._recipientUpdated);
		this.includePageLink?.removeEventListener(
			"change",
			this._linkToggleChanged,
		);
		this.recipient?.destroy?.();
		this.form = null;
		this.input = null;
		this.body = null;
		this.submit = null;
		this.error = null;
		this.recipient = null;
		this.includePageLink = null;
		this.linkPreview = null;
		this.linkError = null;
		this.pageLinkUrl = null;
		this.verifiedLink = null;
		this.linkState = "idle";
		this.linkErrorMessage = null;
		this._submitting = false;
		this.dialog = null;
		if (this.modalController === controller) this.modalController = null;
	}

	async _submit(event: SubmitEvent) {
		event.preventDefault();
		const { error, input, form, body, recipient, confirmation } = this;
		if (!error || !input || !form || !body || !recipient || !confirmation)
			return;
		const recipientKey = this._selectedRecipientKey();
		if (!recipientKey) {
			error.textContent = "Choose a message recipient.";
			error.classList.remove("hidden");
			input.focus();
			return;
		}
		if (this.includePageLink?.checked) {
			if (this.linkState === "idle") {
				await this._syncPageLinkCheck();
			}
			if (this.linkState !== "allowed") {
				this._renderLinkStatus();
				return;
			}
		}
		const data = new FormData(form);
		data.set("recipient", recipientKey);
		data.set("operation_id", this.operationId || crypto.randomUUID());
		if (this.includePageLink?.checked && this.pageLinkUrl) {
			data.set("link_url", this.verifiedLink?.path || this.pageLinkUrl);
		}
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
		this._linkCheckLifecycle?.destroy();
		this._linkCheckLifecycle = null;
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
