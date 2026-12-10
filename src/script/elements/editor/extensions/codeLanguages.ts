import { setIcon } from "../../../shared/icons.ts";

export interface CodeLanguageOption {
	value: string;
	label: string;
	aliases?: readonly string[];
	highlightable?: boolean;
}

export const CODE_LANGUAGES: readonly CodeLanguageOption[] = [
	{
		value: "",
		label: "Plain text",
		aliases: ["text", "txt", "plain", "plaintext", "none"],
		highlightable: false,
	},
	{
		value: "prompt",
		label: "Prompt",
		aliases: ["prompts"],
		highlightable: false,
	},
	{
		value: "javascript",
		label: "JavaScript",
		aliases: ["js", "jsx", "mjs", "cjs"],
	},
	{
		value: "typescript",
		label: "TypeScript",
		aliases: ["ts", "tsx", "mts", "cts"],
	},
	{ value: "python", label: "Python", aliases: ["py", "python3"] },
	{
		value: "bash",
		label: "Bash / Shell",
		aliases: ["sh", "shell", "zsh", "console"],
	},
	{ value: "json", label: "JSON", aliases: ["jsonc"] },
	{
		value: "html",
		label: "HTML / XML",
		aliases: ["xml", "xhtml", "svg", "htm"],
	},
	{ value: "css", label: "CSS", aliases: ["scss"] },
	{ value: "sql", label: "SQL" },
	{ value: "yaml", label: "YAML", aliases: ["yml"] },
	{ value: "markdown", label: "Markdown", aliases: ["md"] },
	{ value: "go", label: "Go", aliases: ["golang"] },
	{ value: "rust", label: "Rust", aliases: ["rs"] },
	{ value: "java", label: "Java" },
	{ value: "c", label: "C", aliases: ["h"] },
	{ value: "cpp", label: "C++", aliases: ["c++", "cc", "cxx", "hpp"] },
	{ value: "csharp", label: "C#", aliases: ["cs", "c#"] },
	{ value: "ruby", label: "Ruby", aliases: ["rb"] },
	{ value: "php", label: "PHP" },
	{ value: "diff", label: "Diff", aliases: ["patch"] },
	{ value: "dockerfile", label: "Dockerfile", aliases: ["docker"] },
];

const LANGUAGE_ALIAS_MAP = new Map<string, string>();
const LANGUAGE_LABEL_MAP = new Map<string, string>();
const HIGHLIGHTABLE_LANGUAGES = new Set<string>();

for (const option of CODE_LANGUAGES) {
	if (option.value) {
		LANGUAGE_ALIAS_MAP.set(option.value, option.value);
		LANGUAGE_LABEL_MAP.set(option.value, option.label);
		if (option.highlightable !== false) {
			HIGHLIGHTABLE_LANGUAGES.add(option.value);
		}
	}
	for (const alias of option.aliases ?? []) {
		LANGUAGE_ALIAS_MAP.set(alias, option.value);
	}
}

const VALID_LANGUAGE_SLUG = /^[a-z0-9][a-z0-9+#-]{0,30}$/;

export const normalizeCodeLanguage = (value: unknown): string | null => {
	if (typeof value !== "string") return null;
	const trimmed = value.trim().toLowerCase();
	if (!trimmed) return null;
	const mapped = LANGUAGE_ALIAS_MAP.get(trimmed);
	if (mapped !== undefined) return mapped || null;
	return VALID_LANGUAGE_SLUG.test(trimmed) ? trimmed : null;
};

export const isHighlightableLanguage = (
	language: string | null | undefined,
): boolean => {
	const normalized = normalizeCodeLanguage(language);
	return normalized !== null && HIGHLIGHTABLE_LANGUAGES.has(normalized);
};

export const formatCodeLanguageLabel = (
	language: string | null | undefined,
): string => {
	const normalized = normalizeCodeLanguage(language);
	if (!normalized) return "Plain text";
	return LANGUAGE_LABEL_MAP.get(normalized) ?? normalized;
};

export interface PromptInlineCodeRange {
	from: number;
	to: number;
}

export const findPromptInlineCodeRanges = (
	text: string,
): PromptInlineCodeRange[] => {
	const ranges: PromptInlineCodeRange[] = [];
	let i = 0;
	while (i < text.length) {
		if (text[i] !== "`") {
			i += 1;
			continue;
		}
		let ticks = 1;
		while (i + ticks < text.length && text[i + ticks] === "`") {
			ticks += 1;
		}
		if (ticks > 1) {
			i += ticks;
			continue;
		}
		let j = i + 1;
		let closed = -1;
		while (j < text.length && text[j] !== "\n") {
			if (text[j] === "`") {
				let closeTicks = 1;
				while (j + closeTicks < text.length && text[j + closeTicks] === "`") {
					closeTicks += 1;
				}
				if (closeTicks === 1 && j > i + 1) {
					closed = j;
				}
				break;
			}
			j += 1;
		}
		if (closed !== -1) {
			ranges.push({ from: i, to: closed + 1 });
			i = closed + 1;
		} else {
			i += 1;
		}
	}
	return ranges;
};

export const extractCodeLanguage = (
	codeEl: Element | null | undefined,
	prefix = "language-",
): string | null => {
	const classAttr = codeEl?.getAttribute("class") || "";
	const lowerPrefix = prefix.toLowerCase();
	for (const token of classAttr.split(/\s+/)) {
		if (token.toLowerCase().startsWith(lowerPrefix)) {
			return normalizeCodeLanguage(token.slice(prefix.length));
		}
	}
	return null;
};

const COPY_FEEDBACK_MS = 1800;

export interface CodeCopyButtonOptions {
	getText: () => string;
	language?: string | null;
	preventMouseDown?: boolean;
	stopClickEvent?: boolean;
	ownerWindow?: Pick<typeof globalThis, "setTimeout" | "clearTimeout">;
}

export interface CodeCopyButtonHandle {
	button: HTMLButtonElement;
	syncLanguage: (language: string | null | undefined) => void;
	destroy: () => void;
}

export const createCodeCopyButton = (
	options: CodeCopyButtonOptions,
): CodeCopyButtonHandle => {
	const {
		getText,
		language = null,
		preventMouseDown = false,
		stopClickEvent = false,
	} = options;

	const button = document.createElement("button");
	button.type = "button";
	button.className = "editor-code-copy";

	const copyIcon = document.createElement("span");
	setIcon(copyIcon, "copy", "editor-code-copy-icon");

	const copyLabel = document.createElement("span");
	copyLabel.className = "editor-code-copy-label";
	copyLabel.textContent = "Copy";

	button.append(copyIcon, copyLabel);

	const syncLanguage = (rawLanguage: string | null | undefined) => {
		const normalized = normalizeCodeLanguage(rawLanguage);
		const copyLabelText = normalized === "prompt" ? "Copy prompt" : "Copy code";
		button.setAttribute("aria-label", copyLabelText);
		button.title = copyLabelText;
	};
	syncLanguage(language);

	const ownerWin =
		options.ownerWindow ?? button.ownerDocument?.defaultView ?? globalThis;
	let resetTimer: ReturnType<typeof setTimeout> | null = null;

	const handleClick = async (event: MouseEvent) => {
		if (stopClickEvent) {
			event.preventDefault();
			event.stopPropagation();
		}
		const copied = await copyCodeText(getText());
		if (resetTimer !== null) {
			ownerWin.clearTimeout(resetTimer);
		}
		button.dataset.copied = copied ? "true" : "false";
		setIcon(copyIcon, copied ? "check" : "copy", "editor-code-copy-icon");
		copyLabel.textContent = copied ? "Copied" : "Copy failed";
		resetTimer = ownerWin.setTimeout(() => {
			resetTimer = null;
			if (!button.isConnected || typeof document === "undefined") return;
			button.dataset.copied = "false";
			setIcon(copyIcon, "copy", "editor-code-copy-icon");
			copyLabel.textContent = "Copy";
		}, COPY_FEEDBACK_MS);
	};

	const handleMouseDown = preventMouseDown
		? (event: MouseEvent) => {
				event.preventDefault();
			}
		: null;

	if (handleMouseDown) {
		button.addEventListener("mousedown", handleMouseDown);
	}
	button.addEventListener("click", handleClick);

	const destroy = () => {
		if (resetTimer !== null) {
			ownerWin.clearTimeout(resetTimer);
			resetTimer = null;
		}
		if (handleMouseDown) {
			button.removeEventListener("mousedown", handleMouseDown);
		}
		button.removeEventListener("click", handleClick);
	};

	return { button, syncLanguage, destroy };
};

export const copyCodeText = async (text: string): Promise<boolean> => {
	try {
		if (globalThis.navigator?.clipboard?.writeText) {
			await globalThis.navigator.clipboard.writeText(text);
			return true;
		}
	} catch {
		// Fall through to legacy selection copy fallback.
	}
	if (typeof document === "undefined" || !document.body) return false;
	const textarea = document.createElement("textarea");
	textarea.value = text;
	textarea.setAttribute("readonly", "");
	textarea.style.position = "fixed";
	textarea.style.opacity = "0";
	textarea.style.pointerEvents = "none";
	document.body.appendChild(textarea);
	try {
		textarea.select();
		return typeof document.execCommand === "function"
			? document.execCommand("copy")
			: false;
	} catch {
		return false;
	} finally {
		textarea.remove();
	}
};
