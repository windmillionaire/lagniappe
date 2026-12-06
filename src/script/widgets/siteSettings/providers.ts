import { setIcon } from "../../shared/icons.ts";
import { SiteSetting } from "./base.ts";

interface ServiceProviderLink {
	url: string;
	icon: string;
	title: string;
	description: string;
}

export class SiteServiceProviders extends SiteSetting {
	declare _links?: ServiceProviderLink[];

	updated(response: { service_providers?: ServiceProviderLink[] }) {
		this._links = response.service_providers;
	}

	postreconcile() {
		if (this._links) this._renderServiceProviders(this._links);
	}

	_renderServiceProviders(links: ServiceProviderLink[]) {
		const container = this.target.querySelector(
			"[data-role='service-providers']",
		);
		if (!container || !links?.length) return;

		const grid = document.createElement("div");
		grid.className = "grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3";

		for (const link of links) {
			const card = document.createElement("a");
			card.href = link.url;
			card.target = "_blank";
			card.rel = "noopener noreferrer";
			card.className =
				"group/link flex flex-col gap-1 rounded-lg border border-base-light/50 bg-surface px-4 py-3 shadow-sm hover:bg-base-bg transition-colors";

			const titleRow = document.createElement("div");
			titleRow.className = "flex flex-row items-center gap-1";

			const icon = document.createElement("span");
			setIcon(
				icon,
				link.icon,
				"text-base-dark text-lg group-hover/link:text-kind-default transition-colors text-sm",
			);

			const title = document.createElement("span");
			title.className =
				"text-sm font-semibold text-base-dark group-hover/link:text-kind-default transition-colors";
			title.textContent = link.title;

			const arrow = document.createElement("span");
			setIcon(arrow, "next", "icon-xs text-base-medium ml-auto");

			titleRow.append(icon, title, arrow);

			const description = document.createElement("span");
			description.className = "text-xs text-base-medium leading-snug";
			description.textContent = link.description;

			card.append(titleRow, description);
			grid.appendChild(card);
		}

		this.updateSummary(`${links.length} external links`);
		container.replaceChildren(grid);
	}
}
