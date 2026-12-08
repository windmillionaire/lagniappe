import { Extension } from "@tiptap/core";

export const TabCharacter = Extension.create({
	name: "tabCharacter",

	addKeyboardShortcuts() {
		return {
			Tab: () => {
				if (!this.editor.isActive("codeBlock")) return false;
				return this.editor.commands.insertContent("\t");
			},
			"Shift-Tab": () => {
				if (!this.editor.isActive("codeBlock")) return false;
				const { state } = this.editor;
				const { selection } = state;
				const { $from } = selection;
				const blockStart = $from.start();
				const blockText = $from.parent.textContent;
				const offset = selection.from - blockStart;
				const lineStartOffset = blockText.lastIndexOf("\n", offset - 1) + 1;
				const lineRest = blockText.slice(lineStartOffset);
				let removeCount = 0;
				if (lineRest.startsWith("\t")) {
					removeCount = 1;
				} else if (lineRest.startsWith("  ")) {
					removeCount = 2;
				} else if (lineRest.startsWith(" ")) {
					removeCount = 1;
				}
				if (removeCount === 0) return true;
				const deleteFrom = blockStart + lineStartOffset;
				return this.editor.commands.deleteRange({
					from: deleteFrom,
					to: deleteFrom + removeCount,
				});
			},
		};
	},
});
