// These are fictional, independent cases. Real access checks belong to the server.
export function exampleAccess(scenario: string, choices: ReadonlySet<string>) {
	const results: Record<string, string> = {};
	let reason = "";
	const view = (allowed: boolean) => (allowed ? "View" : "Hidden");

	if (scenario === "assignment") {
		const page = choices.has("view");
		const restricted = choices.has("restrict");
		const assigned = choices.has("assign");
		results.page = view(page);
		results.practice = assigned ? "Edit" : view(page);
		results.payment = view(page && !restricted);
		if (!page) {
			reason = assigned
				? "Riley can see and edit the assigned practice task. The car page and lease payment stay private."
				: "Riley can’t see the car page or either task. Try assigning just the driving practice.";
		} else {
			const practice = assigned
				? "Riley can edit the assigned practice task."
				: "Riley can see driving practice through the car page.";
			reason = restricted
				? `${practice} Only Dana can see the lease payment because the form requires the Parents group.`
				: `${practice} Without the form restriction, Riley can also see the lease payment.`;
		}
	} else if (scenario === "restrictions") {
		const page = choices.has("family");
		const form = choices.has("drivers");
		results.car = view(page && form);
		results.bike = "View";
		if (page && form)
			reason =
				"Riley meets both restrictions, so the category’s view permission covers both pages.";
		else if (page)
			reason =
				"Riley meets the page restriction. The car’s form still requires Drivers.";
		else if (form)
			reason =
				"Riley meets the form restriction. The car page still requires Family.";
		else
			reason =
				"Riley needs both groups to see the car. The bike is still visible through the Vehicles category.";
	} else if (scenario === "publishing") {
		const published = choices.has("publish");
		const listed = published && choices.has("list");
		results.link = view(published);
		results.directory = listed ? "Listed" : "Hidden";
		results.private = "Hidden";
		if (!published)
			reason =
				"A private document has no public listing and its public link won’t open.";
		else if (listed)
			reason =
				"Visitors can find the schedule on the public homepage. The registration and tasks stay private.";
		else
			reason =
				"Anyone with the link can read the document. Removing a listing leaves the link working.";
	}
	return { results, reason };
}

function checkedOptions(panel: HTMLElement) {
	return Array.from(
		panel.querySelectorAll<HTMLInputElement>("input[type=checkbox]:checked"),
		(input) => input.value,
	);
}

function updateAccess(panel: HTMLElement) {
	const choices = new Set(checkedOptions(panel));
	const { results, reason } = exampleAccess(
		panel.dataset.manualPanel ?? "",
		choices,
	);
	const list = panel.querySelector<HTMLInputElement>("[value='list']");
	if (list) {
		list.disabled = !choices.has("publish");
		if (list.disabled) list.checked = false;
	}
	for (const field of panel.querySelectorAll<HTMLElement>("[data-result]")) {
		const value = results[field.dataset.result ?? ""];
		field.textContent = value;
		field.dataset.access = value.toLowerCase();
	}
	const message = panel.querySelector("[data-reason]");
	if (message) message.textContent = reason;
}

function updateMatches(panel: HTMLElement) {
	const facet = panel.querySelector<HTMLSelectElement>("#example-facet")?.value;
	const filters = facet ? [facet] : checkedOptions(panel);
	const rows = panel.querySelectorAll<HTMLElement>("[data-match]");
	let count = 0;
	for (const row of rows) {
		const fields = row.dataset.match?.split(" ") ?? [];
		row.hidden = !filters.every((filter) => fields.includes(filter));
		if (!row.hidden) count++;
	}
	const status = panel.querySelector("[data-count]");
	if (status) status.textContent = count === 1 ? "1 match" : `${count} matches`;
}

function updateCollaboration(panel: HTMLElement) {
	const choices = checkedOptions(panel);
	for (const edit of panel.querySelectorAll<HTMLElement>("[data-edit]")) {
		edit.hidden = !choices.includes(edit.dataset.edit ?? "");
	}
	const saved = panel.querySelector("[data-count-saved]");
	const local = panel.querySelector("[data-count-local]");
	const reason = panel.querySelector("[data-reason]");
	if (!saved || !local || !reason) return;

	const hasSaved = choices.includes("saved");
	const draft = choices.includes("draft");
	saved.textContent = hasSaved ? "6 tables" : "4 tables";
	local.textContent = draft ? "5 tables · Draft" : saved.textContent;
	if (draft) {
		reason.textContent = hasSaved
			? "Ben can review both counts before deciding which to keep. Ava saved 6, and his draft still says 5."
			: "Each person sees their own typing. The shared count is still 4.";
	} else {
		reason.textContent = hasSaved
			? "After the next sync, Ben sees Ava’s saved count."
			: "Only Ava sees 6. Ben still sees the last saved count.";
	}
}

function updatePlan(panel: HTMLElement) {
	const status = panel.querySelector("[data-reason]");
	if (!status) return;
	const choices = checkedOptions(panel);
	if (choices.includes("delete")) {
		status.textContent =
			"Review both changes. The deletion pauses the whole plan, including the new reminder.";
	} else if (choices.includes("automatic")) {
		status.textContent =
			"The May 11 reminder can be added automatically. Check Result to see what was added.";
	} else {
		status.textContent =
			"Review the new reminder. It waits for you to choose Execute Proposal.";
	}
}

function initPlatformChoice(section: HTMLElement) {
	const controls = section.querySelector<HTMLFieldSetElement>(
		"[data-manual-controls]",
	);
	if (!controls) return;
	const update = () => {
		const system =
			controls.querySelector<HTMLInputElement>("input:checked")?.value;
		for (const block of section.querySelectorAll<HTMLElement>(
			"[data-platform]",
		)) {
			const systems = block.dataset.platform?.split(" ") ?? [];
			block.hidden = !!system && system !== "all" && !systems.includes(system);
		}
	};
	controls.addEventListener("change", update);
	update();
	controls.hidden = false;
}

// Bind to the example itself so replacing a chapter also discards its state.
export function initManualExample(container: Element) {
	const setup = container.querySelector<HTMLElement>("[data-manual-setup]");
	if (setup) initPlatformChoice(setup);
	const example = container.querySelector<HTMLElement>("[data-manual-example]");
	if (!example) return;

	const update = () => {
		const selected = example.querySelector<HTMLInputElement>(
			"input[type=radio]:checked",
		)?.value;
		for (const panel of example.querySelectorAll<HTMLElement>(
			"[data-manual-panel]",
		)) {
			panel.hidden = panel.dataset.manualPanel !== selected;
			if (panel.hidden) continue;
			if (example.dataset.manualExample === "access") updateAccess(panel);
			if (example.dataset.manualExample === "find") updateMatches(panel);
			if (example.dataset.manualExample === "collaboration")
				updateCollaboration(panel);
			if (example.dataset.manualExample === "plan") updatePlan(panel);
		}
		const harvest = example.querySelector<HTMLElement>("#example-harvest");
		if (harvest)
			harvest.hidden = !example.querySelector("#example-picked:checked");
	};
	example.addEventListener("change", update);
	const add = example.querySelector<HTMLButtonElement>(
		"[data-role=example-add]",
	);
	const added = example.querySelector<HTMLElement>("[data-role=example-added]");
	if (add && added) {
		add.addEventListener("click", () => {
			added.hidden = !added.hidden;
			add.textContent = added.hidden ? "Add" : "Undo";
		});
	}
	update();
	for (const controls of example.querySelectorAll<HTMLElement>(
		"[data-manual-controls]",
	)) {
		controls.hidden = false;
	}
}
