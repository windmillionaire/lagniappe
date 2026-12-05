import type { FormRevisionResponse } from "../../types/forms.d.ts";
import type { LoadedWidget } from "../../types/widgets";
import type { FormWidget } from "../../widgets/base/formWidget.ts";
import { loadWidget } from "../../widgets/loader.ts";

/**
 * Build a fully rendered, detached copy of a form widget for revision
 * comparison. The response document is cloned so the original remains
 * available if the user chooses to apply it.
 *
 */
export async function loadRevisionPreview(
	liveWidget: Pick<FormWidget, "key" | "kind" | "name" | "readonly">,
	response: FormRevisionResponse,
	{ readonly = liveWidget.readonly } = {},
): Promise<FormWidget | null> {
	const html = response.html;
	if (!html) return null;
	const responseTarget = html.querySelector(
		`[data-widget='${liveWidget.name}']`,
	);
	if (!responseTarget) return null;

	// Use a shallow shell with lp-load (without loaded) so loadWidget() constructs
	// the widget without rendering the form twice; updated() + prereconcile() +
	// postreconcile() then render the cloned target once with all subclass hooks.
	const shellTarget = responseTarget.cloneNode(false) as HTMLElement;
	shellTarget.removeAttribute("loaded");
	shellTarget.setAttribute("lp-load", "");

	const container = document.createElement("div");
	container.appendChild(shellTarget);
	const view = {
		key: liveWidget.key,
		kind: liveWidget.kind,
		readonly,
		online: true,
		hidden: false,
		showExtractReloadNotice() {},
	};
	const component = {
		elt: container,
		view,
		key: liveWidget.key,
		kind: liveWidget.kind,
		widgets: {},
		get readonly() {
			return readonly;
		},
	};
	const preview = (await loadWidget(component, liveWidget.name, {
		revisionPreview: true,
		schema: response.schema ?? null,
		submission: response.submission ?? null,
	})) as LoadedWidget & FormWidget;

	const previewHost = document.createElement("div");
	previewHost.appendChild(responseTarget.cloneNode(true));
	const previewResponse = {
		...response,
		html: previewHost as unknown as Document,
	};

	try {
		if (preview.updated) await preview.updated(previewResponse);
		if (preview.prereconcile) await preview.prereconcile();
		if (preview.postreconcile) preview.postreconcile();
		return preview;
	} catch (error) {
		preview.destroy?.();
		throw error;
	}
}
