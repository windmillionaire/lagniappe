import { BaseList, type ListAttributes } from "../../elements/base/baseList.ts";
import { STYLES } from "../../generated/styles.mjs";
import { setIcon } from "../../shared/icons.ts";
import { request } from "../../shared/index.ts";
import type { NotePromoteKind } from "../../shared/noteEditor.ts";
import type {
	OfflineMutationRecord,
	OfflineQueue,
	QueueContext,
} from "../../shared/offlineQueue.ts";
import { withTransition } from "../../shared/transitions.ts";
import type Core from "../../views/base/core.ts";

type ActivityListAttributes = ListAttributes & {
	component: ListAttributes["component"] & {
		elt?: HTMLElement;
		name?: string;
		active?: unknown;
	};
	view: Pick<Core, "addFlash" | "offlineQueue" | "ensureOfflineQueue"> & {
		online: boolean;
		syncHomeSectionState?(component: ActivityListAttributes["component"]): void;
		syncNotesIndicator?(options?: { markSeen?: boolean }): void;
		promoteNote?(kind: NotePromoteKind, body: string): Promise<void> | void;
	};
};

export class HomeActivityList extends BaseList {
	declare component: ActivityListAttributes["component"];
	declare view: ActivityListAttributes["view"];

	constructor(attributes: ActivityListAttributes) {
		super(attributes);
		this._click = this._click.bind(this);
	}

	get itemCount() {
		return this.target.querySelectorAll("li:not([data-role='empty'])").length;
	}

	init() {
		this.target.removeEventListener("click", this._click);
		this.target.addEventListener("click", this._click);
	}

	onAfterSwap(nextTarget: HTMLElement, prevTarget: HTMLElement) {
		prevTarget.removeEventListener("click", this._click);
		nextTarget.addEventListener("click", this._click);
	}

	async _click(e: Event) {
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
			openInlineNoteEditor(item, {
				online: this.view.online,
				onSaved: (nextItem) => {
					this.view.addFlash(nextItem);
					this.view.syncNotesIndicator?.({ markSeen: true });
				},
			});
			return;
		}
		const promoteButton = e.target.closest<HTMLButtonElement>(
			"[data-action='promote-note']",
		);
		if (promoteButton) {
			const kind = promoteButton.dataset.promote;
			if (kind !== "task" && kind !== "page" && kind !== "ai") return;
			const item = promoteButton.closest<HTMLElement>("li[data-kind='note']");
			const body =
				item?.querySelector<HTMLElement>("[data-role='note-body']")
					?.textContent ?? "";
			if (!body.trim()) return;
			e.preventDefault();
			await this.view.promoteNote?.(kind, body);
			return;
		}
		const button = e.target.closest<HTMLButtonElement>(
			"[data-action='delete-activity']",
		);
		if (!button) return;

		await this.deleteActivity(button);
	}

	handleOfflineQueue({ phase, queue, record }: QueueContext) {
		if (phase === "queued") return this._offlineQueued(record, queue);
		if (phase === "cancelled") return this._offlineCancelled(record);
	}

	_offlineQueued(record: OfflineMutationRecord, queue: OfflineQueue) {
		if (
			record.kind === "note" &&
			record.action === "create" &&
			!record.route?.startsWith("/pages/")
		) {
			const key = record.client_key;
			if (key) return queue.response(this._renderNote(record, queue, key));
		}

		if (record.action === "delete") return this._removeByKey(record.target_key);
	}

	_offlineCancelled(record: OfflineMutationRecord) {
		if (record.action === "create") return this._removeByKey(record.client_key);
	}

	async deleteActivity(button: HTMLButtonElement) {
		const key = button.dataset.key;
		const item = button.closest<HTMLElement>(
			"li[data-key], [lp-entity][data-key]",
		);
		if (!key || !item) return;

		if (key.startsWith("offline:")) {
			const queue =
				this.view.offlineQueue || (await this.view.ensureOfflineQueue?.());
			await queue?.cancel({
				action: "create",
				client_key: key,
			});
			return;
		}
		if (item.dataset.kind === "note") return;

		const route = `/l/activity/${key}`;
		if (!this.view.online) {
			const queue =
				this.view.offlineQueue || (await this.view.ensureOfflineQueue?.());
			await queue?.queue({
				id: `delete:${key}`,
				kind: item.dataset.kind || "activity",
				action: "delete",
				method: "DELETE",
				route,
				target_key: key,
			});
			return;
		}

		button.disabled = true;
		const response = await request.delete(route);
		button.disabled = false;
		if (response?.ok) {
			await withTransition(() => this._commitRemoveItem(item), {
				label: "home:activity-delete",
			});
		}
	}

	_renderNote(record: OfflineMutationRecord, queue: OfflineQueue, key: string) {
		const body = queue.field(record, "body");
		const visibility = queue.field(record, "visibility") || "private";
		const file = record.files?.[0]?.file;

		const item = document.createElement("li");
		item.dataset.key = key;
		item.dataset.kind = "note";
		item.dataset.offline = "true";
		item.className = [STYLES.note.item.home, "opacity-80"].join(" ");

		const content = document.createElement("div");
		content.className = STYLES.note.content;
		item.append(content);

		if (body) {
			const bodyElt = document.createElement("span");
			bodyElt.className = STYLES.note.body;
			bodyElt.textContent = body;
			content.append(bodyElt);
		}

		if (file) {
			const image = document.createElement("img");
			image.src = URL.createObjectURL(file);
			image.className = STYLES.note.photo.home;
			image.alt = "";
			content.append(image);
		}

		const meta = document.createElement("span");
		meta.className = STYLES.note.meta;
		meta.textContent = `Pending sync · ${visibility === "everyone" ? "Everyone" : "Private"}`;
		content.append(meta);

		const button = document.createElement("button");
		button.className = STYLES.note.discard;
		button.dataset.action = "delete-activity";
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

	_itemByKey(root: HTMLElement | null, key?: string | null) {
		if (!root || !key) return null;
		return Array.from(root.querySelectorAll<HTMLElement>("[data-key]")).find(
			(item) => item.dataset.key === key,
		);
	}

	_removeByKey(key?: string | null) {
		const item = this._itemByKey(this.target, key);
		if (!item) return undefined;
		return withTransition(() => this._commitRemoveItem(item), {
			label: "home:activity-offline-remove",
		});
	}

	ensureEmptyState(list: HTMLElement | null = this.target) {
		if (!list) return false;
		if (list.querySelector("li:not([data-role='empty'])")) return false;
		if (list.querySelector("li[data-role='empty']")) return false;
		const empty = document.createElement("li");
		empty.dataset.role = "empty";
		empty.className = STYLES.note.empty;
		empty.textContent = "No notes yet — use + to add a quick note.";
		list.append(empty);
		return true;
	}

	_commitRemoveItem(item: HTMLElement) {
		const list = item.closest("ul");
		item.remove();

		if (
			list &&
			list.querySelectorAll("li:not([data-role='empty'])").length === 0
		) {
			this.ensureEmptyState(list);
			this.visible = false;
			list.dataset.visible = "false";
			if (this.component.active === this) {
				this.component.active = null;
				if (this.component.elt) this.component.elt.dataset.open = "false";
			}
			this.view.syncHomeSectionState?.(this.component);
		}
		this.view.syncNotesIndicator?.({
			markSeen: Boolean(list?.dataset.visible === "true"),
		});
	}

	_syncActivityState() {
		const isOpen = Boolean(this.visible || this.component.active === this);
		if (this.itemCount === 0) {
			this.ensureEmptyState();
			if (isOpen) {
				this.target.dataset.visible = "true";
			}
		}
		this.target.setAttribute("loaded", "");
		this.view.syncNotesIndicator?.({ markSeen: isOpen });
	}

	onAfterCommitRefresh() {
		this._syncActivityState();
	}

	postreconcile() {
		super.postreconcile();
		this._syncActivityState();
	}

	destroy() {
		if (this._destroyed) return;
		this.target.removeEventListener("click", this._click);
		super.destroy();
	}
}
