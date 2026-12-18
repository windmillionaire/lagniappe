/**
 * Best-effort access to browser storage that never makes application behavior
 * depend on storage availability.
 *
 */
class StorageAdapter {
	declare readonly name: "localStorage" | "sessionStorage";

	constructor(name: "localStorage" | "sessionStorage") {
		this.name = name;
	}

	_storage() {
		try {
			return globalThis[this.name] || null;
		} catch {
			return null;
		}
	}

	get<T = null>(key: string, fallback: T | null = null) {
		try {
			const value = this._storage()?.getItem(key);
			return value === null || value === undefined ? fallback : value;
		} catch {
			return fallback;
		}
	}

	set(key: string, value: string) {
		try {
			const storage = this._storage();
			if (!storage) return false;
			storage.setItem(key, value);
			return true;
		} catch {
			return false;
		}
	}

	remove(key: string) {
		try {
			const storage = this._storage();
			if (!storage) return false;
			storage.removeItem(key);
			return true;
		} catch {
			return false;
		}
	}

	getJSON(key: string, fallback: unknown = null): unknown {
		const value = this.get(key);
		if (value === null) return fallback;

		try {
			return JSON.parse(value);
		} catch {
			this.remove(key);
			return fallback;
		}
	}

	setJSON(key: string, value: unknown) {
		try {
			const serialized = JSON.stringify(value);
			if (serialized === undefined) return false;
			return this.set(key, serialized);
		} catch {
			return false;
		}
	}
}

export const localStore = new StorageAdapter("localStorage");
export const sessionStore = new StorageAdapter("sessionStorage");

export const clearRecentSearchResults = () => {
	const recentKeys = Array.from({ length: localStorage.length }, (_, index) =>
		localStorage.key(index),
	).filter((key): key is string => key?.startsWith("recent-") === true);

	recentKeys.forEach((key) => {
		localStorage.removeItem(key);
	});
};

export interface RecentVisitRecord {
	id: string;
	url: string;
	name: string;
	kind: string;
	parent?: { id?: string; kind?: string; name?: string } | null;
}

const RECENT_SEARCH_KEY = "recent-search";
const RECENT_SEARCH_LIMIT = 10;
const TOP_LEVEL_RECENT_KINDS = new Set(["category", "project", "form"]);

interface StoredRecentEntry {
	id?: string;
	url?: string;
	details?: {
		id?: string;
		kind?: string;
		name?: string;
		parent?: { id?: string; kind?: string; name?: string } | null;
	};
}

export function sanitizeRecentSearchEntries<T>(entries: T[]): {
	entries: T[];
	changed: boolean;
} {
	let changed = false;
	const cleaned = entries.map((raw) => {
		if (!raw || typeof raw !== "object") return raw;
		const entry = raw as StoredRecentEntry;
		const details = entry.details;
		if (!details?.parent) return raw;
		const kind = String(details.kind || "");
		const parentName = String(details.parent.name || "");
		if (
			TOP_LEVEL_RECENT_KINDS.has(kind) ||
			parentName.startsWith("cloud_download")
		) {
			changed = true;
			const { parent: _dropped, ...restDetails } = details;
			return { ...entry, details: restDetails } as T;
		}
		return raw;
	});
	return { entries: cleaned, changed };
}

export const recordRecentVisit = (visit: RecentVisitRecord) => {
	const url = visit.url.trim();
	const name = visit.name.trim();
	const rawKind = visit.kind.trim();
	const kind = rawKind === "builder" ? "form" : rawKind;
	const id = visit.id.trim();
	if (!url || !name || !kind || !id) return;

	const raw = localStore.getJSON(RECENT_SEARCH_KEY, []);
	const existing = Array.isArray(raw)
		? sanitizeRecentSearchEntries(raw as StoredRecentEntry[]).entries
		: [];
	const filtered = existing.filter((entry) => {
		if (!entry || typeof entry !== "object") return false;
		if (entry.url && entry.url === url) return false;
		const entryId = entry.id || entry.details?.id;
		const entryKind = entry.details?.kind;
		if (entryId && entryId === id && (!entryKind || entryKind === kind)) {
			return false;
		}
		return true;
	});
	const parent =
		!TOP_LEVEL_RECENT_KINDS.has(kind) && visit.parent?.name
			? visit.parent
			: null;
	const nextEntry = {
		id,
		url,
		details: {
			id,
			name,
			kind,
			...(parent ? { parent } : {}),
		},
	};
	localStore.setJSON(
		RECENT_SEARCH_KEY,
		[nextEntry, ...filtered].slice(0, RECENT_SEARCH_LIMIT),
	);
};
