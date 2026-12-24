import { HttpErrorResponse } from '@angular/common/http';
import { inject, Injectable } from '@angular/core';
import { Router } from '@angular/router';
import { ActionCode, HttpStatus, ResourceCode, USE_DEFAULT_CONFIG } from '@shared/models';
import { catchError, forkJoin, from, map, Observable, of, switchMap, tap, throwError } from 'rxjs';

import { ActiveOrgService } from '../../../services/auth/active-org.service';
import { PermissionsService } from '../../../services/auth/permissions.service';
import { ProfileService } from '../../../services/auth/profile.service';
import { ConfigService } from '../../../services/config';
import { DESKS_ROUTE, START_TEST_CHAT_STATE } from '../../chat/constants/routes.constants';
import { ChatApiService } from '../../chat/services/chat-api.service';
import { satisfiesChatContract } from '../../chat/utils/chat-contract.util';
import { ExampleFlowDetail, ExampleFlowSaveOptions } from '../models/example-flow.model';
import { GraphVersionSnapshot, SnapshotEndNode, SnapshotStartNode } from '../models/graph-version-preview.model';
import { exampleSaveRefusal } from '../utils/example-save-refusal.util';
import { ExampleFlowsApiService } from './example-flows-api.service';
import { FlowsApiService } from './flows-api.service';

/**
 * What the user has of an example tried in chat: no copy, an untouched copy (`ready`) or a copy saved again since
 * (`changed`), with the desk that runs it, if any.
 */
export type ExampleChatTryState =
    | { kind: 'none' }
    | { kind: 'ready' | 'changed'; flow: { id: number; name: string }; desk: { id: string; name: string } | null };
/** A copy the user already has: an untouched one or one saved again since. */
export type ExampleChatTryCopy = Exclude<ExampleChatTryState, { kind: 'none' }>;
export type ExampleChatTryStart = 'started' | 'needs-model-choice';

/** The flow saved from an example and the desk made for it, as this browser remembers them. */
interface ExampleChatTryRecord {
    flowId: number;
    /** The flow's `save_version` right after the save: any later save, of any kind, makes the copy changed. */
    saveVersion: number;
    deskId: string | null;
}

const STORAGE_PREFIX = 'example-chat-try';
const NO_COPY: ExampleChatTryState = { kind: 'none' };
// An example such as the summary one invites long pasted texts, which the desk default of 4000 characters refuses.
const TRY_DESK_MAX_MESSAGE_LENGTH = 50_000;

/**
 * "Save as flow and try in chat" on an example: saves it as a flow, makes a desk for that flow and opens a test chat on it in
 * Conversations; a later visit offers the copy again while it is untouched. The link from the example to its copy is
 * kept in this browser, per user and organization.
 */
@Injectable({ providedIn: 'root' })
export class ExampleChatTryService {
    private readonly examplesApi = inject(ExampleFlowsApiService);
    private readonly flowsApi = inject(FlowsApiService);
    private readonly chatApi = inject(ChatApiService);
    private readonly configService = inject(ConfigService);
    private readonly permissions = inject(PermissionsService);
    private readonly profile = inject(ProfileService);
    private readonly activeOrg = inject(ActiveOrgService);
    private readonly router = inject(Router);

    /**
     * Conversations are on, the user may save the example, read the default models it is saved with, create desks and
     * open Conversations (its desk list needs read), and the example needs no knowledge source and meets the chat
     * contract as it is.
     */
    canTry(example: ExampleFlowDetail): boolean {
        return (
            this.configService.isChatEnabled &&
            this.storageKey() !== null &&
            exampleSaveRefusal(this.permissions, example) === null &&
            this.permissions.can(ResourceCode.LlmConfigs, ActionCode.Read) &&
            this.permissions.can(ResourceCode.Chats, ActionCode.Create) &&
            this.permissions.can(ResourceCode.Chats, ActionCode.Read) &&
            example.requirements.knowledge_slots.length === 0 &&
            isChatReady(example.flow)
        );
    }

    /** The copy this browser remembers, read again from the server; asks nothing when it remembers none. */
    loadState(slug: string): Observable<ExampleChatTryState> {
        const record = readRecord(this.storageKey(), slug);
        if (!record) return of(NO_COPY);
        return forkJoin({
            flow: this.flowsApi.getGraphById(record.flowId, true).pipe(
                // Deleted or in the recycle bin: there is no copy to offer.
                catchError((error: unknown) =>
                    error instanceof HttpErrorResponse && error.status === HttpStatus.NotFound
                        ? of(null)
                        : throwError(() => error)
                )
            ),
            desks: this.chatApi.getBindings(),
        }).pipe(
            map(({ flow, desks }): ExampleChatTryState => {
                if (!flow) return NO_COPY;
                // A desk re-pointed to another flow is not this flow's, even the one remembered.
                const flowDesks = desks.filter((desk) => desk.graph_id === record.flowId);
                const desk = flowDesks.find((candidate) => candidate.id === record.deskId) ?? flowDesks[0];
                return {
                    kind: flow.save_version === record.saveVersion ? 'ready' : 'changed',
                    flow: { id: record.flowId, name: flow.name },
                    desk: desk ? { id: desk.id, name: desk.name } : null,
                };
            })
        );
    }

    /**
     * Saves the example under its name with the organization's default models, remembers the copy, makes a desk for it
     * and opens a test chat there. Saves nothing when a model slot the example has lacks a default model. A desk that
     * cannot be made leaves the copy remembered without one, for the next try to reuse.
     */
    saveAndTry(example: ExampleFlowDetail): Observable<ExampleChatTryStart> {
        const key = this.storageKey();
        return this.examplesApi.saveOptions(example.slug).pipe(
            switchMap((options) => {
                if (!hasDefaultModels(example, options)) return of<ExampleChatTryStart>('needs-model-choice');
                return this.examplesApi
                    .saveAsFlow(example.slug, {
                        name: example.name,
                        label_ids: [],
                        llm_config: USE_DEFAULT_CONFIG,
                        llm_overrides: {},
                        knowledge: {},
                    })
                    .pipe(
                        // The save answers without the flow's save version, which tells an untouched copy later.
                        switchMap((saved) => this.flowsApi.getGraphById(saved.flow_id, true)),
                        switchMap((flow) => {
                            writeRecord(key, example.slug, {
                                flowId: flow.id,
                                saveVersion: flow.save_version,
                                deskId: null,
                            });
                            return this.openTestChat(key, example.slug, flow, null);
                        }),
                        map((): ExampleChatTryStart => 'started')
                    );
            })
        );
    }

    /** Opens a test chat on a remembered copy, on its desk or on one made for it now. */
    tryExisting(slug: string, state: ExampleChatTryCopy): Observable<void> {
        return this.openTestChat(this.storageKey(), slug, state.flow, state.desk?.id ?? null);
    }

    /**
     * Opens Conversations on the desk, asking it for a test chat. A desk made here is remembered; the save version is
     * not touched, so a changed copy stays changed.
     */
    private openTestChat(
        key: string | null,
        slug: string,
        flow: { id: number; name: string },
        deskId: string | null
    ): Observable<void> {
        const desk$ =
            deskId !== null
                ? of(deskId)
                : this.chatApi
                      .createBinding({
                          name: flow.name,
                          graph_id: flow.id,
                          max_message_length: TRY_DESK_MAX_MESSAGE_LENGTH,
                      })
                      .pipe(
                          map((desk) => desk.id),
                          tap((createdId) => {
                              const record = readRecord(key, slug);
                              if (record?.flowId === flow.id) writeRecord(key, slug, { ...record, deskId: createdId });
                          })
                      );
        return desk$.pipe(
            switchMap((id) =>
                from(this.router.navigate([DESKS_ROUTE, id], { state: { [START_TEST_CHAT_STATE]: true } }))
            ),
            map(() => undefined)
        );
    }

    private storageKey(): string | null {
        const userId = this.profile.currentUserSignal()?.id;
        const orgId = this.activeOrg.activeOrgId();
        return userId === undefined || orgId === null ? null : `${STORAGE_PREFIX}:${userId}:${orgId}`;
    }
}

// The example's own snapshot meets the chat contract, so a desk on its copy answers without a fix.
function isChatReady(flow: GraphVersionSnapshot): boolean {
    const start = flow.nodes.find((node): node is SnapshotStartNode => node.node_type === 'StartNode');
    const end = flow.nodes.find((node): node is SnapshotEndNode => node.node_type === 'EndNode');
    return !!start && !!end && satisfiesChatContract(start.variables, end.output_map);
}

// "Use Default" needs the organization's default model for each kind of model slot the example has.
function hasDefaultModels(example: ExampleFlowDetail, options: ExampleFlowSaveOptions): boolean {
    return example.requirements.llm_slots.every(
        (slot) => typeof options.default_llm_config_ids[slot.kind] === 'number'
    );
}

function readRecords(key: string): Record<string, unknown> {
    try {
        const value: unknown = JSON.parse(localStorage.getItem(key) ?? '{}');
        return typeof value === 'object' && value !== null ? (value as Record<string, unknown>) : {};
    } catch {
        // Unreadable or unavailable: as if nothing were remembered.
        return {};
    }
}

function readRecord(key: string | null, slug: string): ExampleChatTryRecord | null {
    if (key === null) return null;
    const record = readRecords(key)[slug];
    return isRecord(record) ? record : null;
}

function writeRecord(key: string | null, slug: string, record: ExampleChatTryRecord): void {
    if (key === null) return;
    try {
        localStorage.setItem(key, JSON.stringify({ ...readRecords(key), [slug]: record }));
    } catch {
        // localStorage unavailable (quota exceeded, private mode): the next visit offers no copy.
    }
}

function isRecord(value: unknown): value is ExampleChatTryRecord {
    if (typeof value !== 'object' || value === null) return false;
    const { flowId, saveVersion, deskId } = value as Record<string, unknown>;
    return (
        typeof flowId === 'number' && typeof saveVersion === 'number' && (deskId === null || typeof deskId === 'string')
    );
}
