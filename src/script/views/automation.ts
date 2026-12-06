import type { SelectBox } from "../elements/combobox/index.ts";
import { STYLES } from "../generated/styles.mjs";
import type {
	AutomationRunPayload,
	InlineCaptureHandle,
} from "../shared/automationCapture.ts";
import {
	readTriggerValue,
	setActionButtonBusy,
	setTriggerValue,
	syncAutomationSelect,
} from "../shared/automationForm.ts";
import { QueryLifecycle } from "../shared/queryLifecycle.ts";
import { request } from "../shared/request.ts";
import { moveNode } from "../shared/utilities.ts";
import type ViewComponent from "./base/component.ts";
import type { SubcomponentEvent } from "./base/component.ts";
import Entity from "./base/entity.ts";
import type { ViewRoot } from "./base/shell.ts";

interface AutomationDraft {
	name: string;
	prompt: string;
	trigger: string;
	schedule: {
		time?: string;
		weekdays?: number[];
		day_of_month?: number;
		last_day_of_month?: boolean;
	};
	inputs: {
		types?: string[];
		text_placeholder?: string;
		keep_voice_file?: boolean;
	};
	execution_mode: string;
	delivery: {
		notify?: boolean;
		email_self?: boolean;
		skip_if_empty?: boolean;
	};
	unsupported_requests?: string[];
}

interface AutomationStatusResponse {
	ok?: boolean;
	report_url?: string | null;
	automation?: { last_status?: string };
	operation?: {
		phase_label?: string;
		elapsed_seconds?: number;
	} | null;
}

export default class AutomationView extends Entity {
	declare _activeCapture: InlineCaptureHandle | null;
	declare _pollTimer: ReturnType<typeof setTimeout> | null;
	declare _statusPoll: QueryLifecycle;
	declare _selects: SelectBox[];
	declare _selectsPromise: Promise<SelectBox[]> | null;
	declare _captureOpening: boolean;
	declare _revising: boolean;
	declare _saving: boolean;
	declare _running: boolean;
	declare _dirty: boolean;

	constructor(elt: ViewRoot) {
		super(elt);
		this._defaultTabId = "configuration";
		this._activeCapture = null;
		this._pollTimer = null;
		this._statusPoll = new QueryLifecycle();
		this._selects = [];
		this._selectsPromise = null;
		this._captureOpening = false;
		this._revising = false;
		this._saving = false;
		this._running = false;
		this._dirty = false;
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

	destroy() {
		this._captureOpening = false;
		this._activeCapture?.cancel();
		this._activeCapture = null;
		if (this._pollTimer) {
			clearTimeout(this._pollTimer);
			this._pollTimer = null;
		}
		this._statusPoll?.destroy();
		for (const box of this._selects) {
			box.destroy();
		}
		this._selects = [];
		super.destroy();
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
					target.closest("[data-role='detail-revise-input']")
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
		const anchor = root.querySelector<HTMLElement>(
			"[data-nav='view'] [data-menu-anchor]",
		);
		const titleSpan = anchor?.querySelector<HTMLElement>("[data-role='title']");
		if (!anchor || !titleSpan) return;
		if (anchor.querySelector("[data-role='rename-form']")) return;

		const originalName = titleSpan.textContent?.trim() || "";
		const menuWrap = anchor.querySelector<HTMLElement>("[lp-menu='title']");
		titleSpan.hidden = true;
		if (menuWrap) menuWrap.hidden = true;

		const form = document.createElement("form");
		form.dataset.role = "rename-form";
		form.className = STYLES.page.rename.form;

		const input = document.createElement("input");
		input.type = "text";
		input.name = "name";
		input.autocomplete = "off";
		input.setAttribute("data-1p-ignore", "");
		input.maxLength = 100;
		input.value = originalName;
		input.setAttribute("aria-label", "Automation name");
		input.className = STYLES.page.rename.input;
		form.appendChild(input);

		anchor.appendChild(form);
		input.focus({ preventScroll: true });
		input.select();

		let finished = false;
		const restore = () => {
			form.remove();
			titleSpan.hidden = false;
			if (menuWrap) menuWrap.hidden = false;
		};

		const commit = async () => {
			if (finished) return;
			finished = true;
			const nextName = input.value.trim();
			const route = root.dataset.updateRoute;
			if (!nextName || nextName === originalName || !route) {
				restore();
				return;
			}
			input.disabled = true;
			try {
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
			} finally {
				restore();
			}
		};

		form.addEventListener("submit", (event) => {
			event.preventDefault();
			void commit();
		});
		input.addEventListener("blur", () => {
			void commit();
		});
		input.addEventListener("keydown", (event) => {
			if (event.key === "Escape") {
				event.preventDefault();
				finished = true;
				restore();
			}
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
		} else {
			this._setDirty(false);
		}
		this._syncEditButtons();
		this._syncEditFields();
	}

	_syncEditFields() {
		const root = this.elt;
		if (!root) return;
		const trigger = readTriggerValue(root, "edit-trigger");
		const isScheduled = trigger !== "manual";

		const setHidden = (role: string, hidden: boolean) => {
			const el = root.querySelector<HTMLElement>(`[data-role='${role}']`);
			if (el) el.hidden = hidden;
		};

		setHidden("edit-schedule-fields", !isScheduled);
		setHidden("edit-weekly-fields", trigger !== "weekly");
		setHidden("edit-monthly-fields", trigger !== "monthly");

		const lastDayChecked = Boolean(
			root.querySelector<HTMLInputElement>("[data-role='edit-last-day']")
				?.checked,
		);
		setHidden("edit-monthly-day-wrap", lastDayChecked);

		setHidden("edit-input-fields", isScheduled);

		const locationChecked = Boolean(
			root.querySelector<HTMLInputElement>("[data-role='edit-input-location']")
				?.checked,
		);
		setHidden("edit-location-note", !locationChecked || isScheduled);

		const textChecked = Boolean(
			root.querySelector<HTMLInputElement>("[data-role='edit-input-text']")
				?.checked,
		);
		setHidden("edit-placeholder", !textChecked || isScheduled);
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
		const root = this.elt;
		if (!root) return;
		const setVal = (role: string, val: string) => {
			const el = root.querySelector<HTMLInputElement | HTMLTextAreaElement>(
				`[data-role='${role}']`,
			);
			if (el) el.value = val;
		};
		const setChk = (role: string, checked: boolean) => {
			const el = root.querySelector<HTMLInputElement>(`[data-role='${role}']`);
			if (el) el.checked = checked;
		};

		setVal("edit-name", draft.name || "");
		setTriggerValue(root, "edit-trigger", draft.trigger || "manual");
		syncAutomationSelect(
			root.querySelector<HTMLSelectElement>("[data-role='edit-mode']"),
			draft.execution_mode || "review",
		);
		syncAutomationSelect(
			root.querySelector<HTMLSelectElement>("[data-role='edit-time']"),
			draft.schedule?.time || "08:00",
			{ formatAsTime: true },
		);
		syncAutomationSelect(
			root.querySelector<HTMLSelectElement>("[data-role='edit-day']"),
			String(draft.schedule?.day_of_month ?? 1),
		);
		setChk("edit-last-day", Boolean(draft.schedule?.last_day_of_month));
		const weekdays = new Set(draft.schedule?.weekdays || []);
		for (const box of root.querySelectorAll<HTMLInputElement>(
			"[data-role='edit-weekday']",
		)) {
			box.checked = weekdays.has(Number(box.value));
		}
		const types = new Set(draft.inputs?.types || []);
		setChk("edit-input-location", types.has("location"));
		setChk("edit-input-voice", types.has("voice"));
		setChk("edit-input-text", types.has("text"));
		setVal("edit-placeholder", draft.inputs?.text_placeholder || "");
		setChk("edit-delivery-notify", draft.delivery?.notify !== false);
		setChk("edit-delivery-email", Boolean(draft.delivery?.email_self));
		setChk("edit-delivery-skip", Boolean(draft.delivery?.skip_if_empty));
		setVal("edit-prompt", draft.prompt || "");

		const warnList = root.querySelector<HTMLElement>(
			"[data-role='detail-revise-warnings']",
		);
		const warnings = draft.unsupported_requests || [];
		if (warnList) {
			warnList.replaceChildren();
			for (const msg of warnings) {
				const li = document.createElement("li");
				li.textContent = msg;
				warnList.appendChild(li);
			}
			warnList.hidden = warnings.length === 0;
		}
		this._syncEditFields();
		this._setDirty(true);
	}

	_collectEditPayload(root: HTMLElement) {
		const weekdays: number[] = [];
		for (const box of root.querySelectorAll<HTMLInputElement>(
			"[data-role='edit-weekday']",
		)) {
			if (box.checked) weekdays.push(Number(box.value));
		}
		const inputTypes: string[] = [];
		for (const name of ["location", "voice", "text"]) {
			if (
				root.querySelector<HTMLInputElement>(`[data-role='edit-input-${name}']`)
					?.checked
			) {
				inputTypes.push(name);
			}
		}

		return {
			name:
				root
					.querySelector<HTMLInputElement>("[data-role='edit-name']")
					?.value.trim() || "",
			prompt:
				root
					.querySelector<HTMLTextAreaElement>("[data-role='edit-prompt']")
					?.value.trim() || "",
			trigger: readTriggerValue(root, "edit-trigger"),
			schedule: {
				time:
					root.querySelector<HTMLSelectElement>("[data-role='edit-time']")
						?.value || "08:00",
				weekdays,
				day_of_month: Number(
					root.querySelector<HTMLSelectElement>("[data-role='edit-day']")
						?.value || "1",
				),
				last_day_of_month: Boolean(
					root.querySelector<HTMLInputElement>("[data-role='edit-last-day']")
						?.checked,
				),
			},
			inputs: {
				types: inputTypes,
				text_placeholder:
					root
						.querySelector<HTMLInputElement>("[data-role='edit-placeholder']")
						?.value.trim() || "",
			},
			execution_mode:
				root.querySelector<HTMLSelectElement>("[data-role='edit-mode']")
					?.value || "review",
			delivery: {
				notify: Boolean(
					root.querySelector<HTMLInputElement>(
						"[data-role='edit-delivery-notify']",
					)?.checked,
				),
				email_self: Boolean(
					root.querySelector<HTMLInputElement>(
						"[data-role='edit-delivery-email']",
					)?.checked,
				),
				skip_if_empty: Boolean(
					root.querySelector<HTMLInputElement>(
						"[data-role='edit-delivery-skip']",
					)?.checked,
				),
			},
		};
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
		const response = await request.post<{ ok?: boolean; error?: string }>(
			route,
			{ enabled: !currentlyEnabled },
		);
		if (!response?.ok) {
			this._showBanner(
				"error",
				response?.error || "Could not update automation state.",
			);
			return;
		}
		window.location.reload();
	}

	async _clearHistory() {
		const root = this.elt;
		if (!root) return;
		const route = root.dataset.historyRoute;
		if (!route) return;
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
			window.location.reload();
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
		}>(route, payload);
		if (!response?.ok) {
			this._setRunningState(false);
			this._showBanner(
				"error",
				response?.error || "Could not start automation.",
			);
			return;
		}
		this._pollUntilSettled();
	}

	_pollUntilSettled() {
		const root = this.elt;
		const route = root?.dataset.statusRoute;
		if (!route || this._destroyed) return;
		if (this._pollTimer) {
			clearTimeout(this._pollTimer);
			this._pollTimer = null;
		}
		this._statusPoll ??= new QueryLifecycle();
		const pollLifecycle = this._statusPoll;
		const token = pollLifecycle.begin(route, { cancelTransport: true });
		if (!token) return;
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
			this._pollTimer = null;
			const storageKey = this._justRanStorageKey();
			if (storageKey) {
				try {
					sessionStorage.setItem(
						storageKey,
						JSON.stringify({
							status: status || "executed",
							reportUrl: response.report_url ?? null,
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
			window.location.reload();
		};
		this._pollTimer = setTimeout(() => void check(), 2000);
	}
}
