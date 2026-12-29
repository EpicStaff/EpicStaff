import { computed, DestroyRef, inject, Injectable } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { ActionCode, NodeType, ResourceCode } from '@shared/models';
import { isSecretCodeLocked } from '@shared/utils';
import { Subject, throttleTime } from 'rxjs';

import { PermissionsService } from '../../services/auth/permissions.service';
import { ToastService } from '../../services/notifications';
import { filesReadLockOf } from '../core/helpers/storage-grants.util';
import { isTriggerNodeType } from '../core/helpers/trigger-node-type.util';
import { FLOW_EDITOR_EXAMPLE } from '../core/providers/flow-editor-example.token';
import { FLOW_EDITOR_PREVIEW } from '../core/providers/flow-editor-preview.token';

export const TRIGGER_NODES_NEED_USE_MESSAGE =
    'Adding or changing trigger nodes (Webhook, Telegram, Schedule) needs the Use permission on flows.';

export const FILE_NODES_NEED_FILES_READ_MESSAGE = 'You need Files: Read to use this node.';

export const HUMAN_APPROVAL_NODES_NEED_USE_MESSAGE = 'Adding Human approval nodes needs the Use permission on flows.';

export const HUMAN_APPROVAL_NODES_NEED_MEMBER_VIEW_MESSAGE =
    'Adding Human approval nodes needs the Read permission on members.';

/** The permission changing approvers lacks in an editable flow, Flows:Use first, as the backend checks them. */
export type ApproversMissingPermission = 'flows-use' | 'members-read';

/**
 * Whether the visual-programming editor may change the flow: not for a user with Flows:Read
 * without Flows:Update, and never inside a version preview. Trigger nodes also need Flows:Use, and adding a
 * Human approval node needs Flows:Use and Members:Read.
 * Also owns the throttled messages shown when a write interaction is blocked.
 *
 * `providedIn: 'root'` for the live editor; the version preview gets its own instance through
 * FLOW_EDITOR_STATE_PROVIDERS, next to its FLOW_EDITOR_PREVIEW = true.
 */
@Injectable({ providedIn: 'root' })
export class FlowReadOnlyService {
    public readonly isPreview = inject(FLOW_EDITOR_PREVIEW);

    private readonly example = inject(FLOW_EDITOR_EXAMPLE);
    private readonly perms = inject(PermissionsService);
    private readonly toast = inject(ToastService);
    private readonly destroyRef = inject(DestroyRef);

    public readonly isReadOnly = computed(
        () => this.isPreview || !this.perms.can(ResourceCode.Flows, ActionCode.Update)
    );

    /**
     * A trigger node starts flow runs on its own, so creating or changing one (its fields, but also
     * its position) needs Flows:Use on top of an editable flow. Deleting one does not.
     */
    public readonly canEditTriggerNodes = computed(
        () => !this.isReadOnly() && this.perms.can(ResourceCode.Flows, ActionCode.Use)
    );

    /** Whether the user may see who the members are (names, emails), e.g. the approvers of a Human approval node. */
    public readonly canViewMembers = computed(() => this.perms.can(ResourceCode.Memberships, ActionCode.Read));

    /**
     * The approvers of a Human approval node decide how the flow runs, so changing them needs Flows:Use too (same
     * rule as `canEditTriggerNodes`), and picking them shows the members, so it needs Members:Read.
     */
    public readonly canChangeApprovers = computed(
        () => !this.isReadOnly() && this.approversMissingPermission() === null
    );

    /** Why an editable flow's approvers may not be changed; `null` when they may, or when the flow is read-only. */
    public readonly approversMissingPermission = computed<ApproversMissingPermission | null>(() => {
        if (this.isReadOnly()) return null;
        if (!this.perms.can(ResourceCode.Flows, ActionCode.Use)) return 'flows-use';
        return this.canViewMembers() ? null : 'members-read';
    });

    private readonly blocked$ = new Subject<void>();
    private readonly triggerNodesBlocked$ = new Subject<void>();
    private readonly fileNodesBlocked$ = new Subject<void>();
    private readonly humanApprovalNodesBlocked$ = new Subject<void>();

    constructor() {
        this.blocked$.pipe(throttleTime(3000), takeUntilDestroyed(this.destroyRef)).subscribe(() => {
            if (this.isPreview) {
                this.toast.info(
                    this.example?.readOnlyMessage ?? 'Preview mode is read-only. Exit preview to edit the flow',
                    3000,
                    'bottom-right'
                );
                return;
            }
            this.toast.info('You have read-only access to this flow.');
        });
        this.triggerNodesBlocked$
            .pipe(throttleTime(3000), takeUntilDestroyed(this.destroyRef))
            .subscribe(() => this.toast.info(TRIGGER_NODES_NEED_USE_MESSAGE));
        this.fileNodesBlocked$
            .pipe(throttleTime(3000), takeUntilDestroyed(this.destroyRef))
            .subscribe(() => this.toast.info(FILE_NODES_NEED_FILES_READ_MESSAGE));
        this.humanApprovalNodesBlocked$
            .pipe(throttleTime(3000), takeUntilDestroyed(this.destroyRef))
            .subscribe(() => this.toast.info(this.humanApprovalNodesBlockedMessage()));
    }

    /** Whether a node of this type may not be created or changed in this editor. */
    public isNodeTypeReadOnly(type: NodeType): boolean {
        return (
            this.isReadOnly() || (isTriggerNodeType(type) && !this.canEditTriggerNodes()) || this.needsFilesRead(type)
        );
    }

    /**
     * Whether a new node of this type may be added here. A new Human approval node brings in approvers, so it
     * needs Flows:Use, but an existing one stays editable (its message and routes) without it.
     */
    public canCreateNodeType(type: NodeType): boolean {
        return !this.isNodeTypeReadOnly(type) && !this.isHumanApprovalCreationBlocked(type);
    }

    /**
     * Whether a node of this type always reads the flow's attached files and the user lacks Files:Read, so it may
     * neither be created nor changed. Not about the editor being read-only.
     */
    public needsFilesRead(type: NodeType): boolean {
        return (
            filesReadLockOf(
                type,
                (resource, action) => this.perms.can(resource, action),
                () => this.perms.isActivePermissionsLoaded()
            ) !== null
        );
    }

    /** Whether Python code reading these secrets may not be changed or copied here (see `isSecretCodeLocked`). */
    public isSecretCodeLocked(secretIds: readonly number[]): boolean {
        return isSecretCodeLocked(secretIds, this.perms.can(ResourceCode.Secrets, ActionCode.Use));
    }

    /** Say why a write interaction was blocked, at most once per 3 seconds. */
    public notifyBlocked(): void {
        this.blocked$.next();
    }

    /** Say why a node of this type could not be created or changed, at most once per 3 seconds per reason. */
    public notifyNodeTypeBlocked(type: NodeType): void {
        if (this.isReadOnly()) {
            this.notifyBlocked();
        } else if (this.needsFilesRead(type)) {
            this.fileNodesBlocked$.next();
        } else if (this.isNodeTypeReadOnly(type)) {
            this.triggerNodesBlocked$.next();
        }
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
