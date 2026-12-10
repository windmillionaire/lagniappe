import type { Editor } from "@tiptap/core";
import type { Node as ProseMirrorNode, ResolvedPos } from "@tiptap/pm/model";
import { TextSelection } from "@tiptap/pm/state";

export interface EnclosingNode {
	depth: number;
	node: ProseMirrorNode;
	pos: number;
}

export const findEnclosingNode = (
	$from: ResolvedPos,
	nodeName: string,
): EnclosingNode | null => {
	for (let depth = $from.depth; depth > 0; depth--) {
		const node = $from.node(depth);
		if (node.type.name === nodeName) {
			return { depth, node, pos: $from.before(depth) };
		}
	}
	return null;
};

export const exitTrailingEmptyParagraph = (
	editor: Editor,
	nodeName: string,
	minChildCount: number,
): boolean => {
	const { state, view } = editor;
	const { selection } = state;
	if (!selection.empty) return false;
	const { $from } = selection;
	const container = findEnclosingNode($from, nodeName);
	if (!container || $from.depth !== container.depth + 1) return false;
	if (container.node.childCount <= minChildCount) return false;
	if ($from.index(container.depth) !== container.node.childCount - 1) {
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
	const outerParent = $from.node(container.depth - 1);
	const afterIndex = $from.indexAfter(container.depth - 1);
	if (!outerParent.canReplaceWith(afterIndex, afterIndex, paragraphType)) {
		return false;
	}

	const emptyStart = $from.before($from.depth);
	const emptyEnd = $from.after($from.depth);
	const afterContainer = $from.after(container.depth);
	const tr = state.tr.delete(emptyStart, emptyEnd);
	const insertPos = tr.mapping.map(afterContainer);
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
};

export const insertParagraphAfterNode = (
	editor: Editor,
	container: EnclosingNode,
): boolean => {
	const { state, view } = editor;
	const { $from } = state.selection;
	const paragraphType = state.schema.nodes.paragraph;
	if (!paragraphType) return false;
	const outerParent = $from.node(container.depth - 1);
	const afterIndex = $from.indexAfter(container.depth - 1);
	if (!outerParent.canReplaceWith(afterIndex, afterIndex, paragraphType)) {
		return false;
	}
	const insertPos = $from.after(container.depth);
	const tr = state.tr.insert(insertPos, paragraphType.create());
	tr.setSelection(TextSelection.near(tr.doc.resolve(insertPos + 1)));
	view.dispatch(tr.scrollIntoView());
	return true;
};
