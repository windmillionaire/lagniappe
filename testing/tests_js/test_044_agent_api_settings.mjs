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

async function loadUserSettings({
	FormWidget,
	Modal = class {},
	captureError = () => {},
	request = {},
	initSelectBoxes = () => [],
}) {
	return await esmock.strict("../../src/script/widgets/userSettings.ts", {
		"../../src/script/elements/combobox/index.ts": { initSelectBoxes },
		"../../src/script/elements/input.ts": { InputElement: class {} },
		"../../src/script/elements/radio.ts": { RadioElement: class {} },
		"../../src/script/elements/sectionToggle.ts": { SectionToggle: {} },
		"../../src/script/shared/index.ts": {
			captureError,
			Modal,
			request,
		},
		"../../src/script/widgets/base/formWidget.ts": { FormWidget },
	});
}

test("test_agent_api_multi_key_controls_create_edit_revoke_and_keep_secret_ephemeral", async (t) => {
	createBrowser(t, {
		url: "https://example.test/pages/user-1",
		html: `
			<form data-api-keys-route="/users/me/api-keys" data-site-auto-execute="true">
				<fieldset data-role="api-key-settings">
					<p data-role="api-key-status">Loading API keys...</p>
					<ul data-role="api-key-list" hidden></ul>
					<div data-role="api-key-secret" data-visible="false">
						<code data-role="api-key-value"></code>
					</div>
					<p data-role="api-key-message" data-visible="false"></p>
					<div data-role="api-key-create">
						<input data-role="api-key-name-input" type="text" value="" />
						<select data-role="api-key-expiry-input">
							<option value="30d" selected>30 days</option>
							<option value="never">No expiry</option>
						</select>
						<input data-role="api-key-auto-execute-input" type="checkbox" />
						<button type="button" data-action="create-api-key">Create API key</button>
					</div>
				</fieldset>
			</form>
		`,
	});

	let storedInLocalStorage = false;
	replaceGlobal(t, "localStorage", {
		getItem() {
			storedInLocalStorage = true;
			throw new Error("API key read from storage");
		},
		setItem() {
			storedInLocalStorage = true;
			throw new Error("API key written to storage");
		},
	});

	class FormWidget {
		constructor() {
			this.destroyables = [];
		}
		async _initForm() {}
		postreconcile() {
			if (!this._updated) return;
			this._updated = false;
			this.commitReset();
			this.target.dataset.visible = "true";
		}
	}

	const state = {
		credentials: [],
	};
	const calls = [];
	const request = {
		async post(url, payload) {
			calls.push(["POST", url, payload]);
			const created = {
				id: "abcdefghijklmnopqrstuvwx",
				name: payload.name,
				active: true,
				display_prefix: "lgn_abcdefgh…",
				expires_at:
					payload.expiry === "never" ? null : "2027-01-25T12:00:00+00:00",
				expiry_preset: payload.expiry,
				last_used_at: null,
				execution_policy: payload.execution_policy,
				legacy: false,
			};
			state.credentials = [created];
			return {
				ok: true,
				token: "lgn_abcdefghijklmnopqrstuvwx.secret",
				credential: created,
				credentials: [...state.credentials],
				max_keys: 10,
				site_auto_execute: true,
			};
		},
		async patch(url, payload) {
			calls.push(["PATCH", url, payload]);
			state.credentials = state.credentials.map((item) => ({
				...item,
				...(payload.name ? { name: payload.name } : {}),
				...(payload.execution_policy
					? { execution_policy: payload.execution_policy }
					: {}),
			}));
			return {
				ok: true,
				credential: state.credentials[0],
				credentials: [...state.credentials],
				max_keys: 10,
				site_auto_execute: true,
			};
		},
		async delete(url) {
			calls.push(["DELETE", url]);
			state.credentials = [];
			return {
				ok: true,
				revoked: true,
				credentials: [],
				max_keys: 10,
				site_auto_execute: true,
			};
		},
	};

	const { UserSettings } = await loadUserSettings({ FormWidget, request });
	const form = document.querySelector("form");
	const section = form.querySelector("[data-role='api-key-settings']");
	const nameInput = section.querySelector("[data-role='api-key-name-input']");
	const expirySelect = section.querySelector(
		"[data-role='api-key-expiry-input']",
	);
	const policyCheckbox = section.querySelector(
		"[data-role='api-key-auto-execute-input']",
	);
	const secret = section.querySelector("[data-role='api-key-secret']");
	const value = section.querySelector("[data-role='api-key-value']");
	const status = section.querySelector("[data-role='api-key-status']");
	const list = section.querySelector("[data-role='api-key-list']");

	const widget = Object.create(UserSettings.prototype);
	widget.target = form;
	const confirmations = [];
	widget._confirmApiKeyAction = async (_section, _trigger, options) => {
		confirmations.push(options);
		return true;
	};

	nameInput.value = "Toolbox sync";
	expirySelect.value = "never";
	policyCheckbox.checked = true;
	await widget._createApiKey(section, "/users/me/api-keys");

	assert.equal(value.textContent, "lgn_abcdefghijklmnopqrstuvwx.secret");
	assert.equal(secret.dataset.visible, "true");
	assert.equal(status.textContent, "1 of 10 active API keys.");
	assert.equal(list.hidden, false);
	assert.equal(nameInput.value, "");
	assert.equal(policyCheckbox.checked, false);
	assert.equal(
		list.querySelector("[data-role='api-key-policy-badge']")?.textContent,
		"Safe auto-execute",
	);

	// Re-rendering without a token clears the shown-once secret.
	widget._renderApiKeys(section, "/users/me/api-keys", {
		credentials: state.credentials,
		maxKeys: 10,
		siteAutoExecute: true,
	});
	assert.equal(value.textContent, "");
	assert.equal(secret.dataset.visible, "false");

	// In-place rename and policy toggle call PATCH without rotating the key.
	await widget._updateApiKey(
		section,
		"/users/me/api-keys",
		"abcdefghijklmnopqrstuvwx",
		{ name: "Toolbox daily", execution_policy: "review_only" },
		10,
		true,
	);
	assert.equal(
		list.querySelector("[data-role='api-key-item-name']")?.textContent,
		"Toolbox daily",
	);
	assert.equal(
		list.querySelector("[data-role='api-key-policy-badge']")?.textContent,
		"Review only",
	);

	// Revoking prompts confirmation and removes the key.
	await widget._revokeApiKeyById(
		section,
		"/users/me/api-keys",
		"abcdefghijklmnopqrstuvwx",
		"Toolbox daily",
		null,
		10,
		true,
	);
	assert.equal(confirmations.length, 1);
	assert.equal(confirmations[0].title, "Revoke API key");
	assert.equal(status.textContent, "No active API keys.");
	assert.equal(list.hidden, true);
	assert.equal(storedInLocalStorage, false);
	assert.deepEqual(
		calls.map((c) => [c[0], c[1]]),
		[
			["POST", "/users/me/api-keys"],
			["PATCH", "/users/me/api-keys/abcdefghijklmnopqrstuvwx"],
			["DELETE", "/users/me/api-keys/abcdefghijklmnopqrstuvwx"],
		],
	);
});

test("test_agent_api_key_confirmation_uses_app_modal", async () => {
	const modalInstances = [];
	class Modal {
		constructor(view, trigger) {
			this.view = view;
			this.trigger = trigger;
			this.removed = false;
			modalInstances.push(this);
		}
		async attach(element) {
			this.element = element;
			return element;
		}
		async remove() {
			this.removed = true;
		}
	}
	class FormWidget {}
	let capturedError = null;
	const { UserSettings } = await loadUserSettings({
		FormWidget,
		Modal,
		captureError(error) {
			capturedError = error;
		},
	});

	let fixture = null;
	function newFixture() {
		const title = { textContent: "" };
		const description = { textContent: "" };
		const label = { textContent: "" };
		let click = null;
		const confirm = {
			disabled: false,
			focused: false,
			querySelector(selector) {
				return selector === "[data-role='text']" ? label : null;
			},
			addEventListener(type, callback) {
				if (type === "click") click = callback;
			},
			focus() {
				this.focused = true;
			},
			async activate() {
				return await click();
			},
		};
		const modalElement = {
			querySelector(selector) {
				if (selector === "[data-role='confirmation-title']") return title;
				if (selector === "[data-role='confirmation-description']")
					return description;
				if (selector === "[data-role='confirmation-confirm']") return confirm;
				return null;
			},
		};
		return { confirm, description, label, modalElement, title };
	}
	const template = {
		content: {
			querySelector(selector) {
				if (selector !== "#modal") return null;
				return {
					cloneNode() {
						fixture = newFixture();
						return fixture.modalElement;
					},
				};
			},
		},
	};
	const section = {
		querySelector(selector) {
			return selector === "template[data-role='api-key-confirmation-template']"
				? template
				: null;
		},
	};
	const trigger = {};
	const widget = Object.create(UserSettings.prototype);
	widget.view = { dataset: { kind: "user" } };

	const confirmed = widget._confirmApiKeyAction(section, trigger, {
		title: "Revoke API key",
		description: "The key will stop working.",
		label: "Revoke API key",
	});
	await new Promise((resolve) => setImmediate(resolve));
	assert.equal(capturedError, null);
	assert.equal(modalInstances.length, 1);
	assert.equal(fixture.title.textContent, "Revoke API key");
	assert.equal(fixture.description.textContent, "The key will stop working.");
	assert.equal(fixture.label.textContent, "Revoke API key");
	assert.equal(fixture.confirm.focused, true);
	await fixture.confirm.activate();
	assert.equal(await confirmed, true);
	assert.equal(modalInstances[0].removed, true);
});
