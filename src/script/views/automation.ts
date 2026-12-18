import type { SelectBox } from "../elements/combobox/index.ts";
import { STYLES } from "../generated/styles.mjs";
import type {
	AutomationRunPayload,
	InlineCaptureHandle,
} from "../shared/automationCapture.ts";
import {
	type AutomationDraft,
	applyAutomationDraft,
	collectAutomationPayload,
	setActionButtonBusy,
	syncAutomationDynamicFields,
	syncAutomationSlugPreview,
} from "../shared/automationForm.ts";
import {
	type AutomationTargetPickerHandle,
	initAutomationTargetPicker,
} from "../shared/automationTargetPicker.ts";
import { createIcon, setIcon } from "../shared/icons.ts";
import { createModalDialog } from "../shared/modalShell.ts";
import { QueryLifecycle } from "../shared/queryLifecycle.ts";
import { request } from "../shared/request.ts";
import { moveNode } from "../shared/utilities.ts";
import { startInlineRename } from "../widgets/inlineRename.ts";
import type ViewComponent from "./base/component.ts";
import type { SubcomponentEvent } from "./base/component.ts";
import Entity from "./base/entity.ts";
import type { ViewRoot } from "./base/shell.ts";

interface AutomationStatusResponse {
	ok?: boolean;
	report_url?: string | null;
	automation?: { last_status?: string; enabled?: boolean };
	operation?: {
		key?: string;
		revision?: number;
		phase_label?: string;
		elapsed_seconds?: number;
		terminal?: boolean;
	} | null;
}

export default class AutomationView extends Entity {
	declare _activeCapture: InlineCaptureHandle | null;
	declare _pollTimer: ReturnType<typeof setTimeout> | null;
	declare _pollUnsubscribe: (() => void) | null;
	declare _statusPoll: QueryLifecycle;
	declare _selects: SelectBox[];
	declare _selectsPromise: Promise<SelectBox[]> | null;
	declare _captureOpening: boolean;
	declare _revising: boolean;
	declare _saving: boolean;
	declare _running: boolean;
	declare _dirty: boolean;
	declare _keepVoiceFile: boolean;
	declare _targetPicker: AutomationTargetPickerHandle | null;

	constructor(elt: ViewRoot) {
		super(elt);
		this._defaultTabId = "configuration";
		this._activeCapture = null;
		this._pollTimer = null;
		this._pollUnsubscribe = null;
		this._statusPoll = new QueryLifecycle();
		this._selects = [];
		this._selectsPromise = null;
		this._captureOpening = false;
		this._revising = false;
		this._saving = false;
		this._running = false;
		this._dirty = false;
		this._keepVoiceFile = false;
		this._targetPicker = null;
		this.postRender = () => this._syncEditButtons();
	}

	get secondaryCard() {
		return this.elt.querySelector<HTMLElement>("#history");
	}

	_initialTabId() {
		return (
			super._initialTabId() ||
			(this.secondaryInTabs ? "history" : "configuration")
		);
	}

	_reconcileSecondaryCard(secondary: ViewComponent, tabId: string) {
		secondary.reconcile = () => {
			if (this.secondaryInTabs) {
				secondary.elt.dataset.persistent = "false";
				moveNode(this.tabsCard, secondary.elt);
				secondary.elt.dataset.visible =
					tabId === secondary.name ? "true" : "false";
			} else {
				secondary.elt.dataset.persistent = "true";
				moveNode(this.elt.querySelector("#layout"), secondary.elt);
				secondary.elt.dataset.visible = "true";
			}

			secondary.reconcile = null;
		};
	}

	_tabChange(event: SubcomponentEvent) {
		super._tabChange(event);
		const { subcomponent } = event.detail;
		if (subcomponent.elt.dataset.tab !== "true") return;
		this._showBanner("error", null);
		this._showBanner("feedback", null);
		if (this.mobile && subcomponent.name !== "configuration") {
			this._toggleEdit(false);
		}
		this._syncEditButtons(subcomponent.name);
	}

	async init() {
		await super.init();
		this._keepVoiceFile = this.elt?.dataset.keepVoiceFile === "true";
		this._bindControls();
		this._syncEditFields();
		this._syncEditButtons();
		this._restoreJustRanFeedback();
		if (this.elt?.dataset.status === "running") {
			this._setRunningState(true);
			this._pollUntilSettled();
		}
	}

	_ensureSelects() {
		if (this._selects.length || !this.elt || this._destroyed) {
			return Promise.resolve(this._selects);
		}
		if (!this._selectsPromise) {
			this._selectsPromise = import("../shared/automationSelects.ts")
				.then(({ initAutomationSelects }) => {
					if (this._destroyed || !this.elt) return [];
					this._selects = initAutomationSelects(this.elt);
					return this._selects;
				})
				.finally(() => {
					this._selectsPromise = null;
				});
		}
		return this._selectsPromise;
	}

	override hasUnsavedChanges(): boolean {
		return this._dirty || super.hasUnsavedChanges();
	}

	destroy() {
		this._captureOpening = false;
		this._activeCapture?.cancel();
		this._activeCapture = null;
		this._stopStatusPolling();
		this._statusPoll?.destroy();
		for (const box of this._selects) {
			box.destroy();
		}
		this._selects = [];
		this._targetPicker?.destroy();
		this._targetPicker = null;
		super.destroy();
	}

	_stopStatusPolling() {
		if (this._pollTimer) {
			clearTimeout(this._pollTimer);
			this._pollTimer = null;
		}
		if (this._pollUnsubscribe) {
			this._pollUnsubscribe();
			this._pollUnsubscribe = null;
		}
	}

	_bindControls() {
		const root = this.elt;
		if (!root) return;

		for (const button of root.querySelectorAll<HTMLButtonElement>(
			"[data-role='detail-toggle-edit']",
		)) {
			button.addEventListener("click", () => this._toggleEdit(true));
		}

		for (const button of root.querySelectorAll<HTMLButtonElement>(
			"[data-role='detail-close-edit']",
		)) {
			button.addEventListener("click", () => this._toggleEdit(false));
		}

		root
			.querySelector<HTMLButtonElement>("[data-automation-action='rename']")
			?.addEventListener("click", () => this.startRename());

		root
			.querySelector<HTMLButtonElement>(
				"[data-automation-action='toggle-enabled']",
			)
			?.addEventListener("click", () => void this._toggleEnabled());

		for (const radio of root.querySelectorAll<HTMLInputElement>(
			"input[type='radio'][data-role='edit-trigger']",
		)) {
			radio.addEventListener("change", () => this._syncEditFields());
		}

		root
			.querySelector<HTMLInputElement>("[data-role='edit-last-day']")
			?.addEventListener("change", () => this._syncEditFields());

		root
			.querySelector<HTMLInputElement>("[data-role='edit-input-location']")
			?.addEventListener("change", () => this._syncEditFields());

		root
			.querySelector<HTMLInputElement>("[data-role='edit-input-text']")
			?.addEventListener("change", () => this._syncEditFields());

		root
			.querySelector<HTMLInputElement>("[data-role='edit-slug']")
			?.addEventListener("input", () =>
				syncAutomationSlugPreview(root, "edit-"),
			);

		root
			.querySelector<HTMLButtonElement>("[data-role='detail-revise-apply']")
			?.addEventListener("click", () => void this._reviseWithAi());

		const editForm = root.querySelector<HTMLFormElement>(
			"[data-role='detail-edit-form']",
		);
		if (editForm) {
			const onFieldChange = (event: Event) => {
				const target = event.target;
				if (
					target instanceof Element &&
					(target.closest("[data-role='detail-revise-input']") ||
						target.closest("[data-role='edit-target-search']"))
				) {
					return;
				}
				this._setDirty(true);
			};
			editForm.addEventListener("input", onFieldChange);
			editForm.addEventListener("change", onFieldChange);
			editForm.addEventListener("submit", (event) => {
				event.preventDefault();
				void this._saveEdit();
			});
		}

		root
			.querySelector<HTMLButtonElement>("[data-role='detail-clear-history']")
			?.addEventListener("click", () => void this._clearHistory());

		root.addEventListener("click", (event) => {
			const target = event.target;
			if (!(target instanceof Element)) return;
			const deleteBtn = target.closest<HTMLButtonElement>(
				"[data-role='detail-delete-run']",
			);
			if (deleteBtn) {
				event.preventDefault();
				void this._deleteRun(deleteBtn);
			}
		});

		for (const runBtn of root.querySelectorAll<HTMLButtonElement>(
			"[data-role='detail-run']",
		)) {
			runBtn.addEventListener("click", () => this._handleRun());
		}
	}

	_showBanner(
		kind: "feedback" | "error",
		message: string | null,
		linkUrl?: string | null,
	) {
		const el = this.elt?.querySelector<HTMLElement>(
			`[data-role='detail-${kind}']`,
		);
		if (!el) return;
		if (kind === "feedback") {
			const textEl = el.querySelector<HTMLElement>(
				"[data-role='detail-feedback-text']",
			);
			const linkEl = el.querySelector<HTMLAnchorElement>(
				"[data-role='detail-feedback-link']",
			);
			if (textEl) {
				textEl.textContent = message || "";
			} else {
				el.textContent = message || "";
			}
			if (linkEl) {
				if (linkUrl && message) {
					linkEl.href = linkUrl;
					linkEl.hidden = false;
				} else {
					linkEl.hidden = true;
				}
			}
		} else {
			el.textContent = message || "";
		}
		el.hidden = !message;
	}

	_justRanStorageKey(): string | null {
		const key = this.elt?.dataset.automationKey || this.key;
		return key ? `automation-just-ran:${key}` : null;
	}

	_restoreJustRanFeedback() {
		const storageKey = this._justRanStorageKey();
		if (!storageKey) return;
		let raw: string | null = null;
		try {
			raw = sessionStorage.getItem(storageKey);
			if (raw) sessionStorage.removeItem(storageKey);
		} catch {
			return;
		}
		if (!raw) return;
		try {
			const parsed = JSON.parse(raw) as {
				status?: string;
				reportUrl?: string | null;
			};
			const firstRow = this.elt?.querySelector<HTMLElement>(
				"[data-role='detail-run-item']",
			);
			if (firstRow) this.addFlash(firstRow);
			const label =
				parsed.status === "needs_review"
					? "Ready for review."
					: parsed.status === "skipped"
						? "Nothing to report — delivery skipped."
						: parsed.status === "failed"
							? "Automation run failed."
							: "Run finished.";
			this._showBanner(
				parsed.status === "failed" ? "error" : "feedback",
				label,
				parsed.reportUrl ?? null,
			);
		} catch {
			// Ignore malformed sessionStorage payload.
		}
	}

	_setRunningState(
		running: boolean,
		operation?: {
			phase_label?: string;
			elapsed_seconds?: number;
		} | null,
	) {
		const root = this.elt;
		if (!root) return;
		this._running = running;
		for (const runBtn of root.querySelectorAll<HTMLButtonElement>(
			"[data-role='detail-run']",
		)) {
			setActionButtonBusy(runBtn, running, {
				busyText: "Running…",
				idleText: "Run now",
				idleIcon: "generate",
			});
		}
		const pill = root.querySelector<HTMLElement>(
			"[data-role='detail-running']",
		);
		const label = root.querySelector<HTMLElement>(
			"[data-role='detail-running-label']",
		);
		if (pill) {
			pill.hidden = !running;
			pill.dataset.visible = running ? "true" : "false";
		}
		if (label && running) {
			const phase = operation?.phase_label?.trim();
			const elapsed =
				typeof operation?.elapsed_seconds === "number" &&
				operation.elapsed_seconds > 0
					? `${Math.floor(operation.elapsed_seconds)}s`
					: null;
			label.textContent = phase
				? elapsed
					? `${phase} · ${elapsed}`
					: phase
				: "Running";
		}
	}

	startRename() {
		const root = this.elt;
		if (!root) return;
		startInlineRename({
			anchor: root.querySelector<HTMLElement>(
				"[data-nav='view'] [data-menu-anchor]",
			),
			ariaLabel: "Automation name",
			maxLength: 100,
			onSave: async (nextName, { titleSpan }) => {
				const route = root.dataset.updateRoute;
				if (!route) return;
				const response = await request.post<{ ok?: boolean; error?: string }>(
					route,
					{ name: nextName },
				);
				if (response?.ok) {
					titleSpan.textContent = nextName;
					document.title = `${nextName} · Automations`;
					const editName = root.querySelector<HTMLInputElement>(
						"[data-role='edit-name']",
					);
					if (editName) editName.value = nextName;
				} else {
					this._showBanner(
						"error",
						response?.error || "Could not rename automation.",
					);
				}
			},
		});
	}

	_isConfigTabActive(activeTabId?: string | null) {
		if (!this.mobile) return true;
		if (activeTabId) return activeTabId === "configuration";
		const config = this._tabElement("configuration");
		return config?.dataset.visible !== "false";
	}

	_syncEditButtons(activeTabId?: string | null) {
		const root = this.elt;
		if (!root) return;
		const form = root.querySelector<HTMLElement>(
			"[data-role='detail-edit-form']",
		);
		const editing = Boolean(form && !form.hidden);
		const configActive = this._isConfigTabActive(activeTabId);

		for (const editBtn of root.querySelectorAll<HTMLButtonElement>(
			"[data-role='detail-toggle-edit']",
		)) {
			const visible =
				editBtn.dataset.scope === "mobile"
					? configActive && !editing
					: !editing;
			editBtn.hidden = !visible;
			editBtn.dataset.visible = visible ? "true" : "false";
		}
		for (const closeBtn of root.querySelectorAll<HTMLButtonElement>(
			"[data-role='detail-close-edit']",
		)) {
			const visible =
				closeBtn.dataset.scope === "mobile" ? configActive && editing : editing;
			closeBtn.hidden = !visible;
			closeBtn.dataset.visible = visible ? "true" : "false";
		}
	}

	_setDirty(dirty: boolean) {
		this._dirty = dirty;
		const saveBtn = this.elt?.querySelector<HTMLButtonElement>(
			"[data-role='detail-save-edit']",
		);
		if (saveBtn && !this._saving) {
			setActionButtonBusy(saveBtn, false, {
				busyText: "Saving…",
				idleText: "Save changes",
				idleIcon: dirty ? "builder.unsaved" : null,
			});
		}
	}

	_toggleEdit(force?: boolean) {
		const read = this.elt?.querySelector<HTMLElement>(
			"[data-role='detail-read']",
		);
		const form = this.elt?.querySelector<HTMLElement>(
			"[data-role='detail-edit-form']",
		);
		if (!read || !form) return;
		const showEdit = force !== undefined ? force : form.hidden;
		form.hidden = !showEdit;
		read.hidden = showEdit;
		if (showEdit) {
			void this._ensureSelects();
			this._ensureTargetPicker();
			syncAutomationSlugPreview(this.elt, "edit-");
		} else {
			this._setDirty(false);
		}
		this._syncEditButtons();
		this._syncEditFields();
	}

	_ensureTargetPicker() {
		if (this._targetPicker || !this.elt || this._destroyed) return;
		const route = this.elt.dataset.targetsRoute;
		if (!route) return;
		this._targetPicker = initAutomationTargetPicker(this.elt, "edit-", route);
	}

	_syncEditFields() {
		if (!this.elt) return;
		syncAutomationDynamicFields(this.elt, "edit-");
	}

	async _reviseWithAi() {
		if (this._revising) return;
		const root = this.elt;
		if (!root) return;
		const input = root.querySelector<HTMLInputElement>(
			"[data-role='detail-revise-input']",
		);
		const description = input?.value.trim() || "";
		if (!description) return;
		const btn = root.querySelector<HTMLButtonElement>(
			"[data-role='detail-revise-apply']",
		);
		const route = root.dataset.draftRoute || "/automations/draft";
		const key = root.dataset.automationKey || "";
		this._showBanner("error", null);
		this._revising = true;
		setActionButtonBusy(btn, true, {
			busyText: "Revising…",
			idleText: "Revise with AI",
			idleIcon: "generate",
		});

		try {
			const response = await request.post<{
				ok?: boolean;
				draft?: AutomationDraft;
				error?: string;
			}>(route, {
				description,
				automation_key: key,
				current_config: this._collectEditPayload(root),
			});
			if (!response?.ok || !response.draft) {
				this._showBanner(
					"error",
					response?.error || "Could not revise automation.",
				);
				return;
			}
			this._applyDraft(response.draft);
			if (input) input.value = "";
			this._showBanner(
				"feedback",
				"Draft revision applied below—review and click Save changes.",
			);
		} catch (error) {
			this._showBanner(
				"error",
				error instanceof Error ? error.message : "Could not revise automation.",
			);
		} finally {
			this._revising = false;
			setActionButtonBusy(btn, false, {
				busyText: "Revising…",
				idleText: "Revise with AI",
				idleIcon: "generate",
			});
		}
	}

	_applyDraft(draft: AutomationDraft) {
		if (!this.elt) return;
		this._keepVoiceFile = Boolean(draft.inputs?.keep_voice_file);
		applyAutomationDraft(this.elt, "edit-", draft, {
			listRole: "detail-revise-warnings",
		});
		this._setDirty(true);
	}

	_collectEditPayload(root: HTMLElement) {
		return collectAutomationPayload(root, "edit-", {
			keep_voice_file: this._keepVoiceFile,
		});
	}

	async _saveEdit() {
		if (this._saving) return;
		const root = this.elt;
		if (!root) return;
		const route = root.dataset.updateRoute;
		if (!route) return;
		this._showBanner("error", null);

		const saveBtn = root.querySelector<HTMLButtonElement>(
			"[data-role='detail-save-edit']",
		);
		const payload = this._collectEditPayload(root);

		this._saving = true;
		setActionButtonBusy(saveBtn, true, {
			busyText: "Saving…",
			idleText: "Save changes",
			idleIcon: null,
		});

		try {
			const response = await request.post<{ ok?: boolean; error?: string }>(
				route,
				payload,
			);
			if (!response?.ok) {
				this._showBanner("error", response?.error || "Could not save changes.");
				return;
			}
			this._dirty = false;
			window.location.reload();
		} finally {
			this._saving = false;
			setActionButtonBusy(saveBtn, false, {
				busyText: "Saving…",
				idleText: "Save changes",
				idleIcon: this._dirty ? "builder.unsaved" : null,
			});
		}
	}

	async _toggleEnabled() {
		const root = this.elt;
		if (!root) return;
		const route = root.dataset.updateRoute;
		if (!route) return;
		const currentlyEnabled = root.dataset.enabled === "true";
		const nextEnabled = !currentlyEnabled;
		const response = await request.post<{
			ok?: boolean;
			error?: string;
			automation?: { enabled?: boolean };
		}>(route, { enabled: nextEnabled });
		if (!response?.ok) {
			this._showBanner(
				"error",
				response?.error || "Could not update automation state.",
			);
			return;
		}
		const enabled =
			typeof response.automation?.enabled === "boolean"
				? response.automation.enabled
				: nextEnabled;
		root.dataset.enabled = enabled ? "true" : "false";
		const pill = root.querySelector<HTMLElement>(
			"[data-role='automation-enabled-pill']",
		);
		if (pill) {
			pill.textContent = enabled ? "Active" : "Paused";
			pill.className = `inline-flex w-fit items-center rounded-md border px-2.5 py-0.5 font-semibold ${
				enabled
					? "border-project-light bg-project-bg text-project-dark"
					: "border-task-light bg-task-bg text-task-dark"
			}`;
		}
		const toggleBtn = root.querySelector<HTMLButtonElement>(
			"[data-automation-action='toggle-enabled']",
		);
		if (toggleBtn) {
			const icon = toggleBtn.querySelector<HTMLElement>(".icon");
			if (icon) setIcon(icon, enabled ? "snooze" : "run.active");
			const label = Array.from(toggleBtn.children).find(
				(child) =>
					child.tagName === "SPAN" && !child.classList.contains("icon"),
			);
			if (label) {
				label.textContent = enabled ? "Pause schedule" : "Resume schedule";
			}
		}
		void this.showToast?.({
			id: `automation-toggle:${root.dataset.automationKey || ""}`,
			tone: "success",
			message: enabled ? "Schedule resumed." : "Schedule paused.",
		});
	}

	_confirmClearHistory(): Promise<boolean> {
		return new Promise((resolve) => {
			const { modal, titleEl, body, closeButton } = createModalDialog({
				title: "Clear run history",
				kind: "delete",
				role: "confirm-clear-history",
				widthClass: "w-[min(24rem,calc(100vw-2rem))]",
				titleClass: "text-xl font-bold text-base-dark",
				bodyClass: "p-6",
			});
			titleEl.prepend(createIcon("error", "text-delete-default mr-2"));
			closeButton.textContent = "Cancel";

			const stack = body.appendChild(document.createElement("div"));
			stack.className = "space-y-6";

			const section = stack.appendChild(document.createElement("section"));
			const callout = section.appendChild(document.createElement("div"));
			callout.className =
				"bg-delete-bg border border-delete-light rounded-lg p-4 mb-4";
			const message = callout.appendChild(document.createElement("p"));
			message.className = "text-delete-default text-sm";
			message.textContent =
				"Are you sure you want to delete all saved run history for this automation? This cannot be undone.";

			const actions = stack.appendChild(document.createElement("div"));
			actions.className = STYLES.modal.actions;
			const confirmBtn = actions.appendChild(document.createElement("button"));
			confirmBtn.type = "button";
			confirmBtn.dataset.kind = "delete";
			confirmBtn.dataset.role = "confirm-clear-history-submit";
			confirmBtn.className = STYLES.button.submit;
			confirmBtn.textContent = "Clear run history";

			let settled = false;
			const finish = (confirmed: boolean) => {
				if (settled) return;
				settled = true;
				modal.close();
				modal.remove();
				resolve(confirmed);
			};
			closeButton.addEventListener("click", () => finish(false));
			confirmBtn.addEventListener("click", () => finish(true));
			modal.addEventListener("cancel", () => finish(false));
			modal.addEventListener("close", () => finish(false));
			document.body.appendChild(modal);
			modal.showModal();
			confirmBtn.focus();
		});
	}

	async _clearHistory() {
		const root = this.elt;
		if (!root) return;
		const route = root.dataset.historyRoute;
		if (!route) return;
		const confirmed = await this._confirmClearHistory();
		if (!confirmed) return;
		const clearBtn = root.querySelector<HTMLButtonElement>(
			"[data-role='detail-clear-history']",
		);
		const labelEl = clearBtn?.querySelector<HTMLElement>(
			"[data-role='clear-label']",
		);
		if (clearBtn) clearBtn.disabled = true;
		if (labelEl) labelEl.textContent = "Clearing…";
		try {
			const response = await request.delete<{ ok?: boolean; error?: string }>(
				route,
			);
			if (!response?.ok) {
				this._showBanner(
					"error",
					response?.error || "Could not clear history.",
				);
				if (clearBtn) clearBtn.disabled = false;
				if (labelEl) labelEl.textContent = "Clear run history";
				return;
			}
			for (const item of root.querySelectorAll(
				"[data-role='detail-run-item']",
			)) {
				item.remove();
			}
			const listEl = root.querySelector<HTMLElement>(
				"[data-role='detail-run-list']",
			);
			const emptyEl = root.querySelector<HTMLElement>(
				"[data-role='detail-history-empty']",
			);
			if (listEl) listEl.hidden = true;
			if (emptyEl) emptyEl.hidden = false;
			if (clearBtn) {
				clearBtn.hidden = true;
				clearBtn.disabled = false;
			}
			if (labelEl) labelEl.textContent = "Clear run history";
			void this.showToast?.({
				id: `automation-clear-history:${root.dataset.automationKey || ""}`,
				tone: "success",
				message: "Run history cleared.",
			});
		} catch (error) {
			this._showBanner(
				"error",
				error instanceof Error ? error.message : "Could not clear history.",
			);
			if (clearBtn) clearBtn.disabled = false;
			if (labelEl) labelEl.textContent = "Clear run history";
		}
	}

	async _deleteRun(button: HTMLButtonElement) {
		const route = button.dataset.route;
		if (!route || button.disabled) return;
		button.disabled = true;
		try {
			const response = await request.delete<{ ok?: boolean; error?: string }>(
				route,
			);
			if (!response?.ok) {
				this._showBanner("error", response?.error || "Could not delete run.");
				button.disabled = false;
				return;
			}
			const item = button.closest<HTMLElement>("[data-role='detail-run-item']");
			item?.remove();
			const remaining = this.elt?.querySelectorAll(
				"[data-role='detail-run-item']",
			).length;
			if (!remaining) {
				const emptyEl = this.elt?.querySelector<HTMLElement>(
					"[data-role='detail-history-empty']",
				);
				const clearBtn = this.elt?.querySelector<HTMLElement>(
					"[data-role='detail-clear-history']",
				);
				const listEl = this.elt?.querySelector<HTMLElement>(
					"[data-role='detail-run-list']",
				);
				if (emptyEl) emptyEl.hidden = false;
				if (clearBtn) clearBtn.hidden = true;
				if (listEl) listEl.hidden = true;
			}
		} catch (error) {
			this._showBanner(
				"error",
				error instanceof Error ? error.message : "Could not delete run.",
			);
			button.disabled = false;
		}
	}

	_handleRun() {
		if (this._running || this._captureOpening) return;
		const root = this.elt;
		if (!root) return;
		this._activeCapture?.cancel();
		this._activeCapture = null;

		let inputs: string[] = [];
		try {
			const parsed = JSON.parse(root.dataset.inputs || "[]");
			if (Array.isArray(parsed)) inputs = parsed.map(String);
		} catch {
			inputs = [];
		}

		if (inputs.length === 0) {
			void this._triggerRun({});
			return;
		}

		const box = root.querySelector<HTMLElement>("[data-role='detail-capture']");
		if (!box) {
			void this._triggerRun({});
			return;
		}
		this._captureOpening = true;
		void import("../shared/automationCapture.ts")
			.then(({ openInlineCapture }) => {
				if (this._destroyed || this._running || !this.elt) return;
				this._activeCapture = openInlineCapture({
					container: box,
					inputs,
					textPlaceholder: root.dataset.textPlaceholder || "",
					nearbyRoute: root.dataset.nearbyRoute || "/automations/nearby-places",
					directUploadRoute:
						root.dataset.directUploadRoute || "/automations/direct-upload",
					onSubmit: async (payload) => {
						this._activeCapture = null;
						await this._triggerRun(payload);
					},
					onCancel: () => {
						this._activeCapture = null;
					},
				});
			})
			.finally(() => {
				this._captureOpening = false;
			});
	}

	async _triggerRun(payload: AutomationRunPayload) {
		if (this._running) return;
		const root = this.elt;
		if (!root) return;
		const route = root.dataset.runRoute;
		if (!route) return;
		this._setRunningState(true);
		this._showBanner("error", null);
		this._showBanner("feedback", null);

		const response = await request.post<{
			ok?: boolean;
			error?: string;
			operation_key?: string | null;
			operation_revision?: number;
		}>(route, payload);
		if (!response?.ok) {
			this._setRunningState(false);
			this._showBanner(
				"error",
				response?.error || "Could not start automation.",
			);
			return;
		}
		if (response.operation_key) {
			root.dataset.operationKey = response.operation_key;
			root.dataset.operationRevision = String(response.operation_revision ?? 0);
		}
		this._pollUntilSettled();
	}

	_settleFinishedRun(status: string, reportUrl: string | null) {
		this._stopStatusPolling();
		const storageKey = this._justRanStorageKey();
		if (storageKey) {
			try {
				sessionStorage.setItem(
					storageKey,
					JSON.stringify({
						status: status || "executed",
						reportUrl,
					}),
				);
			} catch {
				// Ignore storage errors in private browsing.
			}
		}
		if (this.hash) {
			try {
				localStorage.setItem(`${this.hash}-active`, "history");
			} catch {
				// Ignore storage errors.
			}
		}
		this._dirty = false;
		window.location.reload();
	}

	_subscribeOperationPoll(
		opKey: string,
		revision: number,
		route: string,
		pollLifecycle: QueryLifecycle,
		token: NonNullable<ReturnType<QueryLifecycle["begin"]>>,
	): boolean {
		const coordinator = this.PollingCoordinator;
		if (!coordinator || !opKey) return false;
		let consecutiveErrors = 0;
		const MAX_POLL_ERRORS = 5;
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
				whileBlurred: () => true,
				onResult: async (result) => {
					if (this._destroyed || !pollLifecycle.isCurrent(token)) {
						unsubscribe?.();
						return;
					}
					if (result.status === "error") {
						consecutiveErrors += 1;
						if (consecutiveErrors >= MAX_POLL_ERRORS) {
							this._stopStatusPolling();
							this._setRunningState(false);
							this._showBanner(
								"error",
								"Lost connection while checking automation status. Reload to check progress.",
							);
						}
						return;
					}
					consecutiveErrors = 0;
					if (result.status === "unavailable") {
						await this._fetchFinalStatus(route, pollLifecycle, token);
						return;
					}
					if (result.status === "changed" && result.payload) {
						const payload = result.payload as {
							phase_label?: string;
							elapsed_seconds?: number;
							terminal?: boolean;
						};
						if (payload.terminal) {
							await this._fetchFinalStatus(route, pollLifecycle, token);
							return;
						}
						this._setRunningState(true, {
							phase_label: payload.phase_label,
							elapsed_seconds: payload.elapsed_seconds,
						});
					}
				},
			},
		);
		if (!unsubscribe) return false;
		this._pollUnsubscribe = unsubscribe;
		return true;
	}

	async _fetchFinalStatus(
		route: string,
		pollLifecycle: QueryLifecycle,
		token: NonNullable<ReturnType<QueryLifecycle["begin"]>>,
	) {
		this._stopStatusPolling();
		let response: AutomationStatusResponse | null | undefined;
		try {
			response = await request.get<AutomationStatusResponse>(route, null, {
				signal: token.signal,
			});
		} catch {
			response = null;
		}
		if (this._destroyed || !pollLifecycle.isCurrent(token)) return;
		if (!response?.ok || !response.automation) {
			this._setRunningState(false);
			this._showBanner(
				"error",
				"Lost connection while checking automation status. Reload to check progress.",
			);
			return;
		}
		const status = response.automation.last_status;
		if (status === "running") {
			const opKey = response.operation?.key || this.elt?.dataset.operationKey;
			const opRev = Number(response.operation?.revision ?? 0);
			if (
				opKey &&
				this._subscribeOperationPoll(opKey, opRev, route, pollLifecycle, token)
			) {
				this._setRunningState(true, response.operation ?? null);
				return;
			}
			this._setRunningState(true, response.operation ?? null);
			this._pollTimer = setTimeout(
				() => void this._fetchFinalStatus(route, pollLifecycle, token),
				2500,
			);
			return;
		}
		this._settleFinishedRun(status || "executed", response.report_url ?? null);
	}

	_pollUntilSettled() {
		const root = this.elt;
		const route = root?.dataset.statusRoute;
		if (!route || this._destroyed) return;
		this._stopStatusPolling();
		this._statusPoll ??= new QueryLifecycle();
		const pollLifecycle = this._statusPoll;
		const token = pollLifecycle.begin(route, { cancelTransport: true });
		if (!token) return;

		const opKey = root.dataset.operationKey?.trim() || "";
		const opRev = Number.parseInt(root.dataset.operationRevision || "0", 10);
		if (
			opKey &&
			this._subscribeOperationPoll(
				opKey,
				Number.isNaN(opRev) ? 0 : opRev,
				route,
				pollLifecycle,
				token,
			)
		) {
			return;
		}
		if (typeof this.ensurePollingCoordinator === "function" && opKey) {
			void this.ensurePollingCoordinator().then((coordinator) => {
				if (this._destroyed || !pollLifecycle.isCurrent(token)) return;
				if (
					coordinator &&
					this._subscribeOperationPoll(
						opKey,
						Number.isNaN(opRev) ? 0 : opRev,
						route,
						pollLifecycle,
						token,
					)
				) {
					return;
				}
				this._startLegacyStatusPoll(route, pollLifecycle, token);
			});
			return;
		}
		if (
			this.PollingCoordinator ||
			typeof this.ensurePollingCoordinator === "function"
		) {
			// Running automation without an inline operation key: bootstrap once via /status
			// to discover operation.key and hand off to PollingCoordinator.
			void (async () => {
				if (!this.PollingCoordinator && this.ensurePollingCoordinator) {
					await this.ensurePollingCoordinator();
				}
				if (this._destroyed || !pollLifecycle.isCurrent(token)) return;
				await this._fetchFinalStatus(route, pollLifecycle, token);
			})();
			return;
		}
		this._startLegacyStatusPoll(route, pollLifecycle, token);
	}

	_startLegacyStatusPoll(
		route: string,
		pollLifecycle: QueryLifecycle,
		token: NonNullable<ReturnType<QueryLifecycle["begin"]>>,
	) {
		let consecutiveFailures = 0;
		const MAX_POLL_FAILURES = 5;
		const check = async () => {
			if (this._destroyed || !pollLifecycle.isCurrent(token)) return;
			this._pollTimer = null;
			let response: AutomationStatusResponse | null | undefined;
			try {
				response = await request.get<AutomationStatusResponse>(route, null, {
					signal: token.signal,
				});
			} catch {
				response = null;
			}
			if (this._destroyed || !pollLifecycle.isCurrent(token)) return;
			if (!response?.ok || !response.automation) {
				consecutiveFailures += 1;
				if (consecutiveFailures < MAX_POLL_FAILURES) {
					this._pollTimer = setTimeout(() => void check(), 2500);
					return;
				}
				this._pollTimer = null;
				this._setRunningState(false);
				this._showBanner(
					"error",
					"Lost connection while checking automation status. Reload to check progress.",
				);
				return;
			}
			consecutiveFailures = 0;
			const status = response.automation.last_status;
			if (status === "running") {
				this._setRunningState(true, response.operation ?? null);
				this._pollTimer = setTimeout(() => void check(), 2500);
				return;
			}
			this._settleFinishedRun(
				status || "executed",
				response.report_url ?? null,
			);
		};
		this._pollTimer = setTimeout(() => void check(), 2000);
	}
}
