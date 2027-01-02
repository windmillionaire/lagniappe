import { mergeAttributes, textblockTypeInputRule } from "@tiptap/core";
import CodeBlock, {
	backtickInputRegex,
	tildeInputRegex,
} from "@tiptap/extension-code-block";
import type { Node as ProseMirrorNode } from "@tiptap/pm/model";
import {
	Plugin,
	PluginKey,
	TextSelection,
	type Transaction,
} from "@tiptap/pm/state";
import { Decoration, DecorationSet, type EditorView } from "@tiptap/pm/view";
import {
	CODE_LANGUAGES,
	createCodeCopyButton,
	extractCodeLanguage,
	findPromptInlineCodeRanges,
	formatCodeLanguageLabel,
	isHighlightableLanguage,
	normalizeCodeLanguage,
} from "./codeLanguages.ts";

type SyntaxHighlightModule = typeof import("./syntaxHighlight.ts");

export const CODE_SYNTAX_PLUGIN_KEY = new PluginKey<DecorationSet>(
	"editorCodeSyntaxHighlight",
);

let loadedSyntax: SyntaxHighlightModule | null = null;
let loadingSyntax: Promise<SyntaxHighlightModule | null> | null = null;
const waitingViews = new Set<EditorView>();

export const isSyntaxHighlighterLoaded = (): boolean => loadedSyntax !== null;

const requestSyntaxHighlighter = (view: EditorView) => {
	if (loadedSyntax) return;
	waitingViews.add(view);
	if (loadingSyntax) return;
	loadingSyntax = import("./syntaxHighlight.ts")
		.then((mod) => {
			loadedSyntax = mod;
			for (const activeView of waitingViews) {
				if (activeView.isDestroyed) continue;
				activeView.dispatch(
					activeView.state.tr
						.setMeta(CODE_SYNTAX_PLUGIN_KEY, { refresh: true })
						.setMeta("addToHistory", false),
				);
			}
			waitingViews.clear();
			return mod;
		})
		.catch(() => {
			loadingSyntax = null;
			waitingViews.clear();
			return null;
		});
};

const docHasHighlightableCode = (doc: ProseMirrorNode): boolean => {
	let found = false;
	doc.descendants((node) => {
		if (found) return false;
		if (
			node.type.name === "codeBlock" &&
			isHighlightableLanguage(node.attrs.language) &&
			node.textContent.length > 0
		) {
			found = true;
			return false;
		}
		return true;
	});
	return found;
};

const pushCodeBlockDecorations = (
	node: ProseMirrorNode,
	pos: number,
	syntax: SyntaxHighlightModule | null,
	decorations: Decoration[],
) => {
	const language = normalizeCodeLanguage(node.attrs.language);
	const text = node.textContent;
	if (!language || !text) return;
	const basePos = pos + 1;
	if (language === "prompt") {
		for (const range of findPromptInlineCodeRanges(text)) {
			const from = basePos + range.from;
			const to = basePos + range.to;
			if (to - from < 3 || to > basePos + text.length) continue;
			decorations.push(
				Decoration.inline(from, from + 1, {
					class: "prompt-inline-code-start",
				}),
				Decoration.inline(from + 1, to - 1, {
					class: "prompt-inline-code",
				}),
				Decoration.inline(to - 1, to, {
					class: "prompt-inline-code-end",
				}),
			);
		}
		return;
	}
	if (!syntax || !isHighlightableLanguage(language)) return;
	for (const span of syntax.highlightCodeTokens(text, language)) {
		const from = basePos + span.from;
		const to = basePos + span.to;
		if (to > from && to <= basePos + text.length) {
			decorations.push(Decoration.inline(from, to, { class: span.className }));
		}
	}
};

const buildCodeDecorations = (
	doc: ProseMirrorNode,
	syntax: SyntaxHighlightModule | null,
): DecorationSet => {
	const decorations: Decoration[] = [];
	doc.descendants((node, pos) => {
		if (node.type.name !== "codeBlock") return true;
		pushCodeBlockDecorations(node, pos, syntax, decorations);
		return false;
	});
	return decorations.length
		? DecorationSet.create(doc, decorations)
		: DecorationSet.empty;
};

const updateCodeDecorations = (
	tr: Transaction,
	oldSet: DecorationSet,
	doc: ProseMirrorNode,
	syntax: SyntaxHighlightModule | null,
): DecorationSet => {
	let nextSet = oldSet.map(tr.mapping, doc);
	const touchedBlocks = new Map<number, number>();
	const dirtyCodeBlocks = new Map<number, ProseMirrorNode>();

	const markNode = (node: ProseMirrorNode, pos: number) => {
		if (node.type.name === "codeBlock") {
			touchedBlocks.set(pos, pos + node.nodeSize);
			dirtyCodeBlocks.set(pos, node);
			return false;
		}
		if (node.isTextblock) {
			touchedBlocks.set(pos, pos + node.nodeSize);
			return false;
		}
		return true;
	};

	const markRange = (rawFrom: number, rawTo: number) => {
		const from = Math.max(0, Math.min(rawFrom, doc.content.size));
		const to = Math.max(from, Math.min(rawTo, doc.content.size));
		if (from === to) {
			const $pos = doc.resolve(from);
			for (let depth = $pos.depth; depth > 0; depth--) {
				const node = $pos.node(depth);
				if (node.type.name === "codeBlock" || node.isTextblock) {
					markNode(node, $pos.before(depth));
					break;
				}
			}
			return;
		}
		doc.nodesBetween(from, to, markNode);
	};

	for (let i = 0; i < tr.mapping.maps.length; i++) {
		const stepMap = tr.mapping.maps[i];
		const rest = tr.mapping.slice(i + 1);
		const step = tr.steps[i] as { pos?: unknown } | undefined;
		let touched = false;
		stepMap.forEach((_oldStart, _oldEnd, newStart, newEnd) => {
			touched = true;
			markRange(rest.map(newStart, -1), rest.map(newEnd, 1));
		});
		if (!touched && typeof step?.pos === "number") {
			const mappedPos = rest.map(step.pos, -1);
			markRange(mappedPos, Math.min(doc.content.size, mappedPos + 1));
		}
	}

	if (touchedBlocks.size === 0) return nextSet;

	const toRemove: Decoration[] = [];
	for (const [pos, end] of touchedBlocks) {
		for (const decoration of nextSet.find(pos, end)) {
			if (decoration.from >= pos && decoration.to <= end) {
				toRemove.push(decoration);
			}
		}
	}
	const toAdd: Decoration[] = [];
	for (const [pos, node] of dirtyCodeBlocks) {
		pushCodeBlockDecorations(node, pos, syntax, toAdd);
	}
	if (toRemove.length) nextSet = nextSet.remove(toRemove);
	if (toAdd.length) nextSet = nextSet.add(doc, toAdd);
	return nextSet;
};

const createSyntaxHighlightPlugin = () =>
	new Plugin<DecorationSet>({
		key: CODE_SYNTAX_PLUGIN_KEY,
		state: {
			init(_config, instance) {
				return buildCodeDecorations(instance.doc, loadedSyntax);
			},
			apply(tr, oldSet, _oldState, newState) {
				const meta = tr.getMeta(CODE_SYNTAX_PLUGIN_KEY) as
					| { refresh?: boolean }
					| undefined;
				if (meta?.refresh) {
					return buildCodeDecorations(newState.doc, loadedSyntax);
				}
				if (!tr.docChanged) {
					return oldSet;
				}
				return updateCodeDecorations(tr, oldSet, newState.doc, loadedSyntax);
			},
		},
		props: {
			decorations(state) {
				return CODE_SYNTAX_PLUGIN_KEY.getState(state);
			},
		},
		view(editorView) {
			const maybeLoad = () => {
				if (!loadedSyntax && docHasHighlightableCode(editorView.state.doc)) {
					requestSyntaxHighlighter(editorView);
				}
			};
			maybeLoad();
			return {
				update(_view, prevState) {
					if (prevState.doc !== editorView.state.doc) {
						maybeLoad();
					}
				},
				destroy() {
					waitingViews.delete(editorView);
				},
			};
		},
	});

export const CustomCodeBlock = CodeBlock.extend({
	addAttributes() {
		const prefix = this.options.languageClassPrefix || "language-";
		return {
			language: {
				default: this.options.defaultLanguage ?? null,
				parseHTML: (element) =>
					extractCodeLanguage(element.firstElementChild, prefix),
				rendered: false,
			},
		};
	},

	addInputRules() {
		return [
			textblockTypeInputRule({
				find: backtickInputRegex,
				type: this.type,
				getAttributes: (match) => ({
					language: normalizeCodeLanguage(match[1]),
				}),
			}),
			textblockTypeInputRule({
				find: tildeInputRegex,
				type: this.type,
				getAttributes: (match) => ({
					language: normalizeCodeLanguage(match[1]),
				}),
			}),
		];
	},

	renderHTML({ node, HTMLAttributes }) {
		const prefix = this.options.languageClassPrefix || "language-";
		const lang = normalizeCodeLanguage(node.attrs.language);
		return [
			"pre",
			mergeAttributes(this.options.HTMLAttributes, HTMLAttributes),
			["code", lang ? { class: `${prefix}${lang}` } : {}, 0],
		];
	},

	addKeyboardShortcuts() {
		return {
			...(this.parent?.() ?? {}),
			"Mod-e": () => {
				const { state, view } = this.editor;
				const { $from, $to, from, to } = state.selection;
				if ($from.parent !== $to.parent || $from.parent.type !== this.type) {
					return false;
				}
				if (
					!this.editor.isEditable ||
					normalizeCodeLanguage($from.parent.attrs.language) !== "prompt"
				) {
					return true;
				}
				const text = $from.parent.textContent;
				const relFrom = $from.parentOffset;
				const relTo = $to.parentOffset;
				const tr = state.tr;

				if (relFrom < relTo) {
					const selected = text.slice(relFrom, relTo);
					if (selected.includes("\n")) return true;
					const hasWrappedSelf =
						selected.length >= 3 &&
						selected.startsWith("`") &&
						selected.endsWith("`") &&
						!selected.slice(1, -1).includes("`");
					if (hasWrappedSelf) {
						tr.insertText(selected.slice(1, -1), from, to);
						tr.setSelection(TextSelection.create(tr.doc, from, to - 2));
						view.dispatch(tr);
						return true;
					}
					const surroundedBySingleTicks =
						relFrom > 0 &&
						relTo < text.length &&
						text[relFrom - 1] === "`" &&
						text[relTo] === "`" &&
						text[relFrom - 2] !== "`" &&
						text[relTo + 1] !== "`" &&
						!selected.includes("`");
					if (surroundedBySingleTicks) {
						tr.delete(to, to + 1);
						tr.delete(from - 1, from);
						tr.setSelection(TextSelection.create(tr.doc, from - 1, to - 1));
						view.dispatch(tr);
						return true;
					}
					if (selected.includes("`")) return true;
					tr.insertText(`\`${selected}\``, from, to);
					tr.setSelection(TextSelection.create(tr.doc, from + 1, to + 1));
					view.dispatch(tr);
					return true;
				}

				if (
					relFrom > 0 &&
					relFrom < text.length &&
					text[relFrom - 1] === "`" &&
					text[relFrom] === "`"
				) {
					tr.delete(from - 1, from + 1);
					tr.setSelection(TextSelection.create(tr.doc, from - 1));
					view.dispatch(tr);
					return true;
				}
				if (relFrom < text.length && text[relFrom] === "`") {
					const insideRange = findPromptInlineCodeRanges(text).some(
						(range) => relFrom === range.to - 1,
					);
					if (insideRange) {
						tr.setSelection(TextSelection.create(tr.doc, from + 1));
						view.dispatch(tr);
						return true;
					}
				}
				tr.insertText("``", from, to);
				tr.setSelection(TextSelection.create(tr.doc, from + 1));
				view.dispatch(tr);
				return true;
			},
		};
	},

	addProseMirrorPlugins() {
		return [...(this.parent?.() ?? []), createSyntaxHighlightPlugin()];
	},

	addNodeView() {
		const prefix = this.options.languageClassPrefix || "language-";
		return ({ node, editor, getPos }) => {
			const wrapper = document.createElement("div");
			wrapper.className = "editor-code-block";
			wrapper.dataset.type = "codeBlock";

			const header = document.createElement("div");
			header.className = "editor-code-header";
			header.contentEditable = "false";

			let languageSelect: HTMLSelectElement | null = null;
			let languageLabel: HTMLSpanElement | null = null;
			let customOption: HTMLOptionElement | null = null;

			if (editor.isEditable) {
				languageSelect = document.createElement("select");
				languageSelect.className = "editor-code-language";
				languageSelect.setAttribute("aria-label", "Code language");
				for (const option of CODE_LANGUAGES) {
					const opt = document.createElement("option");
					opt.value = option.value;
					opt.textContent = option.label;
					languageSelect.appendChild(opt);
				}
				header.appendChild(languageSelect);
			} else {
				languageLabel = document.createElement("span");
				languageLabel.className = "editor-code-language-label";
				header.appendChild(languageLabel);
			}

			const pre = document.createElement("pre");
			const code = document.createElement("code");
			pre.appendChild(code);

			const copyControl = createCodeCopyButton({
				getText: () => {
					const pos = typeof getPos === "function" ? getPos() : undefined;
					const liveNode =
						typeof pos === "number" && !editor.isDestroyed
							? editor.state.doc.nodeAt(pos)
							: null;
					return liveNode?.textContent ?? code.textContent ?? "";
				},
				preventMouseDown: true,
				stopClickEvent: true,
			});
			header.appendChild(copyControl.button);

			wrapper.append(header, pre);

			const syncLanguage = (rawLanguage: unknown) => {
				const lang = normalizeCodeLanguage(rawLanguage);
				wrapper.dataset.language = lang ?? "";
				if (lang) {
					code.className = `${prefix}${lang}`;
				} else {
					code.removeAttribute("class");
				}
				if (languageSelect) {
					const targetValue = lang ?? "";
					const hasOption = CODE_LANGUAGES.some(
						(item) => item.value === targetValue,
					);
					if (!hasOption && targetValue) {
						if (!customOption) {
							customOption = document.createElement("option");
							languageSelect.appendChild(customOption);
						}
						customOption.value = targetValue;
						customOption.textContent = targetValue;
					} else if (customOption) {
						customOption.remove();
						customOption = null;
					}
					if (languageSelect.value !== targetValue) {
						languageSelect.value = targetValue;
					}
				}
				if (languageLabel) {
					languageLabel.textContent = formatCodeLanguageLabel(lang);
				}
				copyControl.syncLanguage(lang);
			};
			syncLanguage(node.attrs.language);

			const handleLanguageChange = () => {
				if (!languageSelect || editor.isDestroyed || !editor.isEditable) return;
				const pos = typeof getPos === "function" ? getPos() : undefined;
				if (typeof pos !== "number") return;
				const liveNode = editor.state.doc.nodeAt(pos);
				if (!liveNode || liveNode.type.name !== this.name) return;
				const nextLang = normalizeCodeLanguage(languageSelect.value);
				editor.view.dispatch(
					editor.state.tr.setNodeMarkup(pos, undefined, {
						...liveNode.attrs,
						language: nextLang,
					}),
				);
			};
			languageSelect?.addEventListener("change", handleLanguageChange);

			return {
				dom: wrapper,
				contentDOM: code,
				stopEvent: (event) =>
					Boolean(
						event.target instanceof Node && header.contains(event.target),
					),
				ignoreMutation: (mutation) => {
					if (mutation.type === "attributes") {
						return (
							mutation.target === wrapper ||
							mutation.target === pre ||
							mutation.target === code ||
							header.contains(mutation.target)
						);
					}
					return header.contains(mutation.target);
				},
				update: (updatedNode) => {
					if (updatedNode.type.name !== this.name) return false;
					syncLanguage(updatedNode.attrs.language);
					return true;
				},
				destroy: () => {
					copyControl.destroy();
					languageSelect?.removeEventListener("change", handleLanguageChange);
				},
			};
		};
	},
});
