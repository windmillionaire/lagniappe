import type { Dropdown } from "../elements/combobox/dropdown.ts";
import type { ensureMessageComposer } from "../elements/messageComposer.ts";
import { primitives } from "../elements/primitives.ts";
import { STYLES } from "../generated/styles.mjs";
import { createIcon } from "../shared/icons.ts";
import { ENDPOINTS, request } from "../shared/index.ts";
import { QueryLifecycle, type QueryToken } from "../shared/queryLifecycle.ts";
import type { RequestResult } from "../types/api.d.ts";
import type {
	MessageConversation,
	MessageEntry,
	MessageLink,
	MessageSendResponse,
} from "../types/messaging.d.ts";
import Core, { type ReconcileChange } from "./base/core.ts";

const MESSAGE_POLL_SUBSCRIPTION = "view:channel:messages";
const COMPACT_MESSAGES_QUERY = "(max-width: 639px)";

const MESSAGE_LINK_ICONS: Record<string, string> = {
	home: "home",
	page: "page",
	task: "task",
	project: "project",
	category: "category",
	form: "form",
	file: "file",
	filter: "filter.list",
	user: "users",
	admin: "siteSettings",
	analytics: "analytics",
	manual: "manual",
	help: "help",
};

function isSafeMessageLink(
	link: MessageLink | null | undefined,
): link is MessageLink {
	return Boolean(
		link &&
			typeof link.path === "string" &&
			link.path.startsWith("/") &&
			!link.path.startsWith("//") &&
			typeof link.label === "string" &&
			link.label.trim().length > 0,
	);
}

type Conversation = MessageConversation & { id: string };
type SelectionGuard = QueryToken<string | null> | number;
type ConversationOptions = {
	selection?: SelectionGuard | null;
	prefetched?: RequestResult<MessageHistory> | null;
};
type ConversationList = {
	conversations: MessageConversation[];
	cursor: string | null;
};
type MessageHistory = MessageSendResponse & {
	messages: MessageEntry[];
	cursor: string | null;
};

function hasConversationId(
	conversation: MessageConversation | undefined,
): conversation is Conversation {
	return typeof conversation?.id === "string";
}

function requiredControl<T extends HTMLElement = HTMLElement>(
	root: ParentNode,
	selector: string,
): T {
	const control = root.querySelector<T>(selector);
	if (!control) throw new Error(`Missing message control: ${selector}`);
	return control;
}

export default class Messages extends Core {
	declare list: HTMLElement;
	declare selector: HTMLButtonElement;
	declare selectorLabel: HTMLElement;
	declare mobileClearConversation: HTMLButtonElement;
	declare mobileClearConversationContainer: HTMLElement;
	declare history: HTMLElement;
	declare header: HTMLElement;
	declare loadConversationsButton: HTMLButtonElement;
	declare loadMessagesButton: HTMLButtonElement;
	declare replyForm: HTMLFormElement;
	declare replyTextarea: HTMLTextAreaElement;
	declare replyError: HTMLElement;
	declare replySubmit: HTMLButtonElement;
	declare replySpinner: HTMLElement;
	declare current: Conversation | null;
	declare _selectionLifecycle?: QueryLifecycle;
	declare _listLifecycle?: QueryLifecycle;
	declare conversationCursor: string | null;
	declare messageCursor: string | null;
	declare conversations: Map<string, Conversation>;
	declare conversationStorageKey: string;
	declare preferredConversation: string | null;
	declare canCompose: boolean;
	declare composer?: ReturnType<typeof ensureMessageComposer>;
	declare _composerPromise?: Promise<
		ReturnType<typeof ensureMessageComposer>
	> | null;
	declare conversationDropdown?: Dropdown | null;
	declare replyOperationId?: string;
	declare _conversationSelectorClick?: (event: MouseEvent) => void;
	declare _messagesMobileResize?: EventListener;
	declare _compactQuery?: MediaQueryList | null;
	declare _messageRefresh?: Promise<boolean> | null;
	declare _conversationDropdownPromise?: Promise<Dropdown | null> | null;
	declare _pendingPollBoost?: boolean;

	async _ensureComposer() {
		if (this.composer) return this.composer;
		if (!this._composerPromise) {
			this._composerPromise = import("../elements/messageComposer.ts")
				.then(({ ensureMessageComposer }) => {
					this.composer = ensureMessageComposer(this, {
						onSent: (response) => this.handleMessageSent(response),
					});
					return this.composer;
				})
				.finally(() => {
					this._composerPromise = null;
				});
		}
		return this._composerPromise;
	}

	_openComposer(trigger: HTMLElement | null = null) {
		if (this.composer) {
			void this.composer.open(null, trigger);
			return;
		}
		void this.runColdAction(
			trigger,
			() => this._ensureComposer(),
			(composer) => composer.open(null, trigger),
			trigger ?? this.elt,
		);
	}

	_initPollingSubscription() {
		if (!this.PollingCoordinator) return;
		this.PollingCoordinator.subscribe(
			{
				id: MESSAGE_POLL_SUBSCRIPTION,
				type: "channel",
				channel: "messages",
				revision: null,
			},
			{
				mode: "periodic",
				initial: "scheduled",
				onResult: async (result) => {
					if (result.status !== "changed") return;
					await this.refresh();
				},
			},
		);
		if (this._pendingPollBoost) {
			this._boostMessagePolling();
		}
	}

	_boostMessagePolling() {
		if (!this.PollingCoordinator) {
			this._pendingPollBoost = true;
			return;
		}
		this._pendingPollBoost = false;
		this.PollingCoordinator.boost?.(MESSAGE_POLL_SUBSCRIPTION, {
			durationMs: 60_000,
			pollAfterMs: 2_000,
		});
	}

	_isCompactLayout() {
		return Boolean(this.mobile || this._compactQuery?.matches);
	}

	async init() {
		await super.init();
		this.list = requiredControl(this.elt, "[data-role='conversation-list']");
		this.selector = requiredControl<HTMLButtonElement>(
			this.elt,
			"[data-role='conversation-selector']",
		);
		this.selectorLabel = requiredControl(
			this.selector,
			"[data-role='conversation-selector-label']",
		);
		this.mobileClearConversation = requiredControl<HTMLButtonElement>(
			this.elt,
			"[data-role='mobile-clear-conversation']",
		);
		this.mobileClearConversationContainer = requiredControl(
			this.elt,
			"[data-role='mobile-clear-conversation-container']",
		);
		this.history = requiredControl(this.elt, "[data-role='message-history']");
		this.header = requiredControl(this.elt, "[data-role='message-header']");
		this.loadConversationsButton = requiredControl<HTMLButtonElement>(
			this.elt,
			"[data-action='load-conversations']",
		);
		this.loadMessagesButton = requiredControl<HTMLButtonElement>(
			this.elt,
			"[data-action='load-messages']",
		);
		this.replyForm = requiredControl<HTMLFormElement>(
			this.elt,
			"[data-role='message-reply']",
		);
		this.replyTextarea = requiredControl<HTMLTextAreaElement>(
			this.replyForm,
			"textarea[name='body']",
		);
		this.replyError = requiredControl(
			this.replyForm,
			"[data-role='message-reply-error']",
		);
		this.replySubmit = requiredControl<HTMLButtonElement>(
			this.replyForm,
			"button[type='submit']",
		);
		this.replySpinner = requiredControl(this.replySubmit, "[data-role='icon']");
		this.current = null;
		this._selectionLifecycle = new QueryLifecycle();
		this._listLifecycle = new QueryLifecycle();
		this.conversationCursor = null;
		this.messageCursor = null;
		this.conversations = new Map();
		this.conversationStorageKey = `messages-${this.elt.dataset.currentUser}-active`;
		const initialConversation = this.elt.dataset.initialConversation;
		const storedConversation = localStorage.getItem(
			this.conversationStorageKey,
		);
		this.preferredConversation =
			initialConversation || storedConversation || null;

		const composeButton = this.elt.querySelector<HTMLElement>(
			"[data-action='compose-message']",
		);
		this.canCompose = Boolean(composeButton);
		if (composeButton) {
			composeButton.addEventListener("click", () =>
				this._openComposer(composeButton),
			);
		}
		this.list.addEventListener("click", (event) => {
			const button = (
				event.target as Element | null
			)?.closest?.<HTMLButtonElement>("[data-conversation]");
			const key = button?.dataset.conversation;
			if (key) {
				const selection = this._beginConversationSelection(key);
				if (selection) {
					void this.openConversation(key, {
						selection,
					});
				}
			}
		});
		this._compactQuery =
			typeof window !== "undefined" && typeof window.matchMedia === "function"
				? window.matchMedia(COMPACT_MESSAGES_QUERY)
				: null;
		this._conversationSelectorClick = (event) => {
			if (!this._isCompactLayout() || this.conversationDropdown) return;
			event.preventDefault();
			event.stopPropagation();
			void this.runColdAction(
				this.selector,
				() => this._ensureConversationDropdown(),
				(dropdown) => dropdown?.showPanel?.(),
				this.selector,
			);
		};
		this.selector.addEventListener("click", this._conversationSelectorClick);
		this._messagesMobileResize = () => {
			if (this._isCompactLayout()) {
				void this._ensureConversationDropdown();
			} else {
				this.conversationDropdown?.destroy?.();
				this.conversationDropdown = null;
			}
		};
		this.elt.addEventListener("mobile-resize", this._messagesMobileResize);
		this._compactQuery?.addEventListener?.(
			"change",
			this._messagesMobileResize,
		);
		this.history.addEventListener("click", (event) => {
			const target = event.target as Element | null;
			const startButton = target?.closest?.<HTMLButtonElement>(
				"[data-action='start-conversation']",
			);
			if (startButton) {
				this._openComposer(startButton);
				return;
			}
			const button = target?.closest?.<HTMLButtonElement>(
				"[data-action='delete-message']",
			);
			if (button?.dataset.message)
				void this.deleteMessage(button.dataset.message);
		});
		this.loadConversationsButton.addEventListener("click", () =>
			this.loadConversations({ append: true }),
		);
		this.loadMessagesButton.addEventListener("click", () =>
			this.loadHistory({ prepend: true }),
		);
		this.replyForm.addEventListener(
			"submit",
			(event) => void this.sendReply(event),
		);
		this.replyTextarea.addEventListener("keydown", (event: KeyboardEvent) => {
			if (
				(event.metaKey || event.ctrlKey) &&
				!event.altKey &&
				event.key === "Enter"
			) {
				event.preventDefault();
				this.replyForm.requestSubmit();
			}
		});
		const preferredTarget = initialConversation || storedConversation || null;
		const [, prefetchedHistory] = await Promise.all([
			this.loadConversations(),
			preferredTarget
				? request
						.get<MessageHistory>(ENDPOINTS.messages.history(preferredTarget))
						.then((result) => result ?? null)
				: Promise.resolve(undefined),
		]);
		const candidates = [
			initialConversation,
			storedConversation,
			Array.from(this.conversations.values()).find(
				(conversation) => conversation.unread,
			)?.id || this.conversations.values().next().value?.id,
		].filter((key, index, values): key is string =>
			Boolean(key && values.indexOf(key) === index),
		);
		this.preferredConversation = candidates[0] || null;
		this.renderConversationSelector();
		if (this._isCompactLayout() && candidates.length) {
			await this._ensureConversationDropdown();
		}
		let opened = false;
		for (const candidate of candidates) {
			this.preferredConversation = candidate;
			this.renderConversationSelector();
			const prefetched =
				candidate === preferredTarget ? prefetchedHistory : undefined;
			if (await this.openConversation(candidate, { prefetched })) {
				opened = true;
				break;
			}
			if (candidate === storedConversation) {
				localStorage.removeItem(this.conversationStorageKey);
			}
		}
		if (candidates.length && !opened) {
			this.rememberConversation(null);
			this.renderConversationSelector();
		}
		if (!opened) {
			this.renderEmptyHistory();
		}
		return this;
	}

	async refresh() {
		if (this._messageRefresh) return this._messageRefresh;
		const pending = this._refreshMessages().finally(() => {
			if (this._messageRefresh === pending) this._messageRefresh = null;
		});
		this._messageRefresh = pending;
		return pending;
	}

	_selectionLifecycleInstance(): QueryLifecycle {
		this._selectionLifecycle ??= new QueryLifecycle();
		return this._selectionLifecycle;
	}

	_listLifecycleInstance(): QueryLifecycle {
		this._listLifecycle ??= new QueryLifecycle();
		return this._listLifecycle;
	}

	_currentSelectionEpoch(): number {
		return this._selectionLifecycleInstance().epoch;
	}

	_isSelectionCurrent(selection: SelectionGuard | null | undefined): boolean {
		const lifecycle = this._selectionLifecycleInstance();
		if (lifecycle.destroyed) return false;
		if (selection === null || selection === undefined) return true;
		if (typeof selection === "number") return lifecycle.epoch === selection;
		return lifecycle.isCurrent(selection);
	}

	async _refreshMessages() {
		const lifecycle = this._selectionLifecycleInstance();
		if (lifecycle.destroyed) return false;
		const selection = lifecycle.epoch;
		const active = this.preferredConversation || this.current?.id;
		await this.loadConversations();
		if (!this._isSelectionCurrent(selection)) return false;
		if (
			Array.from(this.conversations.values()).some(
				(conversation) => conversation.unread,
			)
		) {
			this._boostMessagePolling();
		}
		const candidate =
			(active && this.conversations.has(active) ? active : null) ||
			Array.from(this.conversations.values()).find(
				(conversation) => conversation.unread,
			)?.id ||
			this.conversations.values().next().value?.id ||
			null;
		if (candidate) {
			return this.openConversation(candidate, { selection });
		}

		this.current = null;
		this.messageCursor = null;
		this.header.textContent =
			this.conversations.size > 0 ? "Choose a conversation" : "Messages";
		this.renderEmptyHistory();
		this.renderReply();
		this.rememberConversation(null);
		this.renderConversationSelector();
		return false;
	}

	_beginConversationSelection(
		key: string | null,
	): QueryToken<string | null> | null {
		this.preferredConversation = key || null;
		return this._selectionLifecycleInstance().begin(this.preferredConversation);
	}

	async handleMessageSent(response: RequestResult<MessageSendResponse>) {
		const conversation = response.conversation?.id;
		if (!conversation) return false;
		const lifecycle = this._selectionLifecycleInstance();
		if (lifecycle.destroyed) return false;
		const active = this.current?.id || null;
		const selection: SelectionGuard | null = active
			? lifecycle.epoch
			: this._beginConversationSelection(conversation);
		if (selection === null) return false;
		this._boostMessagePolling();
		if (active && active !== conversation) {
			await this.loadConversations();
			return this._isSelectionCurrent(selection);
		}
		const [, opened] = await Promise.all([
			this.loadConversations(),
			this.openConversation(conversation, { selection }),
		]);
		return opened;
	}

	async _ensureConversationDropdown(): Promise<Dropdown | null> {
		if (this.conversationDropdown || this._conversationDropdownPromise) {
			return (
				this.conversationDropdown ?? this._conversationDropdownPromise ?? null
			);
		}
		this._conversationDropdownPromise = import(
			"../elements/combobox/dropdown.ts"
		)
			.then(({ Dropdown }) => {
				if (this._destroyed || !this._isCompactLayout()) return null;
				this.conversationDropdown = new Dropdown(this.selector).init({
					items: [],
					matchReferenceWidth: true,
				});
				this.renderConversationSelector();
				return this.conversationDropdown;
			})
			.catch((error) => {
				this.reportStartupError(
					error,
					this.selector,
					"messages-conversation-dropdown",
				);
				return null;
			})
			.finally(() => {
				this._conversationDropdownPromise = null;
			});
		return this._conversationDropdownPromise;
	}

	async loadConversations({ append = false } = {}) {
		const lifecycle = this._listLifecycleInstance();
		const token = lifecycle.begin(append ? this.conversationCursor : null);
		if (!token) return;
		const params =
			append && this.conversationCursor
				? { cursor: this.conversationCursor }
				: null;
		const response = await request.get<ConversationList>(
			ENDPOINTS.messages.conversations,
			params,
			{ signal: token.signal },
		);
		if (!response?.ok) return;
		if (!lifecycle.isCurrent(token)) return;
		const current = this.current;
		if (!append) this.conversations.clear();
		for (const conversation of response.conversations || []) {
			if (!hasConversationId(conversation)) continue;
			if (
				current &&
				conversation.id === current.id &&
				typeof current.revision === "number" &&
				typeof conversation.revision === "number" &&
				current.revision > conversation.revision
			) {
				this.conversations.set(conversation.id, current);
				continue;
			}
			this.conversations.set(conversation.id, conversation);
		}
		this.conversationCursor = response.cursor || null;
		this.renderConversations();
	}

	_upsertConversationAtTop(conversation: Conversation) {
		const next = new Map<string, Conversation>([
			[conversation.id, conversation],
		]);
		for (const [id, existing] of this.conversations) {
			if (id !== conversation.id) next.set(id, existing);
		}
		this.conversations = next;
	}

	renderConversations() {
		const conversations = Array.from(this.conversations.values());
		this.elt.dataset.empty = conversations.length === 0 ? "true" : "false";
		if (conversations.length === 0 && typeof document !== "undefined") {
			const empty = document.createElement("p");
			empty.dataset.role = "empty";
			empty.className = STYLES.messages?.sidebarEmpty || "";
			empty.textContent = "No conversations yet.";
			this.list.replaceChildren(empty);
		} else {
			this.list.replaceChildren(
				...conversations.map((conversation) => {
					const row = document.createElement("div");
					row.dataset.conversationRow = conversation.id;
					row.className = `${
						STYLES.list.itemHeader
					} group bg-surface hover:bg-user-bg data-[active=true]:bg-user-bg/50`;
					if (conversation.id === this.current?.id) row.dataset.active = "true";

					const button = document.createElement("button");
					button.type = "button";
					button.dataset.conversation = conversation.id;
					button.className =
						"flex min-w-0 grow items-center justify-between gap-2 text-left focus-visible:outline-none focus-visible:underline";
					const name = document.createElement("span");
					name.className = "font-medium";
					name.textContent = conversation.peer.name;
					button.appendChild(name);
					if (conversation.unread) {
						const unread = primitives.badge({
							text: String(conversation.unread),
							kind: "user",
							variant: "count",
							tag: "span",
						});
						button.appendChild(unread);
					}

					const clear = document.createElement("button");
					clear.type = "button";
					clear.className = STYLES.toggle.container;
					clear.dataset.controls = "delete";
					clear.dataset.kind = "delete";
					clear.dataset.active = "false";
					clear.dataset.deleteKey = conversation.id;
					clear.dataset.deleteModalRoute = ENDPOINTS.messages.clearModal(
						conversation.id,
					);
					clear.setAttribute("lp-control", "delete");
					clear.setAttribute("lp-delete", "");
					clear.setAttribute(
						"aria-label",
						`Clear conversation with ${conversation.peer.name}`,
					);
					clear.title = `Clear conversation with ${conversation.peer.name}`;
					clear.append(
						createIcon("trash.active", `${STYLES.toggle.icon.active} icon-lg`),
						createIcon(
							"trash.inactive",
							`${STYLES.toggle.icon.inactive} icon-lg`,
						),
					);
					row.append(button, clear);
					return row;
				}),
			);
		}
		this.renderConversationSelector();
		this.loadConversationsButton.classList.toggle(
			"hidden",
			!this.conversationCursor,
		);
	}

	renderConversationSelector() {
		const selected =
			this.current ||
			(this.preferredConversation &&
				this.conversations.get(this.preferredConversation)) ||
			null;
		const selectedName = selected?.peer?.name || "";
		this.selectorLabel.textContent = selectedName;
		this.selector.classList.toggle("hidden", !selectedName);
		this.selector.setAttribute(
			"aria-label",
			selectedName ? `Conversation: ${selectedName}` : "Conversation",
		);
		const activeConversation = this.current || null;
		this.mobileClearConversationContainer.dataset.visible = activeConversation
			? "true"
			: "false";
		this.mobileClearConversation.disabled = !activeConversation;
		if (activeConversation) {
			this.mobileClearConversation.dataset.deleteKey = activeConversation.id;
			this.mobileClearConversation.dataset.deleteModalRoute =
				ENDPOINTS.messages.clearModal(activeConversation.id);
			const clearLabel = `Clear conversation with ${activeConversation.peer.name}`;
			this.mobileClearConversation.setAttribute("aria-label", clearLabel);
			this.mobileClearConversation.title = clearLabel;
		} else {
			delete this.mobileClearConversation.dataset.deleteKey;
			delete this.mobileClearConversation.dataset.deleteModalRoute;
			this.mobileClearConversation.setAttribute(
				"aria-label",
				"Clear conversation",
			);
			this.mobileClearConversation.title = "Clear conversation";
		}
		this.conversationDropdown?.updateOptions(
			Array.from(this.conversations.values()).map((conversation) => ({
				name: `${conversation.peer.name}${
					conversation.unread ? ` (${conversation.unread} unread)` : ""
				}`,
				onClick: () => {
					const selection = this._beginConversationSelection(conversation.id);
					return selection
						? this.openConversation(conversation.id, {
								selection,
							})
						: false;
				},
			})),
		);
	}

	rememberConversation(key: string | null) {
		this.preferredConversation = key || null;
		if (!this.conversationStorageKey) return;
		if (key) localStorage.setItem(this.conversationStorageKey, key);
		else localStorage.removeItem(this.conversationStorageKey);
	}

	async openConversation(
		key: string,
		{ selection = null, prefetched }: ConversationOptions = {},
	) {
		if (!this._isSelectionCurrent(selection)) return false;
		const signal =
			selection && typeof selection === "object"
				? selection.signal
				: this._selectionLifecycleInstance().controller?.signal;
		const response =
			prefetched !== undefined
				? prefetched
				: await request.get<MessageHistory>(
						ENDPOINTS.messages.history(key),
						null,
						signal ? { signal } : {},
					);
		if (!response?.ok || !hasConversationId(response.conversation))
			return false;
		if (!this._isSelectionCurrent(selection)) {
			return false;
		}
		this.current = response.conversation;
		this.rememberConversation(this.current.id);
		this.replyOperationId = this.operationId?.() || crypto.randomUUID();
		this.conversations.set(this.current.id, this.current);
		this.messageCursor = response.cursor || null;
		this.renderHeader();
		this.renderMessages(response.messages || []);
		this.renderConversations();
		if (this._isCompactLayout() && !this.conversationDropdown) {
			await this._ensureConversationDropdown();
			if (!this._isSelectionCurrent(selection)) return false;
		}
		if (this.current.unread) {
			this._boostMessagePolling();
			await this.markRead({
				selection: selection ?? this._currentSelectionEpoch(),
			});
		}
		return true;
	}

	renderHeader() {
		if (!this.current) return;
		const peer = this.current.peer;
		const label = peer.deleted ? `${peer.name} (deleted)` : peer.name;
		const pageUrl =
			!peer.deleted &&
			typeof peer.page_url === "string" &&
			peer.page_url.startsWith("/pages/")
				? peer.page_url
				: null;
		if (pageUrl) {
			const link = document.createElement("a");
			link.href = pageUrl;
			link.dataset.kind = "user";
			link.dataset.role = "message-peer-link";
			link.className =
				"font-semibold text-user-default hover:underline focus-visible:outline-none focus-visible:underline";
			link.textContent = label;
			this.header.replaceChildren(link);
		} else {
			const title = document.createElement("span");
			title.className = "font-semibold";
			title.textContent = label;
			this.header.replaceChildren(title);
		}
		this.renderReply();
	}

	renderReply() {
		const available = Boolean(this.current?.peer?.replyable);
		this.replyForm.classList.toggle("hidden", !available);
		this.replyTextarea.disabled = !available;
		this.replySubmit.disabled = !available;
		this.replySpinner.dataset.visible = "false";
		this.replyError.classList.add("hidden");
		this.replyError.textContent = "";
	}

	async sendReply(event: Event) {
		event.preventDefault();
		if (!this.current?.peer?.replyable || this.replySubmit.disabled) return;
		const selection = this._currentSelectionEpoch();
		const conversation = this.current.id;
		const data = new FormData();
		data.set("recipient", String(this.current.peer.id));
		data.set("conversation", conversation);
		data.set("body", this.replyTextarea.value);
		data.set(
			"operation_id",
			this.replyOperationId || this.operationId?.() || crypto.randomUUID(),
		);
		this.replyError.classList.add("hidden");
		this.replySubmit.disabled = true;
		this.replySpinner.dataset.visible = "true";
		let response: RequestResult<MessageSendResponse> | undefined;
		try {
			response = await request.post<MessageSendResponse>(
				ENDPOINTS.messages.send,
				data,
			);
		} finally {
			this.replySubmit.disabled = false;
			this.replySpinner.dataset.visible = "false";
		}
		if (!response?.ok) {
			this.replyError.textContent =
				response?.error || "Reply could not be sent.";
			this.replyError.classList.remove("hidden");
			return;
		}
		this._boostMessagePolling();
		this.replyTextarea.value = "";
		const sentConversation = hasConversationId(response.conversation)
			? response.conversation
			: null;
		const sentMessage = response.message;
		const canApplyInPlace =
			this._isSelectionCurrent(selection) &&
			sentConversation !== null &&
			this.current?.id === sentConversation.id &&
			sentMessage?.id != null &&
			!sentConversation.unread &&
			typeof this.current.sequence === "number" &&
			typeof sentConversation.sequence === "number" &&
			sentConversation.sequence === this.current.sequence + 1;
		if (canApplyInPlace) {
			this.current = sentConversation;
			this.replyOperationId = this.operationId?.() || crypto.randomUUID();
			this._upsertConversationAtTop(sentConversation);
			this.renderMessages([sentMessage], { append: true });
			this.renderConversations();
			this.replyTextarea.focus();
			return;
		}
		if (sentConversation && this._isSelectionCurrent(selection)) {
			await Promise.all([
				this.loadConversations(),
				this.openConversation(sentConversation.id, {
					selection,
				}),
			]);
			if (this._isSelectionCurrent(selection)) {
				this.replyTextarea.focus();
			}
			return;
		}
		await this.loadConversations();
	}

	renderEmptyHistory() {
		if (typeof document === "undefined" || !this.elt) {
			this.history.replaceChildren();
			return;
		}
		const container = document.createElement("div");
		container.dataset.role = "empty";
		container.className = STYLES.messages?.empty?.container || "";

		const hasConversations = this.conversations.size > 0;
		this.elt.dataset.empty = hasConversations ? "false" : "true";
		const title = document.createElement("p");
		title.className = STYLES.messages?.empty?.title || "";
		title.textContent = hasConversations
			? "Select a conversation"
			: "No conversations yet";

		const body = document.createElement("p");
		body.className = STYLES.messages?.empty?.body || "";
		if (hasConversations) {
			body.textContent =
				"Choose a conversation from the list to view messages.";
		} else if (this.canCompose) {
			body.textContent =
				"Start a direct message with someone in your workspace.";
		} else {
			body.textContent = "Direct messages from other users will appear here.";
		}

		container.append(title, body);

		if (!hasConversations && this.canCompose) {
			const button = document.createElement("button");
			button.type = "button";
			button.dataset.action = "start-conversation";
			button.className = STYLES.messages?.empty?.action || "";
			button.append(createIcon("add"), document.createTextNode("New message"));
			container.append(button);
		}

		this.history.replaceChildren(container);
		this.loadMessagesButton?.classList?.add("hidden");
	}

	renderMessages(
		messages: MessageEntry[],
		{ prepend = false, append = false } = {},
	) {
		const nodes = messages.map((message) => {
			const article = document.createElement("article");
			article.dataset.message = String(message.id);
			article.className = `group max-w-[85%] rounded-lg p-3 ${
				message.mine ? "self-end bg-user-bg" : "self-start bg-base-bg"
			}`;
			const body = document.createElement("p");
			body.className = "whitespace-pre-wrap break-words";
			body.textContent = message.body;
			const linkRow = isSafeMessageLink(message.link)
				? (() => {
						const row = document.createElement("div");
						row.dataset.role = "message-link";
						row.className =
							"mt-2 flex items-center gap-1.5 border-t border-base-light/60 pt-2 text-sm";
						const iconName = MESSAGE_LINK_ICONS[message.link.kind] || "link";
						const anchor = document.createElement("a");
						anchor.href = message.link.path;
						anchor.className = `${STYLES.link.default} min-w-0 truncate font-medium`;
						anchor.textContent = message.link.label;
						row.append(
							createIcon(iconName, "icon-xs shrink-0 text-base-medium"),
							anchor,
						);
						return row;
					})()
				: null;
			const footer = document.createElement("div");
			footer.className =
				"mt-1 flex items-center justify-between gap-3 text-xs text-base-medium";
			const time = document.createElement("time");
			time.dateTime = message.created || "";
			time.textContent = message.created
				? new Date(message.created).toLocaleString()
				: "";
			const remove = document.createElement("button");
			remove.type = "button";
			remove.dataset.action = "delete-message";
			remove.dataset.message = String(message.id);
			remove.className =
				"text-delete-default rounded inline-flex min-h-9 items-center px-2 opacity-100 sm:min-h-0 sm:px-0 sm:opacity-0 sm:group-hover:opacity-100 sm:group-focus-within:opacity-100 focus-visible:opacity-100 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-delete-default";
			remove.textContent = "Delete";
			footer.append(time, remove);
			if (linkRow) article.append(body, linkRow, footer);
			else article.append(body, footer);
			return article;
		});
		if (prepend) this.history.prepend(...nodes);
		else if (append) {
			this.history.querySelector("[data-role='empty']")?.remove();
			this.history.append(...nodes);
		} else this.history.replaceChildren(...nodes);
		this.loadMessagesButton.classList.toggle("hidden", !this.messageCursor);
		if (!prepend) this.history.scrollTop = this.history.scrollHeight;
	}

	async loadHistory({ prepend = false } = {}) {
		if (!this.current) return;
		const conversation = this.current.id;
		const selection = this._currentSelectionEpoch();
		const params =
			prepend && this.messageCursor ? { cursor: this.messageCursor } : null;
		const signal = this._selectionLifecycleInstance().controller?.signal;
		const response = await request.get<MessageHistory>(
			ENDPOINTS.messages.history(conversation),
			params,
			signal ? { signal } : {},
		);
		if (!response?.ok) return;
		if (
			!this._isSelectionCurrent(selection) ||
			this.current?.id !== conversation
		) {
			return;
		}
		this.messageCursor = response.cursor || null;
		this.renderMessages(response.messages || [], { prepend });
	}

	async markRead({
		selection = this._currentSelectionEpoch(),
	}: {
		selection?: SelectionGuard | null;
	} = {}) {
		const conversation = this.current;
		if (!conversation) return;
		const data = new FormData();
		data.set("revision", String(conversation.revision));
		const response = await request.post<MessageSendResponse>(
			ENDPOINTS.messages.read(conversation.id),
			data,
		);
		if (
			!this._isSelectionCurrent(selection) ||
			this.current?.id !== conversation.id
		) {
			if (hasConversationId(response?.conversation)) {
				this.conversations.set(conversation.id, response.conversation);
			}
			return;
		}
		if (!response?.ok) {
			if (response?.conversation) {
				await this.openConversation(conversation.id, { selection });
			}
			return;
		}
		if (!hasConversationId(response.conversation)) return;
		this.current = response.conversation;
		this.conversations.set(this.current.id, this.current);
		this.renderConversations();
	}

	async deleteMessage(key: string) {
		const response = await request.delete(ENDPOINTS.messages.remove(key));
		if (!response?.ok) return;
		this.history.querySelector(`[data-message="${CSS.escape(key)}"]`)?.remove();
	}

	reconcileChange(change: ReconcileChange = {}) {
		if (
			change.type !== "delete" ||
			!change.key ||
			!this.conversations.has(change.key)
		) {
			return super.reconcileChange(change);
		}
		this.conversations.delete(change.key);
		let replacement: string | null = null;
		let selection: QueryToken<string | null> | null = null;
		if (this.current?.id === change.key) {
			this.current = null;
			this.messageCursor = null;
			this.header.textContent = "Choose a conversation";
			replacement = this.conversations.values().next().value?.id || null;
			if (replacement) this.history.replaceChildren();
			else this.renderEmptyHistory();
			this.renderReply();
			selection = this._beginConversationSelection(replacement);
			this.rememberConversation(replacement);
		}
		this.renderConversations();
		return replacement && selection
			? this.openConversation(replacement, { selection })
			: Promise.resolve();
	}

	destroy() {
		this._selectionLifecycle?.destroy();
		this._listLifecycle?.destroy();
		if (this._conversationSelectorClick) {
			this.selector?.removeEventListener(
				"click",
				this._conversationSelectorClick,
			);
		}
		if (this._messagesMobileResize) {
			this.elt.removeEventListener("mobile-resize", this._messagesMobileResize);
			this._compactQuery?.removeEventListener?.(
				"change",
				this._messagesMobileResize,
			);
		}
		this._compactQuery = null;
		this.conversationDropdown?.destroy?.();
		this.conversationDropdown = null;
		super.destroy();
	}
}
