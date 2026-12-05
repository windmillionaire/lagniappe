import type { OfflineQueue } from "../../shared/offlineQueue.ts";
import type Core from "./core.ts";

type ReplayView = Pick<
	Core,
	| "_destroyed"
	| "ensureOfflineQueue"
	| "online"
	| "refresh"
	| "reportStartupError"
	| "elt"
> & {
	reconcileChange?: Core["reconcileChange"];
};

/**
 * Replay persisted mutations outside the Core startup closure. The queue owns
 * mounted-form polling; reconciliation covers collection and supplemental
 * consumers after successful writes.
 *
 */
export const replayOfflineQueue = async (
	view: ReplayView,
	existingQueue: OfflineQueue | null = null,
): Promise<number> => {
	try {
		if (view._destroyed) return 0;
		const queue = existingQueue || (await view.ensureOfflineQueue());
		if (!queue || view._destroyed || !view.online) return 0;
		const replayed = (await queue.replay()) || 0;
		if (replayed && !view._destroyed) {
			if (typeof view.reconcileChange === "function") {
				await view.reconcileChange({ type: "offline-replay" });
			} else {
				await view.refresh();
			}
		}
		return replayed;
	} catch (error) {
		view.reportStartupError(error, view.elt, "offline-replay");
		return 0;
	}
};
