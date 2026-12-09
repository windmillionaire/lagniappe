import { type Content, Editor } from "@tiptap/core";
import { Collaboration } from "@tiptap/extension-collaboration";
import { FontFamily } from "@tiptap/extension-font-family";
import { TaskItem, TaskList } from "@tiptap/extension-list";
import { Subscript } from "@tiptap/extension-subscript";
import { Superscript } from "@tiptap/extension-superscript";
import { TableKit } from "@tiptap/extension-table";
import { TextAlign } from "@tiptap/extension-text-align";
import { Color, TextStyle } from "@tiptap/extension-text-style";
import { Typography } from "@tiptap/extension-typography";
import { Youtube } from "@tiptap/extension-youtube";
import { CharacterCount } from "@tiptap/extensions";
import { StarterKit } from "@tiptap/starter-kit";
import type { Doc } from "yjs";
import { STYLES } from "../../generated/styles.mjs";
import {
	Callout,
	CustomCodeBlock,
	CustomImage,
	CustomLink,
	Details,
	DetailsSummary,
	EditorPaste,
	EditorUI,
	FlashRemoteChanges,
	ImageUploadPlaceholder,
	LagniappeMention,
	MarkdownSource,
	SelectionHighlight,
	TabCharacter,
	TrackedRanges,
} from "./extensions/index.ts";

const focusEditorOnSurfacePointerDown = (
	editor: Editor,
	target: HTMLElement,
) => {
	const focusEditor = (event: PointerEvent) => {
		if (event.defaultPrevented || event.button !== 0) return;
		if (!editor.isEditable || editor.isDestroyed || !editor.view?.dom) return;
		if (editor.view.dom.contains(event.target as Node | null)) return;

		event.preventDefault();
		editor.commands.focus();
	};

	target.addEventListener("pointerdown", focusEditor);
	editor.on("destroy", () => {
		target.removeEventListener("pointerdown", focusEditor);
	});
};

const isCoarsePointer = () => {
	try {
		return Boolean(
			globalThis.window?.matchMedia?.("(pointer: coarse)")?.matches,
		);
	} catch {
		return false;
	}
};

const createFormattingExtensions = () => [
	TaskList,
	TaskItem.configure({
		nested: true,
	}),
	CustomLink.configure({
		openOnClick: false,
		autolink: true,
		defaultProtocol: "https",
	}),
	Typography,
	TableKit.configure({
		table: {
			HTMLAttributes: {
				class: "editor-table",
			},
			renderWrapper: true,
			resizable: !isCoarsePointer(),
			cellMinWidth: 80,
			handleWidth: 5,
			lastColumnResizable: true,
		},
	}),
	Color,
	TextStyle,
	TextAlign.configure({
		types: ["heading", "paragraph"],
	}),
	Superscript,
	Subscript,
	Youtube.configure({
		nocookie: true,
	}),
	CustomImage.configure({
		HTMLAttributes: {
			class: "editor-image",
		},
	}),
	FontFamily.configure({
		types: ["textStyle"],
	}),
	Callout,
	CustomCodeBlock,
	Details,
	DetailsSummary,
];

const createEditingExtensions = () => [
	CharacterCount.configure({
		wordCounter: (text) => text.trim().split(/\s+/).filter(Boolean).length,
	}),
	TrackedRanges,
	SelectionHighlight,
	MarkdownSource.configure({
		HTMLAttributes: { class: STYLES.editor.markdownSource },
	}),
	ImageUploadPlaceholder,
	EditorPaste,
	EditorUI,
	TabCharacter,
];

export const collaborativeEditor = (
	target: HTMLElement,
	ydoc: Doc,
	editable = true,
) => {
	const extensions = [
		StarterKit.configure({
			codeBlock: false,
			link: false,
			underline: {},
			undoRedo: false,
		}),
		...createFormattingExtensions(),
		Collaboration.configure({
			document: ydoc,
			field: "default",
			yUndoOptions: {
				protectedUndo: true,
				trackedOrigins: new Set([null]),
			},
		}),
		FlashRemoteChanges,
		...createEditingExtensions(),
		LagniappeMention,
	];

	const editor = new Editor({
		element: target,
		injectCSS: false,
		editable,
		editorProps: {
			attributes: {
				"aria-label": "Document editor",
			},
		},
		extensions,
	});

	focusEditorOnSurfacePointerDown(editor, target);

	return editor;
};

export const independentEditor = (
	target: HTMLElement,
	content: Content = "",
) => {
	const extensions = [
		StarterKit.configure({
			codeBlock: false,
			link: false,
			underline: {},
		}),
		...createFormattingExtensions(),
		...createEditingExtensions(),
	];

	const editor = new Editor({
		element: target,
		injectCSS: false,
		editable: true,
		editorProps: {
			attributes: {
				"aria-label": "Document editor",
			},
		},
		content,
		extensions,
	});

	focusEditorOnSurfacePointerDown(editor, target);

	return editor;
};

export const previewEditor = (target: HTMLElement, content: Content) =>
	new Editor({
		element: target,
		injectCSS: false,
		editable: false,
		content,
		extensions: [
			StarterKit.configure({
				codeBlock: false,
				link: false,
				underline: {},
				undoRedo: false,
			}),
			...createFormattingExtensions(),
			LagniappeMention,
		],
	});
