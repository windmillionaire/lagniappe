export interface CoalescingRunnerOptions<Item> {
	/** Merge an incoming item with an already-pending item (default: replace with latest). */
	coalesce?: (pending: Item, incoming: Item) => Item;
	/** Skip scheduling if incoming matches the active item (when idle queue) or pending item. */
	equals?: (a: Item, b: Item) => boolean;
	/** Schedule drain start asynchronously on a microtask instead of synchronously. */
	defer?: boolean;
	/** Continue draining queued items after a failure, rethrowing the first error at the end. */
	continueOnError?: boolean;
	/** Handle errors internally without rejecting the returned drain promise. */
	onError?: (error: unknown) => void;
}

/**
 * Serializes async executions while coalescing overlapping requests.
 * Supports both "latest-wins" (probes, poll follow-ups, replacement prep)
 * and "batch-drain" (coalesce = (acc, item) => [...acc, ...item]).
 */
export class CoalescingRunner<Item = void, Result = void> {
	declare private _executor: (item: Item) => Result | PromiseLike<Result>;
	declare private _coalesce: (pending: Item, incoming: Item) => Item;
	declare private _equals: ((a: Item, b: Item) => boolean) | null;
	declare private _defer: boolean;
	declare private _continueOnError: boolean;
	declare private _onError: ((error: unknown) => void) | null;
	declare private _active: Promise<Result | undefined> | null;
	declare private _currentItem: Item | null;
	declare private _hasPending: boolean;
	declare private _pendingItem: Item | undefined;
	declare private _destroyed: boolean;

	constructor(
		executor: (item: Item) => Result | PromiseLike<Result>,
		{
			coalesce = (_pending, incoming) => incoming,
			equals,
			defer = false,
			continueOnError = false,
			onError,
		}: CoalescingRunnerOptions<Item> = {},
	) {
		this._executor = executor;
		this._coalesce = coalesce;
		this._equals = equals ?? null;
		this._defer = defer;
		this._continueOnError = continueOnError;
		this._onError = onError ?? null;
		this._active = null;
		this._currentItem = null;
		this._hasPending = false;
		this._pendingItem = undefined;
		this._destroyed = false;
	}

	get active(): Promise<Result | undefined> | null {
		return this._active;
	}

	get currentItem(): Item | null {
		return this._currentItem;
	}

	get destroyed(): boolean {
		return this._destroyed;
	}

	private _queue(item: Item): boolean {
		if (this._destroyed) return false;
		if (this._hasPending) {
			const pending = this._pendingItem as Item;
			if (this._equals?.(pending, item)) return true;
			this._pendingItem = this._coalesce(pending, item);
			return true;
		}
		if (
			this._active &&
			this._currentItem !== null &&
			this._equals?.(this._currentItem, item)
		) {
			return true;
		}
		this._hasPending = true;
		this._pendingItem = item;
		return true;
	}

	private _start(): Promise<Result | undefined> {
		if (this._active) return this._active;

		const drain = async (): Promise<Result | undefined> => {
			if (this._defer) await Promise.resolve();
			let lastResult: Result | undefined;
			let firstError: unknown = null;
			let hasError = false;
			while (this._hasPending && !this._destroyed) {
				const next = this._pendingItem as Item;
				this._hasPending = false;
				this._pendingItem = undefined;
				this._currentItem = next;
				try {
					lastResult = await this._executor(next);
				} catch (error) {
					if (this._onError) {
						this._onError(error);
					} else if (this._continueOnError) {
						if (!hasError) {
							hasError = true;
							firstError = error;
						}
					} else {
						this._hasPending = false;
						this._pendingItem = undefined;
						throw error;
					}
				} finally {
					if (this._currentItem === next) this._currentItem = null;
				}
			}
			if (hasError) throw firstError;
			return lastResult;
		};

		const pending = drain().finally(() => {
			if (this._active === pending) {
				this._active = null;
				this._currentItem = null;
			}
		});
		this._active = pending;
		return pending;
	}

	run(item: Item): Promise<Result | undefined> {
		if (!this._queue(item)) return Promise.resolve(undefined);
		return this._start();
	}

	/**
	 * Queue work without returning a promise that an active run could deadlock awaiting.
	 */
	enqueue(item: Item): void {
		if (!this._queue(item)) return;
		const pending = this._start();
		if (!this._onError) {
			void pending.catch(() => undefined);
		}
	}

	destroy(): void {
		this._destroyed = true;
		this._hasPending = false;
		this._pendingItem = undefined;
		this._currentItem = null;
	}
}
