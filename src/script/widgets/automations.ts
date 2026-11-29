import { BaseList, type ListAttributes } from "../elements/base/baseList.ts";
import {
	type AutomationRunPayload,
	type InlineCaptureHandle,
	openInlineCapture,
} from "../shared/automationCapture.ts";
import { createIcon } from "../shared/icons.ts";
import { request } from "../shared/request.ts";
import { withTransition } from "../shared/transitions.ts";
import type { WidgetSettings } from "../types/widgets.d.ts";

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
	automation?: AutomationPayload;
	error?: string;
}

interface StatusResponse {
	ok?: boolean;
	automation?: AutomationPayload;
	report_url?: string | null;
}

type AutomationComponent = {
	elt: HTMLElement;
	name: string;
	show?(name: string): Promise<unknown>;
	widgets?: Record<string, unknown>;
};

export class CreateAutomation {
	declare target: HTMLFormElement;
	declare component: AutomationComponent;
	declare view: { addFlash?: (msg: string, kind?: string) => void };
	declare name: string;
	declare active: boolean;
	declare visible: boolean;
	declare _bound: boolean;
	declare _keepVoiceFile: boolean;

	constructor(
		attributes: WidgetSettings<AutomationComponent> & {
			target: HTMLElement;
		},
	) {
		this.target = attributes.target as HTMLFormElement;
		this.component = attributes.component;
		this.view = (attributes.view ?? {}) as typeof this.view;
		this.name = attributes.name || "CreateAutomation";
		this.active = false;
		this.visible = false;
		this._bound = false;
		this._keepVoiceFile = false;
	}

	async init() {
		if (this._bound) return;
		this._bound = true;

		const draftBtn = this.target.querySelector<HTMLButtonElement>(
			"[data-role='automation-draft-submit']",
		);
		draftBtn?.addEventListener("click", () => void this._draft());

		const backBtn = this.target.querySelector<HTMLButtonElement>(
			"[data-role='automation-back-step']",
		);
		backBtn?.addEventListener("click", () => this._showStep(1));

		const triggerSelect = this.target.querySelector<HTMLSelectElement>(
			"[data-role='automation-field-trigger']",
		);
		triggerSelect?.addEventListener("change", () => this._syncDynamicFields());

		const textCheck = this.target.querySelector<HTMLInputElement>(
			"[data-role='automation-input-text']",
		);
		textCheck?.addEventListener("change", () => this._syncDynamicFields());

		this.target.addEventListener("submit", (event) => {
			event.preventDefault();
			void this._save();
		});
	}

	enable() {
		this.active = true;
		this.visible = true;
		this._syncDynamicFields();
	}

	disable() {
		this.active = false;
		this.visible = false;
	}

	reconcile() {
		this.target.dataset.visible = this.visible ? "true" : "false";
	}

	destroy() {
		this.active = false;
		this.visible = false;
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
	}

	_setError(role: string, message: string | null) {
		const el = this.target.querySelector<HTMLElement>(`[data-role='${role}']`);
		if (!el) return;
		el.textContent = message || "";
		el.hidden = !message;
	}

	_syncDynamicFields() {
		const trigger =
			this.target.querySelector<HTMLSelectElement>(
				"[data-role='automation-field-trigger']",
			)?.value || "manual";
		const isScheduled = trigger !== "manual";

		const schedBox = this.target.querySelector<HTMLElement>(
			"[data-role='automation-schedule-fields']",
		);
		if (schedBox) schedBox.hidden = !isScheduled;

		const weeklyBox = this.target.querySelector<HTMLElement>(
			"[data-role='automation-weekly-fields']",
		);
		if (weeklyBox) weeklyBox.hidden = trigger !== "weekly";

		const monthlyBox = this.target.querySelector<HTMLElement>(
			"[data-role='automation-monthly-fields']",
		);
		if (monthlyBox) monthlyBox.hidden = trigger !== "monthly";

		const monthlyLast = this.target.querySelector<HTMLElement>(
			"[data-role='automation-monthly-last']",
		);
		if (monthlyLast) monthlyLast.hidden = trigger !== "monthly";

		const inputsBox = this.target.querySelector<HTMLElement>(
			"[data-role='automation-input-fields']",
		);
		if (inputsBox) inputsBox.hidden = isScheduled;

		const textChecked = Boolean(
			this.target.querySelector<HTMLInputElement>(
				"[data-role='automation-input-text']",
			)?.checked,
		);
		const placeholderEl = this.target.querySelector<HTMLInputElement>(
			"[data-role='automation-field-placeholder']",
		);
		if (placeholderEl) placeholderEl.hidden = !textChecked || isScheduled;
	}

	async _draft() {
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
		const draftText =
			draftBtn?.querySelector<HTMLElement>("[data-role='text']");
		const draftIcon =
			draftBtn?.querySelector<HTMLElement>("[data-role='icon']");
		const route = this.target.dataset.draftRoute || "/automations/draft";
		if (draftBtn) {
			draftBtn.disabled = true;
			if (draftText) draftText.textContent = "Drafting…";
			else draftBtn.textContent = "Drafting…";
			if (draftIcon) draftIcon.replaceChildren(createIcon("spinner"));
		}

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
			if (draftBtn) {
				draftBtn.disabled = false;
				if (draftText) draftText.textContent = "Draft Automation";
				else draftBtn.textContent = "Draft Automation";
				if (draftIcon) draftIcon.replaceChildren(createIcon("generate"));
			}
		}
	}

	_applyDraft(draft: AutomationDraft) {
		const setVal = (role: string, val: string) => {
			const el = this.target.querySelector<
				HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement
			>(`[data-role='${role}']`);
			if (el) el.value = val;
		};
		const setChk = (role: string, checked: boolean) => {
			const el = this.target.querySelector<HTMLInputElement>(
				`[data-role='${role}']`,
			);
			if (el) el.checked = checked;
		};

		setVal("automation-field-name", draft.name || "");
		setVal("automation-field-trigger", draft.trigger || "manual");
		setVal("automation-field-mode", draft.execution_mode || "review");
		setVal("automation-field-time", draft.schedule?.time || "08:00");
		setVal("automation-field-day", String(draft.schedule?.day_of_month ?? 1));
		setChk(
			"automation-field-last-day",
			Boolean(draft.schedule?.last_day_of_month),
		);

		const weekdays = new Set(draft.schedule?.weekdays || []);
		for (const box of this.target.querySelectorAll<HTMLInputElement>(
			"[data-role='automation-field-weekday']",
		)) {
			box.checked = weekdays.has(Number(box.value));
		}

		const types = new Set(draft.inputs?.types || []);
		setChk("automation-input-location", types.has("location"));
		setChk("automation-input-voice", types.has("voice"));
		setChk("automation-input-text", types.has("text"));
		setVal(
			"automation-field-placeholder",
			draft.inputs?.text_placeholder || "",
		);
		this._keepVoiceFile = Boolean(draft.inputs?.keep_voice_file);

		setChk("automation-delivery-notify", draft.delivery?.notify !== false);
		setChk("automation-delivery-email", Boolean(draft.delivery?.email_self));
		setChk("automation-delivery-skip", Boolean(draft.delivery?.skip_if_empty));
		setVal("automation-field-prompt", draft.prompt || "");

		const warnWrap = this.target.querySelector<HTMLElement>(
			"[data-role='automation-unsupported']",
		);
		const warnList = this.target.querySelector<HTMLElement>(
			"[data-role='automation-unsupported-list']",
		);
		const warnings = draft.unsupported_requests || [];
		if (warnWrap && warnList) {
			warnList.innerHTML = "";
			for (const item of warnings) {
				const li = document.createElement("li");
				li.textContent = item;
				warnList.appendChild(li);
			}
			warnWrap.hidden = warnings.length === 0;
		}
		this._syncDynamicFields();
	}

	async _save() {
		this._setError("automation-save-error", null);
		const saveBtn = this.target.querySelector<HTMLButtonElement>(
			"[data-role='automation-save-submit']",
		);
		const route = this.target.dataset.createRoute || "/automations";

		const trigger =
			this.target.querySelector<HTMLSelectElement>(
				"[data-role='automation-field-trigger']",
			)?.value || "manual";
		const weekdays: number[] = [];
		for (const box of this.target.querySelectorAll<HTMLInputElement>(
			"[data-role='automation-field-weekday']",
		)) {
			if (box.checked) weekdays.push(Number(box.value));
		}
		const inputTypes: string[] = [];
		if (
			this.target.querySelector<HTMLInputElement>(
				"[data-role='automation-input-location']",
			)?.checked
		) {
			inputTypes.push("location");
		}
		if (
			this.target.querySelector<HTMLInputElement>(
				"[data-role='automation-input-voice']",
			)?.checked
		) {
			inputTypes.push("voice");
		}
		if (
			this.target.querySelector<HTMLInputElement>(
				"[data-role='automation-input-text']",
			)?.checked
		) {
			inputTypes.push("text");
		}

		const payload = {
			name:
				this.target
					.querySelector<HTMLInputElement>(
						"[data-role='automation-field-name']",
					)
					?.value.trim() || "",
			prompt:
				this.target
					.querySelector<HTMLTextAreaElement>(
						"[data-role='automation-field-prompt']",
					)
					?.value.trim() || "",
			trigger,
			schedule: {
				time:
					this.target.querySelector<HTMLInputElement>(
						"[data-role='automation-field-time']",
					)?.value || "08:00",
				weekdays,
				day_of_month: Number(
					this.target.querySelector<HTMLInputElement>(
						"[data-role='automation-field-day']",
					)?.value || "1",
				),
				last_day_of_month: Boolean(
					this.target.querySelector<HTMLInputElement>(
						"[data-role='automation-field-last-day']",
					)?.checked,
				),
			},
			inputs: {
				types: inputTypes,
				text_placeholder:
					this.target
						.querySelector<HTMLInputElement>(
							"[data-role='automation-field-placeholder']",
						)
						?.value.trim() || "",
				keep_voice_file: this._keepVoiceFile,
			},
			execution_mode:
				this.target.querySelector<HTMLSelectElement>(
					"[data-role='automation-field-mode']",
				)?.value || "review",
			delivery: {
				notify: Boolean(
					this.target.querySelector<HTMLInputElement>(
						"[data-role='automation-delivery-notify']",
					)?.checked,
				),
				email_self: Boolean(
					this.target.querySelector<HTMLInputElement>(
						"[data-role='automation-delivery-email']",
					)?.checked,
				),
				skip_if_empty: Boolean(
					this.target.querySelector<HTMLInputElement>(
						"[data-role='automation-delivery-skip']",
					)?.checked,
				),
			},
		};

		if (saveBtn) {
			saveBtn.disabled = true;
			saveBtn.textContent = "Saving…";
		}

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
			await this._reloadAutomationList();
		} catch (error) {
			this._setError(
				"automation-save-error",
				error instanceof Error ? error.message : "Could not save automation.",
			);
		} finally {
			if (saveBtn) {
				saveBtn.disabled = false;
				saveBtn.textContent = "Save Automation";
			}
		}
	}

	async _reloadAutomationList() {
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
			if (fresh) {
				await withTransition(() => {
					listEl.innerHTML = fresh.innerHTML;
					listEl.dataset.nearbyRoute = fresh.dataset.nearbyRoute || "";
					listEl.dataset.directUploadRoute =
						fresh.dataset.directUploadRoute || "";
				});
			}
		}
		if (typeof this.component.show === "function") {
			await this.component.show("AutomationList");
		}
	}
}

export class AutomationList extends BaseList {
	declare _activeCapture: InlineCaptureHandle | null;
	declare _pollTimers: Map<string, ReturnType<typeof setTimeout>>;
	declare _clickBound: boolean;

	constructor(attributes: ListAttributes) {
		super(attributes);
		this._activeCapture = null;
		this._pollTimers = new Map();
		this._clickBound = false;
	}

	async init() {
		if (!this._clickBound) {
			this._clickBound = true;
			this.target.addEventListener("click", (event) => {
				const btn = (
					event.target as HTMLElement | null
				)?.closest<HTMLButtonElement>("[data-role='automation-play']");
				if (!btn) return;
				const row = btn.closest<HTMLElement>("[data-role='automation-item']");
				if (!row) return;
				event.preventDefault();
				this._handlePlay(row, btn);
			});
		}
		this._resumeActivePolls();
	}

	destroy() {
		this._activeCapture?.cancel();
		this._activeCapture = null;
		for (const timer of this._pollTimers.values()) {
			clearTimeout(timer);
		}
		this._pollTimers.clear();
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
		playBtn.disabled = true;
		row.dataset.status = "running";
		this._renderStatusPill(row, "running", null, true);

		try {
			const response = await request.post<RunResponse>(route, payload);
			if (!response?.ok) {
				playBtn.disabled = false;
				row.dataset.status = "failed";
				this._showRowFeedback(
					row,
					response?.error || "Could not start automation.",
					null,
				);
				return;
			}
			this._pollStatus(row);
		} catch (error) {
			playBtn.disabled = false;
			row.dataset.status = "failed";
			this._showRowFeedback(
				row,
				error instanceof Error ? error.message : "Could not start automation.",
				null,
			);
		}
	}

	_pollStatus(row: HTMLElement) {
		const key = row.dataset.automationKey || "";
		const route = row.dataset.statusRoute;
		if (!key || !route) return;

		const existing = this._pollTimers.get(key);
		if (existing) clearTimeout(existing);

		const poll = async () => {
			if (!row.isConnected) {
				this._pollTimers.delete(key);
				return;
			}
			try {
				const response = await request.get<StatusResponse>(route);
				const auto = response?.automation;
				if (!auto) return;
				row.dataset.status = auto.last_status;
				if (auto.last_status === "running") {
					const next = setTimeout(() => void poll(), 2500);
					this._pollTimers.set(key, next);
					return;
				}
				this._pollTimers.delete(key);
				const playBtn = row.querySelector<HTMLButtonElement>(
					"[data-role='automation-play']",
				);
				if (playBtn) playBtn.disabled = false;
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
			} catch {
				this._pollTimers.delete(key);
			}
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
		const titleRow = row.querySelector<HTMLElement>(
			"[data-role='automation-title']",
		)?.parentElement;
		if (!titleRow) return;
		titleRow.querySelector("[data-role='automation-status-pill']")?.remove();

		if (status === "running") {
			const span = document.createElement("span");
			span.dataset.role = "automation-status-pill";
			span.className =
				"inline-flex items-center gap-1 rounded-full border border-base-light/50 bg-base-bg px-2 py-0.5 text-xs font-semibold text-base-dark";
			span.textContent = "Running…";
			titleRow.appendChild(span);
		} else if (status === "needs_review" && reportUrl) {
			const link = document.createElement("a");
			link.href = reportUrl;
			link.dataset.role = "automation-status-pill";
			link.className =
				"inline-flex items-center rounded-full border border-task-light bg-task-bg px-2 py-0.5 text-xs font-semibold text-task-dark hover:underline";
			link.textContent = "Needs review →";
			titleRow.appendChild(link);
		} else if (status === "failed") {
			const link = document.createElement("a");
			link.href = reportUrl || "#";
			link.dataset.role = "automation-status-pill";
			link.className =
				"inline-flex items-center rounded-full border border-delete-light bg-delete-bg px-2 py-0.5 text-xs font-semibold text-delete-dark hover:underline";
			link.textContent = enabled ? "Failed" : "Failed · Paused";
			titleRow.appendChild(link);
		}
	}

	_showRowFeedback(row: HTMLElement, message: string, linkUrl: string | null) {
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
