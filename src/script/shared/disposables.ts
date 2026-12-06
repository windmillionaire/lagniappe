import { captureError } from "./errors.ts";

export type Disposable =
	| (() => void)
	| { destroy?(): void }
	| { dispose?(): void }
	| AbortController;

function toCleanup(item: Disposable): (() => void) | null {
	if (typeof item === "function") return item;
	if (
		typeof AbortController !== "undefined" &&
		item instanceof AbortController
	) {
		return () => item.abort();
	}
	if ("dispose" in item && typeof item.dispose === "function") {
		return () => item.dispose?.();
	}
	if ("destroy" in item && typeof item.destroy === "function") {
		return () => item.destroy?.();
	}
	return null;
}

function runSafely(cleanup: () => void) {
	try {
		cleanup();
	} catch (error) {
		captureError(error);
	}
}

/**
 * Collects event listeners, AbortControllers, cleanup callbacks, and objects
 * with `destroy()`/`dispose()` methods for idempotent LIFO teardown.
 */
export class Disposables {
	_items: (() => void)[];
	_disposed: boolean;

	constructor() {
		this._items = [];
		this._disposed = false;
	}

	get disposed(): boolean {
		return this._disposed;
	}

	get size(): number {
		return this._items.length;
	}

	add<T extends Disposable>(item: T | null | undefined): T | null | undefined {
		if (!item) return item;
		const cleanup = toCleanup(item);
		if (!cleanup) return item;
		if (this._disposed) {
			runSafely(cleanup);
			return item;
		}
		this._items.push(cleanup);
		return item;
	}

	listen(
		target: EventTarget | null | undefined,
		event: string,
		handler: EventListenerOrEventListenerObject,
		options?: boolean | AddEventListenerOptions,
	): () => void {
		if (!target) return () => {};
		if (this._disposed) return () => {};
		target.addEventListener(event, handler, options);
		let active = true;
		const remove = () => {
			if (!active) return;
			active = false;
			target.removeEventListener?.(event, handler, options);
		};
		this._items.push(remove);
		return remove;
	}

	clear() {
		const items = this._items;
		this._items = [];
		for (let i = items.length - 1; i >= 0; i -= 1) {
			runSafely(items[i]);
		}
	}

	dispose() {
		if (this._disposed) return;
		this._disposed = true;
		this.clear();
	}
}
