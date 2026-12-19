import { offlineDatabaseName } from "./offlineOwner.ts";

interface OfflineWorkView {
	elt: Element;
	reportStartupError(error: unknown, element: Element, context: string): void;
}

export interface OfflineWorkSummary {
	mutations: boolean;
	sync: boolean;
	mutationCount: number;
	conflictCount: number;
	syncCount: number;
}

/**
 * Inspect persisted offline work without loading either manager into the Core
 * startup closure. Database enumeration avoids opening or creating storage for
 * users who have never used offline behavior.
 *
 */
export const inspectOfflineWork = async (
	view: OfflineWorkView,
): Promise<OfflineWorkSummary> => {
	const fallback: OfflineWorkSummary = {
		mutations: Boolean(view.elt.querySelector("[lp-offline]")),
		sync: Boolean(view.elt.querySelector("[lp-sync]")),
		mutationCount: 0,
		conflictCount: 0,
		syncCount: 0,
	};
	const database = offlineDatabaseName();
	if (!database || !globalThis.indexedDB) {
		return {
			mutations: false,
			sync: false,
			mutationCount: 0,
			conflictCount: 0,
			syncCount: 0,
		};
	}
	if (typeof globalThis.indexedDB.databases !== "function") return fallback;

	try {
		const databases = await globalThis.indexedDB.databases();
		if (!databases.some(({ name }) => name === database)) {
			return {
				mutations: false,
				sync: false,
				mutationCount: 0,
				conflictCount: 0,
				syncCount: 0,
			};
		}
		const { getAllOfflineRecords } = await import("./offline.ts");
		const records = await getAllOfflineRecords();
		const mutationsList = records.mutations ?? [];
		const syncList = records.sync ?? [];
		const conflictCount = mutationsList.filter(
			(record) =>
				typeof record.conflict_state === "string" &&
				record.conflict_state.length > 0,
		).length;
		return {
			mutations: mutationsList.length > 0,
			sync: syncList.length > 0,
			mutationCount: mutationsList.length,
			conflictCount,
			syncCount: syncList.length,
		};
	} catch (error) {
		view.reportStartupError(error, view.elt, "offline-work-inspection");
		return fallback;
	}
};
