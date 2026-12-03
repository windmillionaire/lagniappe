const KIB = 1024;

export const STARTUP_BUDGETS = Object.freeze({
	// Includes the application-owned upstream failure recovery and global nav menu.
	main: 80 * KIB,
	shell: 100 * KIB,
	// Generous regression ceilings; CORE_FORBIDDEN_MODULES enforces lazy boundaries.
	core: 200 * KIB,
	page: 210 * KIB,
	builder: 420 * KIB,
});

export const SHELL_VIEW_ENTRIES = Object.freeze([
	"manual",
	"help",
	"results",
	"analytics",
]);

export const CORE_VIEW_ENTRIES = Object.freeze([
	"project",
	"page",
	"home",
	"user",
	"index",
	"file",
	"report",
	"admin",
	"messages",
	"automation",
]);

export const CORE_FORBIDDEN_MODULES = Object.freeze([
	"/shared/offlineQueue.mjs",
	"/shared/sync.mjs",
	"/forms/revisions/",
	"/shared/deferredOperations.mjs",
	"/shared/modal.mjs",
	"/elements/notifications.mjs",
	"/elements/entityMenu.mjs",
	"/elements/combobox/",
]);

const chunkMap = (bundle) =>
	new Map(
		Object.values(bundle)
			.filter((item) => item.type === "chunk")
			.map((chunk) => [chunk.fileName, chunk]),
	);

export const staticChunkClosure = (bundle, entryNames) => {
	const chunks = chunkMap(bundle);
	const entries = Object.values(bundle).filter(
		(item) => item.type === "chunk" && item.isEntry,
	);
	const pending = entries
		.filter((entry) => entryNames.includes(entry.name))
		.map((entry) => entry.fileName);
	const closure = new Set();
	while (pending.length) {
		const fileName = pending.pop();
		if (closure.has(fileName)) continue;
		const chunk = chunks.get(fileName);
		if (!chunk) continue;
		closure.add(fileName);
		for (const imported of chunk.imports || []) pending.push(imported);
	}
	return closure;
};

export const closureBytes = (bundle, files) =>
	Array.from(files).reduce((total, fileName) => {
		const item = bundle[fileName];
		return total + (item?.type === "chunk" ? Buffer.byteLength(item.code) : 0);
	}, 0);

const union = (...sets) => new Set(sets.flatMap((set) => [...set]));

const formatKiB = (bytes) => `${(bytes / KIB).toFixed(1)} KiB`;

export const validateStartupBudgets = (bundle) => {
	const main = staticChunkClosure(bundle, ["main"]);
	const failures = [];
	const check = (label, files, limit) => {
		const bytes = closureBytes(bundle, files);
		if (bytes > limit) {
			failures.push(`${label}: ${formatKiB(bytes)} > ${formatKiB(limit)}`);
		}
	};

	check("main boot closure", main, STARTUP_BUDGETS.main);
	for (const entry of SHELL_VIEW_ENTRIES) {
		check(
			`main + shell view ${entry}`,
			union(main, staticChunkClosure(bundle, [entry])),
			STARTUP_BUDGETS.shell,
		);
	}
	for (const entry of CORE_VIEW_ENTRIES) {
		const view = staticChunkClosure(bundle, [entry]);
		const limit =
			entry === "page" ? STARTUP_BUDGETS.page : STARTUP_BUDGETS.core;
		check(`main + Core view ${entry}`, union(main, view), limit);
		const modules = new Set(
			[...view].flatMap((fileName) =>
				Object.keys(bundle[fileName]?.modules || {}),
			),
		);
		for (const forbidden of CORE_FORBIDDEN_MODULES) {
			const match = [...modules].find((id) =>
				id
					.replaceAll("\\", "/")
					.replace(/\.m?ts$/, ".mjs")
					.includes(forbidden),
			);
			if (match)
				failures.push(`Core view ${entry} statically includes ${match}`);
		}
	}
	check(
		"Builder view",
		staticChunkClosure(bundle, ["builder"]),
		STARTUP_BUDGETS.builder,
	);

	if (failures.length) {
		throw new Error(
			`Frontend startup budgets failed:\n- ${failures.join("\n- ")}`,
		);
	}
};

export const viewPreloadMap = (bundle, viewEntries) => {
	const mainClosure = staticChunkClosure(bundle, ["main"]);
	const preloads = {};
	for (const entry of Object.keys(viewEntries).sort()) {
		const closure = staticChunkClosure(bundle, [entry]);
		const entryFile = `chunks/views/${entry}.js`;
		preloads[entry] = [...new Set([...closure, ...mainClosure])]
			.filter((fileName) => fileName !== "script.js")
			.sort((left, right) => {
				if (left === entryFile) return -1;
				if (right === entryFile) return 1;
				return left.localeCompare(right);
			})
			.map((fileName) => `/${fileName}`);
	}
	return preloads;
};

export const startupBudget = () => ({
	name: "startup-budget",
	generateBundle(_options, bundle) {
		validateStartupBudgets(bundle);
	},
});
