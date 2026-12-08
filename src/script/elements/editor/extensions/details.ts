import { type Editor, mergeAttributes, Node as TiptapNode } from "@tiptap/core";
import {
	Fragment,
	type Node as ProseMirrorNode,
	type ResolvedPos,
} from "@tiptap/pm/model";
import { Plugin, PluginKey, TextSelection } from "@tiptap/pm/state";
import { setIcon } from "../../../shared/icons.ts";

const DETAILS_TOGGLE_META = "lagniappeDetailsToggle";
const detailsAutoOpenKey = new PluginKey("lagniappeDetailsAutoOpen");

declare module "@tiptap/core" {
	interface Commands<ReturnType> {
		details: {
			setDetails: () => ReturnType;
			unsetDetails: () => ReturnType;
			toggleDetails: () => ReturnType;
			toggleDetailsOpen: (pos?: number) => ReturnType;
		};
	}
}

const findEnclosingDetails = ($from: ResolvedPos, nodeName = "details") => {
	for (let depth = $from.depth; depth > 0; depth--) {
		const node = $from.node(depth);
		if (node.type.name === nodeName) {
			return { depth, node, pos: $from.before(depth) };
		}
	}
	return null;
};

/**
 * Expand any collapsed `details` ancestors enclosing `pos` so scrolled targets
 * (like headings jumped to from Document Outline) become measurable & visible.
 */
export const expandEnclosingDetails = (
	editor: Editor,
	pos: number,
): boolean => {
	if (editor.isDestroyed || !editor.view) return false;
	const { doc } = editor.state;
	const clamped = Math.max(0, Math.min(pos, doc.content.size));
	const $pos = doc.resolve(clamped);
	let tr = editor.state.tr;
	let changed = false;

	for (let depth = $pos.depth; depth > 0; depth--) {
		const node = $pos.node(depth);
		if (node.type.name === "details" && !node.attrs.open) {
			tr = tr.setNodeMarkup($pos.before(depth), undefined, {
				...node.attrs,
				open: true,
			});
			changed = true;
		}
	}
	if (changed) {
		tr.setMeta("addToHistory", false);
		tr.setMeta(DETAILS_TOGGLE_META, true);
		editor.view.dispatch(tr);
	}
	return changed;
};

export const DetailsSummary = TiptapNode.create<{
	HTMLAttributes: Record<string, string>;
}>({
	name: "detailsSummary",
	content: "inline*",
	defining: true,
	isolating: true,

	addOptions() {
		return { HTMLAttributes: {} };
	},

	parseHTML() {
		return [{ tag: "summary" }];
	},

	renderHTML({ HTMLAttributes }) {
		return [
			"summary",
			mergeAttributes(this.options.HTMLAttributes, HTMLAttributes),
			0,
		];
	},

	addNodeView() {
		return ({ editor }) => {
			if (!editor.isEditable) {
				const summary = document.createElement("summary");
				return {
					dom: summary,
					contentDOM: summary,
				};
			}

			const summary = document.createElement("div");
			summary.className = "editor-details-summary";
			summary.dataset.type = "detailsSummary";
			return {
				dom: summary,
				contentDOM: summary,
			};
		};
	},
});

export const Details = TiptapNode.create<{
	HTMLAttributes: Record<string, string>;
}>({
	name: "details",
	group: "block",
	content: "detailsSummary block+",
	defining: true,
	isolating: true,

	addOptions() {
		return { HTMLAttributes: {} };
	},

	addAttributes() {
		return {
			open: {
				default: true,
				parseHTML: (element) => element.hasAttribute("open"),
				renderHTML: (attributes) => (attributes.open ? { open: "" } : {}),
			},
		};
	},

	parseHTML() {
		return [{ tag: "details" }];
	},

	renderHTML({ HTMLAttributes }) {
		return [
			"details",
			mergeAttributes(this.options.HTMLAttributes, HTMLAttributes),
			0,
		];
	},

	addCommands() {
		return {
			setDetails:
				() =>
				({ state, dispatch }) => {
					const { schema, selection } = state;
					const detailsType = schema.nodes[this.name];
					const summaryType = schema.nodes.detailsSummary;
					const paragraphType = schema.nodes.paragraph;
					if (!detailsType || !summaryType || !paragraphType) return false;

					if (selection.$from.parent.type.name === "detailsSummary") {
						return false;
					}

					const range = selection.$from.blockRange(selection.$to);
					if (!range) return false;
					if (
						!range.parent.canReplaceWith(
							range.startIndex,
							range.endIndex,
							detailsType,
						)
					) {
						return false;
					}

					const bodyNodes: ProseMirrorNode[] = [];
					for (let i = range.startIndex; i < range.endIndex; i++) {
						bodyNodes.push(range.parent.child(i));
					}
					const hasOnlyEmptyParagraph =
						bodyNodes.length === 1 &&
						bodyNodes[0].type === paragraphType &&
						bodyNodes[0].content.size === 0;
					const contentNodes =
						bodyNodes.length === 0 || hasOnlyEmptyParagraph
							? [paragraphType.create()]
							: bodyNodes;

					const detailsNode = detailsType.create({ open: true }, [
						summaryType.create(),
						...contentNodes,
					]);

					if (dispatch) {
						const tr = state.tr.replaceRangeWith(
							range.start,
							range.end,
							detailsNode,
						);
						// Place caret inside the newly inserted detailsSummary.
						tr.setSelection(
							TextSelection.near(tr.doc.resolve(range.start + 2)),
						);
						dispatch(tr.scrollIntoView());
					}
					return true;
				},

			unsetDetails:
				() =>
				({ state, dispatch }) => {
					const { schema, selection } = state;
					const paragraphType = schema.nodes.paragraph;
					if (!paragraphType) return false;

					const enclosing = findEnclosingDetails(selection.$from, this.name);
					if (!enclosing) return false;

					const { node, pos, depth } = enclosing;
					const outerParent = selection.$from.node(depth - 1);
					const indexInParent = selection.$from.index(depth - 1);

					const replacement: ProseMirrorNode[] = [];
					const summaryNode = node.firstChild;
					if (summaryNode && summaryNode.content.size > 0) {
						replacement.push(paragraphType.create(null, summaryNode.content));
					}
					for (let i = 1; i < node.childCount; i++) {
						replacement.push(node.child(i));
					}
					if (replacement.length === 0) {
						replacement.push(paragraphType.create());
					}

					if (
						!outerParent.canReplace(
							indexInParent,
							indexInParent + 1,
							Fragment.from(replacement),
						)
					) {
						return false;
					}

					if (dispatch) {
						const tr = state.tr.replaceWith(
							pos,
							pos + node.nodeSize,
							Fragment.from(replacement),
						);
						tr.setSelection(TextSelection.near(tr.doc.resolve(pos + 1)));
						dispatch(tr.scrollIntoView());
					}
					return true;
				},

			toggleDetails:
				() =>
				({ editor, commands }) => {
					if (editor.isActive(this.name)) {
						return commands.unsetDetails();
					}
					return commands.setDetails();
				},

			toggleDetailsOpen:
				(targetPos) =>
				({ state, dispatch }) => {
					let pos = targetPos;
					let node: ProseMirrorNode | null = null;
					if (typeof pos === "number") {
						node = state.doc.nodeAt(pos);
					} else {
						const enclosing = findEnclosingDetails(
							state.selection.$from,
							this.name,
						);
						if (enclosing) {
							pos = enclosing.pos;
							node = enclosing.node;
						}
					}
					if (
						typeof pos !== "number" ||
						!node ||
						node.type.name !== this.name
					) {
						return false;
					}

					const nextOpen = !node.attrs.open;
					if (dispatch) {
						const tr = state.tr.setNodeMarkup(pos, undefined, {
							...node.attrs,
							open: nextOpen,
						});
						tr.setMeta(DETAILS_TOGGLE_META, true);

						if (!nextOpen && node.firstChild) {
							const summaryEnd = pos + 1 + node.firstChild.nodeSize;
							const detailsEnd = pos + node.nodeSize;
							const { from, to } = state.selection;
							if (
								(from >= summaryEnd && from < detailsEnd) ||
								(to > summaryEnd && to <= detailsEnd)
							) {
								// Move caret to the end of summary so it isn't hidden.
								tr.setSelection(
									TextSelection.near(tr.doc.resolve(summaryEnd - 1), -1),
								);
							}
						}
						dispatch(tr);
					}
					return true;
				},
		};
	},

	addKeyboardShortcuts() {
		return {
			Enter: () => {
				const { state, view } = this.editor;
				const { selection } = state;
				const { $from, $to } = selection;

				// Enter inside detailsSummary jumps to (or splits into) the toggle body.
				if (
					$from.parent.type.name === "detailsSummary" &&
					$from.sameParent($to)
				) {
					const summaryDepth = $from.depth;
					const detailsDepth = summaryDepth - 1;
					const detailsNode = $from.node(detailsDepth);
					if (detailsNode.type.name !== this.name) return false;

					const detailsPos = $from.before(detailsDepth);
					const summaryNode = $from.parent;
					const summaryContentEnd = $from.end(summaryDepth);
					const summaryAfterPos = $from.after(summaryDepth);
					const paragraphType = state.schema.nodes.paragraph;
					if (!paragraphType) return false;

					const tr = state.tr;
					if (!detailsNode.attrs.open) {
						tr.setNodeMarkup(detailsPos, undefined, {
							...detailsNode.attrs,
							open: true,
						});
					}

					if (
						selection.empty &&
						$to.parentOffset === summaryNode.content.size
					) {
						tr.setSelection(
							TextSelection.near(tr.doc.resolve(summaryAfterPos), 1),
						);
						view.dispatch(tr.scrollIntoView());
						return true;
					}

					const trailing = summaryNode.content.cut($to.parentOffset);
					tr.delete($from.pos, summaryContentEnd);
					const insertPos = tr.mapping.map(summaryAfterPos);
					tr.insert(insertPos, paragraphType.create(null, trailing));
					tr.setSelection(TextSelection.near(tr.doc.resolve(insertPos + 1)));
					view.dispatch(tr.scrollIntoView());
					return true;
				}

				// Double-Enter on an empty trailing paragraph exits the toggle cleanly.
				if (!selection.empty) return false;
				const details = findEnclosingDetails($from, this.name);
				if (!details || $from.depth !== details.depth + 1) return false;
				if (details.node.childCount <= 2) return false;
				if ($from.index(details.depth) !== details.node.childCount - 1) {
					return false;
				}
				if (
					$from.parent.type.name !== "paragraph" ||
					$from.parent.content.size !== 0
				) {
					return false;
				}
				const paragraphType = state.schema.nodes.paragraph;
				if (!paragraphType) return false;
				const outerParent = $from.node(details.depth - 1);
				const afterIndex = $from.indexAfter(details.depth - 1);
				if (
					!outerParent.canReplaceWith(afterIndex, afterIndex, paragraphType)
				) {
					return false;
				}

				const emptyStart = $from.before($from.depth);
				const emptyEnd = $from.after($from.depth);
				const afterDetails = $from.after(details.depth);
				const tr = state.tr.delete(emptyStart, emptyEnd);
				const insertPos = tr.mapping.map(afterDetails);
				const nextNode = tr.doc.resolve(insertPos).nodeAfter;
				if (
					nextNode &&
					nextNode.type === paragraphType &&
					nextNode.content.size === 0
				) {
					tr.setSelection(TextSelection.near(tr.doc.resolve(insertPos + 1)));
				} else {
					tr.insert(insertPos, paragraphType.create());
					tr.setSelection(TextSelection.near(tr.doc.resolve(insertPos + 1)));
				}
				view.dispatch(tr.scrollIntoView());
				return true;
			},

			Backspace: () => {
				const { selection } = this.editor.state;
				if (!selection.empty) return false;
				const { $from } = selection;
				if (
					$from.parent.type.name === "detailsSummary" &&
					$from.parentOffset === 0
				) {
					return this.editor.commands.unsetDetails();
				}
				return false;
			},

			"Mod-Enter": () => {
				const { state, view } = this.editor;
				const { $from } = state.selection;
				const details = findEnclosingDetails($from, this.name);
				if (!details) return false;
				const paragraphType = state.schema.nodes.paragraph;
				if (!paragraphType) return false;
				const outerParent = $from.node(details.depth - 1);
				const afterIndex = $from.indexAfter(details.depth - 1);
				if (
					!outerParent.canReplaceWith(afterIndex, afterIndex, paragraphType)
				) {
					return false;
				}
				const insertPos = $from.after(details.depth);
				const tr = state.tr.insert(insertPos, paragraphType.create());
				tr.setSelection(TextSelection.near(tr.doc.resolve(insertPos + 1)));
				view.dispatch(tr.scrollIntoView());
				return true;
			},

			ArrowDown: () => {
				const { state, view } = this.editor;
				const { selection } = state;
				if (!selection.empty) return false;
				const { $from } = selection;
				if ($from.parent.type.name !== "detailsSummary") return false;
				const details = findEnclosingDetails($from, this.name);
				if (!details || details.node.attrs.open) return false;

				const afterDetails = $from.after(details.depth);
				if (afterDetails < state.doc.content.size) {
					const tr = state.tr.setSelection(
						TextSelection.near(state.doc.resolve(afterDetails), 1),
					);
					view.dispatch(tr.scrollIntoView());
					return true;
				}
				const paragraphType = state.schema.nodes.paragraph;
				if (!paragraphType) return false;
				const outerParent = $from.node(details.depth - 1);
				const afterIndex = $from.indexAfter(details.depth - 1);
				if (
					!outerParent.canReplaceWith(afterIndex, afterIndex, paragraphType)
				) {
					return false;
				}
				const tr = state.tr.insert(afterDetails, paragraphType.create());
				tr.setSelection(TextSelection.near(tr.doc.resolve(afterDetails + 1)));
				view.dispatch(tr.scrollIntoView());
				return true;
			},
		};
	},

	addProseMirrorPlugins() {
		const nodeName = this.name;
		return [
			new Plugin({
				key: detailsAutoOpenKey,
				appendTransaction(transactions, _oldState, newState) {
					if (transactions.some((tr) => tr.getMeta(DETAILS_TOGGLE_META))) {
						return null;
					}
					if (!transactions.some((tr) => tr.selectionSet)) {
						return null;
					}
					const { $from } = newState.selection;
					let tr: typeof newState.tr | null = null;
					for (let depth = $from.depth; depth > 0; depth--) {
						const node = $from.node(depth);
						if (node.type.name !== nodeName || node.attrs.open) continue;
						const childAtDepth =
							depth < $from.depth ? $from.node(depth + 1) : null;
						if (childAtDepth?.type.name === "detailsSummary") continue;
						tr ??= newState.tr;
						tr.setNodeMarkup($from.before(depth), undefined, {
							...node.attrs,
							open: true,
						});
					}
					if (tr) {
						tr.setMeta("addToHistory", false);
						tr.setMeta(DETAILS_TOGGLE_META, true);
					}
					return tr;
				},
			}),
		];
	},

	addNodeView() {
		return ({ node, editor, getPos }) => {
			if (!editor.isEditable) {
				const details = document.createElement("details");
				details.open = Boolean(node.attrs.open);
				return {
					dom: details,
					contentDOM: details,
					update: (updatedNode) => {
						if (updatedNode.type.name !== this.name) return false;
						details.open = Boolean(updatedNode.attrs.open);
						return true;
					},
				};
			}

			const wrapper = document.createElement("div");
			wrapper.className = "editor-details";
			wrapper.dataset.type = "details";

			const toggleButton = document.createElement("button");
			toggleButton.type = "button";
			toggleButton.className = "editor-details-toggle";
			toggleButton.contentEditable = "false";

			const chevron = document.createElement("span");
			chevron.className = "editor-details-chevron";
			setIcon(chevron, "toggle");
			toggleButton.appendChild(chevron);

			const content = document.createElement("div");
			content.className = "editor-details-content";

			wrapper.append(toggleButton, content);

			const sync = (currentNode: typeof node) => {
				const isOpen = Boolean(currentNode.attrs.open);
				wrapper.dataset.open = isOpen ? "true" : "false";
				toggleButton.setAttribute("aria-expanded", isOpen ? "true" : "false");
				toggleButton.setAttribute(
					"aria-label",
					isOpen ? "Collapse toggle" : "Expand toggle",
				);
			};
			sync(node);

			const handleToggleClick = (event: MouseEvent) => {
				event.preventDefault();
				event.stopPropagation();
				if (editor.isDestroyed || !editor.isEditable) return;
				const pos = typeof getPos === "function" ? getPos() : undefined;
				if (typeof pos !== "number") return;
				editor.commands.toggleDetailsOpen(pos);
			};
			toggleButton.addEventListener("click", handleToggleClick);

			return {
				dom: wrapper,
				contentDOM: content,
				stopEvent: (event) =>
					Boolean(
						event.target instanceof Node && toggleButton.contains(event.target),
					),
				ignoreMutation: (mutation) => {
					if (mutation.type === "attributes") {
						return (
							mutation.target === wrapper ||
							toggleButton.contains(mutation.target)
						);
					}
					return toggleButton.contains(mutation.target);
				},
				update: (updatedNode) => {
					if (updatedNode.type.name !== this.name) return false;
					sync(updatedNode);
					return true;
				},
				destroy: () => {
					toggleButton.removeEventListener("click", handleToggleClick);
				},
			};
		};
	},
});
