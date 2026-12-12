// Use the server-rendered account of this document. A sessionStorage hint can
// outlive a login, and another tab can change the session cookie at any time.
export function offlineOwner() {
	return globalThis.document
		?.querySelector<HTMLMetaElement>('meta[name="offline-owner"]')
		?.content.trim();
}

export function offlineDatabaseName() {
	const owner = offlineOwner();
	return owner ? `offline-db:${owner}` : null;
}

export function offlineHeaders() {
	return { "X-Lagniappe-Offline-Owner": offlineOwner() ?? "" };
}
