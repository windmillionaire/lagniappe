import { offlineDatabaseName } from "./offlineOwner.ts";

interface OfflineWorkView {
	elt: Element;
	reportStartupError(error: unknown, element: Element, context: string): void;
}

/**
 * Inspect persisted offline work without loading either manager into the Core
 * startup closure. Database enumeration avoids opening or creating storage for
 * users who have never used offline behavior.
 *
 */
export const inspectOfflineWork = async (view: OfflineWorkView) => {
	const fallback = {
		mutations: Boolean(view.elt.querySelector("[lp-offline]")),
		sync: Boolean(view.elt.querySelector("[lp-sync]")),
	};
	const database = offlineDatabaseName();
	if (!database || !globalThis.indexedDB)
		return { mutations: false, sync: false };
	if (typeof globalThis.indexedDB.databases !== "function") return fallback;

	try {
		const databases = await globalThis.indexedDB.databases();
		if (!databases.some(({ name }) => name === database)) {
			return { mutations: false, sync: false };
		}
		const { getAllOfflineRecords } = await import("./offline.ts");
		const records = await getAllOfflineRecords();
		return {
			mutations: Boolean(records.mutations?.length),
			sync: Boolean(records.sync?.length),
		};
	} catch (error) {
		view.reportStartupError(error, view.elt, "offline-work-inspection");
		return fallback;
	}
};
