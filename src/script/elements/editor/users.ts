import type { Editor } from "@tiptap/core";
import { USER_COLORS } from "./config.ts";

interface KnownUser {
	name: string;
	hash: string;
	color: string;
}

interface PresenceUser {
	hash?: string;
	name?: string;
}

const DEFAULT_USER_COLOR = "rgba(22, 163, 74, 0.6)";

export class UserManager {
	declare editor: Editor;
	declare users: KnownUser[];
	declare knownUsers: Map<string, KnownUser>;

	constructor(editor: Editor) {
		this.editor = editor;
		this.users = [];
		this.knownUsers = new Map();
	}

	getUserColor(
		hash: string | null | undefined,
		user: PresenceUser | null = null,
	) {
		if (!hash) return "";
		let known = this.knownUsers.get(hash);
		if (!known && user?.name) {
			known = {
				name: user.name,
				hash,
				color:
					USER_COLORS[this.knownUsers.size % USER_COLORS.length] ??
					DEFAULT_USER_COLOR,
			};
			this.knownUsers.set(hash, known);
		} else if (known && user?.name) {
			known.name = user.name;
		}
		return known?.color || DEFAULT_USER_COLOR;
	}

	remoteUpdate(
		userHash: string | null | undefined,
		user: PresenceUser | null = null,
	) {
		const storage = this.editor.storage?.flashRemoteChanges;
		if (!storage) return;
		storage.color = this.getUserColor(userHash, user);
		storage.author =
			(userHash ? this.knownUsers.get(userHash)?.name : undefined) ?? "";
	}

	clearRemoteUpdate() {
		const storage = this.editor.storage?.flashRemoteChanges;
		if (!storage) return;
		storage.color = DEFAULT_USER_COLOR;
		storage.author = "";
	}

	setUsers(users: PresenceUser[]) {
		const activeUsers = new Map<string, { hash: string; name: string }>();
		for (const user of users) {
			if (user?.hash && user?.name)
				activeUsers.set(user.hash, { hash: user.hash, name: user.name });
		}
		this.users = [...activeUsers.values()].map((user) => {
			const color = this.getUserColor(user.hash, user);
			return this.knownUsers.get(user.hash) ?? { ...user, color };
		});
	}

	destroy() {
		this.users = [];
		this.knownUsers.clear();
	}
}
