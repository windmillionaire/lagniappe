import type { Editor } from "@tiptap/core";
import type { DocumentAuthor } from "../../generated/poll.ts";
import { USER_COLORS } from "./config.ts";

interface KnownUser extends DocumentAuthor {
	color: string;
}

const DEFAULT_USER_COLOR = "rgba(22, 163, 74, 0.6)";

export class UserManager {
	declare editor: Editor;
	declare knownUsers: Map<string, KnownUser>;

	constructor(editor: Editor) {
		this.editor = editor;
		this.knownUsers = new Map();
	}

	getUserColor(
		hash: string | null | undefined,
		user: DocumentAuthor | null = null,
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
		user: DocumentAuthor | null = null,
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

	destroy() {
		this.knownUsers.clear();
	}
}
