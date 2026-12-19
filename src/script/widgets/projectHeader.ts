import { request } from "../shared/index.ts";
import type Core from "../views/base/core.ts";
import {
	startEntityDescriptionEdit,
	syncEntityHeaderMetadata,
} from "./entityHeader.ts";
import { startInlineRename } from "./inlineRename.ts";

type ProjectHeaderView = Pick<Core, "elt" | "key" | "successfulResponse">;

interface ProjectPatchResponse {
	name?: string;
	description?: string;
	fingerprint?: string;
}

export function startProjectRename(view: ProjectHeaderView) {
	if (view.elt.dataset.canEdit !== "true" || !view.key) return;
	const key = view.key;
	startInlineRename({
		anchor: view.elt.querySelector<HTMLElement>(
			"[data-nav='view'] [data-menu-anchor]",
		),
		ariaLabel: "Project name",
		onSave: async (nextName, { showError }) => {
			const response = await request.patch<ProjectPatchResponse>(
				`/projects/${key}/patch`,
				{
					schema_id: "name",
					value: nextName,
				},
			);
			if (response?.ok && view.successfulResponse(response)) {
				syncEntityHeaderMetadata(view, {
					name: response?.name || nextName,
					fingerprint: response?.fingerprint,
				});
				return "restore";
			}
			showError(
				response?.error || "Could not rename project. Please try again.",
			);
			return "keep-open";
		},
	});
}

export function startProjectDescriptionEdit(view: ProjectHeaderView) {
	startEntityDescriptionEdit(view, {
		kind: "project",
		routePrefix: "/projects",
		placeholder: "Describe this project...",
		ariaLabel: "Project description",
	});
}
