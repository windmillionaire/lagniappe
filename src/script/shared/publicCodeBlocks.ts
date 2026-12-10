import {
	createCodeCopyButton,
	extractCodeLanguage,
	findPromptInlineCodeRanges,
	formatCodeLanguageLabel,
	isHighlightableLanguage,
} from "../elements/editor/extensions/codeLanguages.ts";
import { applyHighlightToCodeElement } from "../elements/editor/extensions/syntaxHighlight.ts";

const applyPromptInlineCode = (codeEl: HTMLElement, text: string) => {
	const ranges = findPromptInlineCodeRanges(text);
	if (!ranges.length) return;
	const doc = codeEl.ownerDocument;
	const fragment = doc.createDocumentFragment();
	let cursor = 0;
	for (const range of ranges) {
		if (range.from > cursor) {
			fragment.appendChild(doc.createTextNode(text.slice(cursor, range.from)));
		}
		const openTick = doc.createElement("span");
		openTick.className = "prompt-inline-code-start";
		openTick.textContent = "`";

		const body = doc.createElement("span");
		body.className = "prompt-inline-code";
		body.textContent = text.slice(range.from + 1, range.to - 1);

		const closeTick = doc.createElement("span");
		closeTick.className = "prompt-inline-code-end";
		closeTick.textContent = "`";

		fragment.append(openTick, body, closeTick);
		cursor = range.to;
	}
	if (cursor < text.length) {
		fragment.appendChild(doc.createTextNode(text.slice(cursor)));
	}
	codeEl.replaceChildren(fragment);
};

export const enhancePublicCodeBlocks = (
	root: ParentNode | null = typeof document !== "undefined" ? document : null,
): number => {
	if (!root) return 0;
	const blocks = Array.from(
		root.querySelectorAll<HTMLElement>(
			'.html-content pre:not(.markdown-source):not([data-type="markdownSource"])',
		),
	);
	let enhanced = 0;

	for (const pre of blocks) {
		if (pre.closest(".editor-code-block")) continue;
		const codeEl = pre.querySelector<HTMLElement>(":scope > code");
		if (!codeEl) continue;

		const rawText = codeEl.textContent ?? "";
		const language = extractCodeLanguage(codeEl);

		const wrapper = document.createElement("div");
		wrapper.className = "editor-code-block";
		wrapper.dataset.type = "codeBlock";
		wrapper.dataset.language = language ?? "";

		const header = document.createElement("div");
		header.className = "editor-code-header";

		const label = document.createElement("span");
		label.className = "editor-code-language-label";
		label.textContent = formatCodeLanguageLabel(language);

		const { button: copyButton } = createCodeCopyButton({
			getText: () => rawText,
			language,
			ownerWindow: pre.ownerDocument?.defaultView ?? globalThis,
		});
		header.append(label, copyButton);

		pre.parentNode?.insertBefore(wrapper, pre);
		wrapper.append(header, pre);

		if (language === "prompt") {
			applyPromptInlineCode(codeEl, rawText);
		} else if (language && isHighlightableLanguage(language)) {
			applyHighlightToCodeElement(codeEl, language);
		}
		enhanced += 1;
	}

	return enhanced;
};
