import type { SelectBox } from "../elements/combobox/index.ts";
import { createIcon } from "./icons.ts";

type SelectHost = HTMLElement & { _lp_combobox?: SelectBox };

export function formatTimeLabel(hhmm: string): string {
	const match = /^(\d{1,2}):(\d{2})$/.exec(hhmm.trim());
	if (!match) return hhmm;
	const hours24 = Number.parseInt(match[1], 10);
	const minutes = match[2];
	if (Number.isNaN(hours24) || hours24 < 0 || hours24 > 23) return hhmm;
	const suffix = hours24 >= 12 ? "PM" : "AM";
	const hours12 = hours24 % 12 || 12;
	return `${hours12}:${minutes} ${suffix}`;
}

export function syncAutomationSelect(
	select: HTMLSelectElement | null,
	value: string,
	{ formatAsTime = false }: { formatAsTime?: boolean } = {},
) {
	if (!select) return;
	const normalized = String(value || "").trim();
	if (normalized) {
		const existing = Array.from(select.options).find(
			(opt) => opt.value === normalized,
		);
		if (!existing) {
			const opt = document.createElement("option");
			opt.value = normalized;
			opt.textContent = formatAsTime ? formatTimeLabel(normalized) : normalized;
			const insertBefore = Array.from(select.options).find(
				(candidate) => candidate.value > normalized,
			);
			if (insertBefore) {
				select.insertBefore(opt, insertBefore);
			} else {
				select.appendChild(opt);
			}
		}
		select.value = normalized;
	}

	const combobox = select.closest<SelectHost>("[lp-select]")?._lp_combobox;
	if (!combobox) return;

	combobox.items = Array.from(select.options)
		.filter((option) => option.value)
		.map((option) => ({
			id: option.value,
			name: option.textContent ?? "",
			kind: select.dataset.kind || "default",
			disabled: option.disabled,
		}));
	combobox.updatePanel(combobox.results.create(combobox.items));
	combobox.values.clear();
	if (select.value) combobox.values.add(select.value);
	combobox.updateSelect(true);
}

export function readTriggerValue(root: ParentNode, role: string): string {
	const checked = root.querySelector<HTMLInputElement>(
		`input[type='radio'][data-role='${role}']:checked`,
	);
	return checked?.value || "manual";
}

export function setTriggerValue(root: ParentNode, role: string, value: string) {
	const normalized = value || "manual";
	for (const radio of root.querySelectorAll<HTMLInputElement>(
		`input[type='radio'][data-role='${role}']`,
	)) {
		radio.checked = radio.value === normalized;
	}
}

export function setActionButtonBusy(
	button: HTMLButtonElement | null,
	busy: boolean,
	options: {
		busyText: string;
		idleText: string;
		idleIcon?: string | null;
	},
) {
	if (!button) return;
	button.setAttribute("aria-busy", busy ? "true" : "false");
	button.classList.toggle("pointer-events-none", busy);

	const textEl = button.querySelector<HTMLElement>("[data-role='text']");
	const iconEl = button.querySelector<HTMLElement>("[data-role='icon']");
	const nextText = busy ? options.busyText : options.idleText;
	if (textEl) {
		textEl.textContent = nextText;
	} else {
		button.textContent = nextText;
	}

	if (iconEl) {
		const nextIcon = busy ? "spinner" : (options.idleIcon ?? null);
		if (nextIcon) {
			iconEl.replaceChildren(createIcon(nextIcon));
			iconEl.dataset.visible = "true";
		} else {
			iconEl.replaceChildren();
			iconEl.dataset.visible = "false";
		}
	}
}

export interface AutomationDraft {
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

export interface AutomationDraftWarningOptions {
	listRole: string;
	wrapRole?: string;
}

export function syncAutomationDynamicFields(root: ParentNode, prefix: string) {
	const trigger = readTriggerValue(root, `${prefix}trigger`);
	const isScheduled = trigger !== "manual";

	const setHidden = (role: string, hidden: boolean) => {
		const el = root.querySelector<HTMLElement>(`[data-role='${role}']`);
		if (el) el.hidden = hidden;
	};

	setHidden(`${prefix}schedule-fields`, !isScheduled);
	setHidden(`${prefix}weekly-fields`, trigger !== "weekly");
	setHidden(`${prefix}monthly-fields`, trigger !== "monthly");

	const lastDayChecked = Boolean(
		root.querySelector<HTMLInputElement>(`[data-role='${prefix}last-day']`)
			?.checked,
	);
	setHidden(`${prefix}monthly-day-wrap`, lastDayChecked);

	setHidden(`${prefix}input-fields`, isScheduled);

	const locationChecked = Boolean(
		root.querySelector<HTMLInputElement>(
			`[data-role='${prefix}input-location']`,
		)?.checked,
	);
	setHidden(`${prefix}location-note`, !locationChecked || isScheduled);

	const textChecked = Boolean(
		root.querySelector<HTMLInputElement>(`[data-role='${prefix}input-text']`)
			?.checked,
	);
	setHidden(`${prefix}placeholder`, !textChecked || isScheduled);
}

export function applyAutomationDraft(
	root: ParentNode,
	prefix: string,
	draft: AutomationDraft,
	warningOpts?: AutomationDraftWarningOptions,
) {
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

	setVal(`${prefix}name`, draft.name || "");
	setTriggerValue(root, `${prefix}trigger`, draft.trigger || "manual");
	syncAutomationSelect(
		root.querySelector<HTMLSelectElement>(`[data-role='${prefix}mode']`),
		draft.execution_mode || "review",
	);
	syncAutomationSelect(
		root.querySelector<HTMLSelectElement>(`[data-role='${prefix}time']`),
		draft.schedule?.time || "08:00",
		{ formatAsTime: true },
	);
	syncAutomationSelect(
		root.querySelector<HTMLSelectElement>(`[data-role='${prefix}day']`),
		String(draft.schedule?.day_of_month ?? 1),
	);
	setChk(`${prefix}last-day`, Boolean(draft.schedule?.last_day_of_month));

	const weekdays = new Set(draft.schedule?.weekdays || []);
	for (const box of root.querySelectorAll<HTMLInputElement>(
		`[data-role='${prefix}weekday']`,
	)) {
		box.checked = weekdays.has(Number(box.value));
	}

	const types = new Set(draft.inputs?.types || []);
	setChk(`${prefix}input-location`, types.has("location"));
	setChk(`${prefix}input-voice`, types.has("voice"));
	setChk(`${prefix}input-text`, types.has("text"));
	setChk(`${prefix}input-image`, types.has("image"));
	setVal(`${prefix}placeholder`, draft.inputs?.text_placeholder || "");
	setChk(`${prefix}delivery-notify`, draft.delivery?.notify !== false);
	setChk(`${prefix}delivery-email`, Boolean(draft.delivery?.email_self));
	setChk(`${prefix}delivery-skip`, Boolean(draft.delivery?.skip_if_empty));
	setVal(`${prefix}prompt`, draft.prompt || "");

	if (warningOpts) {
		const warnList = root.querySelector<HTMLElement>(
			`[data-role='${warningOpts.listRole}']`,
		);
		const warnContainer = warningOpts.wrapRole
			? root.querySelector<HTMLElement>(`[data-role='${warningOpts.wrapRole}']`)
			: warnList;
		const warnings = draft.unsupported_requests || [];
		if (warnContainer && warnList) {
			warnList.replaceChildren();
			for (const msg of warnings) {
				const li = document.createElement("li");
				li.textContent = msg;
				warnList.appendChild(li);
			}
			warnContainer.hidden = warnings.length === 0;
		}
	}

	syncAutomationDynamicFields(root, prefix);
}

export function collectAutomationPayload(
	root: ParentNode,
	prefix: string,
	extraInputs?: Record<string, unknown>,
) {
	const weekdays: number[] = [];
	for (const box of root.querySelectorAll<HTMLInputElement>(
		`[data-role='${prefix}weekday']`,
	)) {
		if (box.checked) weekdays.push(Number(box.value));
	}
	const inputTypes: string[] = [];
	for (const inputName of ["location", "voice", "text", "image"]) {
		if (
			root.querySelector<HTMLInputElement>(
				`[data-role='${prefix}input-${inputName}']`,
			)?.checked
		) {
			inputTypes.push(inputName);
		}
	}

	return {
		name:
			root
				.querySelector<HTMLInputElement>(`[data-role='${prefix}name']`)
				?.value.trim() || "",
		prompt:
			root
				.querySelector<HTMLTextAreaElement>(`[data-role='${prefix}prompt']`)
				?.value.trim() || "",
		trigger: readTriggerValue(root, `${prefix}trigger`),
		schedule: {
			time:
				root.querySelector<HTMLSelectElement>(`[data-role='${prefix}time']`)
					?.value || "08:00",
			weekdays,
			day_of_month: Number(
				root.querySelector<HTMLSelectElement>(`[data-role='${prefix}day']`)
					?.value || "1",
			),
			last_day_of_month: Boolean(
				root.querySelector<HTMLInputElement>(`[data-role='${prefix}last-day']`)
					?.checked,
			),
		},
		inputs: {
			types: inputTypes,
			text_placeholder:
				root
					.querySelector<HTMLInputElement>(`[data-role='${prefix}placeholder']`)
					?.value.trim() || "",
			...(extraInputs ?? {}),
		},
		execution_mode:
			root.querySelector<HTMLSelectElement>(`[data-role='${prefix}mode']`)
				?.value || "review",
		delivery: {
			notify: Boolean(
				root.querySelector<HTMLInputElement>(
					`[data-role='${prefix}delivery-notify']`,
				)?.checked,
			),
			email_self: Boolean(
				root.querySelector<HTMLInputElement>(
					`[data-role='${prefix}delivery-email']`,
				)?.checked,
			),
			skip_if_empty: Boolean(
				root.querySelector<HTMLInputElement>(
					`[data-role='${prefix}delivery-skip']`,
				)?.checked,
			),
		},
	};
}
