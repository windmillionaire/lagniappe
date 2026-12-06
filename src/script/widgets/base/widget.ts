import { Disposables } from "../../shared/disposables.ts";
import { captureError } from "../../shared/errors.ts";
import type { WidgetLayer } from "../../types/widgets";

export type ProtectionState =
	| "clean"
	| "active"
	| "dirty"
	| "queued"
	| "conflict";

export type WidgetTarget = HTMLElement & { _lp_widget?: unknown };

export interface WidgetComponentRef {
	active?: unknown;
	elt?: HTMLElement | null;
	key?: string | null;
	kind?: string | null;
	readonly?: boolean;
	visible?: boolean;
	isVisibleInTree?(): boolean;
}

export interface WidgetDestroyable {
	destroy?(): void;
}

function isGetterOnlyProperty(instance: object, key: string): boolean {
	let proto: object | null = Object.getPrototypeOf(instance);
	while (proto && proto !== Object.prototype) {
		const descriptor = Object.getOwnPropertyDescriptor(proto, key);
		if (descriptor) return Boolean(descriptor.get && !descriptor.set);
		proto = Object.getPrototypeOf(proto);
	}
	return false;
}

function parseWidgetLayer(value: unknown): WidgetLayer | null {
	if (value === "primary" || value === "mode" || value === "overlay") {
		return value;
	}
	return null;
}

/**
 * Base class for view widgets providing standard lifecycle reconciliation,
 * readonly derivation, visibility/protection queries, target rebinding, and
 * disposable teardown.
 */
export class Widget<
	Component = WidgetComponentRef | null | undefined,
	View = unknown,
> {
	declare target?: HTMLElement;
	declare component: Component;
	declare view: View;
	declare name: string;
	declare key?: string | null;
	declare kind?: string;
	declare visible: boolean;
	declare modified: boolean;
	declare persistent?: boolean;
	declare loaded?: boolean;
	declare loading?: boolean;
	declare initialized?: boolean;
	declare widgetLayer: WidgetLayer;
	declare disposables: Disposables;
	declare destroyables: WidgetDestroyable[];
	declare _destroyed: boolean;
	declare _hasReconciled: boolean;
	declare _readonlyOverride?: boolean;

	prereconcile?(): unknown;
	postreconcile?(): unknown;
	onActivated?(): void;
	onDeactivated?(): void;

	constructor(attributes: Record<string, unknown> = {}) {
		for (const [key, value] of Object.entries(attributes)) {
			if (isGetterOnlyProperty(this, key)) continue;
			(this as Record<string, unknown>)[key] = value;
		}
		this.visible = Boolean(this.visible);
		this.modified = Boolean(this.modified);
		const datasetLayer = parseWidgetLayer(this.target?.dataset?.layer);
		this.widgetLayer =
			parseWidgetLayer(this.widgetLayer) ?? datasetLayer ?? "primary";
		this.disposables = new Disposables();
		this.destroyables = [];
		this._destroyed = false;
		this._hasReconciled = false;
	}

	get readonly(): boolean {
		if (this._readonlyOverride !== undefined) return this._readonlyOverride;
		const component = this.component as
			| { readonly?: boolean }
			| null
			| undefined;
		return Boolean(
			component?.readonly || this.target?.dataset?.readonly === "true",
		);
	}

	set readonly(value: boolean | undefined) {
		this._readonlyOverride = value;
	}

	enable() {
		this.modified =
			this.modified || !this._hasReconciled || this.visible !== true;
		this.visible = true;
	}

	disable(force = false) {
		this.modified = force || this.visible !== false;
		this.visible = false;
	}

	async prepareReconcile(silent = false) {
		if (!this.modified || silent) return;
		await this.prereconcile?.();
	}

	reconcile(silent = false) {
		if (this.target && !this.persistent) {
			this.target.dataset.visible = this.visible ? "true" : "false";
		}

		if (!this.modified) return;
		this.modified = false;
		if (!silent) this._hasReconciled = true;

		if (this.postreconcile && !silent) {
			const result = this.postreconcile();
			if (
				result &&
				typeof result === "object" &&
				"then" in result &&
				typeof (result as PromiseLike<unknown>).then === "function"
			) {
				captureError(
					new TypeError(
						`${this.name}.postreconcile() must commit synchronously. Move awaited work to prereconcile().`,
					),
					this.target,
				);
				void Promise.resolve(result).catch(captureError);
			}
		}
	}

	isVisibleInTree(): boolean {
		if (this._destroyed || this.visible !== true) return false;
		const component = this.component as WidgetComponentRef | null | undefined;
		if (!component) {
			return Boolean(
				!this.target ||
					!("isConnected" in this.target) ||
					this.target.isConnected,
			);
		}
		if (typeof component.isVisibleInTree === "function") {
			return component.isVisibleInTree();
		}
		return component.visible === true;
	}

	protectionState(): ProtectionState {
		const component = this.component as WidgetComponentRef | null | undefined;
		return component?.active === this && this.visible === true
			? "active"
			: "clean";
	}

	rebindTarget(nextTarget: HTMLElement | null | undefined) {
		const previous = this.target as WidgetTarget | undefined;
		if (previous && previous !== nextTarget && previous._lp_widget === this) {
			delete previous._lp_widget;
		}
		if (nextTarget) {
			this.target = nextTarget;
			(nextTarget as WidgetTarget)._lp_widget = this;
		}
	}

	destroy() {
		if (this._destroyed) return;
		this._destroyed = true;
		this.disposables?.dispose();
		if (Array.isArray(this.destroyables)) {
			const items = this.destroyables;
			this.destroyables = [];
			for (const item of items) {
				try {
					item?.destroy?.();
				} catch (error) {
					captureError(error);
				}
			}
		}
		const target = this.target as WidgetTarget | undefined;
		if (target && target._lp_widget === this) {
			delete target._lp_widget;
		}
	}
}
