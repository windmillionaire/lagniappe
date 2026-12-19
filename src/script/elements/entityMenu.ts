import { STYLES } from "../generated/styles.mjs";
import { Dropdown } from "./combobox/dropdown.ts";

/**
 * Adapts template-defined entity actions to the shared Dropdown primitive.
 *
 */
export class EntityMenu {
	declare view: object | null;
	declare dropdowns: Set<Dropdown>;

	constructor(view: object) {
		this.view = view;
		this.dropdowns = new Set();
	}

	_items(container: HTMLElement) {
		const entityKey = container.closest<HTMLElement>("[data-key]")?.dataset.key;
		const nodes = Array.from(
			container.querySelectorAll<HTMLElement & { disabled?: boolean }>(
				":scope > [data-role='menu-items'] > [data-menu-item], :scope > [data-role='menu-items'] > [data-menu-divider]",
			),
		);
		const items: Array<{
			html: string;
			dividerBefore?: boolean;
			onClick: (_option: unknown, event: MouseEvent | null) => void;
		}> = [];
		let pendingDivider = false;
		for (const source of nodes) {
			if (source.hasAttribute("data-menu-divider")) {
				if (items.length > 0) pendingDivider = true;
				continue;
			}
			if (source.disabled || source.dataset.visible === "false") continue;
			const option = source.cloneNode(true) as HTMLElement;
			option.hidden = false;
			option.removeAttribute("id");
			option.setAttribute("role", "menuitem");
			option.querySelectorAll("[id]").forEach((element) => {
				element.removeAttribute("id");
			});
			if (entityKey) option.dataset.entityKey = entityKey;

			items.push({
				html: option.outerHTML,
				dividerBefore: pendingDivider,
				onClick: (_option: unknown, event: MouseEvent | null) => {
					if (source.tagName === "A") {
						event?.preventDefault();
					}
					if (source.isConnected) source.click();
				},
			});
			pendingDivider = false;
		}
		return items;
	}

	toggle(container: HTMLElement | null) {
		if (!container) return;
		this._prune();

		const trigger = container.querySelector<HTMLElement>(
			":scope > [data-role='menu-trigger']",
		);
		const items = this._items(container);
		if (!trigger || items.length === 0) return;
		const title = container
			.closest("[data-menu-anchor]")
			?.querySelector<HTMLElement>("[data-role='title']");

		const dropdown = new Dropdown(trigger).init({
			items,
			loadOptions: async () => this._items(container),
			placement: "bottom-start",
			positionReference: title || trigger,
			matchReferenceWidth: true,
			styles: { panel: STYLES.dropdown.menu },
			popupRole: "menu",
			optionRole: "menuitem",
			triggerRole: null,
		});
		this.dropdowns.add(dropdown);

		// The first click reached the delegated Core handler before Dropdown was
		// attached to the trigger, so open it explicitly. Later clicks are owned
		// directly by Dropdown.
		return dropdown.showPanel();
	}

	_prune() {
		for (const dropdown of this.dropdowns) {
			if (dropdown.element.isConnected) continue;
			dropdown.destroy();
			this.dropdowns.delete(dropdown);
		}
	}

	destroy() {
		this.dropdowns.forEach((dropdown) => {
			dropdown.destroy();
		});
		this.dropdowns.clear();
		this.view = null;
	}
}
