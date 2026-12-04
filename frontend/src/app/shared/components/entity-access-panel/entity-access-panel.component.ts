import { Component, computed, inject, input } from '@angular/core';
import { rxResource } from '@angular/core/rxjs-interop';
import { RouterLink } from '@angular/router';
import { ActionCode, EntityKind, EntityRoleAccessRow, ResourceCode } from '@shared/models';
import { roleDisplayName } from '@shared/utils';

import { PermissionsService } from '../../../services/auth/permissions.service';
import { EntityRoleAccessApiService } from '../../services/entity-role-access/entity-role-access-api.service';
import { FetchErrorStateComponent } from '../fetch-error-state/fetch-error-state.component';
import { Spinner2Component } from '../spinner-type2/spinner.component';

/** In catalog order, labelled as the role editor labels them. */
const ACTION_LABELS: readonly [ActionCode, string][] = [
    [ActionCode.Read, 'View'],
    [ActionCode.Create, 'Create'],
    [ActionCode.Update, 'Edit'],
    [ActionCode.Delete, 'Delete'],
    [ActionCode.Export, 'Export'],
    [ActionCode.Use, 'Use'],
];

const SOURCE_LABELS: Record<Exclude<EntityRoleAccessRow['source'], 'inherited'>, string> = {
    built_in_role: 'Built-in role',
    default_actions: 'Default Actions',
    own: 'Own rule',
};

interface AccessRowView {
    roleId: number;
    roleName: string;
    actions: string;
    source: string;
    /** `?search=` of the roles list that finds the role; null for a role the user may not edit here. */
    editSearch: string | null;
}

/**
 * Read-only "who has access" to one item: every role of the organization, its actions on the item and why.
 * Rules are changed in the role editor; a custom role links there for a user who may edit roles. Shows nothing,
 * and asks the backend nothing, without Read on roles: the backend answers that with a plain 403, which the app
 * reads as a changed role. The host shows the panel only on an item the user can view.
 */
@Component({
    selector: 'app-entity-access-panel',
    imports: [RouterLink, FetchErrorStateComponent, Spinner2Component],
    templateUrl: './entity-access-panel.component.html',
    styleUrls: ['./entity-access-panel.component.scss'],
})
export class EntityAccessPanelComponent {
    readonly entityKind = input.required<EntityKind>();
    /** The item's id; unused for a file or folder, which is named by `path`. */
    readonly entityId = input<number | null>(null);
    /** The path of a file or folder. */
    readonly path = input<string | null>(null);

    protected readonly canReadRoles = computed(() => this.permissions.can(ResourceCode.Roles, ActionCode.Read));
    private readonly canEditRoles = computed(() => this.permissions.can(ResourceCode.Roles, ActionCode.Update));

    protected readonly access = rxResource({
        params: () => {
            if (!this.canReadRoles()) return undefined;
            const kind = this.entityKind();
            if (kind === 'file') {
                const path = this.path();
                return path === null ? undefined : { kind, path };
            }
            const id = this.entityId();
            return id === null ? undefined : { kind, id };
        },
        stream: ({ params }) =>
            params.kind === 'file'
                ? this.api.getRoleAccess(params.kind, params.path)
                : this.api.getRoleAccess(params.kind, params.id),
    });

    protected readonly rows = computed<AccessRowView[]>(() =>
        this.access.hasValue() ? this.access.value().map((row) => this.toView(row)) : []
    );

    private readonly permissions = inject(PermissionsService);
    private readonly api = inject(EntityRoleAccessApiService);

    private toView(row: EntityRoleAccessRow): AccessRowView {
        const actions = ACTION_LABELS.filter(([code]) => row.actions.includes(code)).map(([, label]) => label);
        return {
            roleId: row.role_id,
            roleName: roleDisplayName(row.role_name),
            actions: actions.length ? actions.join(', ') : 'No access',
            source:
                row.source === 'inherited' ? `Inherited from ${row.inherited_from ?? ''}` : SOURCE_LABELS[row.source],
            editSearch: !row.is_built_in && this.canEditRoles() ? row.role_name : null,
        };
    }
}
