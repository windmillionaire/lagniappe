import type { Editor } from "@tiptap/core";
import type { Node as ProseMirrorNode } from "@tiptap/pm/model";
import { Plugin, PluginKey } from "@tiptap/pm/state";
import { Decoration, DecorationSet } from "@tiptap/pm/view";
import { setIcon } from "../../../shared/icons.ts";
import {
	createFrameCoalesced,
	type FrameCoalesced,
	prefersReducedMotion,
} from "../extensions/ui.ts";
import type { Toolbar } from "../toolbar.ts";

export interface FindMatchRange {
	from: number;
	to: number;
}

interface FindPluginState {
	decorations: DecorationSet;
}

interface FindMetaPayload {
	matches: FindMatchRange[];
	activeIndex: number;
}

const FIND_PLUGIN_KEY = new PluginKey<FindPluginState>("editorFindReplace");
const MAX_PREFILL_SELECTION_LENGTH = 120;

export const findMatchesInDoc = (
	doc: ProseMirrorNode,
	query: string,
	caseSensitive = false,
): FindMatchRange[] => {
	if (!query) return [];
	const needle = caseSensitive ? query : query.toLowerCase();
	if (!needle) return [];

	const matches: FindMatchRange[] = [];
	doc.descendants((node, pos) => {
		if (!node.isTextblock) return true;

		let text = "";
		const posMap: number[] = [];
		node.forEach((child, offset) => {
			const childPos = pos + 1 + offset;
			if (child.isText && child.text) {
				for (let i = 0; i < child.text.length; i += 1) {
					text += child.text[i];
					posMap.push(childPos + i);
				}
			} else {
				// Prevent matches from bridging across inline atoms like mentions or hard breaks.
				text += "\ufffc";
				posMap.push(-1);
			}
		});

		if (!text) return false;
		const haystack = caseSensitive ? text : text.toLowerCase();
		let searchStart = 0;
		while (searchStart <= haystack.length - needle.length) {
			const idx = haystack.indexOf(needle, searchStart);
			if (idx === -1) break;
			const endIdx = idx + needle.length - 1;
			let valid = true;
			for (let i = idx; i <= endIdx; i += 1) {
				if (posMap[i] < 0) {
					valid = false;
					break;
				}
			}
			if (valid) {
				matches.push({
					from: posMap[idx],
					to: posMap[endIdx] + 1,
				});
			}
			searchStart = idx + needle.length;
		}
		return false;
	});

	return matches;
};

const buildDecorations = (
	doc: ProseMirrorNode,
	matches: FindMatchRange[],
	activeIndex: number,
) => {
	if (matches.length === 0) return DecorationSet.empty;
	const decorations: Decoration[] = [];
	for (let i = 0; i < matches.length; i += 1) {
		const match = matches[i];
		if (match.from < 0 || match.to > doc.content.size || match.from >= match.to)
			continue;
		decorations.push(
			Decoration.inline(match.from, match.to, {
				class:
					i === activeIndex
						? "editor-find-match editor-find-match-active"
						: "editor-find-match",
			}),
		);
	}
	return DecorationSet.create(doc, decorations);
};

const createFindPlugin = () =>
	new Plugin<FindPluginState>({
		key: FIND_PLUGIN_KEY,
		state: {
			init() {
				return { decorations: DecorationSet.empty };
			},
			apply(tr, prev, _oldState, newState) {
				const meta = tr.getMeta(FIND_PLUGIN_KEY) as FindMetaPayload | undefined;
				if (meta) {
					return {
						decorations: buildDecorations(
							newState.doc,
							meta.matches,
							meta.activeIndex,
						),
					};
				}
				if (tr.docChanged && prev.decorations !== DecorationSet.empty) {
					return {
						decorations: prev.decorations.map(tr.mapping, tr.doc),
					};
				}
				return prev;
			},
		},
		props: {
			decorations(state) {
				return FIND_PLUGIN_KEY.getState(state)?.decorations ?? null;
			},
		},
	});

class FindReplace {
	declare toolbar: Toolbar;
	declare editor: Editor;
	declare name: "findReplace";
	declare usedWithEditor: boolean;
	declare _active: boolean;
	declare _destroyed: boolean;
	declare _caseSensitive: boolean;
	declare _replaceOpen: boolean;
	declare _matches: FindMatchRange[];
	declare _activeIndex: number;
	declare _statusNotice: string | null;
	declare _refreshFrame: FrameCoalesced;
	declare target: HTMLDivElement;
	declare findInput: HTMLInputElement;
	declare replaceInput: HTMLInputElement;
	declare replaceRow: HTMLDivElement;
	declare replaceToggle: HTMLButtonElement;
	declare replaceChevron: HTMLSpanElement;
	declare caseButton: HTMLButtonElement;
	declare prevButton: HTMLButtonElement;
	declare nextButton: HTMLButtonElement;
	declare replaceButton: HTMLButtonElement;
	declare replaceAllButton: HTMLButtonElement;
	declare statusEl: HTMLSpanElement;
	declare _onEditorUpdate: () => void;
	declare _onDocumentKeydown: (event: KeyboardEvent) => void;

	constructor(toolbar: Toolbar) {
		this.toolbar = toolbar;
		this.editor = toolbar.editor;
		this.name = "findReplace";
		this.usedWithEditor = true;
		this._active = false;
		this._destroyed = false;
		this._caseSensitive = false;
		this._replaceOpen = false;
		this._matches = [];
		this._activeIndex = -1;
		this._statusNotice = null;
		this._refreshFrame = createFrameCoalesced(() => {
			if (!this._destroyed && this._active) {
				this._refreshMatches({ scroll: false, preserveNearSelection: false });
			}
		});
		this._onEditorUpdate = this._scheduleRefresh.bind(this);
		this._onDocumentKeydown = this._handleDocumentKeydown.bind(this);
	}

	get readonly() {
		return Boolean(this.toolbar.document?.readonly || !this.editor.isEditable);
	}

	get active() {
		return this._active;
	}

	set active(value: boolean) {
		if (this._active === value) return;
		this._active = value;
		if (value) {
			this._ensurePlugin();
			this._prefillFromSelection();
			this.editor.on("update", this._onEditorUpdate);
			document.addEventListener("keydown", this._onDocumentKeydown);
			this._refreshMatches({ scroll: true, preserveNearSelection: true });
		} else {
			this.editor.off("update", this._onEditorUpdate);
			document.removeEventListener("keydown", this._onDocumentKeydown);
			this._cancelRefresh();
			this._matches = [];
			this._activeIndex = -1;
			this._statusNotice = null;
			this._syncDecorations();
			this._syncControls();
		}
	}

	init() {
		this._ensurePlugin();

		const container = this.toolbar.element.appendChild(
			document.createElement("div"),
		);
		container.dataset.option = this.name;
		container.dataset.role = "editor-find-replace";
		container.setAttribute("role", "search");
		container.setAttribute(
			"aria-label",
			this.readonly ? "Find in document" : "Find and replace",
		);
		container.className = `mt-3 hidden flex-col gap-2 rounded-md border border-base-light/60 bg-surface p-2.5 shadow-sm group-data-[open-form="findReplace"]/toolbar:flex`;
		this.target = container;

		const findRow = document.createElement("div");
		findRow.className = "flex flex-wrap items-center gap-1.5";

		const replaceToggle = document.createElement("button");
		replaceToggle.type = "button";
		replaceToggle.dataset.action = "toggle-replace";
		replaceToggle.setAttribute("aria-label", "Toggle replace");
		replaceToggle.setAttribute("aria-expanded", "false");
		replaceToggle.title = "Toggle replace";
		replaceToggle.className =
			"grid h-7 w-7 shrink-0 cursor-pointer place-items-center rounded-sm text-base-medium transition-colors hover:bg-base-bg hover:text-base-dark focus-visible:outline-2 focus-visible:outline-kind-default";
		const chevron = replaceToggle.appendChild(document.createElement("span"));
		setIcon(chevron, "down", "transition-transform -rotate-90");
		replaceToggle.addEventListener("click", () => {
			this.setReplaceOpen(!this._replaceOpen);
			if (this._replaceOpen) {
				this.replaceInput.focus();
				this.replaceInput.select();
			} else {
				this.findInput.focus();
			}
		});
		this.replaceToggle = replaceToggle;
		this.replaceChevron = chevron;

		const findInput = document.createElement("input");
		findInput.type = "search";
		findInput.name = "find";
		findInput.dataset.role = "find-input";
		findInput.placeholder = "Find in document…";
		findInput.setAttribute("aria-label", "Find in document");
		findInput.autocomplete = "off";
		findInput.spellcheck = false;
		findInput.className =
			"min-w-40 flex-1 rounded-sm border border-base-light bg-canvas px-2.5 py-1 text-sm text-base-dark placeholder:text-base-medium/70 focus:border-page-default focus:outline-none";
		findInput.addEventListener("input", () => {
			this._statusNotice = null;
			this._refreshMatches({ scroll: true, preserveNearSelection: true });
		});
		findInput.addEventListener("keydown", (event) =>
			this._handleInputKeydown(event, "find"),
		);
		this.findInput = findInput;

		const statusEl = document.createElement("span");
		statusEl.dataset.role = "find-status";
		statusEl.setAttribute("role", "status");
		statusEl.setAttribute("aria-live", "polite");
		statusEl.className =
			"min-w-16 shrink-0 text-right text-xs tabular-nums text-base-medium";
		this.statusEl = statusEl;

		const caseButton = document.createElement("button");
		caseButton.type = "button";
		caseButton.dataset.action = "toggle-case";
		caseButton.dataset.active = "false";
		caseButton.setAttribute("aria-label", "Match case");
		caseButton.setAttribute("aria-pressed", "false");
		caseButton.title = "Match case";
		caseButton.className =
			"inline-flex h-7 shrink-0 cursor-pointer items-center justify-center rounded-sm px-1.5 text-xs leading-none font-semibold text-base-dark hover:bg-base-bg focus-visible:outline-2 focus-visible:outline-kind-default data-[active=true]:bg-page-bg data-[active=true]:text-page-dark";
		const caseSpan = caseButton.appendChild(document.createElement("span"));
		caseSpan.className = "translate-y-[0.5px]";
		caseSpan.textContent = "Aa";
		caseButton.addEventListener("click", () => {
			this._caseSensitive = !this._caseSensitive;
			caseButton.dataset.active = this._caseSensitive ? "true" : "false";
			caseButton.setAttribute(
				"aria-pressed",
				this._caseSensitive ? "true" : "false",
			);
			this._statusNotice = null;
			this._refreshMatches({ scroll: true, preserveNearSelection: true });
		});
		this.caseButton = caseButton;

		const prevButton = this._createIconAction(
			"prev-match",
			"up",
			"Previous match (Shift+Enter)",
			() => this.step(-1),
		);
		const nextButton = this._createIconAction(
			"next-match",
			"down",
			"Next match (Enter)",
			() => this.step(1),
		);
		const closeButton = this._createIconAction(
			"close-find",
			"close",
			"Close (Escape)",
			() => this._closeToEditor(),
		);
		this.prevButton = prevButton;
		this.nextButton = nextButton;

		findRow.append(
			replaceToggle,
			findInput,
			statusEl,
			caseButton,
			prevButton,
			nextButton,
			closeButton,
		);

		const replaceRow = document.createElement("div");
		replaceRow.dataset.role = "replace-row";
		replaceRow.className = "hidden flex-wrap items-center gap-1.5";
		this.replaceRow = replaceRow;

		const spacer = document.createElement("span");
		spacer.setAttribute("aria-hidden", "true");
		spacer.className = "hidden h-7 w-7 shrink-0 sm:block";

		const replaceInput = document.createElement("input");
		replaceInput.type = "text";
		replaceInput.name = "replace";
		replaceInput.dataset.role = "replace-input";
		replaceInput.placeholder = "Replace with…";
		replaceInput.setAttribute("aria-label", "Replace with");
		replaceInput.autocomplete = "off";
		replaceInput.className =
			"min-w-40 flex-1 rounded-sm border border-base-light bg-canvas px-2.5 py-1 text-sm text-base-dark placeholder:text-base-medium/70 focus:border-page-default focus:outline-none";
		replaceInput.addEventListener("keydown", (event) =>
			this._handleInputKeydown(event, "replace"),
		);
		this.replaceInput = replaceInput;

		const replaceButton = this._createTextAction(
			"replace-one",
			"Replace",
			"Replace current match (Enter)",
			() => this.replaceCurrent(),
		);
		const replaceAllButton = this._createTextAction(
			"replace-all",
			"Replace all",
			"Replace all matches",
			() => this.replaceAll(),
		);
		this.replaceButton = replaceButton;
		this.replaceAllButton = replaceAllButton;

		replaceRow.append(spacer, replaceInput, replaceButton, replaceAllButton);
		if (this.readonly) {
			replaceToggle.hidden = true;
			replaceToggle.classList.add("hidden");
			replaceRow.hidden = true;
		}
		container.append(findRow, replaceRow);

		container.addEventListener("keydown", (event) => {
			if (event.key === "Escape") {
				event.preventDefault();
				event.stopPropagation();
				this._closeToEditor();
				return;
			}
			if (event.key === "F3") {
				event.preventDefault();
				event.stopPropagation();
				this.step(event.shiftKey ? -1 : 1);
			}
		});

		this._syncControls();
	}

	_createIconAction(
		action: string,
		icon: string,
		label: string,
		onClick: () => void,
	) {
		const button = document.createElement("button");
		button.type = "button";
		button.dataset.action = action;
		button.setAttribute("aria-label", label);
		button.title = label;
		button.className =
			"grid h-7 w-7 shrink-0 cursor-pointer place-items-center rounded-sm text-base-dark hover:bg-base-bg focus-visible:outline-2 focus-visible:outline-kind-default disabled:pointer-events-none disabled:opacity-40";
		const iconEl = button.appendChild(document.createElement("span"));
		setIcon(iconEl, icon);
		button.addEventListener("click", (event) => {
			event.preventDefault();
			onClick();
		});
		return button;
	}

	_createTextAction(
		action: string,
		text: string,
		label: string,
		onClick: () => void,
	) {
		const button = document.createElement("button");
		button.type = "button";
		button.dataset.action = action;
		button.setAttribute("aria-label", label);
		button.title = label;
		button.className =
			"inline-flex h-7 shrink-0 cursor-pointer items-center justify-center rounded-sm border border-base-light bg-canvas px-2.5 text-xs leading-none font-semibold text-base-dark hover:bg-base-bg focus-visible:outline-2 focus-visible:outline-kind-default disabled:pointer-events-none disabled:opacity-40";
		const span = button.appendChild(document.createElement("span"));
		span.className = "translate-y-[0.5px]";
		span.textContent = text;
		button.addEventListener("click", (event) => {
			event.preventDefault();
			onClick();
		});
		return button;
	}

	_ensurePlugin() {
		if (this.editor.isDestroyed) return;
		if (FIND_PLUGIN_KEY.get(this.editor.state)) return;
		this.editor.registerPlugin(createFindPlugin());
	}

	_prefillFromSelection() {
		if (this.editor.isDestroyed || !this.findInput) return;
		const { from, to, empty } = this.editor.state.selection;
		if (empty) return;
		const selected = this.editor.state.doc.textBetween(from, to, "\n");
		if (
			!selected ||
			selected.includes("\n") ||
			selected.length > MAX_PREFILL_SELECTION_LENGTH
		) {
			return;
		}
		this.findInput.value = selected;
	}

	setReplaceOpen(open: boolean) {
		const nextOpen = this.readonly ? false : open;
		this._replaceOpen = nextOpen;
		if (this.replaceRow) {
			this.replaceRow.classList.toggle("hidden", !nextOpen);
			this.replaceRow.classList.toggle("flex", nextOpen);
		}
		this.replaceToggle?.setAttribute(
			"aria-expanded",
			nextOpen ? "true" : "false",
		);
		this.replaceChevron?.classList.toggle("-rotate-90", !nextOpen);
	}

	openWithMode(showReplace: boolean) {
		this._prefillFromSelection();
		const openReplace = showReplace && !this.readonly;
		if (openReplace) this.setReplaceOpen(true);
		this._statusNotice = null;
		this._refreshMatches({ scroll: true, preserveNearSelection: true });
		if (openReplace && this.findInput.value) {
			this.replaceInput?.focus();
			this.replaceInput?.select();
		} else {
			this.focus();
		}
	}

	focus() {
		this.findInput?.focus();
		this.findInput?.select();
	}

	_handleInputKeydown(event: KeyboardEvent, field: "find" | "replace") {
		const mod = event.ctrlKey || event.metaKey;
		const key = event.key.toLowerCase();

		if (event.key === "Escape") {
			event.preventDefault();
			event.stopPropagation();
			this._closeToEditor();
			return;
		}
		if (mod && !event.altKey && !event.shiftKey && key === "f") {
			event.preventDefault();
			event.stopPropagation();
			this.focus();
			return;
		}
		if (
			!this.readonly &&
			mod &&
			(key === "h" || (event.altKey && key === "f"))
		) {
			event.preventDefault();
			event.stopPropagation();
			this.setReplaceOpen(true);
			if (this.findInput.value) {
				this.replaceInput.focus();
				this.replaceInput.select();
			} else {
				this.focus();
			}
			return;
		}
		if (event.key === "Enter") {
			event.preventDefault();
			event.stopPropagation();
			if (field === "find") {
				this.step(event.shiftKey ? -1 : 1);
			} else if (mod) {
				this.replaceAll();
			} else {
				this.replaceCurrent();
			}
		}
	}

	_scheduleRefresh() {
		if (this._destroyed || !this._active) return;
		this._refreshFrame();
	}

	_cancelRefresh() {
		this._refreshFrame.cancel();
	}

	_refreshMatches(options: {
		scroll: boolean;
		preserveNearSelection: boolean;
	}) {
		if (this._destroyed || this.editor.isDestroyed) return;
		const query = this.findInput?.value ?? "";
		const matches = findMatchesInDoc(
			this.editor.state.doc,
			query,
			this._caseSensitive,
		);
		this._matches = matches;

		if (matches.length === 0) {
			this._activeIndex = -1;
		} else if (options.preserveNearSelection) {
			const selFrom = this.editor.state.selection.from;
			const nextIdx = matches.findIndex((match) => match.from >= selFrom);
			this._activeIndex = nextIdx === -1 ? 0 : nextIdx;
		} else if (this._activeIndex < 0) {
			this._activeIndex = 0;
		} else if (this._activeIndex >= matches.length) {
			this._activeIndex = matches.length - 1;
		}

		this._syncDecorations();
		this._syncControls();
		if (options.scroll && this._activeIndex >= 0) {
			this._scrollActiveMatchIntoView();
		}
	}

	_syncDecorations() {
		if (this.editor.isDestroyed || !this.editor.view) return;
		if (!FIND_PLUGIN_KEY.get(this.editor.state)) return;
		const tr = this.editor.state.tr.setMeta(FIND_PLUGIN_KEY, {
			matches: this._active ? this._matches : [],
			activeIndex: this._active ? this._activeIndex : -1,
		} satisfies FindMetaPayload);
		tr.setMeta("addToHistory", false);
		this.editor.view.dispatch(tr);
	}

	_syncControls() {
		const hasQuery = Boolean(this.findInput?.value);
		const count = this._matches.length;
		const hasMatches = count > 0 && this._activeIndex >= 0;
		const activeEl =
			typeof document !== "undefined" ? document.activeElement : null;

		if (this.prevButton) this.prevButton.disabled = !hasMatches;
		if (this.nextButton) this.nextButton.disabled = !hasMatches;
		if (this.replaceButton) this.replaceButton.disabled = !hasMatches;
		if (this.replaceAllButton) this.replaceAllButton.disabled = !hasMatches;

		// Keep keyboard focus inside the bar when replacing/stepping disables the focused button.
		if (this._active && !hasMatches && activeEl) {
			if (
				(activeEl === this.replaceButton ||
					activeEl === this.replaceAllButton) &&
				this.replaceInput
			) {
				this.replaceInput.focus();
			} else if (
				(activeEl === this.prevButton || activeEl === this.nextButton) &&
				this.findInput
			) {
				this.findInput.focus();
			}
		}

		if (!this.statusEl) return;
		if (this._statusNotice) {
			this.statusEl.textContent = this._statusNotice;
		} else if (!hasQuery) {
			this.statusEl.textContent = "";
		} else if (count === 0) {
			this.statusEl.textContent = "No results";
		} else {
			this.statusEl.textContent = `${this._activeIndex + 1} / ${count}`;
		}
	}

	_scrollActiveMatchIntoView() {
		if (this.editor.isDestroyed || !this.editor.view?.dom) return;
		const activeEl = this.editor.view.dom.querySelector<HTMLElement>(
			".editor-find-match-active",
		);
		activeEl?.scrollIntoView?.({
			block: "center",
			inline: "nearest",
			behavior: prefersReducedMotion() ? "auto" : "smooth",
		});
	}

	step(delta: 1 | -1) {
		if (this._matches.length === 0) return;
		this._statusNotice = null;
		const count = this._matches.length;
		if (this._activeIndex < 0) {
			this._activeIndex = delta > 0 ? 0 : count - 1;
		} else {
			this._activeIndex = (this._activeIndex + delta + count) % count;
		}
		this._syncDecorations();
		this._syncControls();
		this._scrollActiveMatchIntoView();
	}

	replaceCurrent() {
		if (
			this._destroyed ||
			this.editor.isDestroyed ||
			!this.editor.isEditable ||
			this._matches.length === 0 ||
			this._activeIndex < 0
		) {
			return;
		}
		const match = this._matches[this._activeIndex];
		if (!match) return;
		const replacement = this.replaceInput?.value ?? "";
		const targetAfter = match.from + replacement.length;

		const tr = this.editor.state.tr.insertText(
			replacement,
			match.from,
			match.to,
		);
		this.editor.view.dispatch(tr);

		this._statusNotice = null;
		const query = this.findInput?.value ?? "";
		const nextMatches = findMatchesInDoc(
			this.editor.state.doc,
			query,
			this._caseSensitive,
		);
		this._matches = nextMatches;
		if (nextMatches.length === 0) {
			this._activeIndex = -1;
		} else {
			const nextIdx = nextMatches.findIndex((item) => item.from >= targetAfter);
			this._activeIndex = nextIdx === -1 ? 0 : nextIdx;
		}
		this._syncDecorations();
		this._syncControls();
		if (this._activeIndex >= 0) {
			this._scrollActiveMatchIntoView();
		}
	}

	replaceAll() {
		if (
			this._destroyed ||
			this.editor.isDestroyed ||
			!this.editor.isEditable ||
			this._matches.length === 0
		) {
			return;
		}
		const replacement = this.replaceInput?.value ?? "";
		const replacedCount = this._matches.length;
		const tr = this.editor.state.tr;
		for (let i = this._matches.length - 1; i >= 0; i -= 1) {
			const match = this._matches[i];
			tr.insertText(replacement, match.from, match.to);
		}
		this.editor.view.dispatch(tr);

		this._statusNotice = `Replaced ${replacedCount}`;
		this._refreshMatches({ scroll: false, preserveNearSelection: false });
	}

	_handleDocumentKeydown(event: KeyboardEvent) {
		if (!this._active || event.key !== "Escape" || event.defaultPrevented) {
			return;
		}
		if (
			document.querySelector(
				"dialog[open], [role='listbox'][data-visible='true'], [role='menu'][data-visible='true'], [data-role='editor-outline-popover']:popover-open",
			)
		) {
			return;
		}
		event.preventDefault();
		event.stopPropagation();
		this._closeToEditor();
	}

	_closeToEditor() {
		const activeMatch =
			this._activeIndex >= 0 ? this._matches[this._activeIndex] : null;
		void this.toolbar.closeForm(this.name);
		if (this.readonly) {
			this.toolbar._findButton?.focus?.();
			return;
		}
		if (!this.editor.isDestroyed) {
			if (
				activeMatch &&
				activeMatch.from >= 0 &&
				activeMatch.from <= this.editor.state.doc.content.size
			) {
				// Place a collapsed caret at the match start so Escape doesn't pop open
				// the selection bubble menu or risk overwriting the match on typing.
				this.editor.chain().focus().setTextSelection(activeMatch.from).run();
			} else {
				this.editor.commands.focus();
			}
		}
	}

	reset() {
		this._statusNotice = null;
		this._matches = [];
		this._activeIndex = -1;
		this._syncDecorations();
		this._syncControls();
	}

	destroy() {
		if (this._destroyed) return;
		this._destroyed = true;
		this._cancelRefresh();
		this.editor.off("update", this._onEditorUpdate);
		document.removeEventListener("keydown", this._onDocumentKeydown);
		if (!this.editor.isDestroyed) {
			this.editor.unregisterPlugin(FIND_PLUGIN_KEY);
		}
		this.target?.remove();
	}
}

export { FindReplace as findReplace };
