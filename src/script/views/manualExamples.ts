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
				? "Because the car page has no group restriction, assigning this task lets Riley view and edit driving practice while the car page and lease payment stay private."
				: "Riley can’t see the car page or either task. Try assigning just the driving practice.";
		} else {
			const practice = assigned
				? "Riley can edit the assigned practice task."
				: "Riley can see driving practice through the car page.";
			reason = restricted
				? `${practice} Only Dana can see the lease payment because its form requires the Parents group.`
				: `${practice} Without the form restriction, Riley can also see the lease payment.`;
		}
	} else if (scenario === "restrictions") {
		const vehicles = choices.has("vehicles");
		const page = choices.has("family");
		const form = choices.has("drivers");
		results.car = view(vehicles && page && form);
		results.bike = view(vehicles);
		if (!vehicles) {
			reason =
				"Groups only narrow access — they never grant it on their own. Without permission to view Vehicles, Riley can’t see either page even while belonging to allowed groups.";
		} else if (page && form) {
			reason =
				"Riley has view permission on Vehicles and meets both restrictions, so both pages are visible.";
		} else if (page) {
			reason =
				"Riley meets the page restriction, but the car’s form still requires the Drivers group.";
		} else if (form) {
			reason =
				"Riley meets the form restriction, but the car page still requires the Family group.";
		} else {
			reason =
				"Riley needs both groups to see the car. The bike is still visible through the Vehicles category.";
		}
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
				"Visitors can find the schedule on the public homepage. The registration file and tasks stay private.";
		else
			reason =
				"Anyone with the link can read the document. Removing the homepage listing leaves the direct link working.";
	}
	return { results, reason };
}

function checkedOptions(container: HTMLElement) {
	return Array.from(
		container.querySelectorAll<HTMLInputElement>(
			"input[type=checkbox]:checked",
		),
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
	const filters = checkedOptions(panel);
	const matchAny = panel.dataset.matchMode === "any";
	const rows = panel.querySelectorAll<HTMLElement>("[data-match]");
	let count = 0;
	for (const row of rows) {
		const fields = row.dataset.match?.split(" ").filter(Boolean) ?? [];
		const matches =
			filters.length === 0
				? true
				: matchAny
					? filters.some((filter) => fields.includes(filter))
					: filters.every((filter) => fields.includes(filter));
		row.hidden = !matches;
		if (matches) count++;
	}
	const reset = panel.querySelector<HTMLButtonElement>(
		"[data-role='example-facet-reset']",
	);
	if (reset) {
		const showingAll = filters.length === 0;
		reset.setAttribute("aria-pressed", showingAll ? "true" : "false");
		reset.dataset.active = showingAll ? "true" : "false";
	}
	const status = panel.querySelector("[data-count]");
	if (status) status.textContent = count === 1 ? "1 match" : `${count} matches`;
}

function updateCollaboration(panel: HTMLElement) {
	const choices = checkedOptions(panel);
	for (const edit of panel.querySelectorAll<HTMLElement>("[data-edit]")) {
		edit.hidden = !choices.includes(edit.dataset.edit ?? "");
	}
	const ava = panel.querySelector("[data-time-ava]");
	const saved = panel.querySelector("[data-time-saved]");
	const local = panel.querySelector("[data-time-local]");
	const reason = panel.querySelector("[data-reason]");
	if (!saved || !local || !reason) return;

	const hasSaved = choices.includes("saved");
	const draft = choices.includes("draft");
	if (ava) ava.textContent = hasSaved ? "9:30 am" : "9:30 am · Draft";
	saved.textContent = hasSaved ? "9:30 am" : "10:00 am";
	local.textContent = draft ? "10:30 am · Draft" : saved.textContent;
	if (draft) {
		reason.textContent = hasSaved
			? "Ben can review both times before deciding which to keep. Ava saved 9:30 am, and his draft still says 10:30 am."
			: "Each person sees only their own typing. The shared start time on the page is still 10:00 am.";
	} else {
		reason.textContent = hasSaved
			? "After the next sync, Ben sees Ava’s saved start time (9:30 am) without reloading."
			: "Only Ava sees 9:30 am in her local draft. Ben still sees the last saved start time of 10:00 am.";
	}
}

function updatePlan(panel: HTMLElement) {
	const status = panel.querySelector("[data-reason]");
	if (!status) return;
	const choices = checkedOptions(panel);
	const automatic = choices.includes("automatic");
	const hasDelete = choices.includes("delete");
	const deleteRow = panel.querySelector<HTMLElement>("[data-plan-delete]");
	if (deleteRow) deleteRow.hidden = !hasDelete;
	const badge = panel.querySelector<HTMLElement>("[data-plan-badge]");
	if (badge) {
		const autoReady = automatic && !hasDelete;
		badge.textContent = autoReady ? "Auto-run eligible" : "Needs review";
		badge.dataset.state = autoReady ? "auto" : "review";
	}
	if (hasDelete && automatic) {
		status.textContent =
			"Review both changes. The deletion pauses automatic execution for the whole plan, including the new reminder.";
	} else if (hasDelete) {
		status.textContent =
			"Review both changes. Automatic execution is off, and deletions always wait for Execute Proposal even when it’s on.";
	} else if (automatic) {
		status.textContent =
			"The May 11 reminder can run automatically. Open Result to see what was added.";
	} else {
		status.textContent =
			"Review the new reminder. It waits for you to choose Execute Proposal.";
	}
}

function updateGarden(example: HTMLElement) {
	const picked = !!example.querySelector("#example-picked:checked");
	const harvest = example.querySelector<HTMLElement>("#example-harvest");
	if (harvest) harvest.hidden = !picked;
	const basketsInput =
		example.querySelector<HTMLInputElement>("#example-baskets");
	const preview = example.querySelector<HTMLElement>("[data-garden-preview]");
	if (preview) {
		const raw = Number.parseInt(basketsInput?.value ?? "3", 10);
		const count = Number.isFinite(raw) && raw > 0 ? raw : 1;
		preview.textContent = picked
			? `Picked produce: Yes · ${count} ${count === 1 ? "basket" : "baskets"}`
			: "Picked produce: No";
	}
}

function updateDelivery(example: HTMLElement, selected: string | undefined) {
	const active = !!example.querySelector("#example-active:checked");
	const delivery = example.querySelector<HTMLElement>("[data-delivery-time]");
	const reason = example.querySelector<HTMLElement>("[data-reason]");
	if (!delivery || !reason) return;
	if (selected === "soon") {
		delivery.textContent = active ? "Skipped" : "Friday, 4:05 pm";
		reason.textContent = active
			? "Recent activity or viewing the notification within five minutes suppresses this email so your inbox stays quiet."
			: "Scheduled five minutes after the assignment. If you’re active on the site before then, Lagniappe skips the email.";
	} else if (selected === "digest") {
		delivery.textContent = "Saturday, 8:00 am";
		reason.textContent = active
			? "Still included. The daily digest summarizes recent events at 8:00 am in your local time even if you already saw them in the app."
			: "Queued for your next morning digest at 8:00 am in your local time, alongside any other activity from the day.";
	} else {
		delivery.textContent = "No notification email";
		reason.textContent =
			"No email is sent, whether you’re online or away. The assignment still appears in your in-app notifications.";
	}
}

function updatePrivacy(example: HTMLElement) {
	const choices = new Set(checkedOptions(example));
	for (const row of example.querySelectorAll<HTMLElement>("[data-boundary]")) {
		const key = row.dataset.boundary ?? "";
		const active = key === "core" || choices.has(key);
		const state = row.querySelector<HTMLElement>("[data-boundary-state]");
		if (state) {
			state.textContent = active ? "Receives data" : "Not used";
			state.dataset.active = active ? "true" : "false";
		}
		row.dataset.active = active ? "true" : "false";
	}
	const reason = example.querySelector<HTMLElement>("[data-reason]");
	if (!reason) return;
	const extras: string[] = [];
	if (choices.has("ocr")) extras.push("Document AI reads the scan");
	if (choices.has("builtin-ai"))
		extras.push("Vertex AI receives the prompt and relevant file content");
	if (choices.has("mcp"))
		extras.push(
			"your connected assistant receives the content under its own provider terms",
		);
	if (choices.has("public"))
		extras.push(
			"anyone with the link can open the published item (only allowed on unrestricted pages)",
		);
	reason.textContent =
		extras.length === 0
			? "Only your Google Cloud project and Redis Cloud store or index this record. Access stays limited to signed-in users with permission."
			: `In addition to your Google Cloud project and Redis Cloud: ${extras.join("; ")}.`;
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

function updateRepair(example: HTMLElement, source?: EventTarget | null) {
	const toggles = Array.from(
		example.querySelectorAll<HTMLInputElement>("[data-repair-toggle]"),
	);
	if (toggles.length === 0) return;
	const triggered =
		source instanceof HTMLInputElement &&
		source.hasAttribute("data-repair-toggle")
			? source
			: null;
	const checked = triggered
		? triggered.checked
		: toggles.some((box) => box.checked);
	for (const box of toggles) {
		box.checked = checked;
	}
	for (const badge of example.querySelectorAll<HTMLElement>(
		"[data-cedar-open-count]",
	)) {
		badge.textContent = checked ? "0 open" : "1 open";
		badge.dataset.complete = checked ? "true" : "false";
	}
}

// Bind to the example itself so replacing a chapter also discards its state.
export function initManualExample(container: Element) {
	const setup = container.querySelector<HTMLElement>("[data-manual-setup]");
	if (setup) initPlatformChoice(setup);
	const example = container.querySelector<HTMLElement>("[data-manual-example]");
	if (!example) return;

	const kind = example.dataset.manualExample;
	const update = (event?: Event) => {
		const selected = example.querySelector<HTMLInputElement>(
			"input[type=radio]:checked",
		)?.value;
		for (const panel of example.querySelectorAll<HTMLElement>(
			"[data-manual-panel]",
		)) {
			panel.hidden = panel.dataset.manualPanel !== selected;
			if (panel.hidden) continue;
			if (kind === "access") updateAccess(panel);
			if (kind === "find") updateMatches(panel);
			if (kind === "collaboration") updateCollaboration(panel);
			if (kind === "plan") updatePlan(panel);
		}
		if (kind === "repair") updateRepair(example, event?.target);
		if (kind === "garden") updateGarden(example);
		if (kind === "delivery") updateDelivery(example, selected);
		if (kind === "privacy") updatePrivacy(example);
	};
	example.addEventListener("change", update);
	example.addEventListener("input", update);
	const facetReset = example.querySelector<HTMLButtonElement>(
		"[data-role='example-facet-reset']",
	);
	if (facetReset) {
		facetReset.addEventListener("click", () => {
			const panel = facetReset.closest<HTMLElement>("[data-manual-panel]");
			if (!panel) return;
			for (const box of panel.querySelectorAll<HTMLInputElement>(
				"input[type=checkbox]",
			)) {
				box.checked = false;
			}
			update();
		});
	}
	update();
	for (const controls of example.querySelectorAll<HTMLElement>(
		"[data-manual-controls]",
	)) {
		controls.hidden = false;
	}
}
