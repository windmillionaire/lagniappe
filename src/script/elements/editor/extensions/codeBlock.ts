import { mergeAttributes, textblockTypeInputRule } from "@tiptap/core";
import CodeBlock, {
	backtickInputRegex,
	tildeInputRegex,
} from "@tiptap/extension-code-block";
import type { Node as ProseMirrorNode } from "@tiptap/pm/model";
import { Plugin, PluginKey } from "@tiptap/pm/state";
import { Decoration, DecorationSet, type EditorView } from "@tiptap/pm/view";
import { setIcon } from "../../../shared/icons.ts";
import {
	CODE_LANGUAGES,
	copyCodeText,
	formatCodeLanguageLabel,
	isHighlightableLanguage,
	normalizeCodeLanguage,
} from "./codeLanguages.ts";

type SyntaxHighlightModule = typeof import("./syntaxHighlight.ts");

export const CODE_SYNTAX_PLUGIN_KEY = new PluginKey<DecorationSet>(
	"editorCodeSyntaxHighlight",
);

const COPY_FEEDBACK_MS = 1800;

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

const buildCodeDecorations = (
	doc: ProseMirrorNode,
	syntax: SyntaxHighlightModule | null,
): DecorationSet => {
	if (!syntax) return DecorationSet.empty;
	const decorations: Decoration[] = [];
	doc.descendants((node, pos) => {
		if (node.type.name !== "codeBlock") return true;
		const language = normalizeCodeLanguage(node.attrs.language);
		if (!language || !isHighlightableLanguage(language)) return false;
		const text = node.textContent;
		if (!text) return false;
		const basePos = pos + 1;
		for (const span of syntax.highlightCodeTokens(text, language)) {
			const from = basePos + span.from;
			const to = basePos + span.to;
			if (to > from && to <= basePos + text.length) {
				decorations.push(
					Decoration.inline(from, to, { class: span.className }),
				);
			}
		}
		return false;
	});
	return decorations.length
		? DecorationSet.create(doc, decorations)
		: DecorationSet.empty;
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
				if (!tr.docChanged && !meta?.refresh) {
					return oldSet;
				}
				return buildCodeDecorations(newState.doc, loadedSyntax);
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
				parseHTML: (element) => {
					const code = element.firstElementChild;
					const classAttr = code?.getAttribute("class") || "";
					for (const token of classAttr.split(/\s+/)) {
						if (token.toLowerCase().startsWith(prefix.toLowerCase())) {
							return normalizeCodeLanguage(token.slice(prefix.length));
						}
					}
					return null;
				},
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

			const copyButton = document.createElement("button");
			copyButton.type = "button";
			copyButton.className = "editor-code-copy";
			copyButton.setAttribute("aria-label", "Copy code");
			copyButton.title = "Copy code";

			const copyIcon = document.createElement("span");
			setIcon(copyIcon, "copy", "editor-code-copy-icon");

			const copyTextEl = document.createElement("span");
			copyTextEl.className = "editor-code-copy-label";
			copyTextEl.textContent = "Copy";

			copyButton.append(copyIcon, copyTextEl);
			header.appendChild(copyButton);

			const pre = document.createElement("pre");
			const code = document.createElement("code");
			pre.appendChild(code);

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
				const copyLabelText = lang === "prompt" ? "Copy prompt" : "Copy code";
				copyButton.setAttribute("aria-label", copyLabelText);
				copyButton.title = copyLabelText;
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

			let copyResetTimer: ReturnType<typeof setTimeout> | null = null;
			const resetCopyState = () => {
				copyResetTimer = null;
				copyButton.dataset.copied = "false";
				setIcon(copyIcon, "copy", "editor-code-copy-icon");
				copyTextEl.textContent = "Copy";
			};

			const handleCopyClick = async (event: MouseEvent) => {
				event.preventDefault();
				event.stopPropagation();
				const pos = typeof getPos === "function" ? getPos() : undefined;
				const liveNode =
					typeof pos === "number" && !editor.isDestroyed
						? editor.state.doc.nodeAt(pos)
						: null;
				const text = liveNode?.textContent ?? code.textContent ?? "";
				const copied = await copyCodeText(text);
				if (copyResetTimer !== null) {
					clearTimeout(copyResetTimer);
				}
				copyButton.dataset.copied = copied ? "true" : "false";
				setIcon(copyIcon, copied ? "check" : "copy", "editor-code-copy-icon");
				copyTextEl.textContent = copied ? "Copied" : "Copy failed";
				copyResetTimer = setTimeout(resetCopyState, COPY_FEEDBACK_MS);
			};
			const handleCopyMouseDown = (event: MouseEvent) => {
				event.preventDefault();
			};
			copyButton.addEventListener("mousedown", handleCopyMouseDown);
			copyButton.addEventListener("click", handleCopyClick);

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
					if (copyResetTimer !== null) {
						clearTimeout(copyResetTimer);
						copyResetTimer = null;
					}
					languageSelect?.removeEventListener("change", handleLanguageChange);
					copyButton.removeEventListener("mousedown", handleCopyMouseDown);
					copyButton.removeEventListener("click", handleCopyClick);
				},
			};
		};
	},
});
