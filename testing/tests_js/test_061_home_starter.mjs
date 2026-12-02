import assert from "node:assert/strict";
import { test } from "node:test";
import esmock from "esmock";
import { createBrowser } from "../utility/js/environment.mjs";

test("test_home_starter_welcome_prefills_plan_opens_automation_and_dismisses", async (t) => {
	const dom = createBrowser(t);
	const { document } = dom.window;
	document.body.innerHTML = `
		<div lp-view data-kind="home" data-user="owner1">
			<section data-role="starter-welcome">
				<button type="button"
				        data-role="dismiss-starter-welcome"
				        data-route="/l/starter-welcome/dismiss">Dismiss</button>
				<button type="button"
				        data-role="starter-plan-prompt"
				        data-prompt="Add my car to Vehicles: ">Add my car</button>
				<button type="button"
				        data-role="starter-open-automation"
				        data-automation-key="auto-starter-1">Run setup</button>
			</section>
			<div id="tools" lp-component data-open="false" data-persistent="true">
				<button type="button" lp-show="tools:CreateToolReport" data-toggle="true">Create Plan</button>
				<form data-widget="CreateToolReport" data-visible="false">
					<textarea name="instructions"></textarea>
				</form>
			</div>
			<div id="automations" lp-component data-open="false" data-persistent="true">
				<button type="button" lp-show="automations:AutomationList" data-toggle="true" aria-expanded="false">Automations</button>
				<div data-widget="AutomationList" data-visible="false">
					<li data-role="automation-item" data-automation-key="auto-starter-1">
						<button type="button" data-role="automation-play">Play</button>
					</li>
				</div>
			</div>
		</div>
	`;

	const postedRoutes = [];
	const renderedTriggers = [];
	const prefilled = [];
	let playClicks = 0;

	const playBtn = document.querySelector("[data-role='automation-play']");
	playBtn.addEventListener("click", () => {
		playClicks += 1;
	});

	class FakeCore {
		constructor(elt) {
			this.elt = elt;
			this.components = {};
			this._destroyed = false;
		}
		getComponent(elt) {
			return elt ? (this.components[elt.id] ?? null) : null;
		}
		async renderComponent(trigger) {
			renderedTriggers.push(trigger?.getAttribute("lp-show"));
			const attr = trigger?.getAttribute("lp-show") || "";
			const [id, widgetName] = attr.split(":");
			const comp = this.components[id];
			if (comp) {
				comp.active = { name: widgetName };
				if (comp.widgets?.[widgetName]) {
					comp.activeWidget = comp.widgets[widgetName];
					if (comp.activeWidget.target) {
						comp.activeWidget.target.dataset.visible = "true";
					}
				}
			}
		}
		_click() {}
		destroy() {
			this._destroyed = true;
		}
	}

	const { default: Home } = await esmock.strict(
		"../../src/script/views/home.ts",
		{
			"../../src/script/shared/request.ts": {
				request: {
					post: async (route) => {
						postedRoutes.push(route);
						return { ok: true };
					},
				},
			},
			"../../src/script/shared/storage.ts": {
				localStore: { getJSON: () => null, setJSON: () => true },
			},
			"../../src/script/shared/transitions.ts": {
				withTransition: async (callback) => callback(),
			},
			"../../src/script/views/base/core.ts": { default: FakeCore },
		},
	);

	const root = document.querySelector("[lp-view]");
	const home = new Home(root);
	home.components.tools = {
		name: "tools",
		elt: root.querySelector("#tools"),
		active: null,
		activeWidget: null,
		widgets: {
			CreateToolReport: {
				target: root.querySelector("[data-widget='CreateToolReport']"),
				prefillPrompt(text) {
					prefilled.push(text);
				},
			},
		},
	};
	home.components.automations = {
		name: "automations",
		elt: root.querySelector("#automations"),
		active: null,
		activeWidget: null,
		widgets: {
			AutomationList: {
				target: root.querySelector("[data-widget='AutomationList']"),
			},
		},
	};

	// 1. Clicking a starter Plan chip opens CreateToolReport and prefills the prompt.
	const planChip = root.querySelector("[data-role='starter-plan-prompt']");
	let prevented = false;
	home._click({
		target: planChip,
		preventDefault() {
			prevented = true;
		},
	});
	await Promise.resolve();
	await Promise.resolve();
	assert.equal(prevented, true);
	assert.deepEqual(renderedTriggers, ["tools:CreateToolReport"]);
	assert.deepEqual(prefilled, ["Add my car to Vehicles: "]);

	// 2. Clicking the Automation shortcut opens AutomationList and triggers Play.
	const autoBtn = root.querySelector("[data-role='starter-open-automation']");
	home._click({
		target: autoBtn,
		preventDefault() {},
	});
	await Promise.resolve();
	await Promise.resolve();
	assert.deepEqual(renderedTriggers, [
		"tools:CreateToolReport",
		"automations:AutomationList",
	]);
	assert.equal(playClicks, 1);

	// 3. Clicking Dismiss POSTs to the dismiss endpoint and removes the card.
	const dismissBtn = root.querySelector(
		"[data-role='dismiss-starter-welcome']",
	);
	home._click({
		target: dismissBtn,
		preventDefault() {},
	});
	await Promise.resolve();
	await Promise.resolve();
	assert.deepEqual(postedRoutes, ["/l/starter-welcome/dismiss"]);
	assert.equal(root.querySelector("[data-role='starter-welcome']"), null);
});
