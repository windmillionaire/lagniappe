import assert from "node:assert/strict";
import { test } from "node:test";
import esmock from "esmock";
import { createBrowser } from "../utility/js/environment.mjs";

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

	widget.revisionPreview = true;
	widget.initialTarget = node("Preview only");
	widget._updated = true;
	widget.postreconcile();
	assert.equal(label.textContent, "Second rename");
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
		assert.equal(usersSection.dataset.visible, "false");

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
