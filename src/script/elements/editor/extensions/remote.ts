import { Decoration, Extension, type Range } from "@tiptap/core";
import type { Node as ProseMirrorNode } from "@tiptap/pm/model";
import type { Transaction } from "@tiptap/pm/state";

interface RemoteFlash extends Range {
	id: string;
	color: string;
	author: string;
}

interface RemoteChangesStorage {
	color: string;
	author: string;
	flashes: RemoteFlash[];
	timeouts: Map<string, ReturnType<typeof setTimeout>>;
}

declare module "@tiptap/core" {
	interface Storage {
		flashRemoteChanges: RemoteChangesStorage;
	}
}

export const FLASH_FADE_DURATION_MS = 2200;

const mapFlashes = (flashes: RemoteFlash[], transaction: Transaction) => {
	if (!transaction.docChanged || flashes.length === 0) return flashes;

	return flashes.flatMap((flash) => {
		const from = transaction.mapping.map(flash.from, 1);
		const to = transaction.mapping.map(flash.to, -1);
		return from < to ? [{ ...flash, from, to }] : [];
	});
};

// Yjs can replace a whole paragraph for a single keystroke. Its step map
// would delete every highlight inside that paragraph. Compare the actual
// content instead, in ProseMirror positions (including wrappers and leaves).
function applyRemoteStep(
	flashes: RemoteFlash[],
	before: ProseMirrorNode,
	after: ProseMirrorNode,
	color: string,
	author: string,
) {
	const start = before.content.findDiffStart(after.content);
	if (start === null) return flashes;
	const end = before.content.findDiffEnd(after.content);
	if (!end) return flashes;
	// In repeated text the common prefix and suffix can overlap.
	const overlap = Math.max(0, start - Math.min(end.a, end.b));
	const oldEnd = end.a + overlap;
	const newEnd = end.b + overlap;
	const offset = newEnd - oldEnd;
	const textChanged =
		before.textBetween(start, oldEnd, "\n", "\ufffc") !==
		after.textBetween(start, newEnd, "\n", "\ufffc");
	if (!textChanged && !offset) return flashes;

	// Keep both sides of an insertion separately so neither one claims the
	// other writer's text. Fragments share the original expiration timer.
	const next: RemoteFlash[] = [];
	for (const flash of flashes) {
		if (flash.to <= start) {
			next.push(flash);
			continue;
		}
		if (flash.from >= oldEnd) {
			next.push({ ...flash, from: flash.from + offset, to: flash.to + offset });
			continue;
		}
		// A surviving separator alone should not carry the old author's badge.
		if (flash.from < start && before.textBetween(flash.from, start).trim()) {
			next.push({ ...flash, to: start });
		}
		if (flash.to > oldEnd && before.textBetween(oldEnd, flash.to).trim()) {
			next.push({ ...flash, from: newEnd, to: flash.to + offset });
		}
	}

	if (!color || !textChanged || newEnd <= start) return next;
	const id = `flash-${Date.now()}-${Math.random()}`;
	after.nodesBetween(start, newEnd, (node, pos) => {
		if (!node.isText) return true;
		const from = Math.max(start, pos);
		const to = Math.min(newEnd, pos + node.nodeSize);
		if (from < to) next.push({ id, from, to, color, author });
		return false;
	});
	return next;
}

function decorations(flashes: RemoteFlash[]) {
	const labeled = new Set<string>();
	return flashes.map(({ id, from, to, color, author }) => {
		const attributes: Record<string, string> = {
			style: `color: ${color}; --remote-change-color: ${color};`,
			class: "remote-change-flash",
			"data-decoration-id": id,
		};
		if (author) {
			attributes.title = `Edited by ${author}`;
			if (!labeled.has(id)) {
				attributes["data-editor-author"] = author;
				labeled.add(id);
			}
		}
		return Decoration.Inline(from, to, attributes);
	});
}

export const FlashRemoteChanges = Extension.create<
	Record<never, never>,
	RemoteChangesStorage
>({
	name: "flashRemoteChanges",

	addStorage() {
		return {
			color: "",
			author: "",
			flashes: [],
			timeouts: new Map(),
		};
	},

	addDecorations() {
		const storage = this.storage;

		return {
			update: "manual",
			create: () => decorations(storage.flashes),
		};
	},

	onTransaction({ editor, transaction, appendedTransactions }) {
		const storage = this.storage;
		if (
			storage.flashes.length === 0 &&
			!transaction.docChanged &&
			appendedTransactions.length === 0
		) {
			return;
		}
		const transactions = appendedTransactions.length
			? [transaction, ...appendedTransactions]
			: [transaction];
		let refresh = false;
		for (const tr of transactions) {
			if (!tr.docChanged) continue;
			if (!tr.getMeta("y-sync$")) {
				storage.flashes = mapFlashes(storage.flashes, tr);
				continue;
			}
			if (!storage.color && !storage.flashes.length) continue;
			for (const [index, before] of tr.docs.entries()) {
				const after = tr.docs[index + 1] ?? tr.doc;
				const next = applyRemoteStep(
					storage.flashes,
					before,
					after,
					storage.color,
					storage.author,
				);
				if (storage.flashes.length || next.length) refresh = true;
				storage.flashes = next;
			}
		}

		if (!refresh) return;
		for (const { id } of storage.flashes) {
			if (storage.timeouts.has(id)) continue;
			const timeout = setTimeout(() => {
				storage.timeouts.delete(id);
				const remaining = storage.flashes.filter((flash) => flash.id !== id);
				if (remaining.length === storage.flashes.length) return;

				storage.flashes = remaining;
				if (!editor.isDestroyed) {
					editor.commands.updateDecorations("flashRemoteChanges");
				}
			}, FLASH_FADE_DURATION_MS + 50);
			storage.timeouts.set(id, timeout);
		}
		editor.commands.updateDecorations("flashRemoteChanges");
	},

	onDestroy() {
		for (const timeout of this.storage.timeouts.values()) {
			clearTimeout(timeout);
		}
		this.storage.timeouts.clear();
	},
});
