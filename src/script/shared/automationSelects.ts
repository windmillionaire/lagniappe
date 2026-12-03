import { SelectBox } from "../elements/combobox/index.ts";
import { syncAutomationSelect } from "./automationForm.ts";

type SelectHost = HTMLElement & { _lp_combobox?: SelectBox };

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
