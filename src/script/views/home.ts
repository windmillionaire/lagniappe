import { QueryLifecycle } from "../shared/queryLifecycle.ts";
import { request } from "../shared/request.ts";
import { localStore } from "../shared/storage.ts";
import { withTransition } from "../shared/transitions.ts";
import { parseTargetSpec } from "../shared/utilities.ts";
import type { LoadedWidget } from "../types/widgets.d.ts";
import type ViewComponent from "./base/component.ts";
import Core, { type ReconcileChange } from "./base/core.ts";

const HOME_CHANNELS = Object.freeze({
	HomeActivityList: "home-notes",
	HomeTaskList: "tasks",
	StarredList: "starred",
	HomePageList: "pages",
	HomeProjectList: "projects",
	HomeCategoryList: "categories",
	IngressList: "ingress",
	ToolReportList: "tool-reports",
	AutomationList: "tool-reports",
} as const);

const HOME_SECTIONS = Object.freeze({
	pages: "HomePageList",
	notes: "HomeActivityList",
	tasks: "HomeTaskList",
	projects: "HomeProjectList",
	categories: "HomeCategoryList",
	starred: "StarredList",
	tools: "ToolReportList",
	automations: "AutomationList",
} as const);

type HomeSectionId = keyof typeof HOME_SECTIONS;

function isHomeSectionId(value: unknown): value is HomeSectionId {
	return typeof value === "string" && value in HOME_SECTIONS;
}

function splitNoteForPromotion(raw: string): {
	title: string;
	description: string;
	fullText: string;
} {
	const fullText = raw.trim();
	if (!fullText) return { title: "", description: "", fullText: "" };
	const lines = fullText.split(/\r?\n/);
	const firstLine = (lines[0] ?? "").trim();
	const rest = lines.slice(1).join("\n").trim();
	if (rest) {
		return {
			title: firstLine.slice(0, 120),
			description: rest,
			fullText,
		};
	}
	if (firstLine.length > 120) {
		return {
			title: firstLine.slice(0, 120).trimEnd(),
			description: firstLine,
			fullText,
		};
	}
	return { title: firstLine, description: "", fullText };
}

export default class Home extends Core {
	declare _homePollUnsubscribers: Map<string, () => void>;
	declare _widgetRefreshLifecycles: Map<LoadedWidget, QueryLifecycle>;
	declare _openSections: Set<HomeSectionId>;
	declare _restoringSections: Set<HomeSectionId>;
	declare _interactedSections: Set<HomeSectionId>;
	declare _suppressSectionPersist: boolean;

	constructor(elt: HTMLElement) {
		super(elt);
		this.hash = "home";
		this._homePollUnsubscribers = new Map();
		this._widgetRefreshLifecycles = new Map();
		this._openSections = new Set();
		this._restoringSections = new Set();
		this._interactedSections = new Set();
		this._suppressSectionPersist = false;
	}

	get _sectionStorageKey() {
		const user = this.elt?.dataset?.user;
		return user ? `home-open-sections:${user}` : "home-open-sections";
	}

	get _notesSeenStorageKey() {
		const user = this.elt?.dataset?.user;
		return user ? `home-notes-seen:${user}` : "home-notes-seen";
	}

	_initPollingSubscription() {}

	async prefetch() {
		const shareId = this._shareQueryParam();
		if (shareId) {
			this._clearShareQueryParam();
			if (
				this._sectionElement("tools")?.querySelector(
					"button[lp-show='tools:CreateToolReport']",
				)
			) {
				this._interactedSections.add("tools");
			}
		}
		await Promise.all([super.prefetch(), this._restoreOpenSections()]);
		this.syncNotesIndicator({ markSeen: this._isSectionListOpen("notes") });
		this._syncHomePollingSubscriptions();
		if (shareId && !this._destroyed) {
			await this._handleIncomingShare(shareId);
		}
	}

	_shareQueryParam(): string | null {
		if (typeof this.queryParam === "function") {
			return this.queryParam("share");
		}
		if (typeof window === "undefined" || !window.location?.search) {
			return null;
		}
		return (
			new URLSearchParams(window.location.search).get("share")?.trim() || null
		);
	}

	_clearShareQueryParam() {
		if (
			typeof window === "undefined" ||
			!window.location?.href ||
			typeof window.history?.replaceState !== "function"
		) {
			return;
		}
		const url = new URL(window.location.href);
		if (!url.searchParams.has("share")) return;
		url.searchParams.delete("share");
		const next = `${url.pathname}${url.search}${url.hash}`;
		window.history.replaceState(window.history.state, "", next);
	}

	async _handleIncomingShare(shareId: string) {
		const [
			{ consumePendingShare, formatSharedInstructions },
			{ showShellToast },
		] = await Promise.all([
			import("../shared/shareTarget.ts"),
			import("../shared/toast.ts"),
		]);
		if (this._destroyed) return;

		if (shareId === "error") {
			showShellToast({
				id: "share-target-error",
				tone: "error",
				message: "Could not import the shared content. Try sharing again.",
			});
			return;
		}

		const result = await consumePendingShare(shareId);
		if (this._destroyed) return;

		if (result.status === "expired") {
			showShellToast({
				id: "share-target-expired",
				tone: "warning",
				message:
					"That shared item expired before it could be opened. Share it again to continue.",
			});
			return;
		}
		if (result.status === "error") {
			showShellToast({
				id: "share-target-error",
				tone: "error",
				message: "Could not import the shared content. Try sharing again.",
			});
			return;
		}
		if (result.status !== "ok") return;

		const toolsElt = this._sectionElement("tools");
		const createTrigger = toolsElt?.querySelector<HTMLElement>(
			"button[lp-show='tools:CreateToolReport']",
		);
		if (!toolsElt || !createTrigger) {
			showShellToast({
				id: "share-target-unavailable",
				tone: "warning",
				message:
					"AI tools are not available for this account, so the shared content could not be opened.",
			});
			return;
		}

		const component = this.getComponent(toolsElt);
		if (component?.active?.name !== "CreateToolReport") {
			await this.renderComponent(createTrigger);
		}
		if (this._destroyed) return;

		const instructions = formatSharedInstructions(result.payload);
		const widget = (component?.activeWidget ??
			component?.widgets?.CreateToolReport) as
			| (LoadedWidget & {
					prefillShare?: (options: {
						instructions?: string;
						files?: File[];
					}) => Promise<void> | void;
					prefillPrompt?: (text: string) => void;
			  })
			| undefined;

		if (widget && typeof widget.prefillShare === "function") {
			await widget.prefillShare({
				instructions,
				files: result.payload.files,
			});
		} else if (widget && typeof widget.prefillPrompt === "function") {
			if (instructions) widget.prefillPrompt(instructions);
		} else {
			const textarea = toolsElt.querySelector<HTMLTextAreaElement>(
				"[data-widget='CreateToolReport'] textarea[name='instructions']",
			);
			if (textarea) {
				if (instructions) {
					textarea.value = instructions;
					textarea.dispatchEvent(new Event("input", { bubbles: true }));
				}
				textarea.focus();
			}
		}
		toolsElt.scrollIntoView?.({ block: "nearest", behavior: "smooth" });

		const notices: string[] = [];
		if (result.payload.truncatedFileCount > 0) {
			notices.push(
				`Attached the first ${result.payload.files.length} shared files (${result.payload.truncatedFileCount} more skipped because reports support up to 12 files).`,
			);
		}
		if (result.payload.skippedEmptyCount > 0) {
			notices.push(
				result.payload.skippedEmptyCount === 1
					? "1 empty shared file was skipped."
					: `${result.payload.skippedEmptyCount} empty shared files were skipped.`,
			);
		}
		if (notices.length > 0) {
			showShellToast({
				id: "share-target-truncated",
				tone: "warning",
				message: notices.join(" "),
			});
		}
	}

	_savedOpenSections(): HomeSectionId[] | null {
		const saved = localStore.getJSON(this._sectionStorageKey);
		if (!Array.isArray(saved)) return null;
		const unique = new Set<HomeSectionId>();
		for (const item of saved) {
			if (isHomeSectionId(item)) unique.add(item);
		}
		return [...unique];
	}

	_defaultOpenSections(): HomeSectionId[] {
		const defaults: HomeSectionId[] = ["tasks"];
		const starredCountText = this.elt
			?.querySelector?.("[data-role='starred-count']")
			?.textContent?.trim();
		const starredCount = Number.parseInt(starredCountText || "0", 10);
		if (!Number.isNaN(starredCount) && starredCount > 0) {
			defaults.push("starred");
		}
		return defaults;
	}

	_sectionElement(sectionId: HomeSectionId) {
		return (
			this.elt?.querySelector?.<HTMLElement>(`#${sectionId}[lp-component]`) ??
			null
		);
	}

	_sectionToggle(sectionId: HomeSectionId, component?: ViewComponent | null) {
		const widgetName = HOME_SECTIONS[sectionId];
		const root = component?.elt ?? this._sectionElement(sectionId);
		return (
			root?.querySelector?.<HTMLButtonElement>(
				`button[lp-show='${sectionId}:${widgetName}'][data-toggle]`,
			) ?? null
		);
	}

	_isSectionListOpen(
		sectionId: HomeSectionId,
		component?: ViewComponent | null,
	) {
		const widgetName = HOME_SECTIONS[sectionId];
		const resolved = component ?? this.components[sectionId] ?? null;
		if (!resolved || resolved.active?.name !== widgetName) return false;
		const target =
			resolved.activeWidget?.target ??
			resolved.elt?.querySelector?.<HTMLElement>(
				`[data-widget='${widgetName}']`,
			);
		return target?.dataset?.visible === "true";
	}

	_canRestoreWidget(
		sectionId: HomeSectionId,
		widget: LoadedWidget,
		savedExplicitly = false,
	) {
		if (
			sectionId === "notes" ||
			sectionId === "tools" ||
			sectionId === "automations" ||
			(sectionId === "tasks" && savedExplicitly)
		) {
			return true;
		}
		const list = widget as LoadedWidget & { itemCount?: number };
		if (typeof list.itemCount === "number") return list.itemCount > 0;
		return Boolean(widget.target?.querySelector?.("li"));
	}

	_persistOpenSections() {
		const ordered = new Set<HomeSectionId>([
			...this._openSections,
			...this._restoringSections,
		]);
		localStore.setJSON(this._sectionStorageKey, [...ordered]);
	}

	async _restoreOpenSections() {
		const saved = this._savedOpenSections();
		const sections = saved !== null ? saved : this._defaultOpenSections();
		if (sections.length === 0) return;

		await Promise.all(
			sections.map((sectionId) =>
				this._restoreSection(sectionId, saved !== null),
			),
		);
	}

	async _restoreSection(sectionId: HomeSectionId, savedExplicitly = false) {
		if (this._destroyed || this._interactedSections.has(sectionId)) return;
		const elt = this._sectionElement(sectionId);
		const component = this.getComponent(elt);
		if (!component || component.active) return;

		const widgetName = HOME_SECTIONS[sectionId];
		const toggle = this._sectionToggle(sectionId, component);
		const target = component.elt.querySelector<HTMLElement>(
			`[data-widget='${widgetName}']`,
		);
		const loadingTrigger =
			toggle && target?.hasAttribute("lp-load")
				? this._setLoadingTrigger(toggle, component, widgetName)
				: null;

		this._restoringSections.add(sectionId);
		try {
			const widget = await component.loadWidget(widgetName);
			if (
				!widget ||
				this._destroyed ||
				!this._restoringSections.has(sectionId) ||
				this._interactedSections.has(sectionId) ||
				component.active ||
				!this._canRestoreWidget(sectionId, widget, savedExplicitly)
			) {
				return;
			}

			await widget.prereconcile?.();
			await component.prepareRender(true);
			if (
				this._destroyed ||
				!this._restoringSections.has(sectionId) ||
				this._interactedSections.has(sectionId) ||
				component.active
			) {
				return;
			}

			await withTransition(
				() => {
					if (
						this._destroyed ||
						!this._restoringSections.has(sectionId) ||
						this._interactedSections.has(sectionId) ||
						component.active
					) {
						return;
					}
					this._suppressSectionPersist = true;
					try {
						component.active = widget;
						widget.enable();
						component.render(true);
					} finally {
						this._suppressSectionPersist = false;
					}
				},
				{ label: `home:restore-${sectionId}` },
			);
		} finally {
			this._restoringSections.delete(sectionId);
			this._clearLoadingTrigger(loadingTrigger);
		}
	}

	renderComponent(trigger?: HTMLElement | null) {
		const attribute =
			trigger?.getAttribute("lp-show") ||
			trigger?.getAttribute("lp-close") ||
			"";
		const componentId = parseTargetSpec(attribute)?.componentId;
		if (isHomeSectionId(componentId)) {
			this._interactedSections.add(componentId);
			this._restoringSections.delete(componentId);
		}
		return super.renderComponent(trigger);
	}

	syncHomeSectionState(
		component?: { elt?: HTMLElement; name?: string } | null,
	) {
		const sectionId = component?.name || component?.elt?.id;
		if (!isHomeSectionId(sectionId)) return;
		const resolved =
			(component && "active" in component
				? (component as ViewComponent)
				: null) ??
			this.components[sectionId] ??
			null;
		const isOpen = this._isSectionListOpen(sectionId, resolved);
		const toggle = this._sectionToggle(sectionId, resolved);
		toggle?.setAttribute("aria-expanded", isOpen ? "true" : "false");
		if (isOpen) this._openSections.add(sectionId);
		else this._openSections.delete(sectionId);
		if (sectionId === "notes") {
			this.syncNotesIndicator({ markSeen: isOpen });
		}
	}

	syncNotesIndicator({ markSeen = false }: { markSeen?: boolean } = {}) {
		const list = this._sectionElement("notes")?.querySelector<HTMLElement>(
			"[data-widget='HomeActivityList']",
		);
		const indicator = this.elt?.querySelector<HTMLElement>(
			"[data-role='notes-indicator']",
		);
		const countElt = this.elt?.querySelector<HTMLElement>(
			"[data-role='notes-count']",
		);
		const dotElt = this.elt?.querySelector<HTMLElement>(
			"[data-role='notes-unread-dot']",
		);
		if (!list || !indicator || !countElt) return;

		const items = Array.from(
			list.querySelectorAll<HTMLElement>("li:not([data-role='empty'])"),
		);
		const count = items.length;
		const latestKey = items[0]?.dataset.key || "";

		countElt.textContent = String(count);
		indicator.hidden = count === 0;

		if (!dotElt) return;
		if (count === 0) {
			dotElt.hidden = true;
			return;
		}
		if (markSeen) {
			if (latestKey) {
				localStore.setJSON(this._notesSeenStorageKey, latestKey);
			}
			dotElt.hidden = true;
			return;
		}
		const seenKey = localStore.getJSON(this._notesSeenStorageKey);
		dotElt.hidden = Boolean(latestKey && seenKey === latestKey);
	}

	_click(e?: MouseEvent) {
		const target = e?.target;
		if (e && target instanceof Element) {
			const dismissStarter = target.closest<HTMLButtonElement>(
				"[data-role='dismiss-starter-welcome']",
			);
			if (dismissStarter) {
				e.preventDefault();
				void this._dismissStarterWelcome(dismissStarter);
				return;
			}
			const planChip = target.closest<HTMLButtonElement>(
				"[data-role='starter-plan-prompt']",
			);
			if (planChip) {
				e.preventDefault();
				const promptText = planChip.dataset.prompt || "";
				if (promptText) void this._openStarterPlanPrompt(promptText);
				return;
			}
			const openAutomation = target.closest<HTMLButtonElement>(
				"[data-role='starter-open-automation']",
			);
			if (openAutomation) {
				e.preventDefault();
				const automationKey = openAutomation.dataset.automationKey || "";
				if (automationKey) void this._openStarterAutomation(automationKey);
				return;
			}
		}
		if (
			e &&
			target instanceof Element &&
			target.closest(
				"[data-role='dismiss-task-feedback'], [data-role='dismiss-page-feedback']",
			)
		) {
			e.preventDefault();
			const isPage = Boolean(
				target.closest("[data-role='dismiss-page-feedback']"),
			);
			const role = isPage ? "page-feedback" : "task-feedback";
			const feedback = this.elt?.querySelector?.<HTMLElement>(
				`[data-role='${role}']`,
			);
			if (feedback) {
				void withTransition(
					() => {
						feedback.dataset.visible = "false";
					},
					{ label: `home:dismiss-${role}` },
				);
			}
			return;
		}
		super._click(e);
	}

	async _dismissStarterWelcome(button: HTMLButtonElement) {
		if (button.disabled) return;
		const route = button.dataset.route;
		const section = this.elt?.querySelector<HTMLElement>(
			"[data-role='starter-welcome']",
		);
		button.disabled = true;
		try {
			const response = route ? await request.post(route) : { ok: true };
			if (response && response.ok === false) {
				button.disabled = false;
				return;
			}
			if (section) {
				await withTransition(
					() => {
						section.remove();
					},
					{ label: "home:dismiss-starter-welcome" },
				);
			}
		} catch {
			button.disabled = false;
		}
	}

	async promoteNote(kind: "task" | "page" | "ai", rawBody: string) {
		const { title, description, fullText } = splitNoteForPromotion(rawBody);
		if (!fullText) return;

		if (kind === "ai") {
			await this._openStarterPlanPrompt(fullText);
			this._sectionElement("tools")?.scrollIntoView?.({
				block: "nearest",
				behavior: "smooth",
			});
			return;
		}

		const sectionId = kind === "task" ? "tasks" : "pages";
		const widgetName = kind === "task" ? "CreateUserTask" : "CreatePage";
		const sectionElt = this._sectionElement(sectionId);
		if (!sectionElt) return;
		const component = this.getComponent(sectionElt);
		const createTrigger = sectionElt.querySelector<HTMLElement>(
			`button[lp-show='${sectionId}:${widgetName}']`,
		);
		if (component?.active?.name !== widgetName && createTrigger) {
			await this.renderComponent(createTrigger);
		}
		const form = sectionElt.querySelector<HTMLFormElement>(
			`form[data-widget='${widgetName}']`,
		);
		if (!form) return;

		const nameInput =
			form.querySelector<HTMLInputElement>("input[name='name']");
		if (nameInput) {
			nameInput.value = title;
			nameInput.dispatchEvent(new Event("input", { bubbles: true }));
		}
		const descInput = form.querySelector<HTMLTextAreaElement>(
			"textarea[name='description']",
		);
		if (descInput) {
			descInput.value = description;
			descInput.dispatchEvent(new Event("input", { bubbles: true }));
		}
		sectionElt.scrollIntoView?.({ block: "nearest", behavior: "smooth" });
		if (nameInput) {
			nameInput.focus();
			const end = nameInput.value.length;
			nameInput.setSelectionRange?.(end, end);
		}
	}

	async _openStarterPlanPrompt(promptText: string) {
		const toolsElt = this._sectionElement("tools");
		if (!toolsElt) return;
		const component = this.getComponent(toolsElt);
		const createTrigger = toolsElt.querySelector<HTMLElement>(
			"button[lp-show='tools:CreateToolReport']",
		);
		if (component?.active?.name !== "CreateToolReport" && createTrigger) {
			await this.renderComponent(createTrigger);
		}
		const widget = (component?.activeWidget ??
			component?.widgets?.CreateToolReport) as
			| (LoadedWidget & { prefillPrompt?: (text: string) => void })
			| undefined;
		if (widget && typeof widget.prefillPrompt === "function") {
			widget.prefillPrompt(promptText);
		} else {
			const textarea = toolsElt.querySelector<HTMLTextAreaElement>(
				"[data-widget='CreateToolReport'] textarea[name='instructions']",
			);
			if (textarea) {
				textarea.value = promptText;
				textarea.dispatchEvent(new Event("input", { bubbles: true }));
				textarea.focus();
			}
		}
	}

	async _openStarterAutomation(automationKey: string) {
		const automationsElt = this._sectionElement("automations");
		if (!automationsElt) return;
		const component = this.getComponent(automationsElt);
		if (!this._isSectionListOpen("automations", component)) {
			const listTrigger = this._sectionToggle("automations", component);
			if (listTrigger) {
				await this.renderComponent(listTrigger);
			}
		}
		const items = Array.from(
			automationsElt.querySelectorAll<HTMLElement>(
				"[data-role='automation-item']",
			),
		);
		const match = items.find(
			(item) => item.dataset.automationKey === automationKey,
		);
		const playButton = match?.querySelector<HTMLButtonElement>(
			"[data-role='automation-play']",
		);
		if (playButton) {
			playButton.scrollIntoView?.({ block: "nearest", behavior: "smooth" });
			playButton.click();
		}
	}

	_setStarredCount(count: number) {
		const safeCount = Math.max(0, count);
		const countElt = this.elt?.querySelector?.<HTMLElement>(
			"[data-role='starred-count']",
		);
		if (countElt) countElt.textContent = String(safeCount);

		const toggle = this._sectionToggle("starred");
		if (toggle) {
			toggle.classList.toggle("opacity-50", safeCount === 0);
			toggle.classList.toggle("pointer-events-none", safeCount === 0);
		}
		if (safeCount === 0) {
			const starredComponent = this.components.starred;
			if (starredComponent?.active?.name === "StarredList") {
				starredComponent.active = null;
			}
			const list = this._sectionElement(
				"starred",
			)?.querySelector?.<HTMLElement>("[data-widget='StarredList']");
			if (list) list.dataset.visible = "false";
			const wasOpen = this._openSections.has("starred");
			this.syncHomeSectionState(starredComponent);
			if (!this._suppressSectionPersist && wasOpen) {
				this._persistOpenSections();
			}
		}
	}

	_adjustStarredCount(delta: number) {
		const countElt = this.elt?.querySelector?.<HTMLElement>(
			"[data-role='starred-count']",
		);
		if (!countElt) return;
		const current = Number.parseInt(countElt.textContent?.trim() || "0", 10);
		if (Number.isNaN(current)) return;
		this._setStarredCount(current + delta);
	}

	onComponentRendered(component: ViewComponent) {
		const sectionId = component.name;
		if (!isHomeSectionId(sectionId)) return;

		if (sectionId === "tasks" && component.active?.name === "CreateUserTask") {
			const feedback = component.elt.querySelector<HTMLElement>(
				"[data-role='task-feedback']",
			);
			if (feedback) feedback.dataset.visible = "false";
		}
		if (sectionId === "pages" && component.active?.name === "CreatePage") {
			const feedback = component.elt.querySelector<HTMLElement>(
				"[data-role='page-feedback']",
			);
			if (feedback) feedback.dataset.visible = "false";
		}

		const wasOpen = this._openSections.has(sectionId);
		this.syncHomeSectionState(component);
		const isOpen = this._openSections.has(sectionId);

		if (!this._suppressSectionPersist && isOpen !== wasOpen) {
			this._persistOpenSections();
		}
	}

	async reconcilePollingSubscriptions() {
		await super.reconcilePollingSubscriptions();
		this._syncHomePollingSubscriptions();
	}

	_syncHomePollingSubscriptions() {
		if (!this.PollingCoordinator) return;
		type HomePollChannel = (typeof HOME_CHANNELS)[keyof typeof HOME_CHANNELS];
		const loadedByChannel = new Map<
			HomePollChannel,
			Array<{ component: ViewComponent; widget: LoadedWidget }>
		>();
		for (const component of Object.values(this.components)) {
			for (const widget of Object.values(component.widgets)) {
				const channel =
					widget && HOME_CHANNELS[widget.name as keyof typeof HOME_CHANNELS];
				if (!widget?.loaded || !channel) continue;
				const entries = loadedByChannel.get(channel) ?? [];
				entries.push({ component, widget });
				loadedByChannel.set(channel, entries);
			}
		}
		const loaded = new Set<string>();
		for (const [channel, entries] of loadedByChannel) {
			const id = `home:channel:${channel}`;
			loaded.add(id);
			if (this._homePollUnsubscribers.has(id)) continue;
			const initialRevision =
				entries.find(({ widget }) => widget.target?.dataset.pollRevision)
					?.widget.target?.dataset.pollRevision ?? null;
			const unsubscribe = this.PollingCoordinator.subscribe(
				{
					id,
					type: "channel",
					channel,
					revision: initialRevision,
				},
				{
					mode: "foreground",
					initial: "scheduled",
					onResult: async (result) => {
						if (result.status !== "changed") return;
						let refreshed = false;
						for (const comp of Object.values(this.components)) {
							for (const w of Object.values(comp.widgets)) {
								if (
									!w?.loaded ||
									HOME_CHANNELS[w.name as keyof typeof HOME_CHANNELS] !==
										channel
								) {
									continue;
								}
								if (await this._refreshHomeWidget(comp, w)) {
									refreshed = true;
								}
							}
						}
						return refreshed;
					},
				},
			);
			this._homePollUnsubscribers.set(id, unsubscribe);
		}
		for (const [id, unsubscribe] of this._homePollUnsubscribers) {
			if (loaded.has(id)) continue;
			unsubscribe?.();
			this._homePollUnsubscribers.delete(id);
		}
	}

	_widgetRefreshLifecycle(widget: LoadedWidget): QueryLifecycle {
		const own = (widget as { _refreshLifecycle?: QueryLifecycle })
			._refreshLifecycle;
		if (
			own &&
			typeof own.begin === "function" &&
			typeof own.isCurrent === "function"
		) {
			return own;
		}
		let lifecycle = this._widgetRefreshLifecycles.get(widget);
		if (!lifecycle) {
			lifecycle = new QueryLifecycle();
			this._widgetRefreshLifecycles.set(widget, lifecycle);
		}
		return lifecycle;
	}

	async _prepareHomeWidgetRefresh(
		component: ViewComponent,
		widget: LoadedWidget,
	) {
		if (!widget?.loaded || !widget.route) return null;
		const route = widget.route;
		const lifecycle = this._widgetRefreshLifecycle(widget);
		const token = lifecycle.begin(route);
		if (!token) return null;
		const response = await this.load(
			component,
			route,
			token.signal ? { signal: token.signal } : {},
		);
		if (
			this._destroyed ||
			token.signal?.aborted ||
			!lifecycle.isCurrent(token, widget.route) ||
			!response ||
			response.updated === false
		) {
			return null;
		}
		const commit = widget.prepareRefresh
			? await widget.prepareRefresh(response)
			: () => widget.refresh?.(response);
		if (
			this._destroyed ||
			token.signal?.aborted ||
			!lifecycle.isCurrent(token, widget.route) ||
			!commit
		) {
			return null;
		}
		return () => {
			if (
				this._destroyed ||
				token.signal?.aborted ||
				!lifecycle.isCurrent(token, widget.route)
			) {
				return;
			}
			if (typeof commit === "function") commit();
			if (response.pollChannel && widget.target) {
				widget.target.dataset.pollChannel = response.pollChannel;
			}
			if (response.pollRevision && widget.target) {
				widget.target.dataset.pollRevision = response.pollRevision;
			}
		};
	}

	async _refreshHomeWidget(component: ViewComponent, widget: LoadedWidget) {
		const commit = await this._prepareHomeWidgetRefresh(component, widget);
		if (!commit) return false;
		await withTransition(commit, { label: `home:refresh-${widget.name}` });
		return true;
	}

	async refreshSupplementalCollections(changes: ReconcileChange[] = []) {
		if (changes.some(({ type }) => type === "star" || type === "unstar")) {
			await this._refreshStarred();
		}
		if (changes.some(({ type }) => type === "delete")) this._hideEmptyLists();
	}

	async refreshToolReports() {
		const toolsComponent = this.getComponent(document.getElementById("tools"));
		if (!toolsComponent) return;
		const toolsWidget = toolsComponent.widgets.ToolReportList;
		if (toolsWidget?.loaded) {
			await this._refreshHomeWidget(toolsComponent, toolsWidget);
		}
	}

	async refreshAutomations() {
		const automationsComponent = this.getComponent(
			document.getElementById("automations"),
		);
		if (!automationsComponent) return;
		const automationsWidget = automationsComponent.widgets.AutomationList;
		if (automationsWidget?.loaded) {
			await this._refreshHomeWidget(automationsComponent, automationsWidget);
		}
	}

	async _refreshStarred() {
		const starredComponent = this.getComponent(
			document.getElementById("starred"),
		);
		if (!starredComponent) return;

		const existingWidget = starredComponent.widgets.StarredList;
		if (existingWidget?.loaded) {
			this._syncHomePollingSubscriptions();
			return;
		}
		const widget =
			existingWidget || (await starredComponent.loadWidget("StarredList"));
		if (!widget) return;

		const commit = existingWidget
			? await this._prepareHomeWidgetRefresh(starredComponent, widget)
			: null;
		await starredComponent.prepareRender(true);
		await withTransition(
			() => {
				if (commit) commit();
				if (starredComponent.active === widget) {
					if (!this._canRestoreWidget("starred", widget)) {
						this._setStarredCount(0);
					} else {
						this._suppressSectionPersist = true;
						try {
							starredComponent.render(true);
						} finally {
							this._suppressSectionPersist = false;
						}
					}
				}
			},
			{ label: "home:refresh-starred" },
		);
		this._syncHomePollingSubscriptions();
	}

	_hideEmptyLists() {
		for (const component of Object.values(this.components)) {
			let hidAny = false;
			for (const widget of Object.values(component.widgets)) {
				const target = widget?.target;
				if (
					target?.tagName === "UL" &&
					target.dataset.persistent !== "true" &&
					target.querySelectorAll("li:not([data-role='empty'])").length === 0
				) {
					if (
						widget.name === "HomeActivityList" &&
						"ensureEmptyState" in widget &&
						typeof widget.ensureEmptyState === "function"
					) {
						widget.ensureEmptyState();
					}
					widget.disable?.(false);
					widget.visible = false;
					target.dataset.visible = "false";
					if (component.active === widget) {
						component.active = null;
						component.elt.dataset.open = "false";
					}
					hidAny = true;
				}
			}
			if (hidAny) {
				const sectionId = component.name;
				const wasOpen =
					isHomeSectionId(sectionId) && this._openSections.has(sectionId);
				this.syncHomeSectionState(component);
				if (!this._suppressSectionPersist && wasOpen) {
					this._persistOpenSections();
				}
			}
		}
		this.syncNotesIndicator({ markSeen: this._isSectionListOpen("notes") });
	}

	destroy() {
		for (const unsubscribe of this._homePollUnsubscribers.values()) {
			unsubscribe?.();
		}
		this._homePollUnsubscribers.clear();
		for (const lifecycle of this._widgetRefreshLifecycles.values()) {
			lifecycle.destroy();
		}
		this._widgetRefreshLifecycles.clear();
		this._openSections.clear();
		this._restoringSections.clear();
		this._interactedSections.clear();
		super.destroy();
	}
}
