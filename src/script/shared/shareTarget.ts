export const SHARE_TARGET_PATH = "/tools/share-target";
export const SHARE_TARGET_CACHE = "share-target-cache";
export const SHARE_TARGET_PREFIX = "/__lp-share-target/";
export const SHARE_TARGET_MAX_FILES = 12;
export const SHARE_TARGET_TTL_MS = 15 * 60 * 1000;

const SHARE_ID_PATTERN = /^[A-Za-z0-9_-]{1,128}$/;

export interface StoredShareFileMeta {
	index: number;
	name: string;
	type: string;
	lastModified: number;
	size: number;
}

export interface StoredShareMeta {
	id: string;
	title: string;
	text: string;
	url: string;
	createdAt: number;
	files: StoredShareFileMeta[];
	truncatedFileCount: number;
	skippedEmptyCount: number;
}

export interface PendingSharePayload {
	id: string;
	title: string;
	text: string;
	url: string;
	files: File[];
	truncatedFileCount: number;
	skippedEmptyCount: number;
}

export type ConsumeShareResult =
	| { status: "ok"; payload: PendingSharePayload }
	| { status: "expired" }
	| { status: "missing" }
	| { status: "error" };

export function isValidShareId(value: unknown): value is string {
	return typeof value === "string" && SHARE_ID_PATTERN.test(value);
}

export function formatSharedInstructions({
	title = "",
	text = "",
	url = "",
}: {
	title?: string;
	text?: string;
	url?: string;
}): string {
	const cleanTitle = title.trim();
	const cleanText = text.trim();
	const cleanUrl = url.trim();

	const parts: string[] = [];
	const textIncludesTitle =
		Boolean(cleanTitle) &&
		Boolean(cleanText) &&
		(cleanText === cleanTitle ||
			cleanText.startsWith(`${cleanTitle}\n`) ||
			cleanText.startsWith(`${cleanTitle}\r\n`));

	if (cleanTitle && cleanTitle !== cleanUrl && !textIncludesTitle) {
		parts.push(cleanTitle);
	}
	if (cleanText) {
		parts.push(cleanText);
	}
	const urlAlreadyPresent =
		Boolean(cleanUrl) && parts.some((part) => part.includes(cleanUrl));
	if (cleanUrl && !urlAlreadyPresent) {
		parts.push(cleanUrl);
	}

	if (parts.length === 2 && !cleanText) {
		return parts.join("\n");
	}
	return parts.join("\n\n");
}

function currentOrigin(): string {
	if (typeof window !== "undefined" && window.location?.origin) {
		return window.location.origin;
	}
	if (typeof globalThis.location?.origin === "string") {
		return globalThis.location.origin;
	}
	return "http://localhost";
}

function shareEntryUrl(shareId: string, suffix: string): string {
	return new URL(
		`${SHARE_TARGET_PREFIX}${encodeURIComponent(shareId)}/${suffix}`,
		currentOrigin(),
	).href;
}

async function deleteShareEntries(cache: Cache, shareId: string) {
	const prefix = `${SHARE_TARGET_PREFIX}${encodeURIComponent(shareId)}/`;
	const keys = await cache.keys();
	const matching = keys.filter((req) => {
		try {
			return new URL(req.url).pathname.startsWith(prefix);
		} catch {
			return false;
		}
	});
	if (matching.length > 0) {
		await Promise.all(matching.map((req) => cache.delete(req)));
	}
}

async function pruneExpiredShares(cache: Cache, now: number) {
	const keys = await cache.keys();
	const ids = new Set<string>();
	for (const req of keys) {
		try {
			const pathname = new URL(req.url).pathname;
			if (!pathname.startsWith(SHARE_TARGET_PREFIX)) continue;
			const id = pathname.slice(SHARE_TARGET_PREFIX.length).split("/")[0];
			if (id) ids.add(id);
		} catch {
			// Ignore malformed cache keys.
		}
	}
	for (const id of ids) {
		const metaRes = await cache.match(shareEntryUrl(id, "meta"));
		if (!metaRes) {
			await deleteShareEntries(cache, id);
			continue;
		}
		try {
			const meta = (await metaRes.json()) as Partial<StoredShareMeta>;
			if (
				typeof meta.createdAt !== "number" ||
				now - meta.createdAt > SHARE_TARGET_TTL_MS
			) {
				await deleteShareEntries(cache, id);
			}
		} catch {
			await deleteShareEntries(cache, id);
		}
	}
}

export async function consumePendingShare(
	shareId: string,
	{ now = Date.now() }: { now?: number } = {},
): Promise<ConsumeShareResult> {
	if (!isValidShareId(shareId)) return { status: "missing" };
	if (typeof caches === "undefined" || typeof caches.open !== "function") {
		return { status: "missing" };
	}

	try {
		if (
			typeof caches.has === "function" &&
			!(await caches.has(SHARE_TARGET_CACHE))
		) {
			return { status: "missing" };
		}

		const cache = await caches.open(SHARE_TARGET_CACHE);
		const metaResponse = await cache.match(shareEntryUrl(shareId, "meta"));
		if (!metaResponse) {
			await pruneExpiredShares(cache, now);
			return { status: "missing" };
		}

		let meta: Partial<StoredShareMeta>;
		try {
			meta = (await metaResponse.json()) as Partial<StoredShareMeta>;
		} catch {
			await deleteShareEntries(cache, shareId);
			return { status: "error" };
		}

		if (
			typeof meta.createdAt !== "number" ||
			now - meta.createdAt > SHARE_TARGET_TTL_MS
		) {
			await deleteShareEntries(cache, shareId);
			await pruneExpiredShares(cache, now);
			return { status: "expired" };
		}

		const files: File[] = [];
		const fileEntries = Array.isArray(meta.files)
			? meta.files.slice(0, SHARE_TARGET_MAX_FILES)
			: [];
		try {
			for (const entry of fileEntries) {
				if (
					!entry ||
					typeof entry.index !== "number" ||
					!Number.isInteger(entry.index) ||
					entry.index < 0
				) {
					continue;
				}
				const fileResponse = await cache.match(
					shareEntryUrl(shareId, `file/${entry.index}`),
				);
				if (!fileResponse) continue;
				const blob = await fileResponse.blob();
				if (blob.size === 0) continue;
				const name =
					typeof entry.name === "string" && entry.name.trim()
						? entry.name.trim()
						: `shared-file-${entry.index + 1}`;
				const type =
					typeof entry.type === "string" && entry.type
						? entry.type
						: blob.type || "";
				const lastModified =
					typeof entry.lastModified === "number" &&
					Number.isFinite(entry.lastModified)
						? entry.lastModified
						: now;
				files.push(new File([blob], name, { type, lastModified }));
			}
		} finally {
			await deleteShareEntries(cache, shareId);
			await pruneExpiredShares(cache, now);
		}

		return {
			status: "ok",
			payload: {
				id: shareId,
				title: typeof meta.title === "string" ? meta.title : "",
				text: typeof meta.text === "string" ? meta.text : "",
				url: typeof meta.url === "string" ? meta.url : "",
				files,
				truncatedFileCount:
					typeof meta.truncatedFileCount === "number" &&
					meta.truncatedFileCount > 0
						? meta.truncatedFileCount
						: 0,
				skippedEmptyCount:
					typeof meta.skippedEmptyCount === "number" &&
					meta.skippedEmptyCount > 0
						? meta.skippedEmptyCount
						: 0,
			},
		};
	} catch {
		return { status: "error" };
	}
}

export async function clearPendingShares(): Promise<void> {
	if (typeof caches === "undefined" || typeof caches.delete !== "function") {
		return;
	}
	try {
		await caches.delete(SHARE_TARGET_CACHE);
	} catch {
		// Best-effort cleanup during logout.
	}
}
