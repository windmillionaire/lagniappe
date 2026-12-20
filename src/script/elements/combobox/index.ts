import { SelectBox } from "./select.ts";

export { Dropdown, type DropdownItem, type DropdownMenu } from "./dropdown.ts";
export { FacetsBox } from "./facets.ts";
export { LocationBox } from "./location.ts";
export { RemoteQueryCombobox } from "./remote.ts";
export { SearchBox } from "./search.ts";
export { SelectBox } from "./select.ts";

type SelectHost = HTMLElement & { _lp_combobox?: SelectBox };

/**
 * Mount Lagniappe's SelectBox combobox on every unmounted `[lp-select]` host
 * containing a `<select>` under `root`, syncing any explicitly `selected`
 * non-hidden option when `data-preload` was not supplied.
 */
export function initSelectBoxes(
	root: ParentNode,
	selector = "[lp-select]",
): SelectBox[] {
	const instances: SelectBox[] = [];
	root.querySelectorAll<SelectHost>(selector).forEach((host) => {
		if (host._lp_combobox) return;
		const select = host.querySelector<HTMLSelectElement>("select");
		if (!select) return;
		const explicitSelected = !select.dataset.preload
			? Array.from(select.options).filter(
					(option) =>
						option.hasAttribute("selected") &&
						!option.hidden &&
						!option.disabled,
				)
			: [];
		const box = new SelectBox(host);
		box.init();
		if (explicitSelected.length > 0 && box.values.size === 0) {
			for (const option of explicitSelected) {
				box.values.add(option.value);
			}
			box.updateSelect(true);
		}
		instances.push(box);
	});
	return instances;
}
