import type {
	DocumentPoll as DocumentPollPayload,
	PollDescriptor,
} from "../generated/poll.ts";

export type { DocumentPoll as DocumentPollPayload } from "../generated/poll.ts";

import type { PollingCoordinator } from "../shared/polling.ts";

interface DocumentIdentity {
	key: string;
	sync_id: string;
	fingerprint?: string | null;
}

export type DocumentCursor = Pick<
	PollDescriptor<"document">,
	"generation" | "revision"
>;

export interface SyncMention {
	occurrence_id: string;
	recipient: string;
	display_name: string;
}

export interface DocumentUpdateContent {
	update?: string | null;
	ydoc?: string | null;
	html?: string | null;
	mentions?: SyncMention[] | null;
}

export type DocumentCheckpoint =
	| {
			status: "ready";
			payload: DocumentUpdateContent & { ydoc: string; html: string };
	  }
	| { status: "unchanged" | "unavailable" | "busy" };

interface DocumentUpdate extends DocumentIdentity, DocumentUpdateContent {
	generation?: string | null;
	revision?: number | null;
	touch_parent?: boolean;
	source_url?: string | null;
	label?: string | null;
}

export interface SyncUpdate extends DocumentUpdate {
	save: boolean;
}

export interface PersistedSyncRecord extends DocumentUpdate {
	save?: boolean;
	timestamp?: number;
}

export interface SyncAcknowledgement {
	sync_id: string;
	generation: string | null;
	revision: number;
	fingerprint: string | null;
	checkpoint_accepted: boolean;
	cursor_accepted?: boolean;
	checkpoint_persisted: boolean;
	entity_touched: boolean;
}

export interface SyncResponse {
	updates: SyncAcknowledgement[];
}

interface CachedDocumentSnapshot {
	mode: "snapshot";
	ydoc?: string | null;
	markup?: string | null;
	fingerprint?: string | null;
	updates?: { update: string }[];
}

export type DocumentState = DocumentPollPayload | CachedDocumentSnapshot;

interface DocumentReadCache {
	read(): Promise<CachedDocumentSnapshot | null>;
	accept(payload: DocumentState): Promise<void>;
	clear(): Promise<void>;
}

type ComponentWidget = SyncWidget | { syncId?: null };

export interface SyncComponent {
	key?: string | null;
	visible?: boolean;
	elt?: HTMLElement | null;
	active?: object | null;
	widgets?: Record<string, ComponentWidget>;
}

export type DocumentSaveState =
	"idle" | "dirty" | "saving" | "saved" | "offline" | "error";

export interface SyncWidget {
	syncId: string;
	key: string;
	component?: SyncComponent | null;
	target?: HTMLElement;
	container?: HTMLElement | null;
	initialized: boolean;
	visible?: boolean;
	readonly?: boolean;
	fingerprint?: string | null;
	snapshot?: string | null;
	setSaveState?(state: DocumentSaveState): void;
	remote: DocumentState | null;
	offlineRecord: PersistedSyncRecord | null;
	readCache?: DocumentReadCache;
	checkpoint(mode: "save" | "replay"): DocumentCheckpoint;
	readonly _versionBusy?: boolean;
	resumeReplay?: () => Promise<void>;
	readonly syncData: DocumentUpdateContent | null;
	_packageState?(): string | null;
	init(): void | Promise<void>;
	sync(): Promise<boolean | undefined>;
	waitForRender(): Promise<unknown>;
	commitSavedBaseline?(snapshot: string, mentions: SyncMention[]): void;
	destroy(): void;
}

export interface SyncView {
	online: boolean;
	hidden: boolean;
	components?: Record<string, SyncComponent>;
	connectivityGeneration?: number;
	PollingCoordinator?:
		| (Pick<
				PollingCoordinator,
				"get" | "update" | "subscribe" | "trigger" | "clientId"
		  > &
				Partial<Pick<PollingCoordinator, "enqueue">>)
		| null;
}

export interface SyncSendOptions {
	replay?: {
		generation: number;
		records: ReadonlyMap<string, PersistedSyncRecord>;
		headless: ReadonlyMap<string, SyncWidget>;
	};
	keepalive?: boolean;
	touchSyncIds?: Iterable<string>;
}
