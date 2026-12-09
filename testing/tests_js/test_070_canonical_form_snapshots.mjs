import assert from "node:assert/strict";
import { test } from "node:test";
import esmock from "esmock";
import { ENDPOINTS } from "../../src/script/shared/endpoints.ts";
import { createBrowser, mockFetch } from "../utility/js/environment.mjs";

const EDITED_MARKER_HTML = `
	<div lp-edited-marker data-edited-route="/test/replace" data-visible="false">
		<span data-role="edited-message"></span>
		<span data-role="form-operation" hidden></span>
		<button type="button" data-role="migration-changes" hidden>View changes</button>
		<button type="button" data-role="edited-reset" hidden>Review update</button>
		<button type="button" data-role="autofill-cancel" hidden>Cancel autofill</button>
		<button type="button" data-role="autofill-retry" hidden>Retry autofill</button>
	</div>
`;

function replaceProp(t, target, name, value) {
	const descriptor = Object.getOwnPropertyDescriptor(target, name);
	Object.defineProperty(target, name, {
		configurable: true,
		writable: true,
		value,
	});
	t.after(() => {
		if (descriptor) Object.defineProperty(target, name, descriptor);
		else delete target[name];
	});
}

function setupBrowser(t, { html, formData = "dom", onIO, onRO, onImage } = {}) {
	const dom = createBrowser(t, { html, formData });
	replaceProp(t, window, "matchMedia", () => ({
		matches: false,
		addEventListener() {},
		removeEventListener() {},
	}));

	class StubIntersectionObserver {
		constructor() {
			onIO?.();
		}
		observe() {}
		unobserve() {}
		disconnect() {}
	}
	class StubResizeObserver {
		constructor() {
			onRO?.();
		}
		observe() {}
		unobserve() {}
		disconnect() {}
	}
	class StubImage {
		constructor() {
			onImage?.();
			this.crossOrigin = "";
			this.onload = null;
			this.onerror = null;
		}
		set src(value) {
			this._src = value;
			queueMicrotask(() => this.onload?.());
		}
		get src() {
			return this._src ?? "";
		}
	}

	for (const host of [globalThis, window]) {
		replaceProp(t, host, "IntersectionObserver", StubIntersectionObserver);
		replaceProp(t, host, "ResizeObserver", StubResizeObserver);
		replaceProp(t, host, "Image", StubImage);
	}

	replaceProp(t, window.HTMLCanvasElement.prototype, "getContext", () => ({
		clearRect() {},
		drawImage() {},
		beginPath() {},
		moveTo() {},
		lineTo() {},
		stroke() {},
	}));

	return dom;
}

function parseDoc(markup) {
	return new DOMParser().parseFromString(markup, "text/html");
}

function mountForm(markup) {
	const host = document.createElement("div");
	host.innerHTML = markup;
	const root = host.firstElementChild;
	document.body.append(root);
	const form = root.matches("form") ? root : root.querySelector("form");
	return { root, form };
}

function escapeAttr(value) {
	return String(value).replaceAll("&", "&amp;").replaceAll("'", "&#39;");
}

async function assertRoundTripEquivalence({
	label,
	WidgetClass,
	name,
	kind = "default",
	key = "entity-1",
	buildHtml,
	buildResponse = (html) => ({ ok: true, html: parseDoc(html) }),
	initialProps = {},
	updatedProps = {},
	widgetOptions = {},
	mutateLocal,
}) {
	const initialHtml = buildHtml({ readonly: false, ...initialProps });
	const updatedHtml = buildHtml({ readonly: false, ...updatedProps });
	const remoteResponse = buildResponse(initialHtml, initialProps);
	const updatedResponse = buildResponse(updatedHtml, updatedProps);

	// 1. Editable mode (readonly: false)
	{
		const { root, form } = mountForm(initialHtml);
		const widget = new WidgetClass({
			target: form,
			name,
			kind,
			key,
			readonly: false,
			component: { readonly: false, elt: root, kind, key },
			view: { elt: document.body, kind, key },
			...widgetOptions,
		});
		await widget.init();
		try {
			assert.equal(
				widget.canApplyRevision(remoteResponse),
				true,
				`${label} (editable): canApplyRevision should succeed`,
			);
			const current = widget.currentSnapshot();
			const remote = widget.extractRemoteSnapshot(remoteResponse);
			assert.equal(
				current,
				remote,
				`${label} (editable): currentSnapshot must equal extractRemoteSnapshot`,
			);
			assert.equal(
				widget.revisionBaseline,
				current,
				`${label} (editable): revisionBaseline must match initial currentSnapshot`,
			);

			mutateLocal(widget);
			const mutated = widget.currentSnapshot();
			assert.notEqual(
				mutated,
				remote,
				`${label} (editable): local mutation must change currentSnapshot`,
			);

			const updatedRemote = widget.extractRemoteSnapshot(updatedResponse);
			assert.notEqual(
				updatedRemote,
				widget.revisionBaseline,
				`${label} (editable): remote change must differ from revisionBaseline`,
			);
		} finally {
			widget.destroy();
			root.remove();
		}
	}

	// 2. Readonly mode (readonly: true)
	{
		const readonlyInitialHtml = buildHtml({ readonly: true, ...initialProps });
		const readonlyUpdatedHtml = buildHtml({ readonly: true, ...updatedProps });
		const readonlyRemoteResponse = buildResponse(
			readonlyInitialHtml,
			initialProps,
		);
		const readonlyUpdatedResponse = buildResponse(
			readonlyUpdatedHtml,
			updatedProps,
		);
		const { root, form } = mountForm(readonlyInitialHtml);
		const widget = new WidgetClass({
			target: form,
			name,
			kind,
			key,
			readonly: true,
			component: { readonly: true, elt: root, kind, key },
			view: { elt: document.body, kind, key },
			...widgetOptions,
		});
		await widget.init();
		try {
			const current = widget.currentSnapshot();
			const remote = widget.extractRemoteSnapshot(readonlyRemoteResponse);
			assert.equal(
				current,
				remote,
				`${label} (readonly): currentSnapshot must equal extractRemoteSnapshot`,
			);
			assert.equal(
				widget.revisionBaseline,
				current,
				`${label} (readonly): revisionBaseline must match initial currentSnapshot`,
			);
			const updatedRemote = widget.extractRemoteSnapshot(
				readonlyUpdatedResponse,
			);
			assert.notEqual(
				updatedRemote,
				widget.revisionBaseline,
				`${label} (readonly): remote change must differ from revisionBaseline`,
			);
		} finally {
			widget.destroy();
			root.remove();
		}
	}
}

function pageInfoHtml({
	readonly = false,
	name = "Bridge Inspection",
	description = "Annual check",
	generation = "3",
	schema = null,
	submission = null,
	categories = [{ id: "cat-1", name: "Ops", kind: "category" }],
	formPreload = { id: "form-1", name: "Checklist", kind: "form" },
} = {}) {
	const schemaAttr = schema
		? `data-schema='${escapeAttr(JSON.stringify(schema))}'`
		: "";
	const submissionAttr =
		schema && submission
			? `data-submission='${escapeAttr(JSON.stringify(submission))}'`
			: "";
	const formPreloadAttr = formPreload
		? `data-preload='${escapeAttr(JSON.stringify(formPreload))}'`
		: "";
	return `
		<form data-widget="PageInfo"
			lp-update
			lp-offline
			lp-deferred
			data-readonly="${readonly}"
			data-name="${escapeAttr(name)}"
			data-description="${escapeAttr(description)}"
			data-route="/pages/page-1/update"
			data-form-generation="${escapeAttr(generation)}"
			${schemaAttr}
			${submissionAttr}>
			<div data-role="categories"
				data-readonly="${readonly}"
				lp-select
				data-preload='${escapeAttr(JSON.stringify(categories))}'>
				<h3>Categories</h3>
				<input data-index="category" data-multiple="true" data-creatable="true" name="category">
			</div>
			<div data-role="form-select" data-kind="form">
				<h3 class="select-heading"><span>Attached Form</span></h3>
				<button type="button"
					lp-select
					data-action="select-form"
					data-index="form"
					data-creatable="true"
					data-form-type="page"
					data-title="Attach Form"
					${formPreloadAttr}
					${readonly ? "disabled" : ""}></button>
			</div>
			${EDITED_MARKER_HTML}
			<button type="submit">Update Page</button>
		</form>
	`;
}

function taskFormHtml({
	readonly = false,
	generation = "2",
	schema,
	submission,
} = {}) {
	return `
		<form data-widget="TaskForm"
			lp-update
			lp-offline
			lp-deferred
			data-kind="form"
			data-readonly="${readonly}"
			data-form-generation="${escapeAttr(generation)}"
			data-schema='${escapeAttr(JSON.stringify(schema))}'
			data-submission='${escapeAttr(JSON.stringify(submission))}'>
			${EDITED_MARKER_HTML}
			<button type="submit">Update</button>
		</form>
	`;
}

function projectInfoHtml({
	readonly = false,
	name = "Bridge Repair",
	description = "Deck and joint work",
} = {}) {
	return `
		<form lp-update
			data-widget="ProjectInfo"
			data-readonly="${readonly}"
			data-route="/projects/p1/update"
			data-name="${escapeAttr(name)}"
			data-description="${escapeAttr(description)}">
			${EDITED_MARKER_HTML}
			<button type="submit"></button>
		</form>
	`;
}

function categoryInfoHtml({
	readonly = false,
	name = "Equipment",
	description = "Field gear",
	formPreload = { id: "form-cat", name: "Gear Form", kind: "form" },
} = {}) {
	const preloadAttr = formPreload
		? `data-preload='${escapeAttr(JSON.stringify(formPreload))}'`
		: "";
	return `
		<form data-widget="CategoryInfo"
			lp-update
			lp-offline
			data-route="/categories/c1/update"
			data-name="${escapeAttr(name)}"
			data-description="${escapeAttr(description)}"
			data-readonly="${readonly}"
			data-kind="category">
			<div data-role="form-select" data-kind="form">
				<h3 class="select-heading"><span>Default Form</span></h3>
				<button lp-select
					type="button"
					${preloadAttr}
					data-action="select-form"
					data-index="form"
					data-kind="form"
					data-title="Attach Form"
					data-form-type="page"
					${readonly ? "disabled" : ""}></button>
			</div>
			${EDITED_MARKER_HTML}
			<button type="submit"></button>
		</form>
	`;
}

function modelTaskInfoHtml({
	readonly = false,
	name = "Inspect bolts",
	formPreload = { id: "form-mt", name: "Bolt Check", kind: "form" },
} = {}) {
	const preloadAttr = formPreload
		? `data-preload='${escapeAttr(JSON.stringify(formPreload))}'`
		: "";
	return `
		<form lp-update
			data-widget="ModelTaskInfo"
			data-readonly="${readonly}"
			data-name="${escapeAttr(name)}"
			data-route="/projects/p1/models/m1/update">
			<div data-role="form-select" data-kind="form">
				<h3 class="select-heading"><span>Attached Form</span></h3>
				<button lp-select
					type="button"
					data-action="select-form"
					data-index="form"
					data-form-type="task"
					data-title="Default Form"
					${preloadAttr}
					${readonly ? "disabled" : ""}></button>
			</div>
			${EDITED_MARKER_HTML}
			<button type="submit"></button>
		</form>
	`;
}

function fileInfoHtml({
	readonly = false,
	name = "Inspection Report",
	description = "Quarterly safety report",
	options = {
		extract: { enabled: false },
		summarize: { enabled: true, complete: true, status: "Summarized" },
	},
	owners = [{ id: "page-42", name: "Main Bridge", kind: "page" }],
} = {}) {
	return `
		<form lp-update
			data-widget="FileInfo"
			data-readonly="${readonly}"
			data-name="${escapeAttr(name)}"
			data-filename="report.pdf"
			data-mimetype="application/pdf"
			data-ai-create="true"
			data-has-text="false"
			data-extractable="true"
			data-options='${escapeAttr(JSON.stringify(options))}'
			data-description="${escapeAttr(description)}"
			data-route="/files/f1/update">
			<div data-role="owner"
				data-readonly="${readonly}"
				lp-select
				data-preload='${escapeAttr(JSON.stringify(owners))}'>
				<h3>Owner</h3>
				<input data-index="file-owner" name="owner-key">
				<input type="hidden" name="owner-control" value="true">
			</div>
			${EDITED_MARKER_HTML}
			<button type="submit"></button>
		</form>
	`;
}

function documentSettingsHtml({
	readonly = false,
	entityLabel = "page",
	url = "https://lagniappe.test/public/p/abc",
	publicSettings = {
		allow_indexing: true,
		title: "Public Guide",
		description: "Field manual",
		directory_category: "",
		directory_order: 2,
		preview_image_asset: "hero.jpg",
	},
	previewImages = [{ name: "hero.jpg", url: "/img/hero.jpg", alt: "Hero" }],
	directoryCategories = [{ id: "cat-1", name: "Guides" }],
} = {}) {
	const urlAttr = url ? `data-url="${escapeAttr(url)}"` : "";
	const entityAttr =
		entityLabel === "file"
			? 'data-entity-label="file" data-directory-default-label="Public Files"'
			: "";
	return `
		<form data-widget="DocumentSettings"
			lp-update
			lp-load
			loaded
			data-readonly="${readonly}"
			${entityAttr}
			${urlAttr}
			data-public-settings='${escapeAttr(JSON.stringify(publicSettings))}'
			data-preview-images='${escapeAttr(JSON.stringify(previewImages))}'
			data-directory-categories='${escapeAttr(JSON.stringify(directoryCategories))}'
			data-site-indexing="true"
			data-site-image="/img/site.jpg"
			data-route="/${entityLabel}s/doc-1/visibility">
			${EDITED_MARKER_HTML}
			<button type="submit"></button>
		</form>
	`;
}

function userSettingsHtml({
	readonly = false,
	name = "Alice",
	email = "alice@example.com",
	aiAccess = "ASK",
	notificationEmailMode = "IMMEDIATE",
	allowAutoExecute = true,
	groups = [{ id: "grp-1", name: "Editors", kind: "group" }],
	reassignPages = [{ id: "page-user-1", name: "Alice Page", kind: "page" }],
	adminRestricted = false,
	restrictedGroups = [{ key: "grp-restrict-1", name: "Operations" }],
	allowMessages = true,
	allowTaskAssignments = false,
} = {}) {
	const restrictedRows = restrictedGroups
		.map(
			(group) => `
				<li>
					<input type="hidden" name="group-key" value="${escapeAttr(group.key)}">
					<span data-role="group-name">${escapeAttr(group.name)}</span>
					<button data-role="remove-restriction" data-key="${escapeAttr(group.key)}" type="button"></button>
				</li>
			`,
		)
		.join("");
	return `
		<form data-widget="UserSettings"
			lp-update
			data-readonly="${readonly}"
			data-route="/pages/u1/update"
			data-name="${escapeAttr(name)}"
			data-can-edit-name="true"
			data-can-edit-email="true"
			data-can-edit-groups="true"
			data-can-edit-ai="true"
			data-ai-access="${escapeAttr(aiAccess)}"
			data-notification-email-mode="${escapeAttr(notificationEmailMode)}"
			data-can-edit-notification-email="true"
			data-can-edit-auto-execute="true"
			data-can-edit-public-email="false"
			data-can-edit-owner-inbound="true">
			<div data-role="visible-to"></div>
			<div data-role="restrict-access" data-form-control="access-restrictions" data-kind="user">
				<input type="hidden" name="restrictions" value="true">
				<label>
					<input type="checkbox" name="admin" value="true" data-role="specific-access" ${adminRestricted ? "checked" : ""}>
					<span>Administrators only</span>
				</label>
				<label>
					<span>Page groups</span>
					<input data-index="group" data-role="restrict-group-input" name="restriction-group" value="transient-picker">
				</label>
				<ul data-role="restricted-group-list">${restrictedRows}</ul>
				<template data-role="restriction-template">
					<li>
						<input type="hidden" name="group-key" value="">
						<span data-role="group-name"></span>
						<button data-role="remove-restriction" data-key="" type="button"></button>
					</li>
				</template>
			</div>
			<section data-role="user-card">
				<div data-role="user-fields">
					<div data-role="user-email">
						<input name="email" type="email" value="${escapeAttr(email)}">
					</div>
					<fieldset data-role="auto-execute-settings">
						<input type="checkbox" name="allow_auto_execute" ${allowAutoExecute ? "checked" : ""}>
					</fieldset>
					<div data-role="user-groups">
						<div lp-select data-kind="user" data-preload='${escapeAttr(JSON.stringify(groups))}'>
							<input data-index="group" data-multiple="true" name="group">
						</div>
					</div>
					<fieldset data-role="user-page">
						<div data-role="remove-page">
							<input type="checkbox" name="remove-user">
						</div>
						<div data-role="page-select" lp-select data-preload='${escapeAttr(JSON.stringify(reassignPages))}'>
							<input data-index="page" name="reassign-page">
						</div>
					</fieldset>
					<fieldset data-role="owner-inbound">
						<input type="checkbox" name="allow_messages_and_mentions" ${allowMessages ? "checked" : ""}>
						<input type="checkbox" name="allow_task_assignments" ${allowTaskAssignments ? "checked" : ""}>
					</fieldset>
				</div>
			</section>
			${EDITED_MARKER_HTML}
			<div data-role="submit-group">
				<button type="submit"></button>
			</div>
		</form>
	`;
}

function pagePermissionsHtml({
	readonly = false,
	admin = false,
	groups = [
		{ key: "grp-a", name: "Ops" },
		{ key: "grp-b", name: "Field" },
	],
	pickerText = "typed search query",
} = {}) {
	const groupRows = groups
		.map(
			(group) => `
				<li>
					<input type="hidden" name="group-key" value="${escapeAttr(group.key)}">
					<span data-role="group-name">${escapeAttr(group.name)}</span>
					<button data-role="remove-restriction" data-key="${escapeAttr(group.key)}" type="button"></button>
				</li>
			`,
		)
		.join("");
	return `
		<form data-widget="PagePermissions"
			lp-update
			data-readonly="${readonly}"
			data-route="/pages/p1/access"
			data-kind="user">
			<div data-role="visible-to"></div>
			<div data-role="restrict-access" data-form-control="access-restrictions" data-kind="user">
				<input type="hidden" name="restrictions" value="true">
				<label>
					<input type="checkbox" name="admin" value="true" data-role="specific-access" ${admin ? "checked" : ""}>
					<span>Administrators only</span>
				</label>
				<label>
					<span>Page groups</span>
					<input data-index="group" data-role="restrict-group-input" data-kind="user"
						name="restriction-group" value="${escapeAttr(pickerText)}">
				</label>
				<ul data-role="restricted-group-list">${groupRows}</ul>
				<template data-role="restriction-template">
					<li>
						<input type="hidden" name="group-key" value="">
						<span data-role="group-name"></span>
						<button data-role="remove-restriction" data-key="" type="button"></button>
					</li>
				</template>
			</div>
			${EDITED_MARKER_HTML}
			<div data-role="submit-group">
				<button type="submit">Save Restrictions</button>
			</div>
		</form>
	`;
}

function publicPermissionsHtml({
	readonly = false,
	publicLevel = "TRUE",
	pageLevel = "VIEW",
	pickerText = "ignored filter text",
} = {}) {
	return `
		<form data-widget="PublicPermissions"
			lp-entity
			lp-update
			lp-load
			loaded
			data-readonly="${readonly}"
			data-key="pub-grp-1"
			data-route="/users/public-permissions">
			<div data-form-control="permission-sections">
				<div data-section="public" data-kind="default">
					<fieldset>
						<label><input type="radio" name="public" value="FALSE" ${publicLevel === "FALSE" ? "checked" : ""}><span>Off</span></label>
						<label><input type="radio" name="public" value="TRUE" ${publicLevel === "TRUE" ? "checked" : ""}><span>On</span></label>
					</fieldset>
				</div>
				<div data-section="pages" data-kind="page">
					<input type="text" data-role="permission-picker" name="page-picker"
						data-index="page" data-kind="page" value="${escapeAttr(pickerText)}">
					<ul data-role="permission-list">
						<li>
							<span data-role="permission-name">Guide</span>
							<fieldset>
								<label><input type="radio" name="page:p1" value="NONE" ${pageLevel === "NONE" ? "checked" : ""}><span>None</span></label>
								<label><input type="radio" name="page:p1" value="VIEW" ${pageLevel === "VIEW" ? "checked" : ""}><span>View</span></label>
								<label><input type="radio" name="page:p1" value="EDIT" ${pageLevel === "EDIT" ? "checked" : ""}><span>Edit</span></label>
							</fieldset>
							<button type="button" data-role="remove-permission"></button>
						</li>
					</ul>
					<template>
						<li>
							<span data-role="permission-name"></span>
							<fieldset>
								<label><input type="radio" value="NONE" checked><span>None</span></label>
								<label><input type="radio" value="VIEW"><span>View</span></label>
								<label><input type="radio" value="EDIT"><span>Edit</span></label>
							</fieldset>
							<button type="button" data-role="remove-permission"></button>
						</li>
					</template>
				</div>
			</div>
			${EDITED_MARKER_HTML}
			<button type="submit"></button>
		</form>
	`;
}

function groupPermissionsHtml({
	readonly = false,
	groupHash = "grp-hash-1",
	groupName = "Field Team",
	modelsLevel = "NONE",
	projectLevel = "EDIT",
	pickerText = "ignored project search",
} = {}) {
	return `
		<form data-widget="GroupPermissions/${escapeAttr(groupHash)}"
			lp-entity
			lp-update
			lp-load
			loaded
			data-readonly="${readonly}"
			data-key="grp-key-1"
			data-name="${escapeAttr(groupName)}"
			data-route="/users/groups/grp-key-1/permissions">
			<label>
				<span>Group Name</span>
				<input type="text" name="name" value="${escapeAttr(groupName)}" autocomplete="off">
			</label>
			<div data-form-control="permission-sections">
				<div data-section="models" data-kind="default">
					<fieldset>
						<label><input type="radio" name="models" value="NONE" ${modelsLevel === "NONE" ? "checked" : ""}><span>None</span></label>
						<label><input type="radio" name="models" value="VIEW" ${modelsLevel === "VIEW" ? "checked" : ""}><span>View</span></label>
						<label><input type="radio" name="models" value="EDIT" ${modelsLevel === "EDIT" ? "checked" : ""}><span>Edit</span></label>
					</fieldset>
				</div>
				<div data-section="projects" data-kind="project">
					<input type="text" data-role="permission-picker" name="project-picker"
						data-index="project" data-kind="project" value="${escapeAttr(pickerText)}">
					<ul data-role="permission-list">
						<li>
							<span data-role="permission-name">Bridge Ops</span>
							<fieldset>
								<label><input type="radio" name="project:pr1" value="NONE" ${projectLevel === "NONE" ? "checked" : ""}><span>None</span></label>
								<label><input type="radio" name="project:pr1" value="VIEW" ${projectLevel === "VIEW" ? "checked" : ""}><span>View</span></label>
								<label><input type="radio" name="project:pr1" value="EDIT" ${projectLevel === "EDIT" ? "checked" : ""}><span>Edit</span></label>
							</fieldset>
							<button type="button" data-role="remove-permission"></button>
						</li>
					</ul>
					<template>
						<li>
							<span data-role="permission-name"></span>
							<fieldset>
								<label><input type="radio" value="NONE" checked><span>None</span></label>
								<label><input type="radio" value="VIEW"><span>View</span></label>
								<label><input type="radio" value="EDIT"><span>Edit</span></label>
							</fieldset>
							<button type="button" data-role="remove-permission"></button>
						</li>
					</template>
				</div>
			</div>
			${EDITED_MARKER_HTML}
			<button type="submit"></button>
		</form>
	`;
}

test("test_snapshot_round_trip_equivalence_for_renderer_driven_forms", async (t) => {
	setupBrowser(t);
	const [{ PageInfo }, { TaskForm }] = await Promise.all([
		import("../../src/script/widgets/pageInfo.ts"),
		import("../../src/script/widgets/taskForm.ts"),
	]);

	// 1A. PageInfo WITH schema & submission
	const pageSchema = [
		{ id: "title", type: "input", input: "text", title: "Title" },
		{ id: "notes", type: "textarea", title: "Notes" },
		{ id: "count", type: "input", input: "number", title: "Count" },
	];
	const pageSubmission = { title: "Alpha", notes: "Initial notes", count: 7 };
	await assertRoundTripEquivalence({
		label: "PageInfo (with schema)",
		WidgetClass: PageInfo,
		name: "PageInfo",
		kind: "page",
		key: "page-1",
		buildHtml: pageInfoHtml,
		initialProps: {
			generation: "3",
			schema: pageSchema,
			submission: pageSubmission,
			categories: [{ id: "cat-1", name: "Ops", kind: "category" }],
			formPreload: { id: "form-1", name: "Checklist", kind: "form" },
		},
		updatedProps: {
			generation: "3",
			schema: pageSchema,
			submission: { ...pageSubmission, title: "Remote Alpha" },
			categories: [{ id: "cat-1", name: "Ops", kind: "category" }],
			formPreload: { id: "form-1", name: "Checklist", kind: "form" },
		},
		buildResponse: (html, props) => ({
			ok: true,
			html: parseDoc(html),
			schema: props.schema,
			submission: props.submission,
		}),
		widgetOptions: {
			schema: pageSchema,
			submission: pageSubmission,
		},
		mutateLocal(widget) {
			const input = widget.target.querySelector("input[name='title']");
			assert.ok(input);
			input.value = "Locally edited title";
		},
	});

	// 1B. PageInfo WITHOUT schema
	await assertRoundTripEquivalence({
		label: "PageInfo (without schema)",
		WidgetClass: PageInfo,
		name: "PageInfo",
		kind: "page",
		key: "page-2",
		buildHtml: pageInfoHtml,
		initialProps: {
			generation: "0",
			schema: null,
			submission: null,
			categories: [{ id: "cat-1", name: "Ops", kind: "category" }],
			formPreload: null,
		},
		updatedProps: {
			generation: "0",
			schema: null,
			submission: null,
			categories: [
				{ id: "cat-1", name: "Ops", kind: "category" },
				{ id: "cat-2", name: "Safety", kind: "category" },
			],
			formPreload: null,
		},
		buildResponse: (html) => ({
			ok: true,
			html: parseDoc(html),
			schema: null,
			submission: null,
		}),
		mutateLocal(widget) {
			widget.categorySelect.addOption({
				id: "cat-local",
				name: "Local Cat",
				kind: "category",
			});
		},
	});

	// 2. TaskForm (with schema/submission + data-form-generation)
	const taskSchema = [
		{ id: "summary", type: "textarea", title: "Summary" },
		{ id: "approved", type: "checkbox", title: "Approved" },
	];
	const taskSubmission = { summary: "Checked deck", approved: true };
	await assertRoundTripEquivalence({
		label: "TaskForm",
		WidgetClass: TaskForm,
		name: "TaskForm",
		kind: "form",
		key: "task-1",
		buildHtml: taskFormHtml,
		initialProps: {
			generation: "2",
			schema: taskSchema,
			submission: taskSubmission,
		},
		updatedProps: {
			generation: "3",
			schema: taskSchema,
			submission: { summary: "Updated remotely", approved: false },
		},
		buildResponse: (html, props) => ({
			ok: true,
			html: parseDoc(html),
			schema: props.schema,
			submission: props.submission,
		}),
		widgetOptions: {
			schema: taskSchema,
			submission: taskSubmission,
		},
		mutateLocal(widget) {
			const textarea = widget.target.querySelector("textarea[name='summary']");
			assert.ok(textarea);
			textarea.value = "Locally edited summary";
		},
	});
});

test("test_snapshot_round_trip_equivalence_for_data_hydrated_forms", async (t) => {
	setupBrowser(t);
	const [
		{ ProjectInfo },
		{ CategoryInfo },
		{ ModelTaskInfo },
		{ FileInfo },
		{ DocumentSettings },
		{ UserSettings },
	] = await Promise.all([
		import("../../src/script/widgets/projectInfo.ts"),
		import("../../src/script/widgets/category.ts"),
		import("../../src/script/widgets/modelTasks.ts"),
		import("../../src/script/widgets/fileInfo.ts"),
		import("../../src/script/widgets/documentSettings.ts"),
		import("../../src/script/widgets/userSettings.ts"),
	]);

	// 3. ProjectInfo
	await assertRoundTripEquivalence({
		label: "ProjectInfo",
		WidgetClass: ProjectInfo,
		name: "ProjectInfo",
		kind: "project",
		key: "proj-1",
		buildHtml: projectInfoHtml,
		initialProps: { name: "Bridge Repair", description: "Annual deck check" },
		updatedProps: { name: "Bridge Repair v2", description: "Updated scope" },
		mutateLocal(widget) {
			const input = widget.target.querySelector("input[name='name']");
			assert.ok(input);
			input.value = "Local Project Name";
		},
	});

	// 4. CategoryInfo
	await assertRoundTripEquivalence({
		label: "CategoryInfo",
		WidgetClass: CategoryInfo,
		name: "CategoryInfo",
		kind: "category",
		key: "cat-1",
		buildHtml: categoryInfoHtml,
		initialProps: {
			name: "Equipment",
			description: "Field gear",
			formPreload: { id: "form-cat", name: "Gear Form", kind: "form" },
		},
		updatedProps: {
			name: "Equipment",
			description: "Field gear",
			formPreload: { id: "form-cat-2", name: "New Gear Form", kind: "form" },
		},
		mutateLocal(widget) {
			const textarea = widget.target.querySelector(
				"textarea[name='description']",
			);
			assert.ok(textarea);
			textarea.value = "Local category description";
		},
	});

	// 5. ModelTaskInfo
	await assertRoundTripEquivalence({
		label: "ModelTaskInfo",
		WidgetClass: ModelTaskInfo,
		name: "ModelTaskInfo",
		kind: "task",
		key: "mt-1",
		buildHtml: modelTaskInfoHtml,
		initialProps: {
			name: "Inspect bolts",
			formPreload: { id: "form-mt", name: "Bolt Check", kind: "form" },
		},
		updatedProps: {
			name: "Inspect bolts and washers",
			formPreload: { id: "form-mt", name: "Bolt Check", kind: "form" },
		},
		mutateLocal(widget) {
			const input = widget.target.querySelector("input[name='name']");
			assert.ok(input);
			input.value = "Local model task";
		},
	});

	// 6. FileInfo
	await assertRoundTripEquivalence({
		label: "FileInfo",
		WidgetClass: FileInfo,
		name: "FileInfo",
		kind: "file",
		key: "file-1",
		buildHtml: fileInfoHtml,
		initialProps: {
			name: "Inspection Report",
			description: "Quarterly safety report",
			owners: [{ id: "page-42", name: "Main Bridge", kind: "page" }],
		},
		updatedProps: {
			name: "Inspection Report",
			description: "Revised safety report",
			owners: [{ id: "page-99", name: "East Span", kind: "page" }],
		},
		mutateLocal(widget) {
			const checkbox = widget.target.querySelector(
				"input[name='enable-extract']",
			);
			assert.ok(checkbox);
			checkbox.checked = true;
		},
	});

	// 7. DocumentSettings (Page: PUBLIC_DIRECTORY_ROOT normalization)
	await assertRoundTripEquivalence({
		label: "DocumentSettings (Page)",
		WidgetClass: DocumentSettings,
		name: "DocumentSettings",
		kind: "page",
		key: "page-doc-1",
		buildHtml: documentSettingsHtml,
		initialProps: {
			entityLabel: "page",
			url: "https://lagniappe.test/public/p/abc",
			publicSettings: {
				allow_indexing: true,
				title: "Public Guide",
				description: "Field manual",
				directory_category: "",
				directory_order: 2,
				preview_image_asset: "hero.jpg",
			},
			previewImages: [{ name: "hero.jpg", url: "/img/hero.jpg", alt: "Hero" }],
			directoryCategories: [{ id: "cat-1", name: "Guides" }],
		},
		updatedProps: {
			entityLabel: "page",
			url: "https://lagniappe.test/public/p/abc",
			publicSettings: {
				allow_indexing: true,
				show_in_directory: false,
				title: "Public Guide",
				description: "Field manual",
				directory_category: "cat-1",
				directory_order: 2,
				preview_image_asset: "hero.jpg",
			},
			previewImages: [{ name: "hero.jpg", url: "/img/hero.jpg", alt: "Hero" }],
			directoryCategories: [{ id: "cat-1", name: "Guides" }],
		},
		mutateLocal(widget) {
			const select = widget.target.querySelector(
				"select[name='directory-category']",
			);
			assert.equal(
				select?.value,
				"__public_pages__",
				"Mounted select holds PUBLIC_DIRECTORY_ROOT before formData normalization",
			);
			assert.deepEqual(
				JSON.parse(widget.currentSnapshot()).fields["directory-category"],
				[""],
				"PUBLIC_DIRECTORY_ROOT must normalize to empty string in snapshot",
			);
			const title = widget.target.querySelector("input[name='public-title']");
			assert.ok(title);
			title.value = "Local Public Guide";
		},
	});

	// 8. DocumentSettings (File: private/public + preview image selection)
	await assertRoundTripEquivalence({
		label: "DocumentSettings (File)",
		WidgetClass: DocumentSettings,
		name: "DocumentSettings",
		kind: "file",
		key: "file-doc-1",
		buildHtml: documentSettingsHtml,
		initialProps: {
			entityLabel: "file",
			url: null,
			publicSettings: {
				allow_indexing: false,
				title: "Public PDF",
				description: "Attachment summary",
				directory_category: "cat-1",
				directory_order: null,
				preview_image_asset: "thumb.png",
			},
			previewImages: [
				{ name: "thumb.png", url: "/img/thumb.png", alt: "Thumb" },
			],
			directoryCategories: [{ id: "cat-1", name: "Manuals" }],
		},
		updatedProps: {
			entityLabel: "file",
			url: "https://lagniappe.test/public/f/xyz",
			publicSettings: {
				allow_indexing: false,
				title: "Public PDF",
				description: "Attachment summary",
				directory_category: "cat-1",
				directory_order: null,
				preview_image_asset: "",
			},
			previewImages: [
				{ name: "thumb.png", url: "/img/thumb.png", alt: "Thumb" },
			],
			directoryCategories: [{ id: "cat-1", name: "Manuals" }],
		},
		mutateLocal(widget) {
			const siteImageRadio = widget.target.querySelector(
				"input[name='preview-image-asset'][value='']",
			);
			assert.ok(siteImageRadio);
			siteImageRadio.checked = true;
		},
	});

	// 9. UserSettings
	await assertRoundTripEquivalence({
		label: "UserSettings",
		WidgetClass: UserSettings,
		name: "UserSettings",
		kind: "user",
		key: "user-1",
		buildHtml: userSettingsHtml,
		initialProps: {
			name: "Alice",
			email: "alice@example.com",
			aiAccess: "ASK",
			notificationEmailMode: "IMMEDIATE",
			allowAutoExecute: true,
			groups: [{ id: "grp-1", name: "Editors", kind: "group" }],
			reassignPages: [{ id: "page-user-1", name: "Alice Page", kind: "page" }],
			adminRestricted: false,
			restrictedGroups: [{ key: "grp-restrict-1", name: "Operations" }],
			allowMessages: true,
			allowTaskAssignments: false,
		},
		updatedProps: {
			name: "Alice",
			email: "alice@example.com",
			aiAccess: "CREATE",
			notificationEmailMode: "DAILY",
			allowAutoExecute: false,
			groups: [{ id: "grp-2", name: "Reviewers", kind: "group" }],
			reassignPages: [{ id: "page-user-1", name: "Alice Page", kind: "page" }],
			adminRestricted: false,
			restrictedGroups: [{ key: "grp-restrict-1", name: "Operations" }],
			allowMessages: true,
			allowTaskAssignments: true,
		},
		mutateLocal(widget) {
			const parsedFields = JSON.parse(widget.currentSnapshot()).fields;
			assert.deepEqual(parsedFields, {
				ai_access: ["ASK"],
				allow_auto_execute: ["true"],
				allow_messages_and_mentions: ["true"],
				allow_task_assignments: ["false"],
				email: ["alice@example.com"],
				group: ["grp-1"],
				"group-key": ["grp-restrict-1"],
				name: ["Alice"],
				notification_email_mode: ["IMMEDIATE"],
				"reassign-page": ["page-user-1"],
				restrictions: ["true"],
				role: ["user-settings"],
			});
			const createRadio = widget.target.querySelector(
				"input[name='ai_access'][value='CREATE']",
			);
			assert.ok(createRadio);
			createRadio.checked = true;
		},
	});
});

test("test_snapshot_round_trip_equivalence_for_pure_jinja_permission_forms", async (t) => {
	setupBrowser(t);
	const [{ PagePermissions }, { PublicPermissions, GroupPermissions }] =
		await Promise.all([
			import("../../src/script/widgets/pagePermissions.ts"),
			import("../../src/script/widgets/userPermissions.ts"),
		]);

	// 10. PagePermissions
	await assertRoundTripEquivalence({
		label: "PagePermissions",
		WidgetClass: PagePermissions,
		name: "PagePermissions",
		kind: "user",
		key: "page-perm-1",
		buildHtml: pagePermissionsHtml,
		initialProps: {
			admin: false,
			groups: [
				{ key: "grp-a", name: "Ops" },
				{ key: "grp-b", name: "Field" },
			],
			pickerText: "typed search query",
		},
		updatedProps: {
			admin: true,
			groups: [],
			pickerText: "different ignored text",
		},
		mutateLocal(widget) {
			const adminCheckbox = widget.target.querySelector("input[name='admin']");
			assert.ok(adminCheckbox);
			adminCheckbox.checked = true;
		},
	});

	// Verify restrict-group-input text never leaks into PagePermissions snapshots.
	{
		const html = pagePermissionsHtml({ pickerText: "partial group query" });
		const { root, form } = mountForm(html);
		const widget = new PagePermissions({
			target: form,
			name: "PagePermissions",
			kind: "user",
			readonly: false,
			component: { readonly: false, elt: root, kind: "user" },
			view: { elt: document.body, kind: "user" },
		});
		await widget.init();
		try {
			const parsed = JSON.parse(widget.currentSnapshot());
			assert.equal("restriction-group" in parsed.fields, false);
			const remoteParsed = JSON.parse(
				widget.extractRemoteSnapshot({ ok: true, html: parseDoc(html) }),
			);
			assert.equal("restriction-group" in remoteParsed.fields, false);
		} finally {
			widget.destroy();
			root.remove();
		}
	}

	// 11. PublicPermissions
	await assertRoundTripEquivalence({
		label: "PublicPermissions",
		WidgetClass: PublicPermissions,
		name: "PublicPermissions",
		kind: "user",
		key: "pub-grp-1",
		buildHtml: publicPermissionsHtml,
		initialProps: {
			publicLevel: "TRUE",
			pageLevel: "VIEW",
			pickerText: "ignored filter text",
		},
		updatedProps: {
			publicLevel: "TRUE",
			pageLevel: "EDIT",
			pickerText: "another ignored filter",
		},
		mutateLocal(widget) {
			const editRadio = widget.target.querySelector(
				"input[name='page:p1'][value='EDIT']",
			);
			assert.ok(editRadio);
			editRadio.checked = true;
		},
	});

	// Verify permission-picker is skipped in PublicPermissions snapshots.
	{
		const html = publicPermissionsHtml({ pickerText: "typing in picker" });
		const { root, form } = mountForm(html);
		const widget = new PublicPermissions({
			target: form,
			name: "PublicPermissions",
			kind: "user",
			readonly: false,
			component: { readonly: false, elt: root, kind: "user" },
			view: { elt: document.body, kind: "user" },
		});
		await widget.init();
		try {
			const parsed = JSON.parse(widget.currentSnapshot());
			assert.equal("page-picker" in parsed.fields, false);
			const remoteParsed = JSON.parse(
				widget.extractRemoteSnapshot({ ok: true, html: parseDoc(html) }),
			);
			assert.equal("page-picker" in remoteParsed.fields, false);
		} finally {
			widget.destroy();
			root.remove();
		}
	}

	// 12. GroupPermissions
	await assertRoundTripEquivalence({
		label: "GroupPermissions",
		WidgetClass: GroupPermissions,
		name: "GroupPermissions/grp-hash-1",
		kind: "user",
		key: "grp-key-1",
		buildHtml: groupPermissionsHtml,
		initialProps: {
			groupHash: "grp-hash-1",
			groupName: "Field Team",
			modelsLevel: "NONE",
			projectLevel: "EDIT",
			pickerText: "ignored project search",
		},
		updatedProps: {
			groupHash: "grp-hash-1",
			groupName: "Field Team North",
			modelsLevel: "NONE",
			projectLevel: "VIEW",
			pickerText: "other ignored project search",
		},
		mutateLocal(widget) {
			const nameInput = widget.target.querySelector("input[name='name']");
			assert.ok(nameInput);
			nameInput.value = "Local Group Name";
		},
	});

	// Verify permission-picker is skipped in GroupPermissions snapshots.
	{
		const html = groupPermissionsHtml({ pickerText: "typing project" });
		const { root, form } = mountForm(html);
		const widget = new GroupPermissions({
			target: form,
			name: "GroupPermissions/grp-hash-1",
			kind: "user",
			readonly: false,
			component: { readonly: false, elt: root, kind: "user" },
			view: { elt: document.body, kind: "user" },
		});
		await widget.init();
		try {
			const parsed = JSON.parse(widget.currentSnapshot());
			assert.equal("project-picker" in parsed.fields, false);
			const remoteParsed = JSON.parse(
				widget.extractRemoteSnapshot({ ok: true, html: parseDoc(html) }),
			);
			assert.equal("project-picker" in remoteParsed.fields, false);
		} finally {
			widget.destroy();
			root.remove();
		}
	}
});

test("test_revision_probe_with_html_and_signature_fields_has_zero_ghost_side_effects", async (t) => {
	let ioConstructions = 0;
	let roConstructions = 0;
	let imageConstructions = 0;
	let canvasCreations = 0;
	let htmlFetches = 0;

	setupBrowser(t, {
		onIO: () => {
			ioConstructions += 1;
		},
		onRO: () => {
			roConstructions += 1;
		},
		onImage: () => {
			imageConstructions += 1;
		},
	});
	const [{ TaskForm }, { EditReconciler }] = await Promise.all([
		import("../../src/script/widgets/taskForm.ts"),
		import("../../src/script/forms/revisions/reconciler.ts"),
	]);

	const originalCreateElement = document.createElement.bind(document);
	replaceProp(t, document, "createElement", (tagName, options) => {
		if (String(tagName).toLowerCase() === "canvas") {
			canvasCreations += 1;
		}
		return originalCreateElement(tagName, options);
	});

	const htmlEndpoint = ENDPOINTS.html(
		"task-probe-1",
		"instructions",
	).getContent;
	mockFetch(t, (call) => {
		if (call.url.pathname === htmlEndpoint) {
			htmlFetches += 1;
			return new Response(
				JSON.stringify({ ok: true, markup: "<p>Follow safety checklist</p>" }),
				{
					status: 200,
					headers: { "content-type": "application/json" },
				},
			);
		}
		throw new Error(`Unexpected fetch: ${call.url.pathname}`);
	});

	const schema = [
		{ id: "instructions", type: "html" },
		{ id: "sig", type: "signature", title: "Sign" },
		{ id: "note", type: "input", input: "text", title: "Note" },
	];
	const initialSubmission = { sig: "/files/sig-1", note: "Baseline note" };
	const initialFormMarkup = taskFormHtml({
		readonly: false,
		generation: "1",
		schema,
		submission: initialSubmission,
	});
	const { root, form } = mountForm(`
		<main lp-entity data-key="task-probe-1" data-fingerprint="fp-1" data-modified="2026-08-01T10:00:00Z">
			${initialFormMarkup}
		</main>
	`);

	const widget = new TaskForm({
		target: form,
		name: "TaskForm",
		kind: "form",
		key: "task-probe-1",
		readonly: false,
		schema,
		submission: initialSubmission,
		component: {
			readonly: false,
			elt: root,
			kind: "form",
			key: "task-probe-1",
		},
		view: { elt: root, kind: "form", key: "task-probe-1" },
	});
	await widget.init();
	// Let HtmlElement's initial mount fetch settle before resetting counters.
	await new Promise((resolve) => setImmediate(resolve));

	assert.equal(htmlFetches, 1, "Initial mount must fetch HTML field once");
	assert.ok(
		canvasCreations >= 1,
		"Initial mount must construct signature <canvas>",
	);
	assert.ok(
		ioConstructions >= 1,
		"Initial mount must construct IntersectionObserver",
	);
	assert.ok(
		roConstructions >= 1,
		"Initial mount must construct ResizeObserver",
	);
	assert.ok(
		imageConstructions >= 1,
		"Initial mount must load saved signature Image",
	);

	// Reset counters AFTER initial mount.
	htmlFetches = 0;
	canvasCreations = 0;
	ioConstructions = 0;
	roConstructions = 0;
	imageConstructions = 0;

	const reconciler = new EditReconciler({ addFlash() {} });
	const marker = widget.target.querySelector("[lp-edited-marker]");
	assert.ok(marker);

	try {
		// Probe 1: Unchanged remote submission (fingerprint advanced from unrelated metadata).
		const unchangedResponse = {
			ok: true,
			html: parseDoc(initialFormMarkup),
			schema,
			submission: { ...initialSubmission },
		};
		await reconciler._stageRevision(marker, widget, unchangedResponse, {
			fingerprint: "fp-2",
			modified: "2026-08-01T10:05:00Z",
		});
		assert.equal(marker.dataset.visible, "false");
		assert.equal(
			htmlFetches,
			0,
			"Unchanged probe must make zero ENDPOINTS.html fetches",
		);
		assert.equal(
			canvasCreations,
			0,
			"Unchanged probe must create zero <canvas> elements",
		);
		assert.equal(
			ioConstructions,
			0,
			"Unchanged probe must construct zero IntersectionObservers",
		);
		assert.equal(
			roConstructions,
			0,
			"Unchanged probe must construct zero ResizeObservers",
		);
		assert.equal(
			imageConstructions,
			0,
			"Unchanged probe must construct zero signature Images",
		);

		// Probe 2: Changed remote submission while local tab has unsaved edits.
		const noteInput = widget.target.querySelector("input[name='note']");
		assert.ok(noteInput);
		noteInput.value = "Local unsaved edit";
		widget.markUnsavedState();

		const remoteSubmission = { sig: "/files/sig-2", note: "Remote edit" };
		const changedResponse = {
			ok: true,
			html: parseDoc(
				taskFormHtml({
					readonly: false,
					generation: "1",
					schema,
					submission: remoteSubmission,
				}),
			),
			schema,
			submission: remoteSubmission,
		};
		await reconciler._stageRevision(marker, widget, changedResponse, {
			fingerprint: "fp-3",
			modified: "2026-08-01T10:10:00Z",
		});
		assert.equal(reconciler._state(marker).mode, "review");
		assert.equal(marker.dataset.visible, "true");
		assert.equal(
			htmlFetches,
			0,
			"Changed probe must make zero ENDPOINTS.html fetches",
		);
		assert.equal(
			canvasCreations,
			0,
			"Changed probe must create zero <canvas> elements",
		);
		assert.equal(
			ioConstructions,
			0,
			"Changed probe must construct zero IntersectionObservers",
		);
		assert.equal(
			roConstructions,
			0,
			"Changed probe must construct zero ResizeObservers",
		);
		assert.equal(
			imageConstructions,
			0,
			"Changed probe must construct zero signature Images",
		);
	} finally {
		reconciler.destroy();
		widget.destroy();
		root.remove();
	}
});

test("test_signature_and_bookmark_snapshot_edge_cases", async (t) => {
	setupBrowser(t);
	const { TaskForm } = await import("../../src/script/widgets/taskForm.ts");

	// 1. SignatureElement edge cases
	{
		const schema = [{ id: "sig", type: "signature", title: "Sign" }];
		const submission = { sig: "/files/sig-1" };
		const markup = taskFormHtml({
			readonly: false,
			generation: "1",
			schema,
			submission,
		});
		const remoteResponse = {
			ok: true,
			html: parseDoc(markup),
			schema,
			submission,
		};

		const { root, form } = mountForm(markup);
		const widget = new TaskForm({
			target: form,
			name: "TaskForm",
			kind: "form",
			key: "task-sig-1",
			readonly: false,
			schema,
			submission,
			component: { readonly: false, elt: root, kind: "form" },
			view: { elt: document.body, kind: "form" },
		});
		await widget.init();

		try {
			const sigElement = Array.from(
				widget.form.renderer.elements.values(),
			).find((element) => element.schema?.id === "sig");
			assert.ok(sigElement);

			// Untouched saved signature matches remote snapshot exactly.
			const remoteSnapshot = widget.extractRemoteSnapshot(remoteResponse);
			const untouchedSnapshot = widget.currentSnapshot();
			assert.equal(untouchedSnapshot, remoteSnapshot);
			assert.equal(
				JSON.parse(untouchedSnapshot).submission.sig,
				"/files/sig-1",
			);

			// Attaching a newly drawn File marks local signature as dirty even when saved URL existed.
			const drawnFile = new File(["drawn-png-bytes"], "signature.png", {
				type: "image/png",
				lastModified: 1700000100000,
			});
			Object.defineProperty(sigElement.signature.fileInput, "files", {
				configurable: true,
				value: [drawnFile],
			});
			const drawnSnapshot = widget.currentSnapshot();
			assert.notEqual(
				drawnSnapshot,
				remoteSnapshot,
				"Newly drawn signature File must mark currentSnapshot dirty",
			);
			assert.deepEqual(JSON.parse(drawnSnapshot).submission.sig, {
				pendingFile: {
					lastModified: 1700000100000,
					name: "signature.png",
					size: drawnFile.size,
					type: "image/png",
				},
			});

			// A different drawn File produces a distinct snapshot.
			const secondFile = new File(["longer-drawn-png-bytes"], "signature.png", {
				type: "image/png",
				lastModified: 1700000200000,
			});
			Object.defineProperty(sigElement.signature.fileInput, "files", {
				configurable: true,
				value: [secondFile],
			});
			assert.notEqual(widget.currentSnapshot(), drawnSnapshot);

			// Clearing the signature resets fileInput & signatureInput and differs from saved remote.
			Object.defineProperty(sigElement.signature.fileInput, "files", {
				configurable: true,
				value: [],
			});
			sigElement.clear();
			const clearedSnapshot = widget.currentSnapshot();
			assert.notEqual(
				clearedSnapshot,
				remoteSnapshot,
				"Clearing signature must differ from saved remote snapshot",
			);
			assert.equal(JSON.parse(clearedSnapshot).submission.sig, null);
		} finally {
			widget.destroy();
			root.remove();
		}
	}

	// 2. BookmarkElement edge cases
	{
		const schema = [{ id: "bm", type: "bookmark", title: "Bookmark" }];
		const submission = {
			bm: { url: "https://example.com", title: "Example" },
		};
		const markup = taskFormHtml({
			readonly: false,
			generation: "1",
			schema,
			submission,
		});
		const remoteResponse = {
			ok: true,
			html: parseDoc(markup),
			schema,
			submission,
		};

		const { root, form } = mountForm(markup);
		const widget = new TaskForm({
			target: form,
			name: "TaskForm",
			kind: "form",
			key: "task-bm-1",
			readonly: false,
			schema,
			submission,
			component: { readonly: false, elt: root, kind: "form" },
			view: { elt: document.body, kind: "form" },
		});
		await widget.init();

		try {
			const remoteSnapshot = widget.extractRemoteSnapshot(remoteResponse);
			const untouchedSnapshot = widget.currentSnapshot();
			assert.equal(
				untouchedSnapshot,
				remoteSnapshot,
				"Untouched BookmarkElement must match remote snapshot with normalized :replace-* defaults",
			);
			assert.deepEqual(JSON.parse(untouchedSnapshot).submission.bm, {
				"replace-description": true,
				"replace-image": true,
				"replace-name": true,
				title: "Example",
				url: "https://example.com",
			});

			// Unchecking :replace-image locally must change currentSnapshot so user intent isn't lost.
			const replaceImage = widget.target.querySelector(
				"input[name='bm:replace-image']",
			);
			assert.ok(replaceImage);
			assert.equal(replaceImage.checked, true);
			replaceImage.checked = false;

			const toggledSnapshot = widget.currentSnapshot();
			assert.notEqual(
				toggledSnapshot,
				remoteSnapshot,
				"Unchecking :replace-image must change currentSnapshot",
			);
			assert.equal(
				JSON.parse(toggledSnapshot).submission.bm["replace-image"],
				false,
			);
		} finally {
			widget.destroy();
			root.remove();
		}
	}

	// 3. Empty BookmarkElement normalizes defaults to null and matches empty remote submission.
	{
		const schema = [{ id: "bm", type: "bookmark", title: "Bookmark" }];
		const submission = {};
		const markup = taskFormHtml({
			readonly: false,
			generation: "1",
			schema,
			submission,
		});
		const remoteResponse = {
			ok: true,
			html: parseDoc(markup),
			schema,
			submission: { bm: null },
		};
		const { root, form } = mountForm(markup);
		const widget = new TaskForm({
			target: form,
			name: "TaskForm",
			kind: "form",
			key: "task-bm-empty",
			readonly: false,
			schema,
			submission,
			component: { readonly: false, elt: root, kind: "form" },
			view: { elt: document.body, kind: "form" },
		});
		await widget.init();
		try {
			assert.equal(
				widget.currentSnapshot(),
				widget.extractRemoteSnapshot(remoteResponse),
			);
			assert.equal(JSON.parse(widget.currentSnapshot()).submission.bm, null);
		} finally {
			widget.destroy();
			root.remove();
		}
	}
});

test("test_queued_offline_record_project_local_snapshot_pure_in_memory", async (t) => {
	setupBrowser(t);
	const [{ PageInfo }, { DocumentSettings }, { PagePermissions }] =
		await Promise.all([
			import("../../src/script/widgets/pageInfo.ts"),
			import("../../src/script/widgets/documentSettings.ts"),
			import("../../src/script/widgets/pagePermissions.ts"),
		]);

	const pendingFile = new File(["signature-image-bytes"], "offline-sig.png", {
		type: "image/png",
		lastModified: 1700000500000,
	});

	// 1. Renderer-capable PageInfo
	{
		const schema = [
			{ id: "title", type: "input", input: "text", title: "Title" },
			{ id: "sig", type: "signature", title: "Sign" },
		];
		const remoteSubmission = { title: "Shared Title", sig: "/files/sig-1" };
		const html = pageInfoHtml({
			readonly: false,
			generation: "4",
			schema,
			submission: remoteSubmission,
			categories: [{ id: "cat-1", name: "Ops", kind: "category" }],
			formPreload: { id: "form-1", name: "Checklist", kind: "form" },
		});
		const remoteResponse = {
			ok: true,
			html: parseDoc(html),
			schema,
			submission: remoteSubmission,
		};

		const { root, form } = mountForm(html);
		const widget = new PageInfo({
			target: form,
			name: "PageInfo",
			kind: "page",
			key: "page-offline-1",
			readonly: false,
			schema,
			submission: remoteSubmission,
			component: { readonly: false, elt: root, kind: "page" },
			view: { elt: document.body, kind: "page" },
		});
		await widget.init();

		try {
			const remoteSnapshot = widget.extractRemoteSnapshot(remoteResponse);
			const matchingDraft = {
				fields: [["form-generation", "3"]],
				files: [],
				form_controls: [
					{ name: "category", options: [{ id: "cat-1", name: "Ops" }] },
					{ name: "form", options: [{ id: "form-1", name: "Checklist" }] },
				],
				renderer_schema: schema,
				renderer_submission: { title: "Shared Title", sig: "/files/sig-1" },
			};
			const matchingLocal = widget.buildLocalRevision(
				remoteResponse,
				matchingDraft,
			);
			assert.equal(
				widget.projectLocalSnapshot(remoteResponse, matchingLocal),
				remoteSnapshot,
				"Matching queued PageInfo draft must equal remoteSnapshot",
			);

			// Divergent renderer submission
			const divergentSubmissionLocal = widget.buildLocalRevision(
				remoteResponse,
				{
					...matchingDraft,
					renderer_submission: { title: "Offline Edit", sig: "/files/sig-1" },
				},
			);
			assert.notEqual(
				widget.projectLocalSnapshot(remoteResponse, divergentSubmissionLocal),
				remoteSnapshot,
				"Divergent renderer_submission must not equal remoteSnapshot",
			);

			// Divergent non-schema description
			const divergentDescriptionLocal = widget.buildLocalRevision(
				remoteResponse,
				{
					...matchingDraft,
					fields: [
						["form-generation", "3"],
						["description", "Offline summary"],
					],
				},
			);
			assert.notEqual(
				widget.projectLocalSnapshot(remoteResponse, divergentDescriptionLocal),
				remoteSnapshot,
				"Divergent PageInfo description must not equal remoteSnapshot",
			);

			// Divergent form_controls selection
			const divergentControlsLocal = widget.buildLocalRevision(remoteResponse, {
				...matchingDraft,
				form_controls: [
					{ name: "category", options: [{ id: "cat-2", name: "Safety" }] },
					{ name: "form", options: [{ id: "form-1", name: "Checklist" }] },
				],
			});
			assert.notEqual(
				widget.projectLocalSnapshot(remoteResponse, divergentControlsLocal),
				remoteSnapshot,
				"Divergent form_controls must not equal remoteSnapshot",
			);

			// Pending file metadata distinguishes local file edits from remote
			const fileDraftLocal = widget.buildLocalRevision(remoteResponse, {
				...matchingDraft,
				files: [
					{
						name: "sig",
						file: pendingFile,
						filename: pendingFile.name,
						type: pendingFile.type,
					},
				],
			});
			const fileSnapshot = widget.projectLocalSnapshot(
				remoteResponse,
				fileDraftLocal,
			);
			assert.notEqual(
				fileSnapshot,
				remoteSnapshot,
				"Pending draft.files must distinguish local file edit from remote",
			);
			assert.deepEqual(JSON.parse(fileSnapshot).files, {
				sig: [
					{
						lastModified: 1700000500000,
						name: "offline-sig.png",
						size: pendingFile.size,
						type: "image/png",
					},
				],
			});
		} finally {
			widget.destroy();
			root.remove();
		}
	}

	// 2. Non-renderer DocumentSettings (with PUBLIC_DIRECTORY_ROOT normalization)
	{
		const html = documentSettingsHtml({
			entityLabel: "page",
			url: "https://lagniappe.test/public/p/abc",
			publicSettings: {
				allow_indexing: true,
				title: "Published Title",
				description: "Published Description",
				directory_category: "",
				directory_order: 2,
				preview_image_asset: "hero.jpg",
			},
			previewImages: [{ name: "hero.jpg", url: "/img/hero.jpg", alt: "Hero" }],
			directoryCategories: [{ id: "cat-1", name: "Guides" }],
		});
		const remoteResponse = { ok: true, html: parseDoc(html) };
		const { root, form } = mountForm(html);
		const widget = new DocumentSettings({
			target: form,
			name: "DocumentSettings",
			kind: "page",
			key: "doc-offline-1",
			readonly: false,
			component: { readonly: false, elt: root, kind: "page" },
			view: { elt: document.body, kind: "page" },
		});
		await widget.init();

		try {
			const remoteSnapshot = widget.extractRemoteSnapshot(remoteResponse);
			const matchingDraft = {
				fields: [
					["visibility", "public"],
					["public-settings-present", "true"],
					["allow-indexing", "true"],
					["show-in-directory", "true"],
					["public-slug", ""],
					["public-title", "Published Title"],
					["public-description", "Published Description"],
					["directory-category", "__public_pages__"],
					["directory-order", "2"],
					["preview-image-asset", "hero.jpg"],
				],
				files: [],
				form_controls: [],
				renderer_schema: null,
				renderer_submission: null,
			};
			const matchingLocal = widget.buildLocalRevision(
				remoteResponse,
				matchingDraft,
			);
			assert.equal(
				widget.projectLocalSnapshot(remoteResponse, matchingLocal),
				remoteSnapshot,
				"Matching queued DocumentSettings draft (with __public_pages__ normalization) must equal remoteSnapshot",
			);

			const divergentLocal = widget.buildLocalRevision(remoteResponse, {
				...matchingDraft,
				fields: matchingDraft.fields.map(([k, v]) =>
					k === "public-title" ? [k, "Offline Title"] : [k, v],
				),
			});
			assert.notEqual(
				widget.projectLocalSnapshot(remoteResponse, divergentLocal),
				remoteSnapshot,
				"Divergent DocumentSettings draft must not equal remoteSnapshot",
			);
		} finally {
			widget.destroy();
			root.remove();
		}
	}

	// 3. Non-renderer PagePermissions
	{
		const html = pagePermissionsHtml({
			admin: false,
			groups: [
				{ key: "grp-a", name: "Ops" },
				{ key: "grp-b", name: "Field" },
			],
		});
		const remoteResponse = { ok: true, html: parseDoc(html) };
		const { root, form } = mountForm(html);
		const widget = new PagePermissions({
			target: form,
			name: "PagePermissions",
			kind: "user",
			key: "perm-offline-1",
			readonly: false,
			component: { readonly: false, elt: root, kind: "user" },
			view: { elt: document.body, kind: "user" },
		});
		await widget.init();

		try {
			const remoteSnapshot = widget.extractRemoteSnapshot(remoteResponse);
			const matchingDraft = {
				fields: [
					["restrictions", "true"],
					["group-key", "grp-b"],
					["group-key", "grp-a"],
					["restriction-group", "ignored picker text"],
				],
				files: [],
				form_controls: [],
				renderer_schema: null,
				renderer_submission: null,
			};
			const matchingLocal = widget.buildLocalRevision(
				remoteResponse,
				matchingDraft,
			);
			assert.equal(
				widget.projectLocalSnapshot(remoteResponse, matchingLocal),
				remoteSnapshot,
				"Matching queued PagePermissions draft (reordered groups + ignored picker) must equal remoteSnapshot",
			);

			const divergentLocal = widget.buildLocalRevision(remoteResponse, {
				...matchingDraft,
				fields: [
					["restrictions", "true"],
					["admin", "true"],
				],
			});
			assert.notEqual(
				widget.projectLocalSnapshot(remoteResponse, divergentLocal),
				remoteSnapshot,
				"Divergent PagePermissions draft must not equal remoteSnapshot",
			);

			const fileLocal = widget.buildLocalRevision(remoteResponse, {
				...matchingDraft,
				files: [{ name: "attachment", file: pendingFile }],
			});
			assert.notEqual(
				widget.projectLocalSnapshot(remoteResponse, fileLocal),
				remoteSnapshot,
				"Pending draft.files on non-renderer form must not equal remoteSnapshot",
			);
		} finally {
			widget.destroy();
			root.remove();
		}
	}
});

test("test_form_revision_modal_renders_readonly_fields_with_standalone_renderer_and_destroys", async (t) => {
	setupBrowser(t);
	const { FormRenderer } = await import("../../src/script/forms/renderer.ts");

	const createdRenderers = [];
	let failRenderError = null;

	class TrackingFormRenderer extends FormRenderer {
		constructor(host) {
			super(host);
			this.hostOptions = host;
			this.renderCalls = 0;
			this.destroyCalls = 0;
			createdRenderers.push(this);
		}
		async render() {
			this.renderCalls += 1;
			if (failRenderError) throw failRenderError;
			return await super.render();
		}
		destroy() {
			this.destroyCalls += 1;
			return super.destroy();
		}
	}

	const { FormRevisionModal } = await esmock.strict(
		"../../src/script/forms/revisions/modals.ts",
		{
			"../../src/script/forms/renderer.ts": {
				FormRenderer: TrackingFormRenderer,
			},
		},
	);

	const fullSchema = [
		{ id: "unchanged", type: "input", input: "text", title: "Unchanged" },
		{ id: "trigger", type: "checkbox", title: "Show details" },
		{
			id: "changed",
			type: "input",
			input: "text",
			title: "Details",
			visibility: [{ id: "trigger", value: true }],
		},
		{ id: "emptyDiff", type: "input", input: "text", title: "Notes" },
	];
	const localSubmission = {
		unchanged: "Same",
		trigger: true,
		changed: "Local Answer",
		emptyDiff: "",
	};
	const serverSubmission = {
		unchanged: "Same",
		trigger: true,
		changed: "Server Answer",
		emptyDiff: "Saved Note",
	};

	const { root, form } = mountForm(`
		<form data-widget="TaskForm">
			${EDITED_MARKER_HTML}
		</form>
	`);
	const marker = form.querySelector("[lp-edited-marker]");
	const htmlFields = { instructions: "<p>Static</p>" };
	const widget = {
		key: "task-modal-1",
		kind: "form",
		target: form,
		schema: fullSchema,
		htmlFields,
		captureFormState: () => ({ renderer_submission: localSubmission }),
		revisionSnapshot: () => "open-snapshot",
	};
	const state = {
		response: {
			schema: fullSchema,
			submission: serverSubmission,
			form_state: {},
		},
		record: null,
	};

	try {
		// Case 1: Normal render — standalone readonly FormRenderer renders differing fields only and destroys every instance.
		const modal = new FormRevisionModal({ view: {} }, marker, widget, state);
		const diffs = await modal._differences({ submission: serverSubmission });

		assert.deepEqual(
			diffs.map((item) => item.id),
			["changed", "emptyDiff"],
			"Only differing fields must be returned",
		);
		assert.equal(createdRenderers.length, 2);
		for (const renderer of createdRenderers) {
			assert.equal(renderer.hostOptions.readonly, true);
			assert.equal(renderer.hostOptions.showEmptyFields, false);
			assert.equal(renderer.hostOptions.key, "task-modal-1");
			assert.equal(renderer.hostOptions.kind, "form");
			assert.equal(renderer.hostOptions.htmlFields, htmlFields);
			assert.deepEqual(
				renderer.hostOptions.schema.map((field) => field.id),
				["trigger", "changed", "emptyDiff"],
				"Standalone renderer must exclude unchanged fields without condition dependencies",
			);
			assert.equal(renderer.renderCalls, 1);
			assert.equal(
				renderer.destroyCalls,
				1,
				"Temporary FormRenderer must be destroyed after cloning cards",
			);
		}
		const changedChoices = Object.fromEntries(
			diffs[0].choices.map((choice) => [
				choice.source,
				choice.value.textContent.trim(),
			]),
		);
		assert.equal(changedChoices.local, "Local Answer");
		assert.equal(changedChoices.server, "Server Answer");

		const emptyChoices = Object.fromEntries(
			diffs[1].choices.map((choice) => [
				choice.source,
				choice.value.textContent.trim(),
			]),
		);
		assert.equal(emptyChoices.local, "Empty");
		assert.equal(emptyChoices.server, "Saved Note");

		// Case 2: Error thrown inside renderer.render() still destroys every temporary renderer.
		createdRenderers.length = 0;
		failRenderError = new Error("Simulated render boom");
		const failingRenderModal = new FormRevisionModal(
			{ view: {} },
			marker,
			widget,
			state,
		);
		await assert.rejects(
			() => failingRenderModal._differences({ submission: serverSubmission }),
			/Simulated render boom/,
		);
		assert.equal(createdRenderers.length, 2);
		for (const renderer of createdRenderers) {
			assert.equal(
				renderer.destroyCalls,
				1,
				"Temporary FormRenderer must be destroyed when render() throws",
			);
		}

		// Case 3: Error thrown after render() during card assembly still destroys every temporary renderer via finally.
		createdRenderers.length = 0;
		failRenderError = null;
		const failingCardModal = new FormRevisionModal(
			{ view: {} },
			marker,
			widget,
			state,
		);
		failingCardModal._value = () => {
			throw new Error("Simulated card extraction boom");
		};
		await assert.rejects(
			() => failingCardModal._differences({ submission: serverSubmission }),
			/Simulated card extraction boom/,
		);
		assert.equal(createdRenderers.length, 2);
		for (const renderer of createdRenderers) {
			assert.equal(
				renderer.destroyCalls,
				1,
				"Temporary FormRenderer must be destroyed via finally when post-render processing throws",
			);
		}
	} finally {
		root.remove();
	}
});

test("test_page_info_extract_remote_fields_prefers_meta_and_falls_back_to_dom", async (t) => {
	setupBrowser(t);
	const [{ PageInfo }, { CategoryInfo }] = await Promise.all([
		import("../../src/script/widgets/pageInfo.ts"),
		import("../../src/script/widgets/category.ts"),
	]);

	const initialHtml = pageInfoHtml({
		generation: "3",
		categories: [{ id: "cat-dom", name: "DOM Cat", kind: "category" }],
		formPreload: { id: "form-dom", name: "DOM Form", kind: "form" },
	});
	const { root, form } = mountForm(initialHtml);
	const widget = new PageInfo({
		target: form,
		name: "PageInfo",
		kind: "page",
		key: "page-meta-1",
		readonly: false,
		component: { readonly: false, elt: root, kind: "page", key: "page-meta-1" },
		view: { elt: document.body, kind: "page", key: "page-meta-1" },
	});
	await widget.init();

	try {
		const responseDoc = parseDoc(initialHtml);
		const responseTarget = responseDoc.querySelector(
			"[data-widget='PageInfo']",
		);
		assert.ok(responseTarget);

		// When response.meta is provided, prefer meta.categories, meta.form, and meta.description over DOM preload.
		assert.deepEqual(
			widget.extractRemoteFields(responseTarget, {
				ok: true,
				generation: 5,
				meta: {
					name: "Meta Page",
					description: "Meta Description",
					form: "form-meta",
					categories: ["cat-z", "cat-a"],
				},
			}),
			{
				description: ["Meta Description"],
				category: ["cat-a", "cat-z"],
				form: ["form-meta"],
				"form-generation": ["5"],
			},
		);

		// Explicit meta.form: null clears form even when DOM preload has a form.
		assert.deepEqual(
			widget.extractRemoteFields(responseTarget, {
				ok: true,
				generation: "4",
				meta: {
					name: "Meta Page",
					description: "",
					form: null,
					categories: [],
				},
			}),
			{
				description: [""],
				"form-generation": ["4"],
			},
		);

		// When response.meta is omitted, fall back to DOM preload attributes.
		assert.deepEqual(widget.extractRemoteFields(responseTarget, { ok: true }), {
			description: ["Annual check"],
			category: ["cat-dom"],
			form: ["form-dom"],
			"form-generation": ["3"],
		});
	} finally {
		widget.destroy();
		root.remove();
	}

	// CategoryInfo stages offline conflicts like PageInfo and TaskForm.
	const catHtml = categoryInfoHtml();
	const catMount = mountForm(catHtml);
	const staged = [];
	const catWidget = new CategoryInfo({
		target: catMount.form,
		name: "CategoryInfo",
		kind: "category",
		key: "cat-offline-1",
		readonly: false,
		component: {
			readonly: false,
			elt: catMount.root,
			kind: "category",
			key: "cat-offline-1",
		},
		view: {
			elt: document.body,
			kind: "category",
			key: "cat-offline-1",
			EditWatcher: {
				async stageConflict(targetWidget, conflict) {
					staged.push({ targetWidget, conflict });
					return true;
				},
			},
		},
	});
	await catWidget.init();
	try {
		const conflictResponse = {
			ok: false,
			status: 409,
			conflict: true,
			conflict_kind: "offline_fingerprint",
		};
		const record = {
			id: "update:category:cat-offline-1",
			kind: "category",
			target_key: "cat-offline-1",
			conflictResponse,
		};
		await catWidget.handleOfflineQueue({ phase: "conflict", record });
		assert.equal(staged.length, 1);
		assert.equal(staged[0].targetWidget, catWidget);
		assert.equal(staged[0].conflict.record, record);
		assert.equal(staged[0].conflict.response, conflictResponse);
	} finally {
		catWidget.destroy();
		catMount.root.remove();
	}
});
