import { buttons } from "../../elements/buttons.ts";
import { SelectBox } from "../../elements/combobox/index.ts";
import type { ENDPOINTS } from "../../shared/endpoints.ts";
import { request } from "../../shared/index.ts";
import {
	type SiteActiveButton,
	SiteSetting,
	type SiteSettingAttributes,
} from "./base.ts";

const LEGACY_INSTANCE_CLASS: Record<string, string | undefined> = {
	B1: "F2",
	B2: "F2",
	F1: "F2",
	B4: "F4",
	B4_1G: "F4",
	B8: "F4",
	F4_1G: "F4",
};
type DeploymentEndpoints = ReturnType<typeof ENDPOINTS.SiteDeployment>;

// Deployment controls also accept numeric defaults alongside count strings.
interface DeploymentSettings {
	DEPLOY_SCALING_TYPE?: string | null;
	DEPLOY_INSTANCE_CLASS?: string | null;
	DEPLOY_MAX_INSTANCES?: string | number | null;
	DEPLOY_MIN_INSTANCES?: string | number | null;
	DEPLOY_MIN_IDLE_INSTANCES?: string | number | null;
}

interface DeploymentResponse {
	deployment?: DeploymentSettings | null;
}

interface DeploymentFields {
	scalingType: "automatic";
	instanceClass: string;
	maxInstances: string | number;
	minInstances: string | number;
}

export class SiteDeployment extends SiteSetting<DeploymentEndpoints> {
	declare _deployment: DeploymentResponse["deployment"];
	declare deploymentForm?: HTMLFormElement | null;
	declare deploymentButton?: SiteActiveButton;

	constructor(attributes: SiteSettingAttributes<DeploymentEndpoints>) {
		super(attributes);
		this._deployment = null;
		this._saveDeployment = this._saveDeployment.bind(this);
	}

	init() {
		this.deploymentForm = this.target.querySelector<HTMLFormElement>(
			"[data-role='deployment-settings']",
		);
		if (!this.deploymentForm) return;

		this.deploymentButton = buttons.active({
			existingButton: this.deploymentForm.querySelector(
				"button[type='submit']",
			),
			text: "Save Deployment Settings",
			processingText: "Saving Deployment Settings",
			completedText: "Deployment Settings Saved",
			processingIcon: "spinner",
			completedIcon: "check",
		});

		this.deploymentForm.addEventListener("submit", this._saveDeployment);
		this.deploymentForm
			.querySelectorAll<HTMLElement>("[data-role='deployment-select']")
			.forEach((element) => {
				const select = new SelectBox(element);
				select.init();
				this.destroyables.push(select);
			});
	}

	updated(response: DeploymentResponse) {
		this._deployment = response.deployment;
	}

	postreconcile() {
		if (this._deployment) this._renderDeployment(this._deployment);
	}

	_renderDeployment(deployment: DeploymentResponse["deployment"]) {
		if (!this.deploymentForm || !deployment) return;

		const data = this._normalizeDeployment(deployment);

		this._setDeploymentField("DEPLOY_SCALING_TYPE", data.scalingType);
		this._setDeploymentField("DEPLOY_INSTANCE_CLASS", data.instanceClass);
		this._setDeploymentField("DEPLOY_MAX_INSTANCES", data.maxInstances);
		this._setDeploymentField("DEPLOY_MIN_INSTANCES", data.minInstances);

		this._updateDeploymentSummary(data);
	}

	_updateDeploymentSummary(deployment: DeploymentFields) {
		const maxInstances =
			Number(deployment.maxInstances) === 1 ? "max instance" : "max instances";
		this.updateSummary(
			`Automatic · ${deployment.instanceClass} · ${deployment.minInstances} min · ${deployment.maxInstances} ${maxInstances}`,
		);
	}

	_normalizeDeployment(deployment: DeploymentSettings): DeploymentFields {
		const first = <T>(value: T | null | undefined, fallback: T) =>
			value === undefined || value === null || value === "" ? fallback : value;
		const rawClass = String(
			first(deployment.DEPLOY_INSTANCE_CLASS, "F2"),
		).toUpperCase();
		const instanceClass = LEGACY_INSTANCE_CLASS[rawClass] || rawClass;
		const migratedFromBasic = deployment.DEPLOY_SCALING_TYPE === "basic";
		return {
			scalingType: "automatic",
			instanceClass,
			maxInstances: first(deployment.DEPLOY_MAX_INSTANCES, 1),
			minInstances: migratedFromBasic
				? 0
				: first(
						deployment.DEPLOY_MIN_INSTANCES ??
							deployment.DEPLOY_MIN_IDLE_INSTANCES,
						0,
					),
		};
	}

	_setDeploymentField(
		name: keyof DeploymentSettings,
		value: string | number | undefined,
	) {
		this.deploymentForm
			?.querySelectorAll<HTMLInputElement | HTMLSelectElement>(
				`[name='${name}']`,
			)
			.forEach((field) => {
				field.value = String(value);
				if (field instanceof window.HTMLSelectElement) {
					this.syncSelectBox(field, value ? String(value) : undefined);
				}
			});
	}

	_showDeploymentError(message: string) {
		const error = this.deploymentForm?.querySelector<HTMLElement>(
			"[data-role='deployment-error']",
		);
		if (!error) return;
		error.textContent = message || "";
		error.dataset.visible = message ? "true" : "false";
	}

	async _saveDeployment(event: SubmitEvent) {
		event.preventDefault();
		event.stopPropagation();
		if (!this.deploymentForm || !this.deploymentButton) return;

		this._showDeploymentError("");
		this.deploymentButton.activate();
		const response = await request.post<DeploymentResponse>(
			this.endpoints.setDeploymentSettings,
			new FormData(this.deploymentForm),
		);
		if (!response?.ok) {
			this._showDeploymentError(
				response?.error || "Unable to save deployment.",
			);
			this.deploymentButton.deactivate("Save Deployment Settings");
			return;
		}

		this._deployment = response.deployment;
		this._renderDeployment(response.deployment);
		this.deploymentButton.deactivate();
	}
}
