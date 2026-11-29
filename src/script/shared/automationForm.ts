import { SelectBox } from "../elements/combobox/index.ts";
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

export function initAutomationSelects(root: ParentNode): SelectBox[] {
	const instances: SelectBox[] = [];
	root
		.querySelectorAll<SelectHost>("[data-role='automation-select'][lp-select]")
		.forEach((host) => {
			if (host._lp_combobox) {
				const select = host.querySelector<HTMLSelectElement>("select");
				if (select) syncAutomationSelect(select, select.value);
				return;
			}
			const select = host.querySelector<HTMLSelectElement>("select");
			const initialValue = select?.value || "";
			const box = new SelectBox(host);
			box.init();
			instances.push(box);
			if (select && initialValue) {
				syncAutomationSelect(select, initialValue);
			}
		});
	return instances;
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
