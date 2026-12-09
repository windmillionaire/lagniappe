import {
	copyCodeText,
	formatCodeLanguageLabel,
	isHighlightableLanguage,
	normalizeCodeLanguage,
} from "../elements/editor/extensions/codeLanguages.ts";
import { applyHighlightToCodeElement } from "../elements/editor/extensions/syntaxHighlight.ts";
import { setIcon } from "./icons.ts";

const COPY_FEEDBACK_MS = 1800;

const extractLanguageFromCode = (codeEl: HTMLElement): string | null => {
	const classAttr = codeEl.getAttribute("class") || "";
	for (const token of classAttr.split(/\s+/)) {
		if (token.toLowerCase().startsWith("language-")) {
			return normalizeCodeLanguage(token.slice(9));
		}
	}
	return null;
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
		const language = extractLanguageFromCode(codeEl);

		const wrapper = document.createElement("div");
		wrapper.className = "editor-code-block";
		wrapper.dataset.type = "codeBlock";
		wrapper.dataset.language = language ?? "";

		const header = document.createElement("div");
		header.className = "editor-code-header";

		const label = document.createElement("span");
		label.className = "editor-code-language-label";
		label.textContent = formatCodeLanguageLabel(language);

		const copyButton = document.createElement("button");
		copyButton.type = "button";
		copyButton.className = "editor-code-copy";
		const copyLabelText = language === "prompt" ? "Copy prompt" : "Copy code";
		copyButton.setAttribute("aria-label", copyLabelText);
		copyButton.title = copyLabelText;

		const copyIcon = document.createElement("span");
		setIcon(copyIcon, "copy", "editor-code-copy-icon");

		const copyLabel = document.createElement("span");
		copyLabel.className = "editor-code-copy-label";
		copyLabel.textContent = "Copy";

		copyButton.append(copyIcon, copyLabel);
		header.append(label, copyButton);

		const ownerWin = pre.ownerDocument?.defaultView ?? globalThis;
		let resetTimer: ReturnType<typeof setTimeout> | null = null;
		copyButton.addEventListener("click", async () => {
			const copied = await copyCodeText(rawText);
			if (resetTimer !== null) ownerWin.clearTimeout(resetTimer);
			copyButton.dataset.copied = copied ? "true" : "false";
			setIcon(copyIcon, copied ? "check" : "copy", "editor-code-copy-icon");
			copyLabel.textContent = copied ? "Copied" : "Copy failed";
			resetTimer = ownerWin.setTimeout(() => {
				resetTimer = null;
				if (!copyButton.isConnected || typeof document === "undefined") return;
				copyButton.dataset.copied = "false";
				setIcon(copyIcon, "copy", "editor-code-copy-icon");
				copyLabel.textContent = "Copy";
			}, COPY_FEEDBACK_MS);
		});

		pre.parentNode?.insertBefore(wrapper, pre);
		wrapper.append(header, pre);

		if (language && isHighlightableLanguage(language)) {
			applyHighlightToCodeElement(codeEl, language);
		}
		enhanced += 1;
	}

	return enhanced;
};
