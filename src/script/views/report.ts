import type { SelectBox } from "../elements/combobox/index.ts";
import type { FormController } from "../forms/controller.ts";
import { STYLES } from "../generated/styles.mjs";
import { createIcon, setIcon } from "../shared/icons.ts";
import { createModalDialog } from "../shared/modalShell.ts";
import { request } from "../shared/request.ts";
import { withTransition } from "../shared/transitions.ts";
import type { DeferredOperationStatus } from "../types/api.d.ts";
import { startInlineRename } from "../widgets/inlineRename.ts";
import type { SubcomponentEvent } from "./base/component.ts";
import Entity from "./base/entity.ts";
import type { ViewRoot } from "./base/shell.ts";

const REPORT_FORM_SELECTOR =
	"[data-role='run-report-form'], [data-role='retry-report-form'], [data-role='revise-report-form']";

interface ReportExecution {
	notification?: string;
	deferred?: boolean;
	operation?: string;
}

export default class Report extends Entity {
	declare RunReportForm?: FormController;
	declare ReviseReportForm?: FormController;
	declare _runningReport?: boolean;
	declare _revisingReport?: boolean;
	declare _rerunningReport?: boolean;
	declare _reportFormsReady?: boolean;
	declare _reportReloadScheduled?: boolean;
	declare _reportFormsPromise?: Promise<this | null> | null;
	declare _reportFormBootstrap?: ((event: SubmitEvent) => void) | null;

	constructor(node: ViewRoot) {
		super(node);
		this._defaultTabId = node.dataset?.defaultTab || "plan";
	}

	_tabStorageKey() {
		return `${this.hash || this.key || "report"}-${this._defaultTabId}-active`;
	}

	_initialTabId() {
		const queryTab = this.querySlug(this.queryParam("tab"));
		if (queryTab) return queryTab;
		if (this.queryParam("schema_page")) return "plan";
		const stored =
			typeof localStorage !== "undefined"
				? localStorage.getItem(this._tabStorageKey())
				: null;
		return stored || this._defaultTabId;
	}

	_tabChange(event: SubcomponentEvent) {
		const { subcomponent } = event.detail;
		if (subcomponent.elt.dataset.tab !== "true") return;
		if (typeof localStorage !== "undefined") {
			localStorage.setItem(this._tabStorageKey(), subcomponent.name);
		}
	}

	async _renderLayout() {
		if (!this.tabsCard) {
			return { activeTabId: null, layoutChanged: false, result: null };
		}
		return await super._renderLayout();
	}

	async init() {
		await super.init();
		this._normalizeAnswerLinks();
		this._receiveDeferredOperation = this._receiveDeferredOperation.bind(this);
		window.addEventListener(
			"deferred-operation",
			this._receiveDeferredOperation,
		);
		const hasForms = this.elt.querySelector(REPORT_FORM_SELECTOR);
		if (hasForms) {
			this._installReportFormBootstrap();
			try {
				await this.ensureReportForms();
			} catch (error) {
				this.reportStartupError(error, hasForms, "report-forms");
			}
		}
	}

	_normalizeAnswerLinks() {
		const container = this.elt.querySelector(
			"[data-role='report-answer-html']",
		);
		if (!container || !window.location?.origin) return;
		for (const link of container.querySelectorAll<HTMLAnchorElement>(
			"a[href]",
		)) {
			const rawHref = link.getAttribute("href")?.trim();
			if (!rawHref) continue;
			try {
				const parsed = new URL(rawHref, window.location.href);
				if (parsed.origin !== window.location.origin) continue;
				if (/^[a-z][a-z0-9+.-]*:/i.test(rawHref) || rawHref.startsWith("//")) {
					link.setAttribute(
						"href",
						`${parsed.pathname}${parsed.search}${parsed.hash}` || "/",
					);
				}
				link.removeAttribute("target");
				link.removeAttribute("rel");
			} catch {
				// Leave malformed URLs untouched.
			}
		}
	}

	ensureReportForms(): Promise<this | null> {
		if (this._reportFormsReady) return Promise.resolve(this);
		if (this._reportFormsPromise) return this._reportFormsPromise;

		const pending = import("../forms/controller.ts")
			.then(async ({ FormController }) => {
				if (this._destroyed) return null;
				await Promise.all([
					this._initRunReportForm(FormController),
					this._initReviseReportForm(FormController),
				]);
				if (this._destroyed) return null;
				this._reportFormsReady = true;
				this._removeReportFormBootstrap();
				return this;
			})
			.catch((error) => {
				if (this._reportFormsPromise === pending) {
					this._reportFormsPromise = null;
				}
				throw error;
			});
		this._reportFormsPromise = pending;
		return pending;
	}

	_installReportFormBootstrap() {
		if (this._reportFormBootstrap) return;
		this._reportFormBootstrap = (event) => {
			const form = event.target as HTMLFormElement | null;
			if (!form?.matches?.(REPORT_FORM_SELECTOR) || this._reportFormsReady)
				return;
			event.preventDefault();
			event.stopImmediatePropagation?.();
			const submitter = event.submitter as HTMLElement | null;
			void this.runColdAction(
				form,
				() => this.ensureReportForms(),
				() => {
					if (!this._destroyed && form.isConnected) {
						form.requestSubmit(submitter || undefined);
					}
				},
				submitter || form,
			);
		};
		this.elt.addEventListener?.("submit", this._reportFormBootstrap, true);
	}

	_removeReportFormBootstrap() {
		if (!this._reportFormBootstrap) return;
		this.elt.removeEventListener?.("submit", this._reportFormBootstrap, true);
		this._reportFormBootstrap = null;
	}

	async _initRunReportForm(Controller: typeof FormController) {
		const target = this.elt.querySelector<HTMLFormElement>(
			"[data-role='run-report-form'], [data-role='retry-report-form']",
		);
		if (!target) return;
		const retrying = target.dataset.role === "retry-report-form";

		this.RunReportForm = new Controller({
			target,
			view: this,
			mountFooter: false,
			messages: {
				submit: retrying ? "Retry Proposal" : "Execute Proposal",
				submitting: retrying ? "Starting Retry" : "Starting Execution",
				submitted: retrying ? "Retry Started" : "Execution Started",
			},
			icon: "run.active",
		});
		await this.RunReportForm.init();
		target.addEventListener("submit", this._runReport.bind(this));
	}

	async _initReviseReportForm(Controller: typeof FormController) {
		const target = this.elt.querySelector<HTMLFormElement>(
			"[data-role='revise-report-form']",
		);
		if (!target) return;

		this.ReviseReportForm = new Controller({
			target,
			view: this,
			mountFooter: false,
			messages: {
				submit: target.dataset.submit || "Revise Plan",
				submitting: target.dataset.submitting || "Revising Plan",
				submitted: target.dataset.submitted || "Revision Started",
			},
			icon: target.dataset.icon || "generate",
		});
		await this.ReviseReportForm.init();
		target.addEventListener("keydown", (event: KeyboardEvent) => {
			if (
				event.target instanceof Element &&
				event.target.tagName === "TEXTAREA" &&
				(event.metaKey || event.ctrlKey) &&
				!event.altKey &&
				event.key === "Enter"
			) {
				event.preventDefault();
				target.requestSubmit();
			}
		});
		target.addEventListener("submit", this._reviseReport.bind(this));
	}

	_click(event?: MouseEvent) {
		const target = event?.target as Element | null | undefined;
		const reportAction = target?.closest?.<HTMLElement>("[data-report-action]");
		if (
			event &&
			reportAction?.dataset.reportAction &&
			this.elt.contains(reportAction)
		) {
			const action = reportAction.dataset.reportAction;
			event.preventDefault();
			event.stopPropagation();
			if (action === "rename") {
				this.startRename();
				return;
			}
			if (action === "rerun") {
				void this._rerunReport();
				return;
			}
			if (action === "save-as-automation") {
				void this._openSaveAsAutomationModal();
				return;
			}
		}

		const skipButton = target?.closest?.<HTMLButtonElement>(
			"[data-role='skip-action']",
		);
		if (event && skipButton && this.elt.contains(skipButton)) {
			event.preventDefault();
			event.stopPropagation();
			this._toggleActionSkip(skipButton);
			return;
		}

		const expandButton = target?.closest?.<HTMLButtonElement>("[lp-expand]");
		if (event && expandButton && this.elt.contains(expandButton)) {
			event.preventDefault();
			event.stopPropagation();
			this._toggleAccordion(expandButton);
			return;
		}

		super._click(event);
	}

	startRename() {
		if (this.elt.dataset.canRename !== "true") return;
		startInlineRename({
			anchor: this.elt.querySelector<HTMLElement>(
				"[data-nav='view'] [data-menu-anchor]",
			),
			ariaLabel: "Plan name",
			maxLength: 120,
			normalize: (value) => value.replace(/\s+/g, " ").trim(),
			onSave: async (nextName, { titleSpan }) => {
				const route = this.elt.dataset.renameRoute;
				if (!route) return;
				const response = await request.post<{
					name?: string;
					fingerprint?: string;
				}>(route, { name: nextName });
				if (response?.ok) {
					const savedName = response.name || nextName;
					titleSpan.textContent = savedName;
					document.title = savedName;
					if (response.fingerprint) {
						this.elt.dataset.fingerprint = response.fingerprint;
					}
					this._showRenameError(null);
				} else {
					this._showRenameError(response?.error || "Could not rename plan.");
					if (response?.reload) {
						window.location.reload();
					}
				}
			},
		});
	}

	_showRenameError(message: string | null) {
		const container = this.elt.querySelector<HTMLElement>(
			"[data-role='report-banners']",
		);
		if (!container) return;
		const existing = container.querySelector<HTMLElement>(
			"[data-role='report-rename-error']",
		);
		if (!message) {
			existing?.remove();
			return;
		}
		const banner = existing || document.createElement("div");
		banner.dataset.role = "report-rename-error";
		banner.dataset.kind = "error";
		banner.dataset.visible = "true";
		banner.setAttribute("role", "alert");
		banner.className = STYLES.message;
		banner.textContent = message;
		if (!existing) container.prepend(banner);
	}

	async _submitReportAction(
		event: SubmitEvent,
		{
			busyKey,
			formWidget,
			fallbackError,
			statusValue,
			statusMessage,
			reloadOnError = false,
		}: {
			busyKey: "_runningReport" | "_revisingReport";
			formWidget?: FormController;
			fallbackError: string;
			statusValue: "running" | "revising";
			statusMessage: string;
			reloadOnError?: boolean;
		},
	) {
		event.preventDefault();
		event.stopPropagation();
		if (this[busyKey]) return;

		const form = event.currentTarget as HTMLFormElement | null;
		if (!form) return;
		this[busyKey] = true;
		const data = new FormData(form);
		data.append("operation-id", this.operationId());
		formWidget?.submitting();

		const response = await request.post<ReportExecution>(form.action, data);
		this[busyKey] = false;
		if (!response?.ok) {
			formWidget?.showError(response?.error || fallbackError);
			if (reloadOnError && response?.reload) {
				if (formWidget?.submitButton) {
					formWidget.submitButton.disabled = true;
				}
				window.setTimeout(() => window.location.reload(), 1000);
			}
			return;
		}

		if (response.notification) {
			const notifications = await this.ensureNotifications();
			notifications?.upsertNotification?.(response.notification);
		}
		formWidget?.success();
		if (response.deferred) {
			const operationsPromise = this.ensureDeferredOperations();
			await this._showDeferredReportStatus(statusValue, statusMessage);
			const operations = await operationsPromise;
			if (response.operation)
				operations?.track(response.operation, { node: this.elt });
			return;
		}
		window.setTimeout(() => window.location.reload(), 250);
	}

	_runReport(event: SubmitEvent) {
		return this._submitReportAction(event, {
			busyKey: "_runningReport",
			formWidget: this.RunReportForm,
			fallbackError: "This report could not be run.",
			statusValue: "running",
			statusMessage: "Saving report changes...",
			reloadOnError: true,
		});
	}

	_reviseReport(event: SubmitEvent) {
		return this._submitReportAction(event, {
			busyKey: "_revisingReport",
			formWidget: this.ReviseReportForm,
			fallbackError: "This report could not be revised.",
			statusValue: "revising",
			statusMessage: "Revising report...",
		});
	}

	async _showDeferredReportStatus(
		statusValue: "running" | "revising",
		message: string,
	) {
		const container =
			this.elt.querySelector<HTMLElement>("[data-role='report-banners']") ||
			this.elt.querySelector<HTMLElement>("#layout");
		if (!container) return;

		let status: HTMLElement | null = null;
		await withTransition(
			() => {
				this.elt.dataset.pending = "true";
				this.elt.dataset.status = statusValue;
				this.elt.dataset.canRename = "false";
				const renameAction = this.elt.querySelector<HTMLElement>(
					"[data-report-action='rename']",
				);
				if (renameAction) renameAction.dataset.visible = "false";

				for (const form of this.elt.querySelectorAll<HTMLElement>(
					REPORT_FORM_SELECTOR,
				)) {
					form.hidden = true;
					form.dataset.visible = "false";
				}

				status = this.elt.querySelector<HTMLElement>(
					"[data-role='report-status']",
				);
				if (!status) {
					status = document.createElement("div");
					status.dataset.role = "report-status";
					status.className = `${STYLES.card.primary} scroll-mt-20 flex flex-col gap-2 p-4 max-sm:rounded-lg max-sm:border sm:px-6`;

					const heading = document.createElement("h2");
					heading.className = "text-base font-semibold text-base-dark";
					heading.textContent = "Status";

					const note = document.createElement("p");
					note.dataset.role = "report-status-note";
					note.className = "flex items-center gap-1.5 text-base-dark";
					status.append(heading, note);
					container.prepend(status);
				} else if (status.parentElement !== container) {
					container.prepend(status);
				}

				const note =
					status.querySelector<HTMLElement>(
						"[data-role='report-status-note']",
					) || status;
				if (note !== status) {
					note.className = "flex items-center gap-1.5 text-base-dark";
				}
				const spinner = createIcon("spinner", "icon-sm shrink-0");
				spinner.setAttribute("aria-hidden", "true");
				const text = document.createElement("span");
				text.textContent = message;
				note.replaceChildren(spinner, text);

				let progress = status.querySelector<HTMLElement>(
					"[data-role='deferred-progress']",
				);
				if (!progress) {
					progress = document.createElement("p");
					progress.dataset.role = "deferred-progress";
					progress.className = "text-sm text-base-medium";
					progress.setAttribute("aria-live", "polite");
					const phase = document.createElement("span");
					phase.dataset.role = "deferred-phase";
					phase.textContent = "Waiting to start";
					const separator = document.createElement("span");
					separator.setAttribute("aria-hidden", "true");
					separator.textContent = " · ";
					const elapsed = document.createElement("span");
					elapsed.dataset.role = "deferred-elapsed";
					elapsed.textContent = "just now";
					progress.append(phase, separator, elapsed);
					status.append(progress);
				}
			},
			{ label: "report:show-deferred-status" },
		);

		if (status) {
			const banner = status as HTMLElement;
			const reducedMotion =
				typeof window !== "undefined" &&
				typeof window.matchMedia === "function" &&
				window.matchMedia("(prefers-reduced-motion: reduce)").matches;
			banner.scrollIntoView?.({
				behavior: reducedMotion ? "auto" : "smooth",
				block: "start",
			});
		}
	}

	_receiveDeferredOperation(event: CustomEvent<DeferredOperationStatus>) {
		const status = event.detail;
		if (!status?.terminal || status.key !== this.elt.dataset.operation) return;
		this._reloadReport();
	}

	_reloadReport(delay = 0) {
		if (this._reportReloadScheduled) return;
		this._reportReloadScheduled = true;
		window.setTimeout(() => window.location.reload(), delay);
	}

	destroy() {
		this._removeReportFormBootstrap();
		window.removeEventListener(
			"deferred-operation",
			this._receiveDeferredOperation,
		);
		this.RunReportForm?.destroy?.();
		this.ReviseReportForm?.destroy?.();
		super.destroy();
	}

	async _toggleActionSkip(button: HTMLButtonElement) {
		const route = button.dataset.route;
		if (button.disabled || !route) return;

		button.disabled = true;
		const actionIndexes = (
			button.closest<HTMLElement>("[data-action-indexes]")?.dataset
				.actionIndexes || ""
		)
			.split(",")
			.map((value) => Number(value))
			.filter(Boolean);
		const includeDependencies =
			button.closest<HTMLElement>("[data-skip-dependencies]")?.dataset
				.skipDependencies !== "false";
		const response = await request.post<{ skipped: number[] }>(route, {
			action_indexes: actionIndexes,
			include_dependencies: includeDependencies,
		});
		button.disabled = false;
		if (!response?.ok) return;

		const skipped = new Set(response.skipped || []);
		await withTransition(
			() => {
				this.elt
					.querySelectorAll<HTMLElement>("[data-action-index]")
					.forEach((item) => {
						this._setActionSkipped(
							item,
							skipped.has(Number(item.dataset.actionIndex)),
						);
					});
				this.elt
					.querySelectorAll<HTMLElement>("[data-schema-action-index]")
					.forEach((impact) => {
						const isSkipped = skipped.has(
							Number(impact.dataset.schemaActionIndex),
						);
						const skippedMessage = impact.querySelector<HTMLElement>(
							"[data-role='schema-impact-skipped']",
						);
						const details = impact.querySelector<HTMLElement>(
							"[data-role='schema-impact-details']",
						);
						if (skippedMessage)
							skippedMessage.dataset.visible = isSkipped ? "true" : "false";
						if (details) details.dataset.visible = isSkipped ? "false" : "true";
					});
			},
			{ label: "report:toggle-skipped-actions" },
		);
	}

	_setActionSkipped(item: HTMLElement, skipped: boolean) {
		item.dataset.skipped = skipped ? "true" : "false";
		const label = item.querySelector<HTMLElement>(
			"[data-role='skipped-label']",
		);
		if (label) label.dataset.visible = item.dataset.skipped;

		const button = item.querySelector<HTMLButtonElement>(
			"[data-role='skip-action']",
		);
		if (!button) return;
		button.title = skipped ? "Restore action" : "Skip action";
		const kind = skipped ? button.dataset.restoreKind : button.dataset.skipKind;
		if (kind) button.dataset.kind = kind;
		button.setAttribute(
			"aria-label",
			`${button.title} ${item.dataset.actionIndex}`,
		);
		const icon = button.querySelector<HTMLElement>("[data-icon]");
		if (icon) {
			setIcon(
				icon,
				skipped ? button.dataset.restoreIcon : button.dataset.skipIcon,
			);
		}
	}

	_readReportInstructions(): string {
		const script = this.elt.querySelector<HTMLScriptElement>(
			"script[data-role='report-instructions-data']",
		);
		if (!script?.textContent) return "";
		try {
			const parsed = JSON.parse(script.textContent);
			return typeof parsed === "string" ? parsed : "";
		} catch {
			return "";
		}
	}

	_readReportScope(): {
		kind?: string;
		key?: string;
		name?: string;
	} | null {
		const raw = this.elt.dataset.reportScope;
		if (!raw) return null;
		try {
			const parsed = JSON.parse(raw);
			return parsed && typeof parsed === "object" ? parsed : null;
		} catch {
			return null;
		}
	}

	async _rerunReport() {
		if (this._rerunningReport) return;
		const route = this.elt.dataset.rerunRoute;
		if (!route) return;
		this._rerunningReport = true;
		const btn = this.elt.querySelector<HTMLButtonElement>(
			"[data-role='report-rerun-button']",
		);
		if (btn) btn.disabled = true;
		try {
			const formData = new FormData();
			formData.append("response_mode", "json");
			const response = await request.post<{
				ok?: boolean;
				report_url?: string;
				error?: string;
			}>(route, formData);
			if (response?.ok && response.report_url) {
				window.location.assign(response.report_url);
				return;
			}
			this._showRenameError(response?.error || "Could not re-run report.");
		} catch (error) {
			this._showRenameError(
				error instanceof Error ? error.message : "Could not re-run report.",
			);
		} finally {
			this._rerunningReport = false;
			if (btn) btn.disabled = false;
		}
	}

	async _openSaveAsAutomationModal() {
		const createRoute = this.elt.dataset.createAutomationRoute;
		if (!createRoute) return;
		const [
			{ formatTimeLabel, readTriggerValue, syncAutomationDynamicFields },
			{ initAutomationSelects },
		] = await Promise.all([
			import("../shared/automationForm.ts"),
			import("../shared/automationSelects.ts"),
		]);
		if (this._destroyed) return;
		const titleEl = this.elt.querySelector<HTMLElement>(
			"[data-nav='view'] [data-role='title']",
		);
		const rawTitle = (titleEl?.textContent || "Automation")
			.replace(/^AI:\s*/i, "")
			.trim()
			.slice(0, 100);
		const instructions = this._readReportInstructions();
		const scope = this._readReportScope();
		const bindableScope =
			scope?.key &&
			scope?.kind &&
			["filter", "page", "category", "project"].includes(scope.kind)
				? scope
				: null;
		const canCreate = this.elt.dataset.canCreateAi === "true";
		const canAuto = this.elt.dataset.canAutoExecute === "true";
		const emailAvailable = this.elt.dataset.emailAvailable === "true";
		const defaultMode =
			this.elt.dataset.reportOutputKind === "answer" || !canCreate
				? "answer_only"
				: this.elt.dataset.reportAutoExecute === "true" && canAuto
					? "auto_execute"
					: "review";

		const { modal, body, closeButton } = createModalDialog({
			title: "Save as Automation",
			widthClass: "max-w-lg",
			role: "save-as-automation-modal",
			bodyClass: "p-4 sm:p-6",
		});

		const form = document.createElement("form");
		form.className = "flex flex-col gap-4";
		form.dataset.role = "save-automation-form";

		const nameLabel = document.createElement("label");
		nameLabel.className = STYLES.label.column;
		const nameSpan = document.createElement("span");
		nameSpan.textContent = "Title";
		const nameInput = document.createElement("input");
		nameInput.type = "text";
		nameInput.name = "name";
		nameInput.maxLength = 100;
		nameInput.required = true;
		nameInput.value = rawTitle || "Saved Automation";
		nameInput.className = STYLES.input;
		nameLabel.append(nameSpan, nameInput);
		form.appendChild(nameLabel);

		const prefix = "save-auto-";
		const makeComboboxSelect = (
			name: string,
			role: string,
			placeholder: string,
			options: Array<[string, string]>,
			selectedValue: string,
		): { wrapper: HTMLDivElement; select: HTMLSelectElement } => {
			const wrapper = document.createElement("div");
			wrapper.className = STYLES.select.wrapper;
			wrapper.dataset.role = "automation-select";
			wrapper.setAttribute("lp-select", "");
			const select = document.createElement("select");
			select.name = name;
			select.dataset.kind = "default";
			select.dataset.multiple = "false";
			select.dataset.placeholder = placeholder;
			select.dataset.role = role;
			select.className = STYLES.select.default;
			for (const [val, text] of options) {
				const opt = document.createElement("option");
				opt.value = val;
				opt.textContent = text;
				if (val === selectedValue) opt.selected = true;
				select.appendChild(opt);
			}
			wrapper.append(select, createIcon("dropdown", STYLES.select.icon));
			return { wrapper, select };
		};

		const makeStyledCheckbox = (
			labelText: string,
			checked: boolean,
			role?: string,
			name?: string,
		): { wrap: HTMLLabelElement; input: HTMLInputElement } => {
			const wrap = document.createElement("label");
			wrap.className = `${STYLES.checkbox.label} cursor-pointer`;
			const boxWrap = document.createElement("div");
			boxWrap.className = STYLES.checkbox.container;
			const input = document.createElement("input");
			input.type = "checkbox";
			if (name) input.name = name;
			if (role) input.dataset.role = role;
			input.checked = checked;
			input.className = STYLES.checkbox.default;
			boxWrap.append(input, createIcon("check", STYLES.checkbox.icon));
			const span = document.createElement("span");
			span.className = "text-sm font-normal text-base-dark";
			span.textContent = labelText;
			wrap.append(boxWrap, span);
			return { wrap, input };
		};

		const scheduleRoot = document.createElement("div");
		scheduleRoot.className = STYLES.task.schedule.root;
		scheduleRoot.dataset.kind = "default";

		const triggerSection = document.createElement("div");
		triggerSection.className = "flex flex-col gap-2";
		const triggerHeading = document.createElement("span");
		triggerHeading.className = STYLES.label.default;
		triggerHeading.textContent = "Schedule";
		const triggerGroup = document.createElement("fieldset");
		triggerGroup.className = STYLES.task.schedule.seg;
		triggerGroup.dataset.role = `${prefix}trigger-group`;
		for (const [val, text] of [
			["manual", "Manual"],
			["daily", "Daily"],
			["weekly", "Weekly"],
			["monthly", "Monthly"],
		]) {
			const optLabel = document.createElement("label");
			optLabel.className = STYLES.task.schedule.segOption;
			const radio = document.createElement("input");
			radio.type = "radio";
			radio.name = `${prefix}trigger`;
			radio.value = val;
			radio.dataset.role = `${prefix}trigger`;
			radio.checked = val === "manual";
			radio.className = STYLES.task.schedule.srInput;
			const span = document.createElement("span");
			span.textContent = text;
			optLabel.append(radio, span);
			triggerGroup.appendChild(optLabel);
		}
		triggerSection.append(triggerHeading, triggerGroup);
		scheduleRoot.appendChild(triggerSection);

		const scheduleSub = document.createElement("div");
		scheduleSub.className = STYLES.task.schedule.sub;
		scheduleSub.dataset.role = `${prefix}schedule-fields`;
		scheduleSub.hidden = true;

		const weeklyFields = document.createElement("div");
		weeklyFields.className = "flex flex-col gap-2";
		weeklyFields.dataset.role = `${prefix}weekly-fields`;
		weeklyFields.hidden = true;
		const weeklyLabel = document.createElement("span");
		weeklyLabel.className = STYLES.label.default;
		weeklyLabel.textContent = "Days of week";
		const weekdayRow = document.createElement("div");
		weekdayRow.className = STYLES.task.schedule.days;
		for (const [idx, shortLabel, fullLabel] of [
			[0, "Mon", "Monday"],
			[1, "Tue", "Tuesday"],
			[2, "Wed", "Wednesday"],
			[3, "Thu", "Thursday"],
			[4, "Fri", "Friday"],
			[5, "Sat", "Saturday"],
			[6, "Sun", "Sunday"],
		] as const) {
			const dayLabel = document.createElement("label");
			dayLabel.className = STYLES.task.schedule.day;
			dayLabel.title = fullLabel;
			const box = document.createElement("input");
			box.type = "checkbox";
			box.name = "weekday";
			box.value = String(idx);
			box.setAttribute("aria-label", fullLabel);
			box.dataset.role = `${prefix}weekday`;
			box.checked = idx === 0;
			box.className = STYLES.task.schedule.srInput;
			const span = document.createElement("span");
			span.textContent = shortLabel;
			dayLabel.append(box, span);
			weekdayRow.appendChild(dayLabel);
		}
		weeklyFields.append(weeklyLabel, weekdayRow);
		scheduleSub.appendChild(weeklyFields);

		const monthlyFields = document.createElement("div");
		monthlyFields.className = "flex flex-col gap-3";
		monthlyFields.dataset.role = `${prefix}monthly-fields`;
		monthlyFields.hidden = true;
		const dayOptions: Array<[string, string]> = [];
		for (let day = 1; day <= 28; day += 1) {
			const suffix =
				day >= 11 && day <= 13
					? "th"
					: day % 10 === 1
						? "st"
						: day % 10 === 2
							? "nd"
							: day % 10 === 3
								? "rd"
								: "th";
			dayOptions.push([String(day), `${day}${suffix}`]);
		}
		const dayWrap = document.createElement("label");
		dayWrap.className = STYLES.label.column;
		dayWrap.dataset.role = `${prefix}monthly-day-wrap`;
		const daySpan = document.createElement("span");
		daySpan.textContent = "Day of month";
		const { wrapper: daySelectWrap, select: daySelect } = makeComboboxSelect(
			"day_of_month",
			`${prefix}day`,
			"Choose day",
			dayOptions,
			"1",
		);
		dayWrap.append(daySpan, daySelectWrap);
		const { wrap: lastDayWrap, input: lastDayBox } = makeStyledCheckbox(
			"Run on the last day of the month",
			false,
			`${prefix}last-day`,
			"last_day_of_month",
		);
		monthlyFields.append(dayWrap, lastDayWrap);
		scheduleSub.appendChild(monthlyFields);

		const timeOptions: Array<[string, string]> = [];
		for (let hour = 0; hour < 24; hour += 1) {
			for (const minute of [0, 30]) {
				const hh = String(hour).padStart(2, "0");
				const mm = String(minute).padStart(2, "0");
				const value = `${hh}:${mm}`;
				timeOptions.push([value, formatTimeLabel(value)]);
			}
		}
		const timeLabel = document.createElement("label");
		timeLabel.className = STYLES.label.column;
		const timeSpan = document.createElement("span");
		timeSpan.textContent = "Local time";
		const { wrapper: timeSelectWrap, select: timeSelect } = makeComboboxSelect(
			"schedule_time",
			`${prefix}time`,
			"Choose time",
			timeOptions,
			"08:00",
		);
		timeLabel.append(timeSpan, timeSelectWrap);
		scheduleSub.appendChild(timeLabel);
		scheduleRoot.appendChild(scheduleSub);
		form.appendChild(scheduleRoot);

		const modeLabel = document.createElement("label");
		modeLabel.className = STYLES.label.column;
		const modeSpan = document.createElement("span");
		modeSpan.textContent = "Run mode";
		const modeOptions: Array<[string, string]> = [];
		if (canAuto) modeOptions.push(["auto_execute", "Auto-run safe changes"]);
		if (canCreate) modeOptions.push(["review", "Review plan first"]);
		modeOptions.push(["answer_only", "Answer only"]);
		const { wrapper: modeSelectWrap, select: modeSelect } = makeComboboxSelect(
			"execution_mode",
			`${prefix}mode`,
			"Choose run mode",
			modeOptions,
			defaultMode,
		);
		modeLabel.append(modeSpan, modeSelectWrap);
		form.appendChild(modeLabel);

		let bindScopeCheckbox: HTMLInputElement | null = null;
		if (bindableScope) {
			const scopeKindLabel =
				bindableScope.kind === "filter" ? "saved filter" : bindableScope.kind;
			const { wrap: scopeWrap, input: scopeInput } = makeStyledCheckbox(
				`Keep focus on ${scopeKindLabel}: ${bindableScope.name || "selected item"}`,
				true,
				undefined,
				"bind_scope",
			);
			bindScopeCheckbox = scopeInput;
			form.appendChild(scopeWrap);
		}

		const deliveryWrap = document.createElement("div");
		deliveryWrap.className =
			"flex flex-wrap items-center gap-x-5 gap-y-2 text-sm";
		const { wrap: notifyWrap, input: notifyBox } = makeStyledCheckbox(
			"In-app notification",
			true,
		);
		deliveryWrap.appendChild(notifyWrap);
		let emailBox: HTMLInputElement | null = null;
		if (emailAvailable) {
			const built = makeStyledCheckbox("Email me", false);
			emailBox = built.input;
			deliveryWrap.appendChild(built.wrap);
		}
		const { wrap: skipWrap, input: skipBox } = makeStyledCheckbox(
			"Only if something to report",
			false,
		);
		deliveryWrap.appendChild(skipWrap);
		form.appendChild(deliveryWrap);

		const promptLabel = document.createElement("label");
		promptLabel.className = STYLES.label.column;
		const promptSpan = document.createElement("span");
		promptSpan.textContent = "Prompt";
		const promptInput = document.createElement("textarea");
		promptInput.name = "prompt";
		promptInput.rows = 6;
		promptInput.required = true;
		promptInput.value = instructions;
		promptInput.className = STYLES.textarea;
		promptLabel.append(promptSpan, promptInput);
		form.appendChild(promptLabel);

		const errorEl = document.createElement("p");
		errorEl.className = "text-sm text-delete-default";
		errorEl.setAttribute("role", "alert");
		errorEl.hidden = true;
		form.appendChild(errorEl);

		const actions = document.createElement("div");
		actions.className = STYLES.modal.actions;
		const submitBtn = document.createElement("button");
		submitBtn.type = "submit";
		submitBtn.dataset.kind = "default";
		submitBtn.className = STYLES.button.submit;
		submitBtn.textContent = "Save Automation";
		actions.appendChild(submitBtn);
		form.appendChild(actions);

		body.appendChild(form);

		let modalSelects: SelectBox[] = [];
		const destroySelects = () => {
			for (const box of modalSelects) {
				box.destroy();
			}
			modalSelects = [];
		};
		const cleanup = () => {
			destroySelects();
			if (modal.open) modal.close();
			modal.remove();
		};
		closeButton.addEventListener("click", cleanup);
		modal.addEventListener("close", () => {
			destroySelects();
			modal.remove();
		});

		const syncScheduleFields = () => {
			syncAutomationDynamicFields(form, prefix);
		};
		for (const radio of form.querySelectorAll<HTMLInputElement>(
			`input[type='radio'][data-role='${prefix}trigger']`,
		)) {
			radio.addEventListener("change", syncScheduleFields);
		}
		lastDayBox.addEventListener("change", syncScheduleFields);

		form.addEventListener("submit", async (event) => {
			event.preventDefault();
			const name = nameInput.value.trim();
			const prompt = promptInput.value.trim();
			if (!name || !prompt) {
				errorEl.textContent = "Title and prompt are required.";
				errorEl.hidden = false;
				return;
			}
			const trigger = readTriggerValue(form, `${prefix}trigger`);
			const weekdays: number[] = [];
			for (const box of form.querySelectorAll<HTMLInputElement>(
				`[data-role='${prefix}weekday']`,
			)) {
				if (box.checked) weekdays.push(Number(box.value));
			}
			if (trigger === "weekly" && !weekdays.length) {
				errorEl.textContent = "Select at least one day of the week.";
				errorEl.hidden = false;
				return;
			}
			errorEl.hidden = true;
			submitBtn.disabled = true;
			submitBtn.textContent = "Saving…";
			try {
				const payload: Record<string, unknown> = {
					name,
					prompt,
					trigger,
					schedule: {
						time: timeSelect.value || "08:00",
						weekdays: trigger === "weekly" ? weekdays : [],
						day_of_month: Number(daySelect.value || "1"),
						last_day_of_month: Boolean(lastDayBox.checked),
					},
					execution_mode: modeSelect.value || defaultMode,
					delivery: {
						notify: notifyBox.checked,
						email_self: Boolean(emailBox?.checked),
						skip_if_empty: skipBox.checked,
					},
				};
				if (bindableScope && bindScopeCheckbox?.checked) {
					payload.target_key = bindableScope.key;
					payload.target_kind = bindableScope.kind;
				}
				const response = await request.post<{
					ok?: boolean;
					error?: string;
					automation?: { url?: string };
				}>(createRoute, payload);
				if (response?.ok && response.automation?.url) {
					cleanup();
					window.location.assign(response.automation.url);
					return;
				}
				errorEl.textContent = response?.error || "Could not save automation.";
				errorEl.hidden = false;
			} catch (error) {
				errorEl.textContent =
					error instanceof Error ? error.message : "Could not save automation.";
				errorEl.hidden = false;
			} finally {
				submitBtn.disabled = false;
				submitBtn.textContent = "Save Automation";
			}
		});

		document.body.appendChild(modal);
		modalSelects = initAutomationSelects(form);
		syncScheduleFields();
		modal.showModal();
		nameInput.focus();
	}

	async _toggleAccordion(button: HTMLButtonElement) {
		const accordion = button.closest<HTMLElement>("[data-role='accordion']");
		const panel = accordion?.querySelector<HTMLElement>(
			"[data-role='accordion-panel']",
		);
		if (!accordion || !panel) return;

		await withTransition(
			() => {
				const open = accordion.dataset.open !== "true";
				accordion.dataset.open = open ? "true" : "false";
				button.dataset.open = accordion.dataset.open;
				button.setAttribute("aria-expanded", open ? "true" : "false");
				panel.dataset.visible = accordion.dataset.open;
			},
			{ label: "report:toggle-accordion" },
		);
	}
}
