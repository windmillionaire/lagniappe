import { BaseList, type ListAttributes } from "../elements/base/baseList.ts";
import type { SelectBox } from "../elements/combobox/index.ts";
import {
	type AutomationRunPayload,
	type InlineCaptureHandle,
	openInlineCapture,
} from "../shared/automationCapture.ts";
import {
	type AutomationDraft,
	applyAutomationDraft,
	collectAutomationPayload,
	setActionButtonBusy,
	syncAutomationDynamicFields,
	syncAutomationSlugPreview,
} from "../shared/automationForm.ts";
import { initAutomationSelects } from "../shared/automationSelects.ts";
import {
	type AutomationTargetPickerHandle,
	initAutomationTargetPicker,
} from "../shared/automationTargetPicker.ts";
import { QueryLifecycle } from "../shared/queryLifecycle.ts";
import { request } from "../shared/request.ts";
import { withTransition } from "../shared/transitions.ts";
import type { WidgetSettings } from "../types/widgets.d.ts";
import { Widget } from "./base/widget.ts";

interface DraftResponse {
	ok?: boolean;
	draft?: AutomationDraft;
	error?: string;
}

interface AutomationPayload {
	key: string;
	name: string;
	last_status: string;
	last_summary?: string | null;
	last_report_key?: string | null;
	active_report_key?: string | null;
	enabled: boolean;
	url: string;
}

interface SaveResponse {
	ok?: boolean;
	automation?: AutomationPayload;
	error?: string;
}

interface RunResponse {
	ok?: boolean;
	started?: boolean;
	report_key?: string;
	report_url?: string | null;
	operation_key?: string | null;
	operation_revision?: number;
	automation?: AutomationPayload;
	error?: string;
}

interface OperationStatus {
	key?: string;
	revision?: number;
	phase_label?: string;
	elapsed_seconds?: number;
	recovering?: boolean;
	error?: string | null;
	note?: string | null;
	terminal?: boolean;
}

interface StatusResponse {
	ok?: boolean;
	automation?: AutomationPayload;
	report_url?: string | null;
	operation?: OperationStatus | null;
}

function formatElapsedSeconds(seconds: number): string {
	const safe = Math.max(0, Math.floor(seconds));
	if (safe < 5) return "just now";
	if (safe < 60) return `${safe}s`;
	const mins = Math.floor(safe / 60);
	const rem = safe % 60;
	return rem > 0 ? `${mins}m ${rem}s` : `${mins}m`;
}

type AutomationComponent = {
	elt: HTMLElement;
	name: string;
	active?: unknown;
	activate?(name?: string | null): Promise<boolean>;
	render?(visible: boolean): void;
	reconcile?: (() => void) | null;
	widgets?: Record<string, unknown>;
};

export class CreateAutomation extends Widget<
	AutomationComponent,
	{ addFlash?: (node?: Element | null) => void }
> {
	declare target: HTMLFormElement;
	declare active: boolean;
	declare _bound: boolean;
	declare _drafting: boolean;
	declare _saving: boolean;
	declare _keepVoiceFile: boolean;
	declare _targetPicker: AutomationTargetPickerHandle | null;
	declare _selects: SelectBox[];

	constructor(
		attributes: WidgetSettings<AutomationComponent> & {
			target: HTMLElement;
		},
	) {
		super(attributes as unknown as Record<string, unknown>);
		this.target = attributes.target as HTMLFormElement;
		this.component = attributes.component;
		this.view = (attributes.view ?? {}) as typeof this.view;
		this.name = attributes.name || "CreateAutomation";
		this.active = false;
		this._bound = false;
		this._drafting = false;
		this._saving = false;
		this._keepVoiceFile = false;
		this._targetPicker = null;
		this._selects = [];
	}

	async init() {
		if (this._bound) return;
		this._bound = true;

		this._selects = initAutomationSelects(this.target);
		if (this.target.dataset.targetsRoute) {
			this._targetPicker = initAutomationTargetPicker(
				this.target,
				"automation-field-",
				this.target.dataset.targetsRoute,
			);
		}

		const draftBtn = this.target.querySelector<HTMLButtonElement>(
			"[data-role='automation-draft-submit']",
		);
		this.disposables.listen(draftBtn, "click", () => void this._draft());

		const backBtn = this.target.querySelector<HTMLButtonElement>(
			"[data-role='automation-back-step']",
		);
		this.disposables.listen(backBtn, "click", () => this._showStep(1));

		for (const radio of this.target.querySelectorAll<HTMLInputElement>(
			"input[type='radio'][data-role='automation-field-trigger']",
		)) {
			this.disposables.listen(radio, "change", () => this._syncDynamicFields());
		}

		const lastDayCheck = this.target.querySelector<HTMLInputElement>(
			"[data-role='automation-field-last-day']",
		);
		this.disposables.listen(lastDayCheck, "change", () =>
			this._syncDynamicFields(),
		);

		const locationCheck = this.target.querySelector<HTMLInputElement>(
			"[data-role='automation-field-input-location']",
		);
		this.disposables.listen(locationCheck, "change", () =>
			this._syncDynamicFields(),
		);

		const textCheck = this.target.querySelector<HTMLInputElement>(
			"[data-role='automation-field-input-text']",
		);
		this.disposables.listen(textCheck, "change", () =>
			this._syncDynamicFields(),
		);

		const slugInput = this.target.querySelector<HTMLInputElement>(
			"[data-role='automation-field-slug']",
		);
		this.disposables.listen(slugInput, "input", () =>
			syncAutomationSlugPreview(this.target, "automation-field-"),
		);

		this.disposables.listen(this.target, "submit", (event) => {
			event.preventDefault();
			void this._save();
		});
	}

	postreconcile() {
		this.active = this.visible;
		if (this.visible) {
			this._syncDynamicFields();
		}
	}

	destroy() {
		if (this._destroyed) return;
		this.active = false;
		this.visible = false;
		for (const box of this._selects) {
			box.destroy();
		}
		this._selects = [];
		this._targetPicker?.destroy();
		this._targetPicker = null;
		super.destroy();
	}

	_showStep(step: 1 | 2) {
		const s1 = this.target.querySelector<HTMLElement>(
			"[data-role='automation-step-1']",
		);
		const s2 = this.target.querySelector<HTMLElement>(
			"[data-role='automation-step-2']",
		);
		if (s1) s1.hidden = step !== 1;
		if (s2) s2.hidden = step !== 2;
		this._syncDynamicFields();
		if (step === 2) {
			syncAutomationSlugPreview(this.target, "automation-field-");
		}
	}

	_setError(role: string, message: string | null) {
		const el = this.target.querySelector<HTMLElement>(`[data-role='${role}']`);
		if (!el) return;
		el.textContent = message || "";
		el.hidden = !message;
	}

	_syncDynamicFields() {
		syncAutomationDynamicFields(this.target, "automation-field-");
	}

	async _draft() {
		if (this._drafting) return;
		const descEl = this.target.querySelector<HTMLTextAreaElement>(
			"[data-role='automation-description']",
		);
		const description = descEl?.value.trim() || "";
		if (!description) {
			this._setError(
				"automation-draft-error",
				"Describe what you want the automation to do.",
			);
			return;
		}
		this._setError("automation-draft-error", null);

		const draftBtn = this.target.querySelector<HTMLButtonElement>(
			"[data-role='automation-draft-submit']",
		);
		const route = this.target.dataset.draftRoute || "/automations/draft";
		this._drafting = true;
		setActionButtonBusy(draftBtn, true, {
			busyText: "Drafting…",
			idleText: "Draft Automation",
			idleIcon: "generate",
		});

		try {
			const response = await request.post<DraftResponse>(route, {
				description,
			});
			if (!response?.ok || !response.draft) {
				this._setError(
					"automation-draft-error",
					response?.error || "Could not draft automation.",
				);
				return;
			}
			this._applyDraft(response.draft);
			this._showStep(2);
		} catch (error) {
			this._setError(
				"automation-draft-error",
				error instanceof Error ? error.message : "Could not draft automation.",
			);
		} finally {
			this._drafting = false;
			setActionButtonBusy(draftBtn, false, {
				busyText: "Drafting…",
				idleText: "Draft Automation",
				idleIcon: "generate",
			});
		}
	}

	_applyDraft(draft: AutomationDraft) {
		this._keepVoiceFile = Boolean(draft.inputs?.keep_voice_file);
		applyAutomationDraft(this.target, "automation-field-", draft, {
			wrapRole: "automation-unsupported",
			listRole: "automation-unsupported-list",
		});
	}

	async _save() {
		if (this._saving) return;
		this._setError("automation-save-error", null);
		const saveBtn = this.target.querySelector<HTMLButtonElement>(
			"[data-role='automation-save-submit']",
		);
		const route = this.target.dataset.createRoute || "/automations";

		const payload = collectAutomationPayload(this.target, "automation-field-", {
			keep_voice_file: this._keepVoiceFile,
		});

		this._saving = true;
		setActionButtonBusy(saveBtn, true, {
			busyText: "Saving…",
			idleText: "Save Automation",
			idleIcon: null,
		});

		try {
			const response = await request.post<SaveResponse>(route, payload);
			if (!response?.ok) {
				this._setError(
					"automation-save-error",
					response?.error || "Could not save automation.",
				);
				return;
			}
			this.target.reset();
			this._showStep(1);
			await this._reloadAutomationList(response.automation?.key || null);
		} catch (error) {
			this._setError(
				"automation-save-error",
				error instanceof Error ? error.message : "Could not save automation.",
			);
		} finally {
			this._saving = false;
			setActionButtonBusy(saveBtn, false, {
				busyText: "Saving…",
				idleText: "Save Automation",
				idleIcon: null,
			});
		}
	}

	async _reloadAutomationList(createdKey: string | null = null) {
		if (typeof this.component.activate === "function") {
			await this.component.activate("AutomationList");
		}
		const listEl = this.component.elt.querySelector<HTMLElement>(
			"[data-widget='AutomationList']",
		);
		const route = listEl?.dataset.route;
		if (listEl && route) {
			const response = await request.get<{ html?: Document | string }>(route);
			const fresh =
				response?.html instanceof Document
					? response.html.querySelector<HTMLElement>(
							"[data-widget='AutomationList']",
						)
					: null;
			await withTransition(() => {
				if (fresh) {
					listEl.innerHTML = fresh.innerHTML;
					listEl.dataset.nearbyRoute = fresh.dataset.nearbyRoute || "";
					listEl.dataset.directUploadRoute =
						fresh.dataset.directUploadRoute || "";
				}
				this.component.render?.(true);
				this.component.reconcile?.();
			});
		} else {
			this.component.render?.(true);
			this.component.reconcile?.();
		}
		if (createdKey && listEl) {
			const createdItem = listEl.querySelector<HTMLElement>(
				`[data-role='automation-item'][data-automation-key='${CSS.escape(createdKey)}']`,
			);
			if (createdItem) {
				this.view.addFlash?.(createdItem);
			}
		}
	}
}

type AutomationListAttributes = ListAttributes & {
	component: AutomationComponent;
};

export class AutomationList extends BaseList {
	declare component: AutomationComponent;
	declare _activeCapture: InlineCaptureHandle | null;
	declare _pollTimers: Map<string, ReturnType<typeof setTimeout>>;
	declare _pollUnsubscribers: Map<string, () => void>;
	declare _pollLifecycles: Map<string, QueryLifecycle>;
	declare _elapsedTimers: Map<string, ReturnType<typeof setInterval>>;
	declare _runStartedAt: Map<string, number>;
	declare _recentFeedback: Map<
		string,
		{ message: string; linkUrl: string | null }
	>;
	declare _clickBound: boolean;
	declare _onClick: (event: MouseEvent) => void;

	constructor(attributes: AutomationListAttributes) {
		super(attributes);
		this._activeCapture = null;
		this._pollTimers = new Map();
		this._pollUnsubscribers = new Map();
		this._pollLifecycles = new Map();
		this._elapsedTimers = new Map();
		this._runStartedAt = new Map();
		this._recentFeedback = new Map();
		this._clickBound = false;
		this._onClick = this._handleClick.bind(this);
	}

	get itemCount() {
		return this.target.querySelectorAll("[data-role='automation-item']").length;
	}

	async init() {
		if (!this._clickBound) {
			this._clickBound = true;
			this.component.elt.addEventListener("click", this._onClick);
		}
		this._resumeActivePolls();
		this._restoreRecentFeedback();
	}

	_syncAutomationState() {
		this.target.dataset.visible = Boolean(
			this.visible || this.component.active === this,
		).toString();
		this._resumeActivePolls();
		this._restoreRecentFeedback();
	}

	onAfterSwap() {
		this._activeCapture?.cancel();
		this._activeCapture = null;
		for (const timer of this._pollTimers?.values() ?? []) {
			clearTimeout(timer);
		}
		this._pollTimers?.clear();
		for (const unsubscribe of this._pollUnsubscribers?.values() ?? []) {
			unsubscribe();
		}
		this._pollUnsubscribers?.clear();
		for (const lifecycle of this._pollLifecycles?.values() ?? []) {
			lifecycle.destroy();
		}
		this._pollLifecycles?.clear();
		for (const timer of this._elapsedTimers?.values() ?? []) {
			clearInterval(timer);
		}
		this._elapsedTimers?.clear();
		const presentKeys = new Set(
			Array.from(
				this.target.querySelectorAll<HTMLElement>(
					"[data-role='automation-item']",
				),
				(item) => item.dataset.automationKey,
			).filter((key): key is string => Boolean(key)),
		);
		for (const key of Array.from(this._runStartedAt?.keys() ?? [])) {
			if (!presentKeys.has(key)) this._runStartedAt.delete(key);
		}
		for (const key of Array.from(this._recentFeedback?.keys() ?? [])) {
			if (!presentKeys.has(key)) this._recentFeedback.delete(key);
		}
	}

	async onDeleteLoadError(status?: number) {
		if (this._destroyed) return;
		if (status === 404) {
			const homeView = this.view as {
				_refreshHomeWidget?(
					component: AutomationComponent,
					widget: AutomationList,
				): Promise<unknown>;
			};
			await homeView._refreshHomeWidget?.(this.component, this);
		}
	}

	syncPollingSubscription() {
		if (this._destroyed) return;
		this._resumeActivePolls();
	}

	onAfterCommitRefresh() {
		this._syncAutomationState();
	}

	postreconcile() {
		super.postreconcile();
		this._syncAutomationState();
	}

	destroy() {
		if (this._destroyed) return;
		if (this._clickBound) {
			this.component.elt.removeEventListener("click", this._onClick);
			this._clickBound = false;
		}
		this._activeCapture?.cancel();
		this._activeCapture = null;
		for (const timer of this._pollTimers.values()) {
			clearTimeout(timer);
		}
		this._pollTimers.clear();
		for (const unsubscribe of this._pollUnsubscribers?.values() ?? []) {
			unsubscribe();
		}
		this._pollUnsubscribers?.clear();
		for (const lifecycle of this._pollLifecycles?.values() ?? []) {
			lifecycle.destroy();
		}
		this._pollLifecycles?.clear();
		for (const timer of this._elapsedTimers.values()) {
			clearInterval(timer);
		}
		this._elapsedTimers.clear();
		this._runStartedAt?.clear();
		this._recentFeedback?.clear();
		super.destroy();
	}

	_handleClick(event: MouseEvent) {
		const target = event.target as HTMLElement | null;
		if (!target?.closest("[data-widget='AutomationList']")) return;
		const dismiss = target.closest<HTMLButtonElement>(
			"[data-role='automation-feedback-dismiss']",
		);
		if (dismiss) {
			event.preventDefault();
			const row = dismiss.closest<HTMLElement>("[data-role='automation-item']");
			const key = row?.dataset.automationKey;
			if (key) this._recentFeedback.delete(key);
			const box = row?.querySelector<HTMLElement>(
				"[data-role='automation-feedback']",
			);
			if (box) box.hidden = true;
			return;
		}
		const btn = target.closest<HTMLButtonElement>(
			"[data-role='automation-play']",
		);
		if (!btn || btn.getAttribute("aria-busy") === "true") return;
		const row = btn.closest<HTMLElement>("[data-role='automation-item']");
		if (!row) return;
		event.preventDefault();
		this._handlePlay(row, btn);
	}

	_restoreRecentFeedback() {
		for (const [key, entry] of this._recentFeedback.entries()) {
			const row = this.target.querySelector<HTMLElement>(
				`[data-role='automation-item'][data-automation-key='${CSS.escape(key)}']`,
			);
			if (!row || row.dataset.status === "running") continue;
			this._showRowFeedback(row, entry.message, entry.linkUrl, false);
		}
	}

	_resumeActivePolls() {
		for (const row of this.target.querySelectorAll<HTMLElement>(
			"[data-role='automation-item'][data-status='running']",
		)) {
			this._pollStatus(row);
		}
	}

	_parseInputs(row: HTMLElement): string[] {
		try {
			const parsed = JSON.parse(row.dataset.inputs || "[]");
			return Array.isArray(parsed) ? parsed.map(String) : [];
		} catch {
			return [];
		}
	}

	_handlePlay(row: HTMLElement, playBtn: HTMLButtonElement) {
		this._activeCapture?.cancel();
		this._activeCapture = null;

		const inputs = this._parseInputs(row);
		if (inputs.length === 0) {
			void this._triggerRun(row, playBtn, {});
			return;
		}
		const captureBox = row.querySelector<HTMLElement>(
			"[data-role='automation-capture']",
		);
		if (!captureBox) {
			void this._triggerRun(row, playBtn, {});
			return;
		}
		const nearbyRoute =
			this.target.dataset.nearbyRoute || "/automations/nearby-places";
		const directUploadRoute =
			this.target.dataset.directUploadRoute || "/automations/direct-upload";

		this._activeCapture = openInlineCapture({
			container: captureBox,
			inputs,
			textPlaceholder: row.dataset.textPlaceholder || "",
			nearbyRoute,
			directUploadRoute,
			onSubmit: async (payload) => {
				this._activeCapture = null;
				await this._triggerRun(row, playBtn, payload);
			},
			onCancel: () => {
				this._activeCapture = null;
			},
		});
	}

	async _triggerRun(
		row: HTMLElement,
		playBtn: HTMLButtonElement,
		payload: AutomationRunPayload,
	) {
		const route = row.dataset.runRoute;
		if (!route) return;
		const key = row.dataset.automationKey;
		if (key) this._recentFeedback.delete(key);
		const feedbackBox = row.querySelector<HTMLElement>(
			"[data-role='automation-feedback']",
		);
		if (feedbackBox) feedbackBox.hidden = true;
		playBtn.setAttribute("aria-busy", "true");
		playBtn.classList.add("pointer-events-none", "opacity-50");
		row.dataset.status = "running";
		this._renderStatusPill(row, "running", null, true);
		this._setRowProgress(row, true, {
			phase_label: "Waiting to start",
			elapsed_seconds: 0,
			note: "Running automation…",
		});

		try {
			const response = await request.post<RunResponse>(route, payload);
			if (!response?.ok) {
				playBtn.setAttribute("aria-busy", "false");
				playBtn.classList.remove("pointer-events-none", "opacity-50");
				row.dataset.status = "failed";
				this._setRowProgress(row, false);
				this._showRowFeedback(
					row,
					response?.error || "Could not start automation.",
					null,
				);
				return;
			}
			if (response.operation_key) {
				row.dataset.operationKey = response.operation_key;
				row.dataset.operationRevision = String(
					response.operation_revision ?? 0,
				);
			}
			this._pollStatus(row);
		} catch (error) {
			playBtn.setAttribute("aria-busy", "false");
			playBtn.classList.remove("pointer-events-none", "opacity-50");
			row.dataset.status = "failed";
			this._setRowProgress(row, false);
			this._showRowFeedback(
				row,
				error instanceof Error ? error.message : "Could not start automation.",
				null,
			);
		}
	}

	_stopElapsedTimer(key: string) {
		const timer = this._elapsedTimers.get(key);
		if (timer) {
			clearInterval(timer);
			this._elapsedTimers.delete(key);
		}
		this._runStartedAt.delete(key);
	}

	_setRowProgress(
		row: HTMLElement,
		active: boolean,
		operation?: OperationStatus | null,
	) {
		const key = row.dataset.automationKey || "";
		const box = row.querySelector<HTMLElement>(
			"[data-role='automation-progress']",
		);
		if (!box) return;
		if (!active) {
			box.hidden = true;
			if (key) this._stopElapsedTimer(key);
			return;
		}
		box.hidden = false;
		const phaseEl = box.querySelector<HTMLElement>(
			"[data-role='automation-phase']",
		);
		const elapsedEl = box.querySelector<HTMLElement>(
			"[data-role='automation-elapsed']",
		);
		const noteEl = box.querySelector<HTMLElement>(
			"[data-role='automation-progress-note']",
		);
		if (phaseEl && operation) {
			const basePhase = operation.phase_label || "Working";
			phaseEl.textContent = operation.error
				? `${basePhase}: ${operation.error}`
				: operation.recovering
					? `${basePhase}. Taking longer than expected.`
					: basePhase;
		}
		if (noteEl && operation?.note) {
			noteEl.textContent = operation.note;
		}
		if (key) {
			const serverElapsed =
				typeof operation?.elapsed_seconds === "number"
					? operation.elapsed_seconds
					: null;
			if (serverElapsed !== null) {
				this._runStartedAt.set(key, Date.now() - serverElapsed * 1000);
			} else if (!this._runStartedAt.has(key)) {
				this._runStartedAt.set(key, Date.now());
			}
			const updateElapsed = () => {
				if (!row.isConnected || box.hidden) {
					this._stopElapsedTimer(key);
					return;
				}
				const started = this._runStartedAt.get(key) ?? Date.now();
				if (elapsedEl) {
					elapsedEl.textContent = formatElapsedSeconds(
						(Date.now() - started) / 1000,
					);
				}
			};
			updateElapsed();
			if (!this._elapsedTimers.has(key)) {
				this._elapsedTimers.set(key, setInterval(updateElapsed, 1000));
			}
		}
	}

	_unsubscribeRowPoll(key: string) {
		const timer = this._pollTimers.get(key);
		if (timer) {
			clearTimeout(timer);
			this._pollTimers.delete(key);
		}
		const unsubscribe = this._pollUnsubscribers?.get(key);
		if (unsubscribe) {
			unsubscribe();
			this._pollUnsubscribers.delete(key);
		}
	}

	_pollStatus(row: HTMLElement) {
		if (this._destroyed) return;
		const key = row.dataset.automationKey || "";
		const route = row.dataset.statusRoute;
		if (!key || !route) return;

		this._unsubscribeRowPoll(key);
		this._pollLifecycles ??= new Map();
		this._pollUnsubscribers ??= new Map();
		const lifecycles = this._pollLifecycles;
		let lifecycle = lifecycles.get(key);
		if (!lifecycle || lifecycle.destroyed) {
			lifecycle = new QueryLifecycle();
			lifecycles.set(key, lifecycle);
		}
		const token = lifecycle.begin(route, { cancelTransport: true });
		if (!token) return;

		this._setRowProgress(row, true);
		const MAX_POLL_FAILURES = 5;

		const cleanup = () => {
			if (lifecycle.isCurrent(token)) {
				this._unsubscribeRowPoll(key);
				if (lifecycles.get(key) === lifecycle) {
					lifecycles.delete(key);
				}
			}
		};

		const resetRow = (message?: string) => {
			cleanup();
			this._setRowProgress(row, false);
			const playBtn = row.querySelector<HTMLButtonElement>(
				"[data-role='automation-play']",
			);
			if (playBtn) {
				playBtn.setAttribute("aria-busy", "false");
				playBtn.classList.remove("pointer-events-none", "opacity-50");
			}
			if (message) this._showRowFeedback(row, message, null);
		};

		const applySettledStatus = (response: StatusResponse) => {
			const auto = response.automation;
			if (!auto) return;
			row.dataset.status = auto.last_status;
			resetRow();
			this._renderStatusPill(
				row,
				auto.last_status,
				response.report_url || auto.url,
				auto.enabled,
			);
			if (auto.last_status === "executed" || auto.last_status === "skipped") {
				this._showRowFeedback(
					row,
					auto.last_summary || "Automation finished.",
					response.report_url || auto.url,
				);
			}
			if (auto.last_status === "needs_review") {
				void pollView.refreshToolReports?.();
			}
		};

		const pollView = (this.view ?? {}) as {
			refreshToolReports?: () => Promise<unknown>;
			PollingCoordinator?: {
				subscribe?: (
					descriptor: {
						id: string;
						type: "operation";
						key: string;
						revision: number;
					},
					options: {
						mode: "periodic";
						initial: "immediate" | "scheduled";
						whileBlurred?: () => boolean;
						onResult: (result: {
							status: string;
							payload?: OperationStatus;
						}) => unknown;
					},
				) => (() => void) | null | undefined;
			} | null;
			ensurePollingCoordinator?: () => Promise<unknown>;
		};

		const subscribeOperation = (opKey: string, revision: number): boolean => {
			const coordinator = pollView.PollingCoordinator;
			if (!coordinator?.subscribe || !opKey) return false;
			let consecutiveErrors = 0;
			const unsubscribe = coordinator.subscribe(
				{
					id: `automation-op:${opKey}`,
					type: "operation",
					key: opKey,
					revision: Number.isInteger(revision) && revision >= 0 ? revision : 0,
				},
				{
					mode: "periodic",
					initial: "immediate",
					whileBlurred: () => row.isConnected,
					onResult: async (result) => {
						if (this._destroyed || !lifecycle.isCurrent(token)) {
							unsubscribe?.();
							return;
						}
						if (!row.isConnected) {
							cleanup();
							this._stopElapsedTimer(key);
							return;
						}
						if (result.status === "error") {
							consecutiveErrors += 1;
							if (consecutiveErrors >= MAX_POLL_FAILURES) {
								resetRow(
									"Lost connection while checking automation status. Refresh to check progress.",
								);
							}
							return;
						}
						consecutiveErrors = 0;
						if (result.status === "unavailable") {
							await fetchStatusOnce();
							return;
						}
						if (result.status === "changed" && result.payload) {
							if (result.payload.terminal) {
								await fetchStatusOnce();
								return;
							}
							this._setRowProgress(row, true, result.payload);
						}
					},
				},
			);
			if (!unsubscribe) return false;
			this._pollUnsubscribers.set(key, unsubscribe);
			return true;
		};

		const fetchStatusOnce = async () => {
			this._unsubscribeRowPoll(key);
			let response: StatusResponse | null | undefined;
			try {
				response = await request.get<StatusResponse>(route, null, {
					signal: token.signal,
				});
			} catch {
				response = null;
			}
			if (this._destroyed || !lifecycle.isCurrent(token)) return;
			if (!row.isConnected) {
				cleanup();
				this._stopElapsedTimer(key);
				return;
			}
			const auto = response?.ok ? response.automation : null;
			if (!auto) {
				resetRow(
					"Lost connection while checking automation status. Refresh to check progress.",
				);
				return;
			}
			if (auto.last_status === "running") {
				this._setRowProgress(row, true, response?.operation);
				const opKey = response?.operation?.key || row.dataset.operationKey;
				const opRev = Number(response?.operation?.revision ?? 0);
				if (opKey) {
					row.dataset.operationKey = opKey;
					row.dataset.operationRevision = String(opRev);
					if (subscribeOperation(opKey, opRev)) return;
				}
				const next = setTimeout(() => void fetchStatusOnce(), 2500);
				this._pollTimers.set(key, next);
				return;
			}
			applySettledStatus(response as StatusResponse);
		};

		const opKey = row.dataset.operationKey?.trim() || "";
		const opRev = Number.parseInt(row.dataset.operationRevision || "0", 10);
		if (opKey && subscribeOperation(opKey, Number.isNaN(opRev) ? 0 : opRev)) {
			return;
		}
		if (
			pollView.PollingCoordinator?.subscribe ||
			typeof pollView.ensurePollingCoordinator === "function"
		) {
			void (async () => {
				if (!pollView.PollingCoordinator && pollView.ensurePollingCoordinator) {
					await pollView.ensurePollingCoordinator();
				}
				if (this._destroyed || !lifecycle.isCurrent(token)) return;
				if (
					opKey &&
					subscribeOperation(opKey, Number.isNaN(opRev) ? 0 : opRev)
				) {
					return;
				}
				await fetchStatusOnce();
			})();
			return;
		}

		let consecutiveFailures = 0;
		const poll = async () => {
			if (this._destroyed || !lifecycle.isCurrent(token)) return;
			this._pollTimers.delete(key);
			if (!row.isConnected) {
				cleanup();
				this._stopElapsedTimer(key);
				return;
			}
			let response: StatusResponse | null | undefined;
			try {
				response = await request.get<StatusResponse>(route, null, {
					signal: token.signal,
				});
			} catch {
				response = null;
			}
			if (this._destroyed || !lifecycle.isCurrent(token)) return;
			if (!row.isConnected) {
				cleanup();
				this._stopElapsedTimer(key);
				return;
			}
			const auto = response?.ok ? response.automation : null;
			if (!auto) {
				consecutiveFailures += 1;
				if (consecutiveFailures < MAX_POLL_FAILURES) {
					const next = setTimeout(() => void poll(), 2500);
					this._pollTimers.set(key, next);
					return;
				}
				resetRow(
					"Lost connection while checking automation status. Refresh to check progress.",
				);
				return;
			}
			consecutiveFailures = 0;
			row.dataset.status = auto.last_status;
			if (auto.last_status === "running") {
				this._setRowProgress(row, true, response?.operation);
				const next = setTimeout(() => void poll(), 2500);
				this._pollTimers.set(key, next);
				return;
			}
			applySettledStatus(response as StatusResponse);
		};

		const initial = setTimeout(() => void poll(), 2000);
		this._pollTimers.set(key, initial);
	}

	_renderStatusPill(
		row: HTMLElement,
		status: string,
		reportUrl: string | null,
		enabled: boolean,
	) {
		const header =
			row.querySelector<HTMLElement>("[data-role='automation-header']") ??
			row.querySelector<HTMLElement>("[data-role='automation-title']")
				?.parentElement;
		if (!header) return;
		header.querySelector("[data-role='automation-status-pill']")?.remove();

		if (status === "running") {
			const span = document.createElement("span");
			span.dataset.role = "automation-status-pill";
			span.className =
				"mt-1 inline-flex w-fit items-center rounded-md border border-base-light/50 bg-base-bg px-2 py-0.5 text-xs font-semibold text-base-dark";
			span.textContent = "Running";
			header.appendChild(span);
		} else if (status === "needs_review" && reportUrl) {
			const link = document.createElement("a");
			link.href = reportUrl;
			link.dataset.role = "automation-status-pill";
			link.className =
				"mt-1 inline-flex w-fit items-center rounded-md border border-task-light bg-task-bg px-2 py-0.5 text-xs font-semibold text-task-dark hover:underline";
			link.textContent = "Needs review →";
			header.appendChild(link);
		} else if (status === "failed") {
			const link = document.createElement("a");
			link.href = reportUrl || "#";
			link.dataset.role = "automation-status-pill";
			link.className =
				"mt-1 inline-flex w-fit items-center rounded-md border border-delete-light bg-delete-bg px-2 py-0.5 text-xs font-semibold text-delete-dark hover:underline";
			link.textContent = enabled ? "Failed" : "Failed · Paused";
			header.appendChild(link);
		}
	}

	_showRowFeedback(
		row: HTMLElement,
		message: string,
		linkUrl: string | null,
		remember = true,
	) {
		if (remember && row.dataset.automationKey) {
			this._recentFeedback.set(row.dataset.automationKey, {
				message,
				linkUrl,
			});
		}
		const box = row.querySelector<HTMLElement>(
			"[data-role='automation-feedback']",
		);
		const text = row.querySelector<HTMLElement>(
			"[data-role='automation-feedback-text']",
		);
		const link = row.querySelector<HTMLAnchorElement>(
			"[data-role='automation-feedback-link']",
		);
		if (!box || !text) return;
		text.textContent = message;
		if (link) {
			link.href = linkUrl || "#";
			link.hidden = !linkUrl;
		}
		box.hidden = false;
	}
}
