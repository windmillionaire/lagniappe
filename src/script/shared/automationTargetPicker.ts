import { STYLES } from "../generated/styles.mjs";
import { createIcon } from "./icons.ts";
import { QueryLifecycle } from "./queryLifecycle.ts";
import { request } from "./request.ts";

export interface AutomationTargetSelection {
	key: string;
	kind: string;
	name: string;
	group?: string;
}

export interface AutomationTargetPickerHandle {
	setTarget(target: AutomationTargetSelection | null): void;
	destroy(): void;
}

const KIND_LABELS: Readonly<Record<string, string>> = {
	filter: "Saved filter",
	category: "Category",
	project: "Project",
	page: "Page",
	file: "File",
};

function targetVisualKind(kind: string): string {
	return kind === "page" ||
		kind === "project" ||
		kind === "category" ||
		kind === "file"
		? kind
		: "default";
}

function targetIconName(kind: string): string {
	if (
		kind === "page" ||
		kind === "project" ||
		kind === "category" ||
		kind === "file"
	) {
		return kind;
	}
	return "bookmark";
}

export function renderRemovableContextPill(options: {
	kind: string;
	name: string;
	role: string;
	clearRole: string;
	clearLabel: string;
	clearTitle?: string;
	onClear: () => void;
}): HTMLDivElement {
	const visualKind = targetVisualKind(options.kind);
	const pill = document.createElement("div");
	pill.dataset.role = options.role;
	pill.dataset.kind = visualKind;
	pill.className = `${STYLES.badge.default} ${STYLES.filterBar.chip}`;

	const icon = createIcon(targetIconName(options.kind), STYLES.badge.icon);
	const labelSpan = document.createElement("span");
	labelSpan.className = "truncate";
	const kindLabel = KIND_LABELS[options.kind] || options.kind;
	labelSpan.textContent = kindLabel
		? `${kindLabel}: ${options.name}`
		: options.name;

	const clearBtn = document.createElement("button");
	clearBtn.type = "button";
	clearBtn.dataset.role = options.clearRole;
	clearBtn.setAttribute("aria-label", options.clearLabel);
	if (options.clearTitle) clearBtn.title = options.clearTitle;
	clearBtn.className = STYLES.filterBar.chipRemove;
	clearBtn.appendChild(createIcon("close", "icon-sm"));
	clearBtn.addEventListener("click", (event) => {
		event.preventDefault();
		event.stopPropagation();
		options.onClear();
	});

	pill.append(icon, labelSpan, clearBtn);
	return pill;
}

export function setAutomationTargetValue(
	root: ParentNode,
	prefix: string,
	target: AutomationTargetSelection | null,
	{ notifyChange = false }: { notifyChange?: boolean } = {},
) {
	const keyInput = root.querySelector<HTMLInputElement>(
		`[data-role='${prefix}target-key']`,
	);
	const kindInput = root.querySelector<HTMLInputElement>(
		`[data-role='${prefix}target-kind']`,
	);
	const pillHost = root.querySelector<HTMLElement>(
		`[data-role='${prefix}target-pill-host']`,
	);

	const nextKey = target?.key?.trim() || "";
	const nextKind = target?.kind?.trim() || "";
	const nextName =
		target?.name?.trim() || (nextKind ? KIND_LABELS[nextKind] || nextKind : "");

	if (keyInput) keyInput.value = nextKey;
	if (kindInput) kindInput.value = nextKind;

	if (pillHost) {
		pillHost.replaceChildren();
		if (nextKey && nextKind) {
			pillHost.hidden = false;
			const pill = renderRemovableContextPill({
				kind: nextKind,
				name: nextName,
				role: `${prefix}target-pill`,
				clearRole: `${prefix}target-clear`,
				clearLabel: "Remove focused item",
				clearTitle: "Run across entire workspace instead",
				onClear: () => {
					setAutomationTargetValue(root, prefix, null, { notifyChange: true });
				},
			});
			pillHost.appendChild(pill);
		} else {
			pillHost.hidden = true;
		}
	}

	if (notifyChange && keyInput) {
		keyInput.dispatchEvent(new Event("change", { bubbles: true }));
	}
}

export function initAutomationTargetPicker(
	root: ParentNode,
	prefix: string,
	targetsRoute: string,
): AutomationTargetPickerHandle | null {
	const picker = root.querySelector<HTMLElement>(
		`[data-role='${prefix}target-picker']`,
	);
	const searchInput = root.querySelector<HTMLInputElement>(
		`[data-role='${prefix}target-search']`,
	);
	const panel = root.querySelector<HTMLElement>(
		`[data-role='${prefix}target-panel']`,
	);
	if (!picker || !searchInput || !panel || !targetsRoute) return null;

	const keyInput = root.querySelector<HTMLInputElement>(
		`[data-role='${prefix}target-key']`,
	);
	const kindInput = root.querySelector<HTMLInputElement>(
		`[data-role='${prefix}target-kind']`,
	);
	if (keyInput?.value && kindInput?.value) {
		setAutomationTargetValue(root, prefix, {
			key: keyInput.value,
			kind: kindInput.value,
			name: keyInput.dataset.targetName || "",
		});
	}

	const lifecycle = new QueryLifecycle();
	let destroyed = false;
	let debounceTimer: ReturnType<typeof setTimeout> | null = null;
	let items: AutomationTargetSelection[] = [];
	let activeIndex = -1;

	const closePanel = () => {
		panel.hidden = true;
		panel.replaceChildren();
		items = [];
		activeIndex = -1;
		searchInput.setAttribute("aria-expanded", "false");
	};

	const highlightActive = () => {
		const buttons = panel.querySelectorAll<HTMLButtonElement>(
			"[data-role='target-option']",
		);
		buttons.forEach((btn, idx) => {
			const selected = idx === activeIndex;
			btn.setAttribute("aria-selected", selected ? "true" : "false");
			btn.classList.toggle("bg-base-bg", selected);
		});
	};

	const selectItem = (item: AutomationTargetSelection) => {
		setAutomationTargetValue(root, prefix, item, { notifyChange: true });
		searchInput.value = "";
		closePanel();
	};

	const renderResults = (
		results: AutomationTargetSelection[],
		query: string,
	) => {
		panel.replaceChildren();
		items = results;
		activeIndex = -1;

		if (!results.length) {
			const empty = document.createElement("div");
			empty.className = STYLES.filterBar.empty;
			empty.textContent = query
				? `No matching items for "${query}".`
				: "Type to search Saved Filters, Categories, Projects, or Pages…";
			panel.appendChild(empty);
			panel.hidden = false;
			searchInput.setAttribute("aria-expanded", "true");
			return;
		}

		const list = document.createElement("div");
		list.className = "flex max-h-60 flex-col gap-0.5 overflow-y-auto p-1";
		for (const item of results) {
			const btn = document.createElement("button");
			btn.type = "button";
			btn.role = "option";
			btn.dataset.role = "target-option";
			btn.dataset.kind = targetVisualKind(item.kind);
			btn.className = `${STYLES.filterBar.fieldOption} justify-between`;

			const left = document.createElement("span");
			left.className = "flex min-w-0 items-center gap-2";
			left.appendChild(
				createIcon(
					targetIconName(item.kind),
					"icon-sm shrink-0 text-kind-default",
				),
			);
			const nameSpan = document.createElement("span");
			nameSpan.className = "truncate text-base-dark";
			nameSpan.textContent = item.name;
			left.appendChild(nameSpan);

			const meta = document.createElement("span");
			meta.className = "shrink-0 text-xs text-base-medium";
			meta.textContent = KIND_LABELS[item.kind] || item.group || item.kind;

			btn.append(left, meta);
			btn.addEventListener("mousedown", (event) => {
				event.preventDefault();
			});
			btn.addEventListener("click", () => selectItem(item));
			list.appendChild(btn);
		}
		if (!query) {
			const hint = document.createElement("div");
			hint.className =
				"border-t border-base-light/50 px-2.5 py-1.5 text-xs text-base-medium";
			hint.textContent = "Type to search Categories, Projects, or Pages…";
			panel.append(list, hint);
		} else {
			panel.appendChild(list);
		}
		panel.hidden = false;
		searchInput.setAttribute("aria-expanded", "true");
	};

	const runSearch = (query: string) => {
		const trimmed = query.trim();
		const token = lifecycle.begin(trimmed);
		if (!token) return;
		const url = trimmed
			? `${targetsRoute}?q=${encodeURIComponent(trimmed)}`
			: targetsRoute;
		void request
			.get<{ ok?: boolean; targets?: AutomationTargetSelection[] }>(url, null, {
				signal: token.signal,
			})
			.then((response) => {
				if (destroyed || !lifecycle.isCurrent(token)) return;
				if (response?.ok && Array.isArray(response.targets)) {
					renderResults(response.targets, trimmed);
				}
			})
			.catch(() => {
				if (destroyed || !lifecycle.isCurrent(token)) return;
			});
	};

	const onInput = () => {
		if (debounceTimer) clearTimeout(debounceTimer);
		debounceTimer = setTimeout(() => {
			runSearch(searchInput.value);
		}, 180);
	};

	const onFocus = () => {
		runSearch(searchInput.value);
	};

	const onKeyDown = (event: KeyboardEvent) => {
		if (panel.hidden) {
			if (event.key === "ArrowDown") {
				event.preventDefault();
				runSearch(searchInput.value);
			}
			return;
		}
		if (event.key === "Escape") {
			event.preventDefault();
			closePanel();
			return;
		}
		if (event.key === "ArrowDown" && items.length) {
			event.preventDefault();
			activeIndex = (activeIndex + 1) % items.length;
			highlightActive();
			return;
		}
		if (event.key === "ArrowUp" && items.length) {
			event.preventDefault();
			activeIndex = activeIndex <= 0 ? items.length - 1 : activeIndex - 1;
			highlightActive();
			return;
		}
		if (event.key === "Enter" && activeIndex >= 0 && items[activeIndex]) {
			event.preventDefault();
			selectItem(items[activeIndex]);
		}
	};

	const onDocPointerDown = (event: PointerEvent) => {
		if (event.target instanceof Node && !picker.contains(event.target)) {
			closePanel();
		}
	};

	searchInput.addEventListener("input", onInput);
	searchInput.addEventListener("focus", onFocus);
	searchInput.addEventListener("keydown", onKeyDown);
	document.addEventListener("pointerdown", onDocPointerDown);

	return {
		setTarget(target) {
			setAutomationTargetValue(root, prefix, target);
		},
		destroy() {
			destroyed = true;
			if (debounceTimer) clearTimeout(debounceTimer);
			lifecycle.destroy();
			searchInput.removeEventListener("input", onInput);
			searchInput.removeEventListener("focus", onFocus);
			searchInput.removeEventListener("keydown", onKeyDown);
			document.removeEventListener("pointerdown", onDocPointerDown);
		},
	};
}
