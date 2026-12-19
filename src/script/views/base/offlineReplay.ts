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
	syncOfflineIndicator?: () => Promise<void> | void;
	ensureOfflineModal?: Core["ensureOfflineModal"];
	showToast?: Core["showToast"];
	components?: Core["components"];
};

function hasMountedConflictHandler(
	view: ReplayView,
	targetKey: string | null | undefined,
) {
	if (!targetKey || !view.components) return false;
	for (const component of Object.values(view.components)) {
		for (const widget of Object.values(component.widgets ?? {})) {
			if (
				widget &&
				"key" in widget &&
				widget.key === targetKey &&
				typeof (widget as { handleOfflineQueue?: unknown })
					.handleOfflineQueue === "function"
			) {
				return true;
			}
		}
	}
	return false;
}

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
		if (!view._destroyed) {
			await view.syncOfflineIndicator?.();
			const conflicts = Array.isArray(queue.conflicts)
				? queue.conflicts
				: Array.isArray(queue.records)
					? queue.records.filter((record) => Boolean(record.conflict_state))
					: [];
			const crossPageConflicts = conflicts.filter(
				(record) => !hasMountedConflictHandler(view, record.target_key),
			);
			if (crossPageConflicts.length > 0) {
				const count = crossPageConflicts.length;
				const firstLabel = crossPageConflicts[0]?.label;
				const message =
					count === 1 && firstLabel
						? `Offline edit needs review: ${firstLabel}`
						: `${count} offline ${count === 1 ? "edit needs" : "edits need"} review.`;
				void view.showToast?.({
					id: "offline-sync-conflicts",
					tone: "warning",
					message,
					duration: 10_000,
					action: {
						label: "Review",
						onClick: async () => {
							const modal = await view.ensureOfflineModal?.();
							await modal?.attach?.();
						},
					},
				});
			}
		}
		return replayed;
	} catch (error) {
		view.reportStartupError(error, view.elt, "offline-replay");
		return 0;
	}
};
