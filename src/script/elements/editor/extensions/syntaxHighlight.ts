import hljs from "highlight.js/lib/core";
import bash from "highlight.js/lib/languages/bash";
import c from "highlight.js/lib/languages/c";
import cpp from "highlight.js/lib/languages/cpp";
import csharp from "highlight.js/lib/languages/csharp";
import css from "highlight.js/lib/languages/css";
import diff from "highlight.js/lib/languages/diff";
import dockerfile from "highlight.js/lib/languages/dockerfile";
import go from "highlight.js/lib/languages/go";
import java from "highlight.js/lib/languages/java";
import javascript from "highlight.js/lib/languages/javascript";
import json from "highlight.js/lib/languages/json";
import markdown from "highlight.js/lib/languages/markdown";
import php from "highlight.js/lib/languages/php";
import python from "highlight.js/lib/languages/python";
import ruby from "highlight.js/lib/languages/ruby";
import rust from "highlight.js/lib/languages/rust";
import sql from "highlight.js/lib/languages/sql";
import typescript from "highlight.js/lib/languages/typescript";
import xml from "highlight.js/lib/languages/xml";
import yaml from "highlight.js/lib/languages/yaml";
import { normalizeCodeLanguage } from "./codeLanguages.ts";

hljs.registerLanguage("javascript", javascript);
hljs.registerLanguage("typescript", typescript);
hljs.registerLanguage("python", python);
hljs.registerLanguage("bash", bash);
hljs.registerLanguage("json", json);
hljs.registerLanguage("html", xml);
hljs.registerLanguage("xml", xml);
hljs.registerLanguage("css", css);
hljs.registerLanguage("sql", sql);
hljs.registerLanguage("yaml", yaml);
hljs.registerLanguage("markdown", markdown);
hljs.registerLanguage("go", go);
hljs.registerLanguage("rust", rust);
hljs.registerLanguage("java", java);
hljs.registerLanguage("c", c);
hljs.registerLanguage("cpp", cpp);
hljs.registerLanguage("csharp", csharp);
hljs.registerLanguage("ruby", ruby);
hljs.registerLanguage("php", php);
hljs.registerLanguage("diff", diff);
hljs.registerLanguage("dockerfile", dockerfile);

export interface HighlightSpan {
	from: number;
	to: number;
	className: string;
}

interface EmitterNode {
	scope?: string;
	children?: Array<string | EmitterNode>;
}

interface HighlightResultInternal {
	_emitter?: {
		rootNode?: EmitterNode;
	};
}

const scopeToClassName = (scope: string): string =>
	scope
		.split(".")
		.map((part, index) => (index === 0 ? `hljs-${part}` : `${part}_`))
		.join(" ");

const collectEmitterSpans = (
	node: EmitterNode,
	state: { offset: number; spans: HighlightSpan[] },
) => {
	const start = state.offset;
	for (const child of node.children ?? []) {
		if (typeof child === "string") {
			state.offset += child.length;
		} else {
			collectEmitterSpans(child, state);
		}
	}
	const end = state.offset;
	if (node.scope && end > start) {
		state.spans.push({
			from: start,
			to: end,
			className: scopeToClassName(node.scope),
		});
	}
};

const buildEmitterFragment = (
	node: EmitterNode,
	doc: Document,
): DocumentFragment => {
	const fragment = doc.createDocumentFragment();
	for (const child of node.children ?? []) {
		if (typeof child === "string") {
			fragment.appendChild(doc.createTextNode(child));
		} else if (child.scope) {
			const span = doc.createElement("span");
			span.className = scopeToClassName(child.scope);
			span.appendChild(buildEmitterFragment(child, doc));
			fragment.appendChild(span);
		} else {
			fragment.appendChild(buildEmitterFragment(child, doc));
		}
	}
	return fragment;
};

const highlightRoot = (code: string, language: string): EmitterNode | null => {
	const normalized = normalizeCodeLanguage(language);
	if (!normalized || !hljs.getLanguage(normalized)) return null;
	try {
		const result = hljs.highlight(code, {
			language: normalized,
			ignoreIllegals: true,
		}) as unknown as HighlightResultInternal;
		return result._emitter?.rootNode ?? null;
	} catch {
		return null;
	}
};

export const highlightCodeTokens = (
	code: string,
	language: string,
): HighlightSpan[] => {
	if (!code) return [];
	const root = highlightRoot(code, language);
	if (!root) return [];
	const state = { offset: 0, spans: [] as HighlightSpan[] };
	collectEmitterSpans(root, state);
	return state.spans;
};

export const applyHighlightToCodeElement = (
	codeEl: HTMLElement,
	language: string,
): boolean => {
	const code = codeEl.textContent ?? "";
	if (!code) return false;
	const root = highlightRoot(code, language);
	if (!root) return false;
	const doc = codeEl.ownerDocument || document;
	codeEl.replaceChildren(buildEmitterFragment(root, doc));
	codeEl.dataset.highlighted = "true";
	return true;
};
