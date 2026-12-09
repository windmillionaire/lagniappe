import { Decoration, Extension, type Range } from "@tiptap/core";
import type { Node as ProseMirrorNode } from "@tiptap/pm/model";
import type { Transaction } from "@tiptap/pm/state";

interface RemoteFlash extends Range {
	id: string;
	attributes: Record<string, string>;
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

const extractDocText = (doc: ProseMirrorNode) => {
	let text = "";
	const posMap: number[] = [];
	let firstBlock = true;

	doc.descendants((node, pos) => {
		if (node.isText && node.text) {
			for (let i = 0; i < node.text.length; i += 1) {
				text += node.text[i];
				posMap.push(pos + i);
			}
			return false;
		}
		if (node.isBlock && node.isTextblock) {
			if (firstBlock) {
				firstBlock = false;
			} else {
				text += "\n";
				posMap.push(pos);
			}
			return true;
		}
		if (node.isLeaf) {
			if (node.isBlock) {
				if (firstBlock) {
					firstBlock = false;
				} else {
					text += "\n";
					posMap.push(pos);
				}
			}
			// Keep a 1:1 sentinel for non-text leaf nodes (images, hard breaks, mentions, hrs).
			text += "\ufffc";
			posMap.push(pos);
			return false;
		}
		return true;
	});

	return { text, posMap };
};

const mapFlashes = (flashes: RemoteFlash[], transaction: Transaction) => {
	if (!transaction.docChanged || flashes.length === 0) return flashes;

	return flashes.flatMap((flash) => {
		const from = transaction.mapping.map(flash.from, 1);
		const to = transaction.mapping.map(flash.to, -1);
		return from < to ? [{ ...flash, from, to }] : [];
	});
};

const remoteTransactionFlashes = (
	transaction: Transaction,
	userColor: string,
	author: string,
) => {
	const flashes: RemoteFlash[] = [];
	let docBeforeStep = transaction.before;
	let prevText = extractDocText(docBeforeStep).text;

	for (let i = 0; i < transaction.steps.length; i++) {
		const step = transaction.steps[i];
		const map = transaction.mapping.maps[i];
		const applyResult = step?.apply?.(docBeforeStep);
		const docAfterStep = applyResult?.doc || docBeforeStep;

		if (!map) {
			docBeforeStep = docAfterStep;
			continue;
		}

		const { text: newText, posMap: stepTextPosMap } =
			extractDocText(docAfterStep);

		if (prevText === newText) {
			docBeforeStep = docAfterStep;
			continue;
		}

		let prefix = 0;
		const minLen = Math.min(prevText.length, newText.length);
		while (
			prefix < minLen &&
			prevText.charCodeAt(prefix) === newText.charCodeAt(prefix)
		) {
			prefix++;
		}

		let suffix = 0;
		const maxSuffix = Math.min(
			prevText.length - prefix,
			newText.length - prefix,
		);
		while (
			suffix < maxSuffix &&
			prevText.charCodeAt(prevText.length - 1 - suffix) ===
				newText.charCodeAt(newText.length - 1 - suffix)
		) {
			suffix++;
		}

		const changeStartText = prefix;
		const changeEndText = newText.length - suffix;

		if (changeEndText > changeStartText) {
			const afterMap = transaction.mapping.slice(i + 1);
			const changeStart = stepTextPosMap[changeStartText] ?? 0;
			const finalTextPos = stepTextPosMap[changeEndText - 1];
			const changeEnd =
				finalTextPos === undefined
					? docAfterStep.content.size
					: finalTextPos + 1;

			const highlightFrom = afterMap.map(changeStart, 1);
			const highlightTo = afterMap.map(changeEnd, -1);

			if (highlightTo > highlightFrom) {
				const decorationId = `flash-${Date.now()}-${Math.random()}`;
				let authorLabelAssigned = false;

				transaction.doc.nodesBetween(
					highlightFrom,
					highlightTo,
					(node, pos) => {
						if (!node.isText) return true;
						const from = Math.max(highlightFrom, pos);
						const to = Math.min(highlightTo, pos + node.nodeSize);
						if (to > from) {
							const attributes: RemoteFlash["attributes"] = {
								style: `color: ${userColor}; --remote-change-color: ${userColor};`,
								class: "remote-change-flash",
								"data-decoration-id": decorationId,
							};
							if (author) {
								attributes.title = `Edited by ${author}`;
								if (!authorLabelAssigned) {
									attributes["data-editor-author"] = author;
									authorLabelAssigned = true;
								}
							}
							flashes.push({
								id: decorationId,
								from,
								to,
								attributes,
							});
						}
						return true;
					},
				);
			}
		}

		prevText = newText;
		docBeforeStep = docAfterStep;
	}

	return flashes;
};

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
			create: () =>
				storage.flashes.map(({ from, to, attributes }) =>
					Decoration.Inline(from, to, attributes),
				),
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
		let addedFlashes = false;

		for (const tr of transactions) {
			if (!tr.docChanged) continue;
			storage.flashes = mapFlashes(storage.flashes, tr);
			if (!tr.getMeta("y-sync$") || !storage.color) continue;

			const newFlashes = remoteTransactionFlashes(
				tr,
				storage.color,
				storage.author,
			);
			if (newFlashes.length === 0) continue;

			storage.flashes.push(...newFlashes);
			addedFlashes = true;
			for (const decorationId of new Set(newFlashes.map(({ id }) => id))) {
				const timeout = setTimeout(() => {
					storage.timeouts.delete(decorationId);
					const remaining = storage.flashes.filter(
						({ id }) => id !== decorationId,
					);
					if (remaining.length === storage.flashes.length) return;

					storage.flashes = remaining;
					if (!editor.isDestroyed) {
						editor.commands.updateDecorations("flashRemoteChanges");
					}
				}, FLASH_FADE_DURATION_MS + 50);
				storage.timeouts.set(decorationId, timeout);
			}
		}

		if (addedFlashes) {
			editor.commands.updateDecorations("flashRemoteChanges");
		}
	},

	onDestroy() {
		for (const timeout of this.storage.timeouts.values()) {
			clearTimeout(timeout);
		}
		this.storage.timeouts.clear();
	},
});
