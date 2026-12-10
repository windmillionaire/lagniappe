import { mergeAttributes, Node as TiptapNode } from "@tiptap/core";
import { setIcon } from "../../../shared/icons.ts";
import {
	exitTrailingEmptyParagraph,
	findEnclosingNode,
	insertParagraphAfterNode,
} from "./containerBlock.ts";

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
					const existing = findEnclosingNode(state.selection.$from, this.name);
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
					const existing = findEnclosingNode(state.selection.$from, this.name);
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
					const existing = findEnclosingNode(state.selection.$from, this.name);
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
				const callout = findEnclosingNode($from, this.name);
				if (!callout || $from.depth !== callout.depth + 1) return false;
				if ($from.index(callout.depth) !== 0) return false;
				if ($from.parent.type.name !== "paragraph") return false;
				return this.editor.commands.lift(this.name);
			},

			Enter: () => exitTrailingEmptyParagraph(this.editor, this.name, 1),

			"Mod-Enter": () => {
				const callout = findEnclosingNode(
					this.editor.state.selection.$from,
					this.name,
				);
				return callout ? insertParagraphAfterNode(this.editor, callout) : false;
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
				setIcon(iconEl, meta.icon, "editor-callout-icon");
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
