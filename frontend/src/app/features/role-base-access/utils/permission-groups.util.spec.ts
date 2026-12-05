import { ActionCode, CatalogResponse, ResourceCode } from '@shared/models';

import { buildGrantedPermissionGroups, RoleGrants } from './permission-groups.util';

function resource(code: ResourceCode, group: string, applicableActions: ActionCode[]) {
    return {
        code,
        label: code,
        group,
        description: '',
        applicable_actions: applicableActions,
        platform_actions: [],
        entity_actions: [],
        recommended_with: {} as CatalogResponse['resource_types'][number]['recommended_with'],
    };
}

const catalog: CatalogResponse = {
    actions: [
        { code: ActionCode.Create, label: 'Create', bit: 1 },
        { code: ActionCode.Read, label: 'Read', bit: 2 },
        { code: ActionCode.Update, label: 'Update', bit: 4 },
        { code: ActionCode.Delete, label: 'Delete', bit: 8 },
        { code: ActionCode.Use, label: 'Use', bit: 16 },
    ],
    resource_types: [
        resource(ResourceCode.Roles, 'admin', [ActionCode.Create, ActionCode.Read, ActionCode.Update]),
        resource(ResourceCode.Flows, 'workspace', [ActionCode.Read, ActionCode.Update, ActionCode.Use]),
        resource(ResourceCode.Agents, 'workspace', [ActionCode.Create, ActionCode.Read, ActionCode.Delete]),
        resource(ResourceCode.Secrets, 'config', [ActionCode.Read, ActionCode.Use]),
    ],
};

/** Flattens the result to `group: resource[actions] …` with the group's visible columns, for readable tables. */
function summarize(grants: RoleGrants): string[] {
    return buildGrantedPermissionGroups(catalog, grants).map((group) => {
        const columns = group.actions.map((action) => action.code).join(',');
        const rows = group.resources
            .map((entry) => `${entry.resource.code}[${[...entry.grantedActions].join(',')}]`)
            .join(' ');
        return `${group.key} (${group.permissionCount}) cols=${columns}: ${rows}`;
    });
}

describe('buildGrantedPermissionGroups', () => {
    it.each<[string, RoleGrants, string[]]>([
        [
            'only granted, applicable actions are shown, with columns per group',
            {
                [ResourceCode.Flows]: [ActionCode.Read, ActionCode.Use],
                [ResourceCode.Agents]: [],
                [ResourceCode.Secrets]: [ActionCode.Delete],
                [ResourceCode.Roles]: [ActionCode.Create],
            },
            ['admin (1) cols=create: roles[create]', 'workspace (2) cols=read,use: flows[read,use]'],
        ],
        [
            'the superadmin wildcard grants every applicable action',
            '*',
            [
                'admin (3) cols=create,read,update: roles[create,read,update]',
                'workspace (6) cols=create,read,update,delete,use: flows[read,update,use] agents[create,read,delete]',
                'config (2) cols=read,use: secrets[read,use]',
            ],
        ],
    ])('%s', (_case, grants, expected) => {
        expect(summarize(grants)).toEqual(expected);
    });
});
