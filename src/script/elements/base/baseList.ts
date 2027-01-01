import { STYLES } from "../../generated/styles.mjs";
import { setIcon } from "../../shared/icons.ts";
import type {
	OfflineMutationRecord,
	OfflineQueue,
	QueueContext,
} from "../../shared/offlineQueue.ts";
import { withTransition } from "../../shared/transitions.ts";
import { Widget } from "../../widgets/base/widget.ts";

export interface ListAttributes {
	[key: string]: unknown;
	target: HTMLElement;
	name: string;
	component: { active?: unknown };
	view: {
		addFlash: (item: HTMLLIElement) => void;
		offlineQueue?: OfflineQueue | null;
		ensureOfflineQueue?(): Promise<OfflineQueue | null>;
	};
	readonly?: boolean;
	visible?: boolean;
	modified?: boolean;
	loaded?: boolean;
}

export type ListHtml = Pick<ParentNode, "querySelector" | "querySelectorAll">;

export function listHtml(response: unknown): ListHtml | undefined {
	if (!response || typeof response !== "object" || !("html" in response)) {
		return;
	}
	const { html } = response;
	if (
		html &&
		typeof html === "object" &&
		"querySelector" in html &&
		typeof html.querySelector === "function" &&
		"querySelectorAll" in html &&
		typeof html.querySelectorAll === "function"
	) {
		return html as ListHtml;
	}
}

export class BaseList extends Widget<
	ListAttributes["component"],
	ListAttributes["view"]
> {
	declare target: ListAttributes["target"];
	declare name: ListAttributes["name"];
	declare refreshScope: "collection";
	declare _created: HTMLLIElement[];
	declare _updated: HTMLElement | HTMLElement[] | null;
	declare _itemCount: number;
	declare _isEmpty: boolean;
	declare _offlineClick: (e: Event) => Promise<void>;
	declare _paginationStack: string[];
	declare _activePageRoute: string | null;
	declare _paginating: boolean;
	declare _inPaginationCommit: boolean;
	declare _paginationEpoch: number;
	declare _paginationController: AbortController | null;

	onAfterSwap?(nextTarget: HTMLElement, prevTarget: HTMLElement): void;
	onAfterCommitRefresh?(html: ListHtml): void;

	constructor(attributes: ListAttributes) {
		super(attributes);
		this.refreshScope = "collection";
		this._created = [];
		this._updated = null;
		this._itemCount = 0;
		this._isEmpty = false;
		this._offlineClick = this._handleOfflineClick.bind(this);
		this._paginationStack = [];
		this._activePageRoute = null;
		this._paginating = false;
		this._inPaginationCommit = false;
		this._paginationEpoch = 0;
		this._paginationController = null;
	}

	resetPagination() {
		this._paginationEpoch += 1;
		this._paginationController?.abort();
		this._paginationController = null;
		this._paginating = false;
		this._paginationStack = [];
		this._activePageRoute = null;
	}

	_syncPaginationControls() {
		const prev = this.target.querySelector<HTMLButtonElement>(
			"[lp-control='previous']",
		);
		if (!prev) return;
		const previousRoute =
			this._paginationStack[this._paginationStack.length - 1];
		if (previousRoute) {
			prev.dataset.route = previousRoute;
		}
	}

	async paginate(
		direction: "previous" | "next",
		route: string,
		load: (url: string, options?: { signal?: AbortSignal }) => Promise<unknown>,
	): Promise<boolean> {
		if (this._paginating || this._destroyed) return false;
		const targetRoute =
			direction === "previous" && this._paginationStack.length > 0
				? this._paginationStack[this._paginationStack.length - 1]
				: route;
		if (!targetRoute) return false;

		const epoch = ++this._paginationEpoch;
		this._paginationController?.abort();
		const controller =
			typeof AbortController !== "undefined" ? new AbortController() : null;
		this._paginationController = controller;
		const isCurrent = () =>
			!this._destroyed &&
			this._paginationEpoch === epoch &&
			!controller?.signal.aborted;

		this._paginating = true;
		try {
			const response = await load(
				targetRoute,
				controller ? { signal: controller.signal } : undefined,
			);
			if (!isCurrent() || !response) return false;
			const commit = this.prepareRefresh
				? await this.prepareRefresh(response)
				: () => this.refresh?.(response);
			if (!commit || !isCurrent()) return false;
			const currentRoute =
				this._activePageRoute ??
				(this as { route?: string }).route ??
				this.target?.dataset.route ??
				null;
			await withTransition(
				() => {
					if (!isCurrent()) return;
					if (direction === "next") {
						if (currentRoute) this._paginationStack.push(currentRoute);
						this._activePageRoute = targetRoute;
					} else {
						this._paginationStack.pop();
						this._activePageRoute =
							this._paginationStack.length > 0 ? targetRoute : null;
					}
					this._inPaginationCommit = true;
					try {
						commit();
					} finally {
						this._inPaginationCommit = false;
					}
					this._syncPaginationControls();
				},
				{ label: `${this.name}:paginate` },
			);
			return isCurrent();
		} catch (error) {
			if (!isCurrent()) return false;
			throw error;
		} finally {
			if (this._paginationEpoch === epoch) {
				this._paginating = false;
				this._paginationController = null;
			}
		}
	}

	init() {
		if (this._handlesOfflinePageNotes()) {
			this.target.removeEventListener("click", this._offlineClick);
			this.target.addEventListener("click", this._offlineClick);
		}
	}

	_handlesOfflinePageNotes() {
		return this.target?.dataset?.offlineSurface === "page";
	}

	async _handleOfflineClick(e: Event) {
		if (!(e.target instanceof Element)) return;
		const editButton = e.target.closest<HTMLButtonElement>(
			"[data-action='edit-note']",
		);
		if (editButton) {
			const item = editButton.closest<HTMLLIElement>("li[data-kind='note']");
			if (!item) return;
			e.preventDefault();
			const { openInlineNoteEditor } = await import(
				"../../shared/noteEditor.ts"
			);
			const online =
				"online" in this.view
					? Boolean((this.view as { online?: boolean }).online)
					: true;
			openInlineNoteEditor(item, {
				online,
				onSaved: (nextItem) => this.view.addFlash?.(nextItem),
			});
			return;
		}
		const button = e.target.closest<HTMLButtonElement>(
			"[data-action='discard-offline-note']",
		);
		const key = button?.dataset.key;
		if (!button || !key?.startsWith("offline:")) return;
		const queue =
			this.view.offlineQueue || (await this.view.ensureOfflineQueue?.());
		await queue?.cancel({
			action: "create",
			client_key: key,
		});
	}

	override protectionState() {
		if (this.target?.querySelector("[data-role='note-edit-form']")) {
			return "dirty" as const;
		}
		return super.protectionState();
	}

	handleOfflineQueue({ phase, queue, record }: QueueContext) {
		if (!this._handlesOfflinePageNotes()) return undefined;
		if (record.kind !== "note" || record.action !== "create") return undefined;
		const listRoute = this.target.dataset.route;
		if (listRoute && record.route && record.route !== listRoute) {
			return undefined;
		}
		if (phase === "queued") {
			const key = record.client_key;
			if (key) {
				return queue.response(this._renderOfflinePageNote(record, queue, key));
			}
		}
		if (phase === "cancelled" && record.client_key) {
			const item = Array.from(
				this.target.querySelectorAll<HTMLElement>("[data-key]"),
			).find((candidate) => candidate.dataset.key === record.client_key);
			if (!item) return undefined;
			return withTransition(
				() => {
					item.remove();
					this._syncTargetState();
				},
				{ label: "page:note-offline-remove" },
			);
		}
		return undefined;
	}

	_renderOfflinePageNote(
		record: OfflineMutationRecord,
		queue: OfflineQueue,
		key: string,
	) {
		const body = queue.field(record, "body");
		const visibility = queue.field(record, "visibility") || "private";
		const file = record.files?.[0]?.file;

		const item = document.createElement("li");
		item.dataset.key = key;
		item.dataset.kind = "note";
		item.dataset.offline = "true";
		item.className = [STYLES.note.item.page, "opacity-80"].join(" ");

		const content = document.createElement("div");
		content.className = STYLES.note.content;
		item.append(content);

		if (body) {
			const bodyElt = document.createElement("p");
			bodyElt.className = STYLES.note.body;
			bodyElt.textContent = body;
			content.append(bodyElt);
		}

		if (file) {
			const image = document.createElement("img");
			image.src = URL.createObjectURL(file);
			image.className = STYLES.note.photo.page;
			image.alt = "";
			content.append(image);
		}

		const meta = document.createElement("div");
		meta.className = STYLES.note.meta;
		meta.textContent = `Pending sync · ${visibility === "everyone" ? "Everyone" : "Private"}`;
		content.append(meta);

		const button = document.createElement("button");
		button.className = STYLES.note.discard;
		button.dataset.action = "discard-offline-note";
		button.dataset.key = key;
		button.type = "button";
		button.setAttribute("aria-label", "Discard pending note");
		button.title = "Discard pending note";
		item.append(button);

		const icon = document.createElement("span");
		setIcon(icon, "close");
		button.append(icon);

		return item;
	}

	get itemCount() {
		return (
			this._itemCount || Array.from(this.target.querySelectorAll("li")).length
		);
	}

	get ifEmpty() {
		if (this.readonly || !this._isEmpty || this._created.length > 0)
			return false;
		return this.itemCount === 0 ? this.target.dataset.ifEmpty : false;
	}

	updated(response: unknown) {
		const html = listHtml(response);
		if (!html) return;

		this._itemCount = Array.from(html.querySelectorAll("li")).length;
		this._updated = html.querySelector<HTMLElement>(
			`[data-widget='${this.name}']`,
		);
		this._isEmpty = this._updated?.children?.length === 0;
	}

	created(response: unknown) {
		const html = listHtml(response);
		if (!html) return;
		this._created = Array.from(html.querySelectorAll("li"))
			.map((elt) => {
				return this.target.querySelector(`[data-key="${elt.dataset.key}"]`)
					? null
					: elt;
			})
			.filter((elt) => elt !== null);
		this.modified = this.modified || this._created.length > 0;
	}

	_swapTarget(nextTarget: HTMLElement) {
		const prevTarget = this.target;
		prevTarget.removeEventListener("click", this._offlineClick);
		prevTarget.replaceWith(nextTarget);
		this.rebindTarget(nextTarget);
		if (this._handlesOfflinePageNotes()) {
			nextTarget.addEventListener("click", this._offlineClick);
		}
		this.onAfterSwap?.(nextTarget, prevTarget);
	}

	_syncTargetState() {
		const empty = this.target.querySelector("[data-role='empty']");
		const items = this.target.querySelectorAll("li:not([data-role='empty'])");
		if (items.length > 0) empty?.remove();

		const visible =
			this.visible ||
			this.component.active === this ||
			this.target.dataset.persistent === "true";

		this.target.dataset.visible =
			this.itemCount > 0 && visible ? "true" : "false";

		this._itemCount = 0;
		this.loaded = true;
		this.target.setAttribute("loaded", "");
	}

	_prepareTargetSwap(response: unknown): (() => void) | null {
		if (this._destroyed) return null;
		const html = listHtml(response);
		const nextTarget =
			html?.querySelector<HTMLElement>(`[data-widget='${this.name}']`) ?? null;
		if (!html || !nextTarget) return null;
		return () => {
			if (this._destroyed) return;
			this._commitTargetSwap(nextTarget, html);
		};
	}

	_commitTargetSwap(nextTarget: HTMLElement, html: ListHtml) {
		if (!this._inPaginationCommit) {
			this.resetPagination();
		}
		this._itemCount = 0;
		this._isEmpty = nextTarget.children?.length === 0;
		this._swapTarget(nextTarget);
		this._syncTargetState();
		this.onAfterCommitRefresh?.(html);
	}

	async prepareRefresh(
		response: unknown,
	): Promise<(() => void) | null | undefined> {
		return this._prepareTargetSwap(response);
	}

	refresh(response: unknown) {
		const commit = this._prepareTargetSwap(response);
		commit?.();
	}

	updateTarget() {
		if (!this._updated || Array.isArray(this._updated)) return;
		const nextTarget = this._updated;
		this._updated = null;
		this._swapTarget(nextTarget);
	}

	postreconcile() {
		this.updateTarget();

		if (this._created && this._created.length > 0) {
			this.target.prepend(...this._created);
			for (const item of this._created) this.view.addFlash(item);
			this._created = [];
		}

		this._syncTargetState();
	}

	destroy() {
		this._paginationEpoch += 1;
		this._paginationController?.abort();
		this._paginationController = null;
		this._paginating = false;
		this.target?.removeEventListener("click", this._offlineClick);
		super.destroy();
	}
}
