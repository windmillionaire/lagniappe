/** Messaging projections returned by the conversation, history, and send routes. */
export interface MessageConversation {
	id: string | null;
	peer: {
		id: string | null;
		name: string;
		available: boolean;
		replyable: boolean;
		deleted: boolean;
		page_url?: string | null;
	};
	unread: number;
	revision: number;
	sequence?: number;
}

export interface MessageLink {
	path: string;
	label: string;
	kind: string;
}

export interface MessageLinkCheckResponse {
	allowed: boolean;
	link?: MessageLink;
	error?: string;
}

export interface MessageEntry {
	id: string | null;
	body: string;
	link?: MessageLink | null;
	mine: boolean;
	created: string | null;
	sequence?: number;
}

export interface MessageSendResponse {
	conversation: MessageConversation;
	message?: MessageEntry;
	created?: boolean;
}
