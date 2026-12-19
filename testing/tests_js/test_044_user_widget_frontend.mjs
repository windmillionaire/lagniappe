import assert from "node:assert/strict";
import { registerHooks } from "node:module";
import { test } from "node:test";
import esmock from "esmock";
import { createBrowser } from "../utility/js/environment.mjs";

registerHooks({
	load(url, context, nextLoad) {
		if (url.endsWith(".css")) {
			return { format: "module", source: "", shortCircuit: true };
		}
		return nextLoad(url, context);
	},
});

function replaceGlobal(t, name, value) {
	const descriptor = Object.getOwnPropertyDescriptor(globalThis, name);
	Object.defineProperty(globalThis, name, {
		configurable: true,
		writable: true,
		value,
	});
	t.after(() => {
		if (descriptor) Object.defineProperty(globalThis, name, descriptor);
		else delete globalThis[name];
	});
}

test("test_create_user_focuses_on_open_and_reset_without_stealing_live_field_focus", async (t) => {
	let activeElement = null;
	const body = { id: "body" };
	replaceGlobal(t, "document", {
		body,
		get activeElement() {
			return activeElement;
		},
	});
	class FormWidget {
		constructor(attributes = {}) {
			Object.assign(this, attributes);
			this._created = false;
			this._updated = false;
		}
		async prereconcile() {}
		postreconcile() {
			this._created = false;
			this._updated = false;
		}
	}
	const { CreateUser } = await esmock.strict(
		"../../src/script/widgets/user.ts",
		{
			"../../src/script/elements/facetedSearch.ts": {
				FacetedSearchElement: class {},
			},
			"../../src/script/elements/input.ts": { InputElement: class {} },
			"../../src/script/elements/radio.ts": { RadioElement: class {} },
			"../../src/script/widgets/base/formWidget.ts": { FormWidget },
		},
	);

	function createWidget(visible) {
		const name = { id: "name" };
		const email = { id: "email" };
		const submit = { id: "submit" };
		const target = {
			dataset: { visible: visible ? "true" : "false" },
			contains(element) {
				return [name, email, submit].includes(element);
			},
		};
		let focusCount = 0;
		const widget = new CreateUser({ target });
		widget.nameElement = {
			focus() {
				focusCount += 1;
				activeElement = name;
			},
		};
		widget.form = {
			resetSubmitButton() {
				widget.submitReset = true;
			},
		};
		widget.prepareReset = async () => {
			widget.resetPrepared = true;
		};
		widget.commitReset = () => {
			const resetName = { id: "reset-name" };
			widget.target = {
				dataset: { visible: "true" },
				contains(element) {
					return element === resetName;
				},
			};
			widget.nameElement = {
				focus() {
					focusCount += 1;
					activeElement = resetName;
				},
			};
			activeElement = body;
			return true;
		};
		return {
			email,
			get focusCount() {
				return focusCount;
			},
			submit,
			target,
			widget,
		};
	}

	const opening = createWidget(false);
	activeElement = body;
	await opening.widget.prereconcile();
	opening.target.dataset.visible = "true";
	opening.widget.postreconcile();
	assert.equal(opening.focusCount, 1);
	assert.equal(activeElement.id, "name");

	const movedDuringOpen = createWidget(false);
	activeElement = body;
	await movedDuringOpen.widget.prereconcile();
	activeElement = movedDuringOpen.email;
	movedDuringOpen.target.dataset.visible = "true";
	movedDuringOpen.widget.postreconcile();
	assert.equal(movedDuringOpen.focusCount, 0);
	assert.equal(activeElement, movedDuringOpen.email);

	const ordinary = createWidget(true);
	activeElement = ordinary.email;
	await ordinary.widget.prereconcile();
	ordinary.widget.postreconcile();
	assert.equal(ordinary.focusCount, 0);
	assert.equal(activeElement, ordinary.email);

	const inactive = createWidget(false);
	inactive.widget.visible = false;
	inactive.widget.postreconcile();
	assert.equal(inactive.target.dataset.visible, "false");

	const created = createWidget(true);
	created.widget._created = true;
	activeElement = created.submit;
	await created.widget.prereconcile();
	created.widget.postreconcile();
	assert.equal(created.widget.resetPrepared, true);
	assert.equal(created.widget.submitReset, true);
	assert.equal(created.focusCount, 1);
	assert.equal(activeElement.id, "reset-name");
});

test("test_group_permissions_tracks_rename_draft_after_target_rebuild", async () => {
	const node = (name) => ({
		dataset: { name },
		input: { value: name },
		querySelector() {
			return this.input;
		},
	});
	class FormWidget {
		constructor(attributes) {
			Object.assign(this, attributes);
		}
		get formData() {
			return new Map([["name", this.target.input.value]]);
		}
		async prepareSubmit() {
			return true;
		}
		markUnsavedState() {
			this.unsavedState = true;
		}
		async reset() {}
		async prepareRevision() {}
		postreconcile() {
			if (!this._updated) return;
			this.target = this.initialTarget;
			this._updated = false;
			this.unsavedState = false;
		}
	}
	const { GroupPermissions } = await esmock.strict(
		"../../src/script/widgets/userPermissions.ts",
		{
			"../../src/script/widgets/base/formWidget.ts": { FormWidget },
		},
	);
	const label = { textContent: "Original" };
	const button = {
		dataset: { key: "group" },
		querySelector: () => label,
	};
	const widget = new GroupPermissions({
		target: node("Original"),
		key: "group",
		component: { elt: { querySelectorAll: () => [button] } },
	});

	widget.target.input.value = "First rename";
	assert.equal(await widget.prepareSubmit(), true);
	widget.initialTarget = node("First rename");
	widget._updated = true;
	widget.postreconcile();
	assert.equal(label.textContent, "First rename");

	widget.target.input.value = "Second rename";
	assert.equal(widget.formData.get("name"), "Second rename");
	assert.equal(await widget.prepareSubmit(), true);
	widget.target.input.value = "Newer draft";
	widget.initialTarget = node("Second rename");
	widget._updated = true;
	widget.postreconcile();
	assert.equal(widget.formData.get("name"), "Newer draft");
	assert.equal(label.textContent, "Second rename");
	assert.equal(widget.unsavedState, true);
});

test("test_permission_sections_remove_button_updates_rows_and_visibility", async (t) => {
	createBrowser(t, {
		html: `
			<div data-form-control="permission-sections" class="lp-permissions">
				<div data-section="users" data-kind="user">
					<fieldset>
						<label><input type="radio" name="users" value="NONE" checked><span>None</span></label>
						<label><input type="radio" name="users" value="VIEW"><span>View</span></label>
					</fieldset>
				</div>
				<div data-section="groups" data-kind="user">
					<ul data-role="permission-list">
						<li>
							<span data-role="permission-name">Staff</span>
							<fieldset>
								<label><input type="radio" name="group-1" value="VIEW" checked><span>View</span></label>
							</fieldset>
							<button type="button" data-role="remove-permission" aria-label="Remove Staff">×</button>
						</li>
					</ul>
				</div>
			</div>`,
	});

	const { default: PermissionSections } = await import(
		"../../src/script/forms/controls/permissionSections.ts"
	);
	const root = document.querySelector(
		"[data-form-control='permission-sections']",
	);
	let changes = 0;
	const control = new PermissionSections(root, {
		onChange: () => {
			changes += 1;
		},
	});
	try {
		await control.init();
		const usersSection = root.querySelector("[data-section='users']");
		assert.equal(usersSection.dataset.visible, "true");

		root.querySelector("button[data-role='remove-permission']").click();
		await new Promise((resolve) => setTimeout(resolve, 0));

		assert.equal(changes, 1);
		assert.equal(root.querySelectorAll("[data-section='groups'] li").length, 0);
		assert.equal(usersSection.dataset.visible, "true");
	} finally {
		control.destroy();
	}
});

test("test_create_form_and_create_user_init_return_super_init_promise", async () => {
	const sentinel = Promise.resolve("initialized");
	class StubFormWidget {
		init() {
			return sentinel;
		}
	}
	const { CreateForm } = await esmock.strict(
		"../../src/script/widgets/form.ts",
		{
			"../../src/script/widgets/base/formWidget.ts": {
				FormWidget: StubFormWidget,
			},
		},
	);
	const { CreateUser } = await esmock.strict(
		"../../src/script/widgets/user.ts",
		{
			"../../src/script/widgets/base/formWidget.ts": {
				FormWidget: StubFormWidget,
			},
		},
	);

	assert.equal(new CreateForm().init(), sentinel);
	assert.equal(new CreateUser().init(), sentinel);
});

test("test_permission_sections_allows_upgrade_overrides_and_disables_hidden_inputs", async (t) => {
	createBrowser(t, {
		html: `
			<div id="perm-root">
				<div data-section="models">
					<input type="radio" name="models" value="NONE" />
					<input type="radio" name="models" value="VIEW" checked />
					<input type="radio" name="models" value="CREATE" />
				</div>
				<div data-section="categories">
					<input type="radio" name="cat1" value="EDIT" checked />
					<button type="button" data-role="remove-permission">Remove</button>
				</div>
				<div data-section="users">
					<input type="radio" name="users" value="VIEW" checked />
					<input type="radio" name="users" value="DELETE" />
				</div>
				<div data-section="groups">
					<ul data-role="permission-list">
						<li><input type="radio" name="grp1" value="ASSIGN" checked /></li>
					</ul>
				</div>
			</div>
		`,
	});

	const { default: PermissionSections } = await import(
		"../../src/script/forms/controls/permissionSections.ts"
	);
	const root = document.querySelector("#perm-root");
	const control = new PermissionSections(root);

	control.setVisibility();
	const categories = root.querySelector("[data-section='categories']");
	const users = root.querySelector("[data-section='users']");
	const groups = root.querySelector("[data-section='groups']");

	// Models = VIEW still allows category upgrade overrides, and Users + Groups stay visible together.
	assert.equal(categories.dataset.visible, "true");
	assert.equal(categories.querySelector("input").disabled, false);
	assert.equal(users.dataset.visible, "true");
	assert.equal(groups.dataset.visible, "true");

	// Switching Models to CREATE hides categories AND disables its inputs so stale values never submit.
	root.querySelector("[name='models'][value='CREATE']").checked = true;
	root.querySelector("[name='users'][value='DELETE']").checked = true;
	control.setVisibility();

	assert.equal(categories.dataset.visible, "false");
	assert.equal(categories.querySelector("input").disabled, true);
	assert.equal(categories.querySelector("button").disabled, true);
	assert.equal(groups.dataset.visible, "false");
	assert.equal(groups.querySelector("input").disabled, true);
});

test("test_user_settings_preserves_ai_email_and_disables_email_categories_on_none", async (t) => {
	createBrowser(t, {
		html: `
			<form data-widget="UserSettings"
				data-name="Casey"
				data-can-edit-name="true"
				data-can-edit-notification-email="true"
				data-notification-email-mode="DAILY">
				<section data-role="user-card">
					<div data-role="user-fields">
						<div data-role="user-email"><input name="email" value="casey@example.com" readonly /></div>
						<div data-role="user-groups-readonly">Groups</div>
						<details data-role="effective-permissions"><summary>Effective permissions</summary></details>
						<div data-role="notification-email"></div>
						<div data-role="notification-email-categories">
							<input type="checkbox" name="notification_email_cat_collaboration" checked />
							<input type="checkbox" name="notification_email_cat_tasks" />
							<input type="checkbox" name="notification_email_cat_ai" checked />
						</div>
						<fieldset data-role="ai-email-settings"><code>ai@mail.example.com</code></fieldset>
					</div>
				</section>
			</form>
		`,
	});

	const { UserSettings } = await import(
		"../../src/script/widgets/userSettings.ts"
	);
	const form = document.querySelector("form");
	const widget = new UserSettings({
		target: form,
		component: { elt: form, name: "info" },
		view: { elt: form, online: true },
	});
	const mount = widget._ensureMount();
	widget.buildHtml(mount);
	widget._initNotificationEmailCategories(mount);

	assert.ok(form.querySelector("[data-role='ai-email-settings']"));
	assert.ok(form.querySelector("[data-role='user-groups-readonly']"));
	assert.ok(form.querySelector("[data-role='effective-permissions']"));

	const fd = widget.formData;
	assert.equal(fd.get("notification_email_cat_collaboration"), "true");
	assert.equal(fd.get("notification_email_cat_tasks"), "false");
	assert.equal(fd.get("notification_email_cat_ai"), "true");

	// Switching mode to NONE disables the category checkboxes.
	const noneRadio = form.querySelector(
		"[name='notification_email_mode'][value='NONE']",
	);
	noneRadio.checked = true;
	noneRadio.dispatchEvent(new Event("change", { bubbles: true }));
	assert.equal(
		form.querySelector("[name='notification_email_cat_collaboration']")
			.disabled,
		true,
	);
});

test("test_users_view_group_public_selector_resolves_public_permissions", async (t) => {
	createBrowser(t, {
		url: "https://example.test/users/index?group=public",
		html: `
			<div lp-view data-kind="user">
				<div id="tools" lp-component>
					<div id="user-groups" lp-component>
						<button type="button" lp-show="user-groups:PublicPermissions">Public</button>
						<button type="button" data-key="g1" lp-show="user-groups:GroupPermissions/h1">Field</button>
					</div>
				</div>
			</div>
		`,
	});
	const { default: Users } = await import("../../src/script/views/user.ts");
	const view = new Users(document.querySelector("[lp-view]"));
	const target = view._defaultToolTarget(document.querySelector("#tools"));
	assert.deepEqual(target, {
		componentId: "user-groups",
		widgetName: "PublicPermissions",
	});
});
