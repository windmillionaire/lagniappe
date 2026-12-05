export interface KeyedDeltaRow<Row extends HTMLElement = HTMLElement> {
	key: string;
	html?: string | null;
	node?: Row | null;
}

export interface KeyedDelta<Row extends HTMLElement = HTMLElement> {
	upsert?: KeyedDeltaRow<Row>[];
	remove?: string[];
	order?: string[];
	empty?: string | null;
}

export interface KeyedCommitSummary<Row extends HTMLElement> {
	added: Row[];
	replaced: Row[];
	removed: Row[];
}

export interface KeyedCollectionPolicy<
	Row extends HTMLElement,
	Prepared = void,
> {
	/** Query all currently mounted keyed rows across all buckets. */
	queryRows(): Row[];
	/** Extract stable identity key from a row (always dataset.key). */
	keyOf(row: Row): string | undefined;
	/** Parse an HTML fragment from delta.upsert into a Row. */
	parseRow(html: string | null | undefined): Row | null;
	/** Parse delta.empty HTML into an empty-state placeholder element. */
	parseEmpty?(html: string | null | undefined): HTMLElement | null;
	/** Map a row to its owning container bucket (single tbody or active/completed ul). */
	bucketOf(row: Row): HTMLElement | null;
	/** Whether an element belongs to keyed items when walking sibling pointers inside a bucket. */
	matchesRow(el: Element): boolean;
	/** Return false to keep a protected row mounted instead of removing it. */
	canRemove?(row: Row): boolean;
	/** Return false to keep a protected row mounted instead of replacing it. */
	canReplace?(current: Row, incoming: Row): boolean;
	/** Return true to keep existing row order frozen in this bucket (e.g. open task). */
	shouldDeferOrder?(bucket: HTMLElement): boolean;
	/** Async off-DOM preparation before replacing an existing row. */
	prepareSwap?(current: Row, incoming: Row): Promise<Prepared> | Prepared;
	/** Async off-DOM preparation before inserting a new row. */
	prepareInsert?(incoming: Row): Promise<Prepared> | Prepared;
	/** Clean up an uncommitted prepared payload when discarded or superseded. */
	discardPrepared?(prepared: Prepared): void;
	/** Synchronous commit hooks (called inside withTransition). */
	onBeforeDetach?(rows: Row[]): void;
	onRemove?(row: Row): void;
	onSwap?(current: Row, incoming: Row, prepared: Prepared): void;
	onInsert?(incoming: Row, prepared: Prepared): void;
	onEmpty?(isEmpty: boolean, emptyNode: HTMLElement | null): void;
	onAfterCommit?(summary: KeyedCommitSummary<Row>): void;
	/** Optional error label used when an upsert fragment fails key validation. */
	invalidRowMessage?: string;
}

export type PreparedKeyedDelta =
	| { fallbackRequired: true; cancelled?: false; commit: null; discard(): void }
	| {
			fallbackRequired: false;
			cancelled?: boolean;
			commit: () => void;
			discard(): void;
	  };

export interface PrepareKeyedDeltaOptions {
	isStale?: () => boolean;
}

interface SwapPlan<Row extends HTMLElement> {
	key: string;
	current: Row;
	incoming: Row;
}

interface InsertPlan<Row extends HTMLElement> {
	key: string;
	incoming: Row;
}

interface InternalPlan<Row extends HTMLElement> {
	existing: Map<string, Row>;
	toRemove: { key: string; row: Row }[];
	toSwap: SwapPlan<Row>[];
	toInsert: InsertPlan<Row>[];
	order: string[] | null;
	hasDetachIntent: boolean;
	emptyNode: HTMLElement | null;
	isEmpty: boolean;
}

function nextMatchingSibling(
	node: Element | null,
	matchesRow: (el: Element) => boolean,
): Element | null {
	let current = node;
	while (current && !matchesRow(current)) {
		current = current.nextElementSibling;
	}
	return current;
}

function firstMatchingChild(
	bucket: HTMLElement,
	matchesRow: (el: Element) => boolean,
): Element | null {
	return nextMatchingSibling(bucket.firstElementChild, matchesRow);
}

function buildPlan<Row extends HTMLElement, Prepared>(
	delta: KeyedDelta<Row>,
	policy: KeyedCollectionPolicy<Row, Prepared>,
): InternalPlan<Row> | null {
	const existing = new Map<string, Row>();
	for (const row of policy.queryRows()) {
		const key = policy.keyOf(row);
		if (key) existing.set(key, row);
	}

	const removeKeys = Array.isArray(delta.remove) ? delta.remove : [];
	const upserts = Array.isArray(delta.upsert) ? delta.upsert : [];
	const order = Array.isArray(delta.order) ? delta.order : null;

	// Pre-flight check: verify every key in delta.order will exist after remove + upsert.
	if (order) {
		const known = new Set<string>(existing.keys());
		for (const key of removeKeys) known.delete(key);
		for (const update of upserts) {
			if (update.key) known.add(update.key);
		}
		if (order.some((key) => !known.has(key))) {
			return null;
		}
	}

	const toRemove: { key: string; row: Row }[] = [];
	const seenRemove = new Set<string>();
	for (const key of removeKeys) {
		if (seenRemove.has(key)) continue;
		seenRemove.add(key);
		const row = existing.get(key);
		if (!row) continue;
		if (policy.canRemove && !policy.canRemove(row)) continue;
		toRemove.push({ key, row });
	}

	const toSwap: SwapPlan<Row>[] = [];
	const toInsert: InsertPlan<Row>[] = [];
	for (const update of upserts) {
		const incoming = update.node ?? policy.parseRow(update.html);
		if (!incoming || policy.keyOf(incoming) !== update.key) {
			throw new Error(
				policy.invalidRowMessage || "Invalid keyed collection refresh row",
			);
		}
		const current = existing.get(update.key);
		if (current) {
			if (policy.canReplace && !policy.canReplace(current, incoming)) continue;
			toSwap.push({ key: update.key, current, incoming });
		} else {
			toInsert.push({ key: update.key, incoming });
		}
	}

	const emptyNode =
		delta.empty && policy.parseEmpty ? policy.parseEmpty(delta.empty) : null;
	const remainingCount = existing.size - toRemove.length + toInsert.length;
	const isEmpty = order
		? order.length === 0 && remainingCount === 0
		: remainingCount === 0;

	return {
		existing,
		toRemove,
		toSwap,
		toInsert,
		order,
		hasDetachIntent: removeKeys.length > 0 || upserts.length > 0,
		emptyNode,
		isEmpty,
	};
}

function createCommit<Row extends HTMLElement, Prepared>(
	plan: InternalPlan<Row>,
	policy: KeyedCollectionPolicy<Row, Prepared>,
	preparedSwaps: { swap: SwapPlan<Row>; prepared: Prepared }[],
	preparedInserts: { insert: InsertPlan<Row>; prepared: Prepared }[],
): { commit: () => void; discard: () => void } {
	let settled = false;

	const discard = () => {
		if (settled) return;
		settled = true;
		if (!policy.discardPrepared) return;
		for (const item of preparedSwaps) policy.discardPrepared(item.prepared);
		for (const item of preparedInserts) policy.discardPrepared(item.prepared);
	};

	const commit = () => {
		if (settled) return;
		settled = true;

		const liveByKey = new Map(plan.existing);
		const detachingRows: Row[] = [
			...plan.toRemove.map((item) => item.row),
			...preparedSwaps.map((item) => item.swap.current),
		];
		if (plan.hasDetachIntent || detachingRows.length > 0) {
			policy.onBeforeDetach?.(detachingRows);
		}

		const removed: Row[] = [];
		for (const { key, row } of plan.toRemove) {
			policy.onRemove?.(row);
			row.remove();
			liveByKey.delete(key);
			removed.push(row);
		}

		const replaced: Row[] = [];
		for (const { swap, prepared } of preparedSwaps) {
			swap.current.replaceWith(swap.incoming);
			policy.onSwap?.(swap.current, swap.incoming, prepared);
			liveByKey.set(swap.key, swap.incoming);
			replaced.push(swap.incoming);
		}

		const added: Row[] = [];
		for (const { insert, prepared } of preparedInserts) {
			const bucket = policy.bucketOf(insert.incoming);
			if (bucket && !bucket.contains(insert.incoming)) {
				bucket.append(insert.incoming);
			}
			policy.onInsert?.(insert.incoming, prepared);
			liveByKey.set(insert.key, insert.incoming);
			added.push(insert.incoming);
		}

		// Ensure any swapped rows whose bucket changed (e.g. active <-> completed)
		// are placed into their target bucket even if order is omitted or deferred.
		for (const row of replaced) {
			const bucket = policy.bucketOf(row);
			if (bucket && !bucket.contains(row)) {
				bucket.append(row);
			}
		}

		// Per-bucket minimal-move ordering using sibling cursors.
		if (plan.order) {
			const byBucket = new Map<HTMLElement, Row[]>();
			for (const key of plan.order) {
				const row = liveByKey.get(key);
				if (!row) continue;
				const bucket = policy.bucketOf(row);
				if (!bucket) continue;
				let desired = byBucket.get(bucket);
				if (!desired) {
					desired = [];
					byBucket.set(bucket, desired);
				}
				desired.push(row);
			}

			for (const [bucket, desired] of byBucket) {
				if (policy.shouldDeferOrder?.(bucket)) {
					for (const row of desired) {
						if (!bucket.contains(row)) bucket.append(row);
					}
					continue;
				}
				let next = firstMatchingChild(bucket, policy.matchesRow);
				for (const row of desired) {
					if (row === next) {
						next = nextMatchingSibling(
							next.nextElementSibling,
							policy.matchesRow,
						);
					} else {
						bucket.insertBefore(row, next);
					}
				}
			}
		}

		const hasLiveRows = liveByKey.size > 0;
		policy.onEmpty?.(!hasLiveRows, !hasLiveRows ? plan.emptyNode : null);
		policy.onAfterCommit?.({ added, replaced, removed });
	};

	return { commit, discard };
}

/**
 * Synchronous keyed collection planner for policies without async preparation
 * (e.g. IndexTable). Runs pre-flight unknown-key validation and row parsing
 * with zero DOM mutations, returning a pure commit closure.
 */
export function planKeyedDelta<Row extends HTMLElement>(
	delta: KeyedDelta<Row>,
	policy: KeyedCollectionPolicy<Row, void>,
): PreparedKeyedDelta {
	const plan = buildPlan(delta, policy);
	if (!plan) {
		return { fallbackRequired: true, commit: null, discard() {} };
	}
	const swaps = plan.toSwap.map((swap) => ({ swap, prepared: undefined }));
	const inserts = plan.toInsert.map((insert) => ({
		insert,
		prepared: undefined,
	}));
	const { commit, discard } = createCommit(plan, policy, swaps, inserts);
	return { fallbackRequired: false, commit, discard };
}

/**
 * Async keyed collection reconciler supporting off-DOM preparation
 * (`prepareSwap` / `prepareInsert`) and cancellation cleanup (`isStale`).
 */
export async function prepareKeyedDelta<
	Row extends HTMLElement,
	Prepared = void,
>(
	delta: KeyedDelta<Row>,
	policy: KeyedCollectionPolicy<Row, Prepared>,
	options: PrepareKeyedDeltaOptions = {},
): Promise<PreparedKeyedDelta> {
	const plan = buildPlan(delta, policy);
	if (!plan) {
		return { fallbackRequired: true, commit: null, discard() {} };
	}

	const preparedSwaps: { swap: SwapPlan<Row>; prepared: Prepared }[] = [];
	const preparedInserts: { insert: InsertPlan<Row>; prepared: Prepared }[] = [];

	const discardAll = () => {
		if (!policy.discardPrepared) return;
		for (const item of preparedSwaps) policy.discardPrepared(item.prepared);
		for (const item of preparedInserts) policy.discardPrepared(item.prepared);
	};

	try {
		const [swaps, inserts] = await Promise.all([
			Promise.all(
				plan.toSwap.map(async (swap) => ({
					swap,
					prepared: policy.prepareSwap
						? await policy.prepareSwap(swap.current, swap.incoming)
						: (undefined as Prepared),
				})),
			),
			Promise.all(
				plan.toInsert.map(async (insert) => ({
					insert,
					prepared: policy.prepareInsert
						? await policy.prepareInsert(insert.incoming)
						: (undefined as Prepared),
				})),
			),
		]);
		preparedSwaps.push(...swaps);
		preparedInserts.push(...inserts);
	} catch (error) {
		discardAll();
		throw error;
	}

	if (options.isStale?.()) {
		discardAll();
		return {
			fallbackRequired: false,
			cancelled: true,
			commit: () => {},
			discard() {},
		};
	}

	const { commit, discard } = createCommit(
		plan,
		policy,
		preparedSwaps,
		preparedInserts,
	);
	return { fallbackRequired: false, commit, discard };
}

export interface DiffRowsOptions<Row extends HTMLElement> {
	keyOf(row: Row): string | undefined;
	fingerprintOf?(row: Row): string | null | undefined;
	pruneMissing?: boolean;
	preserveExistingOrder?: boolean;
	empty?: string | null;
}

/**
 * Converts a full server-rendered row list into a KeyedDelta so full-HTML
 * refresh paths share the exact same keyed reconciler as incremental deltas.
 */
export function diffRowsToDelta<Row extends HTMLElement>(
	existingRows: readonly Row[],
	incomingRows: readonly Row[],
	{
		keyOf,
		fingerprintOf,
		pruneMissing = true,
		preserveExistingOrder = false,
		empty = null,
	}: DiffRowsOptions<Row>,
): KeyedDelta<Row> {
	const existingByKey = new Map<string, Row>();
	const existingOrder: string[] = [];
	for (const row of existingRows) {
		const key = keyOf(row);
		if (!key || existingByKey.has(key)) continue;
		existingByKey.set(key, row);
		existingOrder.push(key);
	}

	const incomingKeys = new Set<string>();
	const incomingOrder: string[] = [];
	const newKeys: string[] = [];
	const upsert: KeyedDeltaRow<Row>[] = [];

	for (const row of incomingRows) {
		const key = keyOf(row);
		if (!key || incomingKeys.has(key)) continue;
		incomingKeys.add(key);
		incomingOrder.push(key);
		const current = existingByKey.get(key);
		if (!current) {
			newKeys.push(key);
			upsert.push({ key, node: row });
			continue;
		}
		if (fingerprintOf) {
			const currentFp = fingerprintOf(current);
			const incomingFp = fingerprintOf(row);
			if (currentFp && incomingFp && currentFp === incomingFp) {
				continue;
			}
		}
		upsert.push({ key, node: row });
	}

	const remove: string[] = [];
	if (pruneMissing) {
		for (const key of existingOrder) {
			if (!incomingKeys.has(key)) remove.push(key);
		}
	}

	const order = preserveExistingOrder
		? [
				...newKeys,
				...existingOrder.filter(
					(key) => !pruneMissing || incomingKeys.has(key),
				),
			]
		: incomingOrder;

	return {
		upsert,
		remove,
		order,
		empty,
	};
}
