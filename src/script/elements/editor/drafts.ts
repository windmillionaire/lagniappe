import * as Y from "yjs";
import {
	base64ToUint8Array,
	uint8ArrayToBase64,
} from "../../shared/utilities.ts";
import type { PersistedSyncRecord, SyncUpdate } from "../../types/sync.d.ts";

// A state vector alone misses deletion-only edits. Applying the second snapshot
// also checks tombstones, without changing either mounted editor.
function mergeSnapshots(base: string, other: string): string {
	if (base === other) return base;
	const doc = new Y.Doc();
	try {
		Y.applyUpdate(doc, base64ToUint8Array(base));
		let changed = false;
		doc.on("update", () => {
			changed = true;
		});
		Y.applyUpdate(doc, base64ToUint8Array(other));
		return changed ? uint8ArrayToBase64(Y.encodeStateAsUpdate(doc)) : base;
	} finally {
		doc.destroy();
	}
}

/** An ordinary save has no replay token. Only clear work it actually covers. */
export function checkpointCoversDraft(
	stored: PersistedSyncRecord,
	saved: SyncUpdate,
	touched: boolean,
): boolean {
	if (!stored.ydoc || !saved.ydoc || (stored.touch_parent && !touched))
		return false;
	if (stored.mentions?.length) {
		const sent = new Set(
			saved.mentions?.map((mention) => mention.occurrence_id),
		);
		if (stored.mentions.some((mention) => !sent.has(mention.occurrence_id)))
			return false;
	}
	return mergeSnapshots(saved.ydoc, stored.ydoc) === saved.ydoc;
}

/** Preserve concurrent edits when queuing an offline change or a failed live save. */
export function combineDrafts(
	stored: PersistedSyncRecord,
	incoming: SyncUpdate,
): SyncUpdate | null {
	if (!stored.ydoc) return incoming;
	const touch_parent = stored.touch_parent || incoming.touch_parent;
	const save = Boolean(stored.save || incoming.save);
	const ydoc = incoming.ydoc
		? mergeSnapshots(stored.ydoc, incoming.ydoc)
		: stored.ydoc;
	const mentions = new Map(
		[...(stored.mentions ?? []), ...(incoming.mentions ?? [])].map(
			(mention) => [mention.occurrence_id, mention],
		),
	);
	if (ydoc === stored.ydoc) {
		// A late failure must not invalidate an in-flight replay of the newer draft.
		if (
			save === Boolean(stored.save) &&
			Boolean(touch_parent) === Boolean(stored.touch_parent) &&
			mentions.size === (stored.mentions?.length ?? 0)
		)
			return null;
		return { ...stored, save, touch_parent, mentions: [...mentions.values()] };
	}
	const merged = {
		...incoming,
		save,
		touch_parent,
		ydoc,
		mentions: [...mentions.values()],
	};
	// A merged snapshot has no matching HTML or incremental update. Replay will
	// render the full state before submitting the checkpoint.
	if (ydoc !== incoming.ydoc) {
		delete merged.html;
		merged.update = null;
	}
	return merged;
}
