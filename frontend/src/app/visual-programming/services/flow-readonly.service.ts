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

export const TRIGGER_NODES_NEED_USE_MESSAGE =
    'Adding or changing trigger nodes (Webhook, Telegram, Schedule) needs the Run permission on this flow.';

export const READ_ONLY_FLOW_MESSAGE = 'You have read-only access to this flow.';

/**
 * Why `count` nodes were left where they are by a copy into a flow (paste, extract to subflow, unpack): their code
 * reads secrets the user can't use (`isNodeCodeSecretLocked`). `notDone` says what did not happen to them.
 */
export function secretCodeNodesLeftMessage(count: number, notDone: string): string {
    return `${count} node${count > 1 ? 's were' : ' was'} not ${notDone}. ${SECRET_CODE_COPY_NEEDS_USE_MESSAGE}`;
}

/** What the editor knows of the open flow: the user's own actions on it. */
type OpenFlowActions = { readonly entity_actions_allowed?: readonly ActionCode[] };

/**
 * Whether the visual-programming editor may change the flow: not without Edit on the open flow, and never inside a
 * version preview. Trigger nodes also need Run on it. The open flow's own actions (`entity_actions_allowed`) decide;
 * while the flow page has bound none, or the flow carries none, the role's Flows actions do.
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
    private readonly destroyRef = inject(DestroyRef);

    private readonly openFlowSource = signal<Signal<OpenFlowActions | null> | null>(null);

    public readonly isReadOnly = computed(() => this.isPreview || !this.canOnOpenFlow(ActionCode.Update));

    /**
     * A trigger node starts flow runs on its own, so creating or changing one (its fields, but also
     * its position) needs Run on the open flow on top of an editable flow. Deleting one does not.
     */
    public readonly canEditTriggerNodes = computed(() => !this.isReadOnly() && this.canOnOpenFlow(ActionCode.Use));

    private readonly blocked$ = new Subject<void>();
    private readonly triggerNodesBlocked$ = new Subject<void>();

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
    }

    /** The flow the editor shows, as the flows page holds it; `null` when the page leaves. */
    public bindOpenFlow(source: Signal<OpenFlowActions | null> | null): void {
        this.openFlowSource.set(source);
    }

    /** Whether a node of this type may not be created or changed in this editor. */
    public isNodeTypeReadOnly(type: NodeType): boolean {
        return this.isReadOnly() || (isTriggerNodeType(type) && !this.canEditTriggerNodes());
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

    private canOnOpenFlow(action: ActionCode): boolean {
        return canOnEntity(this.openFlowSource()?.() ?? {}, action, this.perms, ResourceCode.Flows);
    }
}
