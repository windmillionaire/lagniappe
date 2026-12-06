import { Widget } from "../../widgets/base/widget.ts";

export interface ListAttributes {
	[key: string]: unknown;
	target: HTMLElement;
	name: string;
	component: { active?: unknown };
	view: { addFlash: (item: HTMLLIElement) => void };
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

	onAfterSwap?(nextTarget: HTMLElement, prevTarget: HTMLElement): void;
	onAfterCommitRefresh?(html: ListHtml): void;

	constructor(attributes: ListAttributes) {
		super(attributes);
		this.refreshScope = "collection";
		this._created = [];
		this._updated = null;
		this._itemCount = 0;
		this._isEmpty = false;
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
		prevTarget.replaceWith(nextTarget);
		this.rebindTarget(nextTarget);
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
}
