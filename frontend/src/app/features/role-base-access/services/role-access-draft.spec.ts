import { computed } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import {
    ActionCode,
    EntityKind,
    EntityPermissionChange,
    OwnRuleSummary,
    ResourceCode,
    RoleEntityPermissionRow,
    RoleFileEntityPermissionRow,
    RolePermission,
} from '@shared/models';

import { RoleAccessDraft, RoleAccessDraftResource } from './role-access-draft';

const { Create, Read, Update, Delete, Export, Use } = ActionCode;

const FLOW_ACTIONS: readonly ActionCode[] = [Read, Update, Delete, Export, Use];
/** Catalog `entity_actions` of files: Create is left out, a folder holds it too. */
const FILE_ACTIONS: readonly ActionCode[] = [Read, Update, Delete, Export];

const RESOURCES: readonly RoleAccessDraftResource[] = [
    { code: ResourceCode.Flows, kinds: ['flow'], entityActions: FLOW_ACTIONS, supportsAutoGrant: true },
    { code: ResourceCode.Files, kinds: ['file'], entityActions: FILE_ACTIONS, supportsAutoGrant: false },
];

/** The role's saved Default Actions: View on flows and on files. */
const SAVED: readonly RolePermission[] = [
    { resource_type: ResourceCode.Flows, actions: [Read], auto_grant_new_entities: true },
    { resource_type: ResourceCode.Files, actions: [Read] },
];

const BILLING_BOT = 1;
const REFUND_BOT = 2;
const PAYROLL = 3;

const FINANCE = 10;
const FINANCE_2026 = 11;
const INVOICE = 12;
const REPORT = 13;
const MARKETING = 20;

function flowRow(
    entityId: number,
    name: string,
    actions: ActionCode[],
    source: RoleEntityPermissionRow['source'],
    editableActions: readonly ActionCode[] = FLOW_ACTIONS
): RoleEntityPermissionRow {
    return { entity_id: entityId, name, actions, source, editable_actions: [...editableActions] };
}

function fileRow(row: {
    entityId: number;
    path: string;
    itemType: 'file' | 'folder';
    actions: ActionCode[];
    source: RoleEntityPermissionRow['source'];
    inheritedFrom?: string;
    itemsInsideDiffer?: boolean;
    ownRulesInside?: number;
}): RoleFileEntityPermissionRow {
    return {
        entity_id: row.entityId,
        name: row.path.split('/').pop() ?? row.path,
        path: row.path,
        item_type: row.itemType,
        actions: row.actions,
        source: row.source,
        editable_actions: [...FILE_ACTIONS, Create],
        inherited_from: row.inheritedFrom ?? null,
        items_inside_differ: row.itemsInsideDiffer ?? false,
        own_rules_inside: row.ownRulesInside ?? 0,
    };
}

/** Page 1 of the flows: Billing bot follows the Default Actions, Refund bot has View and Edit, Payroll is hidden. */
const FLOW_ROWS: readonly RoleEntityPermissionRow[] = [
    flowRow(BILLING_BOT, 'Billing bot', [Read], 'default_actions'),
    flowRow(REFUND_BOT, 'Refund bot', [Read, Update], 'own'),
    flowRow(PAYROLL, 'Payroll', [], 'own'),
];

/** Own rules: Refund bot (View, Edit), Payroll (nothing) and one flow on page 2, not loaded (View, Export). */
const FLOWS_SUMMARY: OwnRuleSummary = {
    rules: 3,
    rules_with_action: { [Read]: 2, [Update]: 1, [Export]: 1 },
    rules_without_action: { [Read]: 1, [Update]: 2, [Delete]: 3, [Export]: 2, [Use]: 3 },
    has_items_without_rule: true,
};

function changesOf(draft: RoleAccessDraft): EntityPermissionChange[] {
    return draft.payload().entity_permission_changes ?? [];
}

function changeOf(draft: RoleAccessDraft, kind: EntityKind, entityId: number): EntityPermissionChange | undefined {
    return changesOf(draft).find((change) => change.entity_kind === kind && change.entity_id === entityId);
}

function sentDefaults(draft: RoleAccessDraft, resourceCode: string): RolePermission | undefined {
    return draft.payload().permissions?.find((entry) => entry.resource_type === resourceCode);
}

describe('RoleAccessDraft', () => {
    let draft: RoleAccessDraft;

    beforeEach(() => {
        TestBed.configureTestingModule({ providers: [RoleAccessDraft] });
        draft = TestBed.inject(RoleAccessDraft);
    });

    describe('flows', () => {
        beforeEach(() => {
            draft.load(RESOURCES, SAVED);
            draft.setOwnRuleSummary('flow', FLOWS_SUMMARY);
            draft.addRows('flow', FLOW_ROWS);
        });

        it('leaves no change and no "Own" when View is unticked on a flow and ticked back', () => {
            draft.toggleItem('flow', BILLING_BOT, Read, false);
            draft.toggleItem('flow', BILLING_BOT, Read, true);

            const billingBot = draft.rowView('flow', BILLING_BOT);
            expect(billingBot.actions).toEqual(new Set([Read]));
            expect(billingBot.isOwn).toBe(false);
            expect(draft.payload()).toEqual({});
        });

        it('drops "Own" from a flow whose rule is made equal to the Default Actions, and saves it', () => {
            draft.toggleItem('flow', REFUND_BOT, Update, false);

            const refundBot = draft.rowView('flow', REFUND_BOT);
            expect(refundBot.actions).toEqual(new Set([Read]));
            expect(refundBot.isOwn).toBe(false);
            // Sent either as its full list or as a reset: both leave Refund bot with View only after the save.
            const change = changeOf(draft, 'flow', REFUND_BOT);
            expect(change).toBeDefined();
            expect(new Set(change?.actions ?? [Read])).toEqual(new Set([Read]));
        });

        it('keeps every loaded flow\'s ticks after a Default Actions change and compares "Own" with the new ones', () => {
            draft.toggleDefault(ResourceCode.Flows, Update, true);

            expect(draft.defaultActions(ResourceCode.Flows)).toEqual(new Set([Read, Update]));
            expect(draft.rowView('flow', BILLING_BOT)).toMatchObject({ actions: new Set([Read]), isOwn: true });
            expect(draft.rowView('flow', REFUND_BOT)).toMatchObject({ actions: new Set([Read, Update]), isOwn: false });
            expect(draft.rowView('flow', PAYROLL)).toMatchObject({ actions: new Set(), isOwn: true });
        });

        it('saves a Default Actions change as the Default Actions alone, with no change on any flow', () => {
            draft.toggleDefault(ResourceCode.Flows, Update, true);

            const payload = draft.payload();
            const flows = sentDefaults(draft, ResourceCode.Flows);
            expect(new Set(flows?.actions)).toEqual(new Set([Read, Update]));
            expect(flows?.auto_grant_new_entities).toBe(true);
            expect(payload.entity_permission_changes ?? []).toEqual([]);
            expect(payload.give_actions_everywhere ?? []).toEqual([]);
            expect(payload.remove_actions_everywhere ?? []).toEqual([]);
        });

        it('saves "Apply to new flows" turned off with the unchanged Default Actions', () => {
            draft.setApplyToNewItems(ResourceCode.Flows, false);

            expect(draft.applyToNewItems(ResourceCode.Flows)).toBe(false);
            const flows = sentDefaults(draft, ResourceCode.Flows);
            expect(flows?.auto_grant_new_entities).toBe(false);
            expect(new Set(flows?.actions)).toEqual(new Set([Read]));
            expect(changesOf(draft)).toEqual([]);
        });

        it('ticks View too when an action is ticked on a flow, and saves both', () => {
            draft.toggleItem('flow', PAYROLL, Update, true);

            expect(draft.rowView('flow', PAYROLL).actions).toEqual(new Set([Read, Update]));
            expect(new Set(changeOf(draft, 'flow', PAYROLL)?.actions)).toEqual(new Set([Read, Update]));
        });

        it.each([
            { action: Read, state: 'some', why: 'Default Actions hold it, Payroll does not' },
            { action: Export, state: 'some', why: 'only a flow on a page not loaded holds it' },
            { action: Delete, state: 'none', why: 'neither the Default Actions nor any own rule holds it' },
        ])('shows the top state of $action as $state: $why', ({ action, state }) => {
            expect(draft.topState(ResourceCode.Flows, action)).toBe(state);
        });

        it('counts an unsaved edit of a flow in the top state', () => {
            draft.toggleItem('flow', PAYROLL, Delete, true);

            expect(draft.topState(ResourceCode.Flows, Delete)).toBe('some');
        });

        it('a top click after an unsaved edit of one flow gives the action everywhere and keeps the edit', () => {
            draft.toggleItem('flow', PAYROLL, Update, true);
            draft.toggleTop(ResourceCode.Flows, Export);

            expect(draft.topState(ResourceCode.Flows, Export)).toBe('all');
            expect(draft.defaultActions(ResourceCode.Flows)).toEqual(new Set([Read, Export]));
            expect(draft.rowView('flow', BILLING_BOT).actions).toEqual(new Set([Read, Export]));
            expect(draft.rowView('flow', REFUND_BOT).actions).toEqual(new Set([Read, Update, Export]));
            expect(draft.rowView('flow', PAYROLL).actions).toEqual(new Set([Read, Update, Export]));

            const payload = draft.payload();
            expect(new Set(sentDefaults(draft, ResourceCode.Flows)?.actions)).toEqual(new Set([Read, Export]));
            const given = payload.give_actions_everywhere ?? [];
            expect(given.map((entry) => entry.entity_kind)).toEqual(['flow']);
            // View goes with Export: a hidden flow given Export alone would break "every action needs View".
            expect(new Set(given[0]?.actions)).toEqual(new Set([Read, Export]));
            // Payroll is named in the save, so the click does not reach it there: its change must carry Export.
            expect(changesOf(draft).map((change) => change.entity_id)).toEqual([PAYROLL]);
            expect(new Set(changeOf(draft, 'flow', PAYROLL)?.actions)).toEqual(new Set([Read, Update, Export]));
        });

        it('lets an edit of one flow after a top click win, and saves that flow with its full actions', () => {
            draft.toggleTop(ResourceCode.Flows, Export);
            draft.toggleItem('flow', BILLING_BOT, Export, false);

            expect(draft.rowView('flow', BILLING_BOT)).toMatchObject({ actions: new Set([Read]), isOwn: true });
            expect(draft.topState(ResourceCode.Flows, Export)).toBe('some');
            const given = draft.payload().give_actions_everywhere ?? [];
            expect(given.find((entry) => entry.entity_kind === 'flow')?.actions).toContain(Export);
            expect(changeOf(draft, 'flow', BILLING_BOT)?.actions).toEqual([Read]);
        });

        it('resets every own flow to the Default Actions on "reset all"', () => {
            draft.resetAll('flow');

            for (const entityId of [BILLING_BOT, REFUND_BOT, PAYROLL]) {
                expect(draft.rowView('flow', entityId)).toMatchObject({ actions: new Set([Read]), isOwn: false });
            }
            const changes = [...changesOf(draft)].sort((first, second) => first.entity_id - second.entity_id);
            expect(changes).toEqual([
                { entity_kind: 'flow', entity_id: REFUND_BOT, actions: null },
                { entity_kind: 'flow', entity_id: PAYROLL, actions: null },
            ]);
        });

        it('takes an action off the Default Actions and every flow with setTop, also where the top cell shows "-"', () => {
            expect(draft.topState(ResourceCode.Flows, Export)).toBe('some');

            draft.setTop(ResourceCode.Flows, Export, false);

            expect(draft.topState(ResourceCode.Flows, Export)).toBe('none');
            expect(draft.payload()).toEqual({
                remove_actions_everywhere: [{ entity_kind: 'flow', actions: [Export] }],
            });
        });

        it.each([
            {
                edit: 'a Default Actions untick',
                run: () => draft.toggleDefault(ResourceCode.Flows, Read, false),
                sent: true,
            },
            {
                edit: 'a Default Actions tick',
                run: () => draft.toggleDefault(ResourceCode.Flows, Update, true),
                sent: true,
            },
            {
                edit: 'a top click, which changes the Default Actions too',
                run: () => draft.toggleTop(ResourceCode.Flows, Export),
                sent: true,
            },
            {
                edit: 'an edit of one flow only',
                run: () => draft.toggleItem('flow', PAYROLL, Update, true),
                sent: false,
            },
        ])("keeps the existing items' actions whenever it saves the Default Actions: $edit", ({ run, sent }) => {
            run();

            // Read by key: the flag is not on the payload type until the save request carries it.
            const payload = draft.payload() as Record<string, unknown>;
            expect({
                permissions: 'permissions' in payload,
                keepExistingItemActions: payload['keep_existing_item_actions'],
            }).toEqual({ permissions: sent, keepExistingItemActions: sent ? true : undefined });
        });

        it('updates a computed that reads the draft when the draft changes', () => {
            const exportState = computed(() => draft.topState(ResourceCode.Flows, Export));
            const billingBotHasExport = computed(() => draft.rowView('flow', BILLING_BOT).actions.has(Export));
            expect(exportState()).toBe('some');
            expect(billingBotHasExport()).toBe(false);

            draft.toggleTop(ResourceCode.Flows, Export);

            expect(exportState()).toBe('all');
            expect(billingBotHasExport()).toBe(true);
        });
    });

    describe('flows, Default Actions', () => {
        it('ticks View in the Default Actions when Create is ticked, and changes no loaded flow', () => {
            draft.load(RESOURCES, [{ resource_type: ResourceCode.Flows, actions: [], auto_grant_new_entities: true }]);
            draft.addRows('flow', [
                flowRow(BILLING_BOT, 'Billing bot', [], 'default_actions'),
                flowRow(REFUND_BOT, 'Refund bot', [Read, Update], 'own'),
            ]);

            draft.toggleDefault(ResourceCode.Flows, Create, true);

            expect(draft.defaultActions(ResourceCode.Flows)).toEqual(new Set([Create, Read]));
            expect(draft.rowView('flow', BILLING_BOT).actions).toEqual(new Set());
            expect(draft.rowView('flow', REFUND_BOT).actions).toEqual(new Set([Read, Update]));
        });

        it.each([ResourceCode.Flows, ResourceCode.Files])(
            'unticks Create too when View is unticked in the Default Actions of %s',
            (resourceCode) => {
                draft.load(RESOURCES, [{ resource_type: resourceCode, actions: [Create, Read, Update] }]);

                draft.toggleDefault(resourceCode, Read, false);

                expect(draft.defaultActions(resourceCode)).toEqual(new Set());
            }
        );

        it('does not count Create, which no flow can hold, when comparing a flow with the Default Actions', () => {
            draft.load(RESOURCES, [
                { resource_type: ResourceCode.Flows, actions: [Create, Read], auto_grant_new_entities: true },
            ]);
            draft.addRows('flow', [flowRow(BILLING_BOT, 'Billing bot', [Read], 'default_actions')]);

            expect(draft.rowView('flow', BILLING_BOT).isOwn).toBe(false);
        });

        it.each([
            { hasItemsWithoutRule: true, state: 'some' },
            { hasItemsWithoutRule: false, state: 'all' },
        ])(
            'after a Default Actions change counts flows without a rule (they keep the old ones): $hasItemsWithoutRule -> $state',
            ({ hasItemsWithoutRule, state }) => {
                draft.load(RESOURCES, SAVED);
                draft.setOwnRuleSummary('flow', {
                    rules: 0,
                    rules_with_action: {},
                    rules_without_action: {},
                    has_items_without_rule: hasItemsWithoutRule,
                });

                draft.toggleDefault(ResourceCode.Flows, Update, true);

                expect(draft.topState(ResourceCode.Flows, Update)).toBe(state);
            }
        );

        it('a new role (no item has a rule): a Default Actions tick shows "some", the existing flows keep nothing; a top click gives "all"', () => {
            draft.load(RESOURCES, []);
            // What the loader seeds for a role that is not saved yet.
            draft.setOwnRuleSummary('flow', {
                rules: 0,
                rules_with_action: {},
                rules_without_action: {},
                has_items_without_rule: true,
            });

            draft.toggleDefault(ResourceCode.Flows, Read, true);
            expect(draft.topState(ResourceCode.Flows, Read)).toBe('some');

            draft.toggleTop(ResourceCode.Flows, Read);
            expect(draft.topState(ResourceCode.Flows, Read)).toBe('all');
        });

        it.each([
            { rules: 2, hasOwnRules: true },
            { rules: 0, hasOwnRules: false },
        ])(
            'tells from the summary alone, no own row loaded, whether flows have own rules: $rules rules -> $hasOwnRules',
            ({ rules, hasOwnRules }) => {
                draft.load(RESOURCES, SAVED);
                draft.setOwnRuleSummary('flow', {
                    rules,
                    rules_with_action: { [Read]: rules },
                    rules_without_action: {},
                    has_items_without_rule: true,
                });
                draft.addRows('flow', [flowRow(BILLING_BOT, 'Billing bot', [Read], 'default_actions')]);

                expect(draft.hasOwnRules('flow')).toBe(hasOwnRules);
            }
        );

        it('makes an action of flows whose first load failed exact with a top click: "all", then "none", saved as given, then taken off', () => {
            // No summary: the first load of flows failed, so no flow is loaded either.
            draft.load(RESOURCES, SAVED);

            draft.toggleTop(ResourceCode.Flows, Export);
            expect(draft.topState(ResourceCode.Flows, Export)).toBe('all');
            expect(draft.payload().give_actions_everywhere).toEqual([{ entity_kind: 'flow', actions: [Read, Export] }]);

            draft.toggleTop(ResourceCode.Flows, Export);
            expect(draft.topState(ResourceCode.Flows, Export)).toBe('none');
            const payload = draft.payload();
            expect(payload.give_actions_everywhere).toEqual([{ entity_kind: 'flow', actions: [Read] }]);
            expect(payload.remove_actions_everywhere).toEqual([{ entity_kind: 'flow', actions: [Export] }]);

            // No top click reached Edit: still unknown.
            expect(draft.topState(ResourceCode.Flows, Update)).toBe('some');
        });

        it('disables the actions a flow does not hold and the saver cannot turn on', () => {
            draft.load(RESOURCES, SAVED);
            draft.addRows('flow', [flowRow(REFUND_BOT, 'Refund bot', [Read, Update], 'own', [Read, Delete])]);

            expect(draft.rowView('flow', REFUND_BOT).disabledActions).toEqual(new Set([Export, Use]));
        });
    });

    describe('files, only the top level loaded', () => {
        beforeEach(() => {
            draft.load(RESOURCES, SAVED);
            // The only own rule is on folder Finance/2026/Q4, three levels deep and not loaded: View and Edit.
            draft.setOwnRuleSummary('file', {
                rules: 1,
                rules_with_action: { [Read]: 1, [Update]: 1 },
                rules_without_action: { [Create]: 1, [Delete]: 1, [Export]: 1 },
                has_items_without_rule: true,
            });
            draft.addRows('file', [
                fileRow({
                    entityId: FINANCE,
                    path: 'Finance',
                    itemType: 'folder',
                    actions: [Read],
                    source: 'default_actions',
                    itemsInsideDiffer: true,
                    ownRulesInside: 1,
                }),
                fileRow({
                    entityId: MARKETING,
                    path: 'Marketing',
                    itemType: 'folder',
                    actions: [Read],
                    source: 'default_actions',
                }),
            ]);
        });

        it.each([
            { action: Read, state: 'all' },
            { action: Update, state: 'some' },
            { action: Delete, state: 'none' },
        ])('shows the top state of $action as $state, counting the rule deep inside Finance', ({ action, state }) => {
            expect(draft.topState(ResourceCode.Files, action)).toBe(state);
        });

        it('a top click on a fully held action removes it from the Default Actions and every item', () => {
            draft.toggleTop(ResourceCode.Files, Read);

            expect(draft.topState(ResourceCode.Files, Read)).toBe('none');
            expect(draft.defaultActions(ResourceCode.Files)).toEqual(new Set());
            expect(draft.rowView('file', FINANCE).actions).toEqual(new Set());
            expect(draft.rowView('file', MARKETING).actions).toEqual(new Set());

            const payload = draft.payload();
            expect(sentDefaults(draft, ResourceCode.Files)?.actions).toEqual([]);
            const removed = (payload.remove_actions_everywhere ?? []).find((entry) => entry.entity_kind === 'file');
            expect(removed?.actions).toContain(Read);
            expect(payload.give_actions_everywhere ?? []).toEqual([]);
            expect(changesOf(draft)).toEqual([]);
        });
    });

    describe('files, Create in the Default Actions', () => {
        // Own rules: invoice.pdf (a file: View, Edit) and folder Marketing; a file cannot hold Create.
        it.each([
            {
                marketing: 'holds Create',
                summary: {
                    rules: 2,
                    rules_with_action: { [Create]: 1, [Read]: 2, [Update]: 2 },
                    rules_without_action: { [Delete]: 2, [Export]: 2 },
                    has_items_without_rule: true,
                },
                state: 'all',
            },
            {
                marketing: 'lacks Create',
                summary: {
                    rules: 2,
                    rules_with_action: { [Read]: 2, [Update]: 2 },
                    rules_without_action: { [Create]: 1, [Delete]: 2, [Export]: 2 },
                    has_items_without_rule: true,
                },
                state: 'some',
            },
        ])(
            'shows the top state of Create as $state when the own folder $marketing, not counting the file',
            ({ summary, state }) => {
                draft.load(RESOURCES, [{ resource_type: ResourceCode.Files, actions: [Create, Read] }]);
                draft.setOwnRuleSummary('file', summary);

                expect(draft.topState(ResourceCode.Files, Create)).toBe(state);
            }
        );
    });

    describe('files tree', () => {
        beforeEach(() => {
            draft.load(RESOURCES, SAVED);
            // Finance has its own rule; inside it invoice.pdf is hidden by its own rule, the rest follows Finance.
            draft.setOwnRuleSummary('file', {
                rules: 2,
                rules_with_action: { [Create]: 1, [Read]: 1, [Update]: 1 },
                // invoice.pdf cannot hold Create, so it is in neither map for Create.
                rules_without_action: { [Read]: 1, [Update]: 1, [Delete]: 2, [Export]: 2 },
                has_items_without_rule: true,
            });
            draft.addRows('file', [
                fileRow({
                    entityId: FINANCE,
                    path: 'Finance',
                    itemType: 'folder',
                    actions: [Create, Read, Update],
                    source: 'own',
                    itemsInsideDiffer: true,
                    ownRulesInside: 1,
                }),
                fileRow({
                    entityId: MARKETING,
                    path: 'Marketing',
                    itemType: 'folder',
                    actions: [Read],
                    source: 'default_actions',
                }),
            ]);
            draft.addRows('file', [
                fileRow({
                    entityId: FINANCE_2026,
                    path: 'Finance/2026',
                    itemType: 'folder',
                    actions: [Create, Read, Update],
                    source: 'inherited',
                    inheritedFrom: 'Finance',
                    itemsInsideDiffer: true,
                    ownRulesInside: 1,
                }),
            ]);
            draft.addRows('file', [
                fileRow({
                    entityId: INVOICE,
                    path: 'Finance/2026/invoice.pdf',
                    itemType: 'file',
                    actions: [],
                    source: 'own',
                }),
                fileRow({
                    entityId: REPORT,
                    path: 'Finance/2026/report.pdf',
                    itemType: 'file',
                    actions: [Read, Update],
                    source: 'inherited',
                    inheritedFrom: 'Finance',
                }),
            ]);
        });

        it('moves the items that follow a folder with its unsaved change, and saves only the folder', () => {
            draft.toggleItem('file', FINANCE, Export, true);

            expect(draft.rowView('file', FINANCE_2026).actions).toEqual(new Set([Create, Read, Update, Export]));
            expect(draft.rowView('file', REPORT)).toMatchObject({
                actions: new Set([Read, Update, Export]),
                isOwn: false,
                inheritedFrom: 'Finance',
            });
            expect(draft.rowView('file', INVOICE)).toMatchObject({ actions: new Set(), isOwn: true });
            expect(changesOf(draft).map((change) => change.entity_id)).toEqual([FINANCE]);
            expect(new Set(changeOf(draft, 'file', FINANCE)?.actions)).toEqual(new Set([Create, Read, Update, Export]));
        });

        it('keeps Create on a folder when View is unticked (a drop box)', () => {
            draft.toggleItem('file', FINANCE, Read, false);

            expect(draft.rowView('file', FINANCE).actions).toEqual(new Set([Create]));
        });

        it('resets a folder alone: it takes the Default Actions, its followers move with it, own items inside stay', () => {
            draft.resetItem('file', FINANCE);

            expect(draft.rowView('file', FINANCE)).toMatchObject({ actions: new Set([Read]), isOwn: false });
            expect(draft.rowView('file', REPORT).actions).toEqual(new Set([Read]));
            expect(draft.rowView('file', INVOICE)).toMatchObject({ actions: new Set(), isOwn: true });
            const [change, ...others] = changesOf(draft);
            expect(others).toEqual([]);
            expect(change).toMatchObject({ entity_kind: 'file', entity_id: FINANCE, actions: null });
            expect(change?.include_inside ?? false).toBe(false);
        });

        it('resets a folder with the items inside: the own file inside follows it again', () => {
            draft.resetItem('file', FINANCE, true);

            expect(draft.rowView('file', INVOICE)).toMatchObject({ actions: new Set([Read]), isOwn: false });
            expect(draft.rowView('file', FINANCE).itemsInsideDiffer).toBe(false);
            expect(changesOf(draft)).toEqual([
                { entity_kind: 'file', entity_id: FINANCE, actions: null, include_inside: true },
            ]);
        });

        it('keeps the reset of the rules inside when the folder is edited after it, and names the folder once', () => {
            draft.resetItem('file', FINANCE, true);
            draft.toggleItem('file', FINANCE, Export, true);

            expect(draft.rowView('file', FINANCE).itemsInsideDiffer).toBe(false);
            expect(changesOf(draft)).toEqual([
                { entity_kind: 'file', entity_id: FINANCE, actions: [Read, Export], include_inside: true },
            ]);
        });

        it('keeps a top-level folder\'s actions after a Default Actions change and shows it as "Own"', () => {
            draft.toggleDefault(ResourceCode.Files, Update, true);

            expect(draft.rowView('file', MARKETING)).toMatchObject({ actions: new Set([Read]), isOwn: true });
            expect(draft.rowView('file', REPORT)).toMatchObject({ actions: new Set([Read, Update]), isOwn: false });
        });
    });

    describe('files, an edit inside a folder reset with the rules inside', () => {
        it('sends the edited file with its actions next to the folder, so the reset inside does not overwrite it', () => {
            draft.load(RESOURCES, [{ resource_type: ResourceCode.Files, actions: [Read, Update] }]);
            draft.addRows('file', [
                fileRow({
                    entityId: FINANCE,
                    path: 'hr/',
                    itemType: 'folder',
                    actions: [Read, Update],
                    source: 'default_actions',
                    itemsInsideDiffer: true,
                    ownRulesInside: 1,
                }),
            ]);
            draft.addRows('file', [
                fileRow({ entityId: INVOICE, path: 'hr/a', itemType: 'file', actions: [Read], source: 'own' }),
            ]);

            draft.resetItem('file', FINANCE, true);
            draft.toggleItem('file', INVOICE, Update, false);

            expect(changesOf(draft)).toEqual([
                { entity_kind: 'file', entity_id: FINANCE, actions: null, include_inside: true },
                { entity_kind: 'file', entity_id: INVOICE, actions: [Read] },
            ]);
        });
    });

    describe('files, folder paths as the backend gives them, with a trailing slash', () => {
        it('finds the folder above each item: its followers move with it and a reset with the rules inside reaches them', () => {
            draft.load(RESOURCES, SAVED);
            draft.addRows('file', [
                fileRow({
                    entityId: FINANCE,
                    path: 'Finance/',
                    itemType: 'folder',
                    actions: [Read, Update],
                    source: 'own',
                    itemsInsideDiffer: true,
                    ownRulesInside: 1,
                }),
            ]);
            draft.addRows('file', [
                fileRow({
                    entityId: REPORT,
                    path: 'Finance/report.pdf',
                    itemType: 'file',
                    actions: [Read, Update],
                    source: 'inherited',
                    inheritedFrom: 'Finance/',
                }),
                fileRow({
                    entityId: INVOICE,
                    path: 'Finance/invoice.pdf',
                    itemType: 'file',
                    actions: [],
                    source: 'own',
                }),
            ]);

            draft.toggleItem('file', FINANCE, Export, true);

            expect(draft.rowView('file', REPORT)).toMatchObject({
                actions: new Set([Read, Update, Export]),
                isOwn: false,
                inheritedFrom: 'Finance',
            });
            expect(draft.rowView('file', FINANCE).itemsInsideDiffer).toBe(true);

            draft.resetItem('file', FINANCE, true);

            expect(draft.rowView('file', INVOICE)).toMatchObject({ actions: new Set([Read]), isOwn: false });
            expect(changesOf(draft)).toEqual([
                { entity_kind: 'file', entity_id: FINANCE, actions: null, include_inside: true },
            ]);
        });
    });
});
