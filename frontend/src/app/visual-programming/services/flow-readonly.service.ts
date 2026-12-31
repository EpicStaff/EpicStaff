import { computed, DestroyRef, inject, Injectable, Signal, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { ActionCode, NodeType, ResourceCode } from '@shared/models';
import { SecretsStorageService } from '@shared/services';
import { canOnEntity, isSecretCodeLocked, SECRET_CODE_COPY_NEEDS_USE_MESSAGE } from '@shared/utils';
import { Subject, throttleTime } from 'rxjs';

import { PermissionsService } from '../../services/auth/permissions.service';
import { ToastService } from '../../services/notifications';
import { codeSecretIds } from '../core/helpers/code-secret-ids.util';
import { isTriggerNodeType } from '../core/helpers/trigger-node-type.util';
import { NodeModel } from '../core/models/node.model';
import { FLOW_EDITOR_PREVIEW } from '../core/providers/flow-editor-preview.token';
import { FlowFileAccessStore } from './flow-file-access.store';
import { VisibleReferencesStore } from './visible-references.store';

export const TRIGGER_NODES_NEED_USE_MESSAGE =
    'Adding or changing trigger nodes (Webhook, Telegram, Schedule) needs the Run permission on this flow.';

export const READ_ONLY_FLOW_MESSAGE = 'You have read-only access to this flow.';

/** Why nodes holding a reference to an item the user can't see were left out of a copy or a move. */
export const HIDDEN_REFERENCES_MESSAGE =
    "Nodes that reference items you don't have access to can't be copied or moved.";

export const HUMAN_APPROVAL_NODES_NEED_USE_MESSAGE =
    'Adding Human approval nodes needs the Run permission on this flow.';

export const HUMAN_APPROVAL_NODES_NEED_MEMBER_VIEW_MESSAGE =
    'Adding Human approval nodes needs the Read permission on members.';

/** The permission changing approvers lacks in an editable flow, Run on it first, as the backend checks them. */
export type ApproversMissingPermission = 'flows-use' | 'members-read';

/**
 * Says that `count` nodes were left where they are by a copy or a move into a flow (paste, extract to subflow,
 * unpack), and why: `reason` is `SECRET_CODE_COPY_NEEDS_USE_MESSAGE` or `HIDDEN_REFERENCES_MESSAGE`. `notDone` says
 * what did not happen to them ("pasted").
 */
export function nodesLeftMessage(count: number, notDone: string, reason: string): string {
    return `${count} node${count > 1 ? 's were' : ' was'} not ${notDone}. ${reason}`;
}

/** What the editor knows of the open flow: the user's own actions on it. */
type OpenFlowActions = { readonly entity_actions_allowed?: readonly ActionCode[] };

/**
 * Whether the visual-programming editor may change the flow: not without Edit on the open flow, and never inside a
 * version preview. Trigger nodes also need Run on it, and adding a Human approval node needs Run on it and
 * Members:Read. The open flow's own actions (`entity_actions_allowed`) decide; while the flow page has bound none, or
 * the flow carries none, the role's Flows actions do.
 * Also owns the throttled messages shown when a write interaction is blocked.
 *
 * `providedIn: 'root'` for the live editor; the version preview gets its own instance through
 * FLOW_EDITOR_STATE_PROVIDERS, next to its FLOW_EDITOR_PREVIEW = true.
 */
@Injectable({ providedIn: 'root' })
export class FlowReadOnlyService {
    public readonly isPreview = inject(FLOW_EDITOR_PREVIEW);

    private readonly perms = inject(PermissionsService);
    private readonly toast = inject(ToastService);
    private readonly secretsStorage = inject(SecretsStorageService);
    private readonly visibleReferences = inject(VisibleReferencesStore);
    private readonly flowFileAccess = inject(FlowFileAccessStore);
    private readonly destroyRef = inject(DestroyRef);

    private readonly openFlowSource = signal<Signal<OpenFlowActions | null> | null>(null);

    public readonly isReadOnly = computed(() => this.isPreview || !this.canOnOpenFlow(ActionCode.Update));

    /**
     * A trigger node starts flow runs on its own, so creating or changing one (its fields, but also
     * its position) needs Run on the open flow on top of an editable flow. Deleting one does not.
     */
    public readonly canEditTriggerNodes = computed(() => !this.isReadOnly() && this.canOnOpenFlow(ActionCode.Use));

    /** Whether the user may see who the members are (names, emails), e.g. the approvers of a Human approval node. */
    public readonly canViewMembers = computed(() => this.perms.can(ResourceCode.Memberships, ActionCode.Read));

    /**
     * The approvers of a Human approval node decide how the flow runs, so changing them needs Run on the open flow
     * too (same rule as `canEditTriggerNodes`), and picking them shows the members, so it needs Members:Read.
     */
    public readonly canChangeApprovers = computed(
        () => !this.isReadOnly() && this.approversMissingPermission() === null
    );

    /** Why an editable flow's approvers may not be changed; `null` when they may, or when the flow is read-only. */
    public readonly approversMissingPermission = computed<ApproversMissingPermission | null>(() => {
        if (this.isReadOnly()) return null;
        if (!this.canOnOpenFlow(ActionCode.Use)) return 'flows-use';
        return this.canViewMembers() ? null : 'members-read';
    });

    private readonly blocked$ = new Subject<void>();
    private readonly triggerNodesBlocked$ = new Subject<void>();
    private readonly humanApprovalNodesBlocked$ = new Subject<void>();

    constructor() {
        this.blocked$.pipe(throttleTime(3000), takeUntilDestroyed(this.destroyRef)).subscribe(() => {
            if (this.isPreview) {
                this.toast.info('Preview mode is read-only. Exit preview to edit the flow', 3000, 'bottom-right');
                return;
            }
            this.toast.info(READ_ONLY_FLOW_MESSAGE);
        });
        this.triggerNodesBlocked$
            .pipe(throttleTime(3000), takeUntilDestroyed(this.destroyRef))
            .subscribe(() => this.toast.info(TRIGGER_NODES_NEED_USE_MESSAGE));
        this.humanApprovalNodesBlocked$
            .pipe(throttleTime(3000), takeUntilDestroyed(this.destroyRef))
            .subscribe(() => this.toast.info(this.humanApprovalNodesBlockedMessage()));
    }

    /** The flow the editor shows, as the flows page holds it; `null` when the page leaves. */
    public bindOpenFlow(source: Signal<OpenFlowActions | null> | null): void {
        this.openFlowSource.set(source);
    }

    /** Whether a node of this type may not be created or changed in this editor. */
    public isNodeTypeReadOnly(type: NodeType): boolean {
        return this.isReadOnly() || (isTriggerNodeType(type) && !this.canEditTriggerNodes());
    }

    /**
     * Whether this node may not be changed in this editor: its type may not (`isNodeTypeReadOnly`), or it is locked by
     * its files (`isNodeFileAccessLocked`). Its position, connections and deletion are not judged here.
     */
    public isNodeReadOnly(node: NodeModel): boolean {
        return this.isNodeTypeReadOnly(node.type) || this.isNodeFileAccessLocked(node);
    }

    /**
     * Whether a new node of this type may be added here. A new Human approval node brings in approvers, so it
     * needs Run on the open flow, but an existing one stays editable (its message and routes) without it.
     */
    public canCreateNodeType(type: NodeType): boolean {
        return !this.isNodeTypeReadOnly(type) && !this.isHumanApprovalCreationBlocked(type);
    }

    /**
     * Whether the node uses files the user does not hold in full, as the server's summary of the flow says: only its
     * position, its connections and deleting it are theirs. A node not saved yet never is.
     */
    public isNodeFileAccessLocked(node: NodeModel): boolean {
        return node.backendId !== null && this.flowFileAccess.isNodeLocked(node.type, node.backendId);
    }

    /** Whether Python code reading these secrets may not be changed or copied here (see `isSecretCodeLocked`); a secret the user can't see (`null`) locks it. */
    public isSecretCodeLocked(secretIds: readonly (number | null)[]): boolean {
        return isSecretCodeLocked(secretIds, (secretId) => this.secretsStorage.canUseSecret(secretId));
    }

    /**
     * Whether this node may not be copied into a flow (paste, extract to subflow, unpack): its code reads a secret the
     * user can't see or can't use, and the backend refuses creating such code. Nodes without code never are.
     */
    public isNodeCodeSecretLocked(node: NodeModel): boolean {
        return this.isSecretCodeLocked(codeSecretIds(node));
    }

    /**
     * Whether the node references an item the user can't see, which a new node can't be given (the backend refuses
     * it on create): an agent, subflow or knowledge collection the node's `reference_names` names (an inline surface's
     * collections by their row's) while the loaded list lacks it, or a Telegram bot key secret they can't see.
     * A reference made in this session carries no name, so it never counts: the list may predate the item. While a list
     * is not loaded nothing counts either; the backend still refuses a hidden reference on save. Its file access is
     * judged apart: a paste keeps only what the flow it lands in can honour, a move carries it or is refused as a whole
     * (`flowFilesAfterMove`).
     */
    public holdsHiddenReference(node: NodeModel): boolean {
        const isHiddenNamed = (
            kind: 'agent' | 'flow' | 'collection',
            id: number | null | undefined,
            name: string | null | undefined
        ): boolean => !!name && id != null && this.visibleReferences.isHidden(kind, id);
        switch (node.type) {
            case NodeType.AGENT:
            case NodeType.TASK:
                return (
                    isHiddenNamed('agent', node.data.agent_definition, node.referenceNames?.['agent_definition']) ||
                    (node.data.inline_surface?.knowledge ?? []).some((item) =>
                        isHiddenNamed('collection', item.collection, item.reference_names?.collection)
                    )
                );
            case NodeType.SUBGRAPH:
                return !node.isBlocked && isHiddenNamed('flow', node.data.id, node.referenceNames?.['subgraph']);
            case NodeType.KNOWLEDGE_RETRIEVER:
                return isHiddenNamed(
                    'collection',
                    node.data.source_collection,
                    node.referenceNames?.['source_collection']
                );
            case NodeType.TELEGRAM_TRIGGER:
                // A hidden key reads as null and is named in `reference_names`; a new node would get no key at all.
                return (
                    node.data.telegram_bot_api_key_secret_id === null &&
                    !!node.referenceNames?.['telegram_bot_api_key_secret_id']
                );
            default:
                return false;
        }
    }

    /**
     * Whether the node may not be moved into another flow (extract to subflow, unpack) because it may not be copied
     * either (`isNodeCodeSecretLocked`, `holdsHiddenReference`). Its file access is judged for the whole move
     * (`flowFilesAfterMove`).
     */
    public isNodeMoveLocked(node: NodeModel): boolean {
        return this.isNodeCodeSecretLocked(node) || this.holdsHiddenReference(node);
    }

    /**
     * Why `nodes`, all move-locked (`isNodeMoveLocked`), were not moved (`notDone`), each under its first reason:
     * code reading secrets the user can't use, then a reference to an item they can't see.
     */
    public moveLockedMessage(nodes: readonly NodeModel[], notDone: string): string {
        const reasonOf = (node: NodeModel): string =>
            this.isNodeCodeSecretLocked(node) ? SECRET_CODE_COPY_NEEDS_USE_MESSAGE : HIDDEN_REFERENCES_MESSAGE;
        const reasons = nodes.map(reasonOf);
        return [SECRET_CODE_COPY_NEEDS_USE_MESSAGE, HIDDEN_REFERENCES_MESSAGE]
            .map((reason) => ({ reason, count: reasons.filter((nodeReason) => nodeReason === reason).length }))
            .filter(({ count }) => count > 0)
            .map(({ reason, count }) => nodesLeftMessage(count, notDone, reason))
            .join(' ');
    }

    /** Say why a write interaction was blocked, at most once per 3 seconds. */
    public notifyBlocked(): void {
        this.blocked$.next();
    }

    /** Say why a node of this type could not be created or changed, at most once per 3 seconds per reason. */
    public notifyNodeTypeBlocked(type: NodeType): void {
        if (this.isReadOnly()) {
            this.notifyBlocked();
        } else if (this.isNodeTypeReadOnly(type)) {
            this.triggerNodesBlocked$.next();
        }
    }

    /** Whether the user may do `action` on the open flow; the role's Flows action while no flow is bound. */
    public canOnOpenFlow(action: ActionCode): boolean {
        return canOnEntity(this.openFlowSource()?.() ?? {}, action, this.perms, ResourceCode.Flows);
    }

    /** Say why a new node of this type could not be added (see `canCreateNodeType`), at most once per 3 seconds. */
    public notifyNodeCreationBlocked(type: NodeType): void {
        if (!this.isNodeTypeReadOnly(type) && this.isHumanApprovalCreationBlocked(type)) {
            this.humanApprovalNodesBlocked$.next();
        } else {
            this.notifyNodeTypeBlocked(type);
        }
    }

    /** Why a new Human approval node may not be added in this editable flow, naming the missing permission. */
    public humanApprovalNodesBlockedMessage(): string {
        return this.approversMissingPermission() === 'members-read'
            ? HUMAN_APPROVAL_NODES_NEED_MEMBER_VIEW_MESSAGE
            : HUMAN_APPROVAL_NODES_NEED_USE_MESSAGE;
    }

    private isHumanApprovalCreationBlocked(type: NodeType): boolean {
        return type === NodeType.HUMAN_APPROVAL && !this.canChangeApprovers();
    }
}
