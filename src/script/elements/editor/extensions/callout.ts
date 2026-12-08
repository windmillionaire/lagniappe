import { mergeAttributes, Node as TiptapNode } from "@tiptap/core";
import type { ResolvedPos } from "@tiptap/pm/model";
import { TextSelection } from "@tiptap/pm/state";
import { setIcon } from "../../../shared/icons.ts";

export const CALLOUT_KINDS = ["note", "tip", "warning"] as const;
export type CalloutKind = (typeof CALLOUT_KINDS)[number];

const CALLOUT_META: Record<CalloutKind, { label: string; icon: string }> = {
	note: { label: "Note", icon: "calloutNote" },
	tip: { label: "Tip", icon: "calloutTip" },
	warning: { label: "Warning", icon: "calloutWarning" },
};

export const normalizeCalloutKind = (value: unknown): CalloutKind => {
	if (
		typeof value === "string" &&
		(CALLOUT_KINDS as readonly string[]).includes(value)
	) {
		return value as CalloutKind;
	}
	return "note";
};

export const nextCalloutKind = (current: CalloutKind): CalloutKind => {
	const index = CALLOUT_KINDS.indexOf(current);
	return CALLOUT_KINDS[(index + 1) % CALLOUT_KINDS.length];
};

declare module "@tiptap/core" {
	interface Commands<ReturnType> {
		callout: {
			setCallout: (attributes?: { kind?: CalloutKind }) => ReturnType;
			toggleCallout: (attributes?: { kind?: CalloutKind }) => ReturnType;
			setCalloutKind: (kind: CalloutKind) => ReturnType;
		};
	}
}

const findEnclosingCallout = ($from: ResolvedPos, nodeName: string) => {
	for (let depth = $from.depth; depth > 0; depth--) {
		const node = $from.node(depth);
		if (node.type.name === nodeName) {
			return { depth, node, pos: $from.before(depth) };
		}
	}
	return null;
};

export const Callout = TiptapNode.create<{
	HTMLAttributes: Record<string, string>;
}>({
	name: "callout",
	group: "block",
	content: "block+",
	defining: true,

	addOptions() {
		return { HTMLAttributes: {} };
	},

	addAttributes() {
		return {
			kind: {
				default: "note" satisfies CalloutKind,
				parseHTML: (element) =>
					normalizeCalloutKind(element.getAttribute("data-callout")),
				renderHTML: (attributes) => ({
					"data-callout": normalizeCalloutKind(attributes.kind),
				}),
			},
		};
	},

	parseHTML() {
		return [{ tag: 'aside[data-type="callout"]' }];
	},

	renderHTML({ HTMLAttributes }) {
		return [
			"aside",
			mergeAttributes(this.options.HTMLAttributes, HTMLAttributes, {
				"data-type": "callout",
			}),
			0,
		];
	},

	addCommands() {
		return {
			setCallout:
				(attributes) =>
				({ state, dispatch, commands }) => {
					const kind = normalizeCalloutKind(attributes?.kind);
					const existing = findEnclosingCallout(
						state.selection.$from,
						this.name,
					);
					if (existing) {
						if (dispatch) {
							dispatch(
								state.tr.setNodeMarkup(existing.pos, undefined, {
									...existing.node.attrs,
									kind,
								}),
							);
						}
						return true;
					}
					return commands.wrapIn(this.name, { kind });
				},

			toggleCallout:
				(attributes) =>
				({ state, dispatch, commands }) => {
					const existing = findEnclosingCallout(
						state.selection.$from,
						this.name,
					);
					if (existing) {
						if (attributes?.kind) {
							const requested = normalizeCalloutKind(attributes.kind);
							if (
								normalizeCalloutKind(existing.node.attrs.kind) !== requested
							) {
								if (dispatch) {
									dispatch(
										state.tr.setNodeMarkup(existing.pos, undefined, {
											...existing.node.attrs,
											kind: requested,
										}),
									);
								}
								return true;
							}
						}
						return commands.lift(this.name);
					}
					return commands.wrapIn(this.name, {
						kind: normalizeCalloutKind(attributes?.kind),
					});
				},

			setCalloutKind:
				(kind) =>
				({ state, dispatch }) => {
					const existing = findEnclosingCallout(
						state.selection.$from,
						this.name,
					);
					if (!existing) return false;
					const normalized = normalizeCalloutKind(kind);
					if (dispatch) {
						dispatch(
							state.tr.setNodeMarkup(existing.pos, undefined, {
								...existing.node.attrs,
								kind: normalized,
							}),
						);
					}
					return true;
				},
		};
	},

	addKeyboardShortcuts() {
		return {
			Backspace: () => {
				const { selection } = this.editor.state;
				if (!selection.empty) return false;
				const { $from } = selection;
				if ($from.parentOffset !== 0) return false;
				const callout = findEnclosingCallout($from, this.name);
				if (!callout || $from.depth !== callout.depth + 1) return false;
				if ($from.index(callout.depth) !== 0) return false;
				if ($from.parent.type.name !== "paragraph") return false;
				return this.editor.commands.lift(this.name);
			},

			Enter: () => {
				const { state, view } = this.editor;
				const { selection } = state;
				if (!selection.empty) return false;
				const { $from } = selection;
				const callout = findEnclosingCallout($from, this.name);
				if (!callout || $from.depth !== callout.depth + 1) return false;
				if (callout.node.childCount <= 1) return false;
				if ($from.index(callout.depth) !== callout.node.childCount - 1) {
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
				const outerParent = $from.node(callout.depth - 1);
				const afterIndex = $from.indexAfter(callout.depth - 1);
				if (
					!outerParent.canReplaceWith(afterIndex, afterIndex, paragraphType)
				) {
					return false;
				}

				const emptyStart = $from.before($from.depth);
				const emptyEnd = $from.after($from.depth);
				const afterCallout = $from.after(callout.depth);
				const tr = state.tr.delete(emptyStart, emptyEnd);
				const insertPos = tr.mapping.map(afterCallout);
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

			"Mod-Enter": () => {
				const { state, view } = this.editor;
				const { $from } = state.selection;
				const callout = findEnclosingCallout($from, this.name);
				if (!callout) return false;
				const paragraphType = state.schema.nodes.paragraph;
				if (!paragraphType) return false;
				const outerParent = $from.node(callout.depth - 1);
				const afterIndex = $from.indexAfter(callout.depth - 1);
				if (
					!outerParent.canReplaceWith(afterIndex, afterIndex, paragraphType)
				) {
					return false;
				}
				const insertPos = $from.after(callout.depth);
				const tr = state.tr.insert(insertPos, paragraphType.create());
				tr.setSelection(TextSelection.near(tr.doc.resolve(insertPos + 1)));
				view.dispatch(tr.scrollIntoView());
				return true;
			},
		};
	},

	addNodeView() {
		return ({ node, editor, getPos }) => {
			if (!editor.isEditable) {
				const aside = document.createElement("aside");
				aside.dataset.type = "callout";
				aside.dataset.callout = normalizeCalloutKind(node.attrs.kind);
				return {
					dom: aside,
					contentDOM: aside,
					update: (updatedNode) => {
						if (updatedNode.type.name !== this.name) return false;
						aside.dataset.callout = normalizeCalloutKind(
							updatedNode.attrs.kind,
						);
						return true;
					},
				};
			}

			const aside = document.createElement("aside");
			aside.className = "editor-callout";
			aside.dataset.type = "callout";

			const header = document.createElement("div");
			header.className = "editor-callout-header";
			header.contentEditable = "false";

			const kindButton = document.createElement("button");
			kindButton.type = "button";
			kindButton.className = "editor-callout-kind";
			kindButton.title = "Switch callout style";

			const iconEl = document.createElement("span");
			iconEl.className = "editor-callout-icon";

			const labelEl = document.createElement("span");
			labelEl.className = "editor-callout-label";

			kindButton.append(iconEl, labelEl);
			header.appendChild(kindButton);

			const body = document.createElement("div");
			body.className = "editor-callout-body";

			aside.append(header, body);

			const sync = (currentNode: typeof node) => {
				const kind = normalizeCalloutKind(currentNode.attrs.kind);
				const meta = CALLOUT_META[kind];
				aside.dataset.callout = kind;
				setIcon(iconEl, meta.icon);
				labelEl.textContent = meta.label;
				kindButton.setAttribute(
					"aria-label",
					`Callout style: ${meta.label}. Click to change.`,
				);
			};
			sync(node);

			const handleKindClick = (event: MouseEvent) => {
				event.preventDefault();
				event.stopPropagation();
				if (editor.isDestroyed || !editor.isEditable) return;
				const pos = typeof getPos === "function" ? getPos() : undefined;
				if (typeof pos !== "number") return;
				const liveNode = editor.state.doc.nodeAt(pos);
				if (!liveNode || liveNode.type.name !== this.name) return;
				const next = nextCalloutKind(normalizeCalloutKind(liveNode.attrs.kind));
				editor.view.dispatch(
					editor.state.tr.setNodeMarkup(pos, undefined, {
						...liveNode.attrs,
						kind: next,
					}),
				);
				editor.view.focus();
			};
			kindButton.addEventListener("click", handleKindClick);

			return {
				dom: aside,
				contentDOM: body,
				stopEvent: (event) =>
					Boolean(
						event.target instanceof Node && header.contains(event.target),
					),
				ignoreMutation: (mutation) => {
					if (mutation.type === "attributes") {
						return (
							mutation.target === aside || header.contains(mutation.target)
						);
					}
					return header.contains(mutation.target);
				},
				update: (updatedNode) => {
					if (updatedNode.type.name !== this.name) return false;
					sync(updatedNode);
					return true;
				},
				destroy: () => {
					kindButton.removeEventListener("click", handleKindClick);
				},
			};
		};
	},
});
