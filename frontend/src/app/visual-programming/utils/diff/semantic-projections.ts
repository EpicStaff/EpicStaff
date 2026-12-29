import {
    DecisionQuestion,
    effectiveExecutionTimeoutSeconds,
    ExecutionTimeoutLimits,
    HIDDEN_FILE_NAME,
    NodeType,
    toLlmConfigSelection,
} from '@shared/models';

import {
    DEFAULT_INITIAL_STATE,
    DEFAULT_KEY_VALUE_MODE,
    isSetInitialState,
    MISSING_END_OUTPUT_MAP,
} from '../../core/constants/default-node-data';
import { findCdtSection } from '../../core/models/cdt-section.model';
import { ComputationConfig, PromptConfig } from '../../core/models/classification-decision-table.model';
import { ConditionGroup } from '../../core/models/decision-table.model';
import { FlowFilePicksWireKey } from '../../core/models/flow-files.model';
import { HumanApprovalNodeData } from '../../core/models/human-approval-node.model';
import {
    AgentNodeModel,
    BaseNodeModel,
    NodeModel,
    NodePythonCode,
    NoteLinkedRegion,
} from '../../core/models/node.model';
import { ScheduleTriggerNodeData } from '../../core/models/schedule-trigger.model';
import { InlineSurface } from '../../core/models/task-node.model';
import { FieldName } from './field-display';
import {
    emptyToNull,
    normalizeSearchConfigs,
    sortByCanonicalJson,
    sortedNumbers,
    sortedStrings,
    sortWeekdays,
    storedText,
    stripNodeNumberSuffix,
} from './normalize';

/**
 * Semantic projections: what of each node type counts as content in a version diff. A projection
 * turns a node into one plain, normalized object, like a serializer would. Layout, canvas ids and
 * backend ids are never projected, so two loads of the same node give equal objects.
 *
 * How `diff-fields.ts` walks a projection:
 * - every top-level key is a field;
 * - the value of a `NESTED_FIELDS` key is an object whose keys are fields too (`python_code.code`);
 * - the value of a `KEYED_COLLECTIONS` key is an object of items keyed by the item key; each item's
 *   keys are fields (`condition_groups[name=yes].next_node`), and an item on one side only is added
 *   or deleted as a whole;
 * - every other value (scalars, lists, maps like `input_map`) is compared whole.
 */

export type Projection = Readonly<Record<string, unknown>>;

/** Fields whose value is a fixed set of sub-fields, each compared on its own. `null` = absent. */
export const NESTED_FIELDS: ReadonlySet<FieldName> = new Set<FieldName>([
    'python_code',
    'pre_computation',
    'post_computation',
    'inline_surface',
]);

/** Keyed collections, and how an item key is written in a path: `condition_groups[name=yes]`, `tasks[2]`. */
export const KEYED_COLLECTIONS: Readonly<Partial<Record<FieldName, string>>> = {
    condition_groups: 'name=',
    prompts: 'key=',
    tasks: '',
};

export function isNestedField(field: string): boolean {
    return (NESTED_FIELDS as ReadonlySet<string>).has(field);
}

/** How an item key is written in a path, or `undefined` when `field` is not a keyed collection. */
export function keyPrefixOf(field: string): string | undefined {
    return Object.hasOwn(KEYED_COLLECTIONS, field)
        ? (KEYED_COLLECTIONS as Readonly<Record<string, string>>)[field]
        : undefined;
}

export interface ProjectionContext {
    /** Match key of the node with this canvas id on the same side; `null` when there is no such node. */
    nodeKey(canvasId: string | null | undefined): string | null;
    /**
     * The deployment's execution timeout limits: the default the backend stores for code saved without a timeout of
     * its own (a new node on the canvas, a version saved before code had one), and the maximum it caps a timeout at.
     */
    executionTimeoutLimits: ExecutionTimeoutLimits;
    /**
     * The path of the Flow files row of this storage file on the same side, else on the other side; `null` when
     * neither side has a row for it.
     */
    flowFilePath(storageFileId: number): string | null;
    /**
     * Whether the user holds Members:Read. Without it the live node lists the approvers' ids only and a version their
     * emails as `null`, so only the count of approvers compares.
     */
    canViewMembers: boolean;
}

export interface NodeProjection<TNode extends NodeModel> {
    project(node: TNode, context: ProjectionContext): Projection;
    /**
     * Node-model paths (`data.test_payload`, `data.fields[].id`) that the save comparables in
     * `utils/save/diff.ts` read but the diff leaves out on purpose, each with the reason.
     */
    ignored: Readonly<Record<string, string>>;
}

type NodeOfType<TType extends NodeType> = Extract<NodeModel, { type: TType }>;

export type SemanticProjectionRegistry = { [TType in NodeType]: NodeProjection<NodeOfType<TType>> };

/** Node-model paths no projection reads, for every node type. */
export const IGNORED_NODE_PATHS: Readonly<Record<string, string>> = {
    id: 'canvas id, new on every load',
    backendId: 'backend id, new after a restore or import',
    nodeUuid: 'the match key itself',
    type: 'part of the match',
    position: 'layout',
    size: 'layout',
    color: 'layout',
    icon: 'layout',
    nodeNumber: 'layout (the #N badge); restore renumbers it',
    ports: 'layout, rebuilt from the node data',
    isBlocked: 'derived from the subflow reference',
};

const PYTHON_CODE_IGNORED = {
    id: 'backend id of the code row',
    name: 'a copy of node_name',
    secret_ids: 'secrets are compared by their resolved names',
    global_kwargs: 'no panel shows or edits it, so a change could not be marked anywhere',
};

const INLINE_SURFACE_IGNORED = {
    'data.inline_surface.id': 'backend id of the surface row',
    'data.inline_surface.created_at': 'timestamp',
    'data.inline_surface.updated_at': 'timestamp',
    'data.inline_surface.storage_items': 'not stored in versions',
    'data.inline_surface.knowledge': 'not stored in versions',
};

const TEST_AID = 'a testing aid, not part of the flow';

export const SEMANTIC_PROJECTIONS = {
    [NodeType.START]: {
        project: (node) => ({ variables: startVariables(node.data.initialState) }),
        ignored: {},
    },
    [NodeType.END]: {
        project: (node) => ({ output_map: node.data.output_map ?? MISSING_END_OUTPUT_MAP }),
        ignored: {},
    },
    [NodeType.NOTE]: {
        project: (node) => ({
            content: storedText(node.data.content),
            linked_region: wholePixelRegion(node.data.linkedRegion),
        }),
        ignored: {
            node_name: 'not shown on the note',
            'data.backgroundColor': 'layout',
            'data.fontSize': 'cosmetic',
        },
    },
    [NodeType.PYTHON]: {
        project: (node, context) => ({
            node_name: nodeName(node),
            // Only here: the webhook and table load mappers drop the venv, so their models never hold one.
            python_code: { ...pythonCode(node.data, context), venv_id: node.data.venv_id ?? null },
            graph_storage_file_permissions: storageFilePicks(
                node,
                'graph_storage_file_permissions',
                node.graphStorageFilePermissions,
                context
            ),
            ...inputOutput(node),
        }),
        ignored: { test_input: TEST_AID, ...prefixKeys('data.', PYTHON_CODE_IGNORED) },
    },
    [NodeType.WEBHOOK_TRIGGER]: {
        project: (node, context) => ({
            node_name: nodeName(node),
            python_code: pythonCode(node.data.python_code, context),
            graph_storage_file_permissions: storageFilePicks(
                node,
                'graph_storage_file_permissions',
                node.graphStorageFilePermissions,
                context
            ),
            webhook_trigger: node.data.webhook_trigger,
        }),
        ignored: {
            'data.test_payload': TEST_AID,
            ...prefixKeys('data.python_code.', PYTHON_CODE_IGNORED),
            input_map: 'the run ignores it: the node always gets every flow variable',
            output_variable_path: 'the run ignores it: the node always writes its result to variables',
        },
    },
    [NodeType.TELEGRAM_TRIGGER]: {
        project: (node) => ({
            node_name: nodeName(node),
            telegram_bot_api_key_secret_id: node.data.telegram_bot_api_key_secret_id,
            webhook_trigger: node.data.webhook_trigger,
            fields: sortByCanonicalJson(
                (node.data.fields ?? []).map(({ parent, field_name, variable_path }) => ({
                    parent: storedText(parent ?? ''),
                    field_name: storedText(field_name ?? ''),
                    variable_path: storedText(variable_path ?? ''),
                }))
            ),
        }),
        ignored: { 'data.test_payload': TEST_AID, 'data.fields[].id': 'backend id of the field row' },
    },
    [NodeType.SCHEDULE_TRIGGER]: {
        project: (node) => ({
            node_name: nodeName(node),
            is_active: node.data.isActive,
            run_mode: node.data.runMode,
            start_date_time: emptyToNull(node.data.startDateTime),
            ...scheduleSettings(node.data),
            timezone: node.data.timezone,
        }),
        ignored: {},
    },
    [NodeType.TASK]: {
        project: (node) => ({
            node_name: nodeName(node),
            instructions: storedText(node.data.instructions ?? ''),
            output_schema: node.data.output_schema ?? {},
            remember_output: node.data.remember_output ?? false,
            agent_definition: node.data.agent_definition,
            ...inputOutput(node),
            surface_list: sortedNumbers(node.data.surface_list),
            inline_surface: inlineSurface(node.data.inline_surface),
        }),
        ignored: INLINE_SURFACE_IGNORED,
    },
    [NodeType.AGENT]: {
        project: (node) => ({
            node_name: nodeName(node),
            agent_definition: node.data.agent_definition,
            ...inputOutput(node),
            surface_list: sortedNumbers(node.data.surface_list),
            inline_surface: inlineSurface(node.data.inline_surface),
            tasks: agentTasks(node.data.tasks ?? []),
        }),
        ignored: INLINE_SURFACE_IGNORED,
    },
    [NodeType.FILE_EXTRACTOR]: {
        project: (node, context) => ({
            node_name: nodeName(node),
            ...inputOutput(node),
            graph_storage_file_permissions: storageFilePicks(
                node,
                'graph_storage_file_permissions',
                node.graphStorageFilePermissions,
                context
            ),
        }),
        ignored: {},
    },
    [NodeType.AUDIO_TO_TEXT]: {
        project: (node, context) => ({
            node_name: nodeName(node),
            ...inputOutput(node),
            graph_storage_file_permissions: storageFilePicks(
                node,
                'graph_storage_file_permissions',
                node.graphStorageFilePermissions,
                context
            ),
        }),
        ignored: {},
    },
    [NodeType.SUBGRAPH]: {
        project: (node) => ({
            node_name: nodeName(node),
            subgraph: node.data.id,
            ...inputOutput(node),
            separate_session: node.separate_session ?? false,
        }),
        ignored: {},
    },
    [NodeType.KNOWLEDGE_RETRIEVER]: {
        project: (node) => ({
            node_name: nodeName(node),
            ...inputOutput(node),
            source_collection: node.data?.source_collection,
            rag_type: node.data?.rag_type,
            rag_id: node.data?.rag_id,
            query: storedText(node.data?.query ?? ''),
            search_method: node.data?.search_method,
            search_configs: normalizeSearchConfigs(node.data?.search_configs),
            continue_on_search_error: node.data?.continue_on_search_error ?? false,
        }),
        ignored: {},
    },
    [NodeType.KEY_VALUE]: {
        project: (node) => ({
            node_name: nodeName(node),
            key_value_table: node.data?.key_value_table,
            mode: node.data?.mode ?? DEFAULT_KEY_VALUE_MODE,
            // Entries run in order.
            entries: node.data?.entries ?? [],
        }),
        ignored: {
            input_map: 'the run ignores it: each entry names the flow state path it reads or writes',
            output_variable_path: 'always null: read values go to each entry’s own path',
        },
    },
    [NodeType.TABLE]: {
        project: (node, context) => {
            const table = node.data.table;
            return {
                node_name: nodeName(node),
                condition_groups: keyedBy(
                    comparedConditionGroups(NodeType.TABLE, table.condition_groups ?? []),
                    ({ key }) => key,
                    ({ group }, index) => ({
                        position: index + 1,
                        group_type: group.group_type,
                        expression: emptyToNull(group.expression),
                        conditions: (group.conditions ?? []).map(({ condition_name, condition }) => ({
                            condition_name,
                            condition,
                        })),
                        manipulation: emptyToNull(group.manipulation),
                        next_node: context.nodeKey(group.next_node),
                    })
                ),
                default_next_node: context.nodeKey(table.default_next_node),
                next_error_node: context.nodeKey(table.next_error_node),
            };
        },
        ignored: {},
    },
    [NodeType.CLASSIFICATION_TABLE]: {
        project: (node, context) => {
            const table = node.data.table;
            const sections = table.sections ?? [];
            const prompts = table.prompts ?? {};
            return {
                node_name: nodeName(node),
                pre_computation: computation(
                    table.pre_computation,
                    {
                        code: table.pre_computation_code,
                        inputMap: table.pre_input_map,
                        outputVariablePath: table.pre_output_variable_path,
                    },
                    context
                ),
                pre_graph_storage_file_permissions: storageFilePicks(
                    node,
                    'pre_graph_storage_file_permissions',
                    node.preGraphStorageFilePermissions,
                    context
                ),
                post_computation: computation(
                    table.post_computation,
                    {
                        code: table.post_computation_code,
                        inputMap: table.post_input_map,
                        outputVariablePath: table.post_output_variable_path,
                    },
                    context
                ),
                post_graph_storage_file_permissions: storageFilePicks(
                    node,
                    'post_graph_storage_file_permissions',
                    node.postGraphStorageFilePermissions,
                    context
                ),
                condition_groups: keyedBy(
                    comparedConditionGroups(NodeType.CLASSIFICATION_TABLE, table.condition_groups ?? []),
                    ({ key }) => key,
                    ({ group }, index) => ({
                        position: index + 1,
                        // Stored trimmed (the bulk save validates the groups with their serializer).
                        expression: emptyToNull(storedText(group.expression ?? '')),
                        prompt_id: emptyToNull(group.prompt_id),
                        manipulation: emptyToNull(storedText(group.manipulation ?? '')),
                        continue_flag: !!(group.continue_flag ?? group.continue),
                        route_code: emptyToNull(storedText(group.route_code ?? '')),
                        // Section ids are internal; colour is layout.
                        section: findCdtSection(sections, group.section)?.name ?? null,
                        next_node: context.nodeKey(group.next_node),
                        dock_visible: group.dock_visible !== false,
                        field_expressions: group.field_expressions ?? {},
                        field_manipulations: group.field_manipulations ?? {},
                    })
                ),
                prompts: keyedBy(
                    Object.keys(prompts).sort(),
                    (promptKey) => promptKey,
                    (promptKey) => promptProjection(prompts[promptKey])
                ),
                // One value for what the panel shows as one choice: a config id, "Use Default" or none. The
                // default itself is the organization's, resolved by the server; it is not part of the flow.
                default_llm_config: toLlmConfigSelection({
                    llm_config: table.default_llm_config ?? null,
                    use_default_llm_config: table.use_default_llm_config ?? false,
                }),
                // Absent on a node loaded before the field existed: the same "no fallback" as null.
                fallback_llm_config: table.fallback_llm_config ?? null,
                default_next_node: context.nodeKey(table.default_next_node),
                next_error_node: context.nodeKey(table.next_error_node),
            };
        },
        ignored: {
            'data.table.pre_computation.secret_ids': 'secrets are compared by their resolved names',
            'data.table.post_computation.secret_ids': 'secrets are compared by their resolved names',
            'data.table.sections[].metadata': 'section colour is layout; groups are compared by section name',
            explanations: 'generated step explanations shown in the editor, not part of how the table routes',
        },
    },
    // The routes are canvas connections, so the version diff shows them as edges (`collectSemanticEdges`).
    [NodeType.HUMAN_APPROVAL]: {
        project: (node, context) => ({
            node_name: nodeName(node),
            ...inputOutput(node),
            message: storedText(node.data.message ?? ''),
            approver_members: approverMembers(node.data, context.canViewMembers),
            response_type: node.data.response_type ?? 'boolean',
            // The author's order is the answer order, so it counts.
            choices: node.data.choices ?? [],
            allow_multiple_choices: node.data.allow_multiple_choices ?? false,
            allow_other_answer: node.data.allow_other_answer ?? false,
            timeout_enabled: node.data.timeout_enabled ?? false,
            timeout_seconds: node.data.timeout_seconds ?? null,
        }),
        ignored: {
            'data.approver_user_ids':
                'members are compared by email in `approver_members`; only their count when the user may not view members',
        },
    },
    // Never loaded from or saved to the backend; kept so the registry covers every node type.
    [NodeType.TOOL]: {
        project: (node) => ({ node_name: nodeName(node) }),
        ignored: {},
    },
} satisfies SemanticProjectionRegistry;

export function projectNode(node: NodeModel, context: ProjectionContext): Projection {
    const projection = SEMANTIC_PROJECTIONS[node.type] as NodeProjection<NodeModel>;
    return projection.project(node, context);
}

function prefixKeys(prefix: string, record: Readonly<Record<string, string>>): Record<string, string> {
    return Object.fromEntries(Object.entries(record).map(([key, value]) => [`${prefix}${key}`, value]));
}

/** Restore and import renumber nodes, so the ` #N` suffix is not part of the name. Stored trimmed. */
function nodeName(node: BaseNodeModel): string {
    return stripNodeNumberSuffix(storedText(node.node_name ?? ''));
}

/**
 * A node's picks (one of its pick fields) as the paths of the picked files, sorted: picks come in no set order. A pick
 * is named by its Flow files row, else by the node's own name for it, else `Hidden file`. A pick of a file the reader
 * can't see (`null`) is left out: a restore never changes it. A node without picks (an older version) reads as none,
 * as a restore leaves it.
 */
function storageFilePicks(
    node: BaseNodeModel,
    field: FlowFilePicksWireKey,
    picks: readonly (number | null)[] | undefined,
    context: ProjectionContext
): string[] {
    const pickNames = node.storageFilePickNames?.[field];
    return (picks ?? [])
        .filter((pick): pick is number => pick !== null)
        .map((pick) => context.flowFilePath(pick) ?? pickNames?.[String(pick)] ?? HIDDEN_FILE_NAME)
        .sort();
}

/**
 * A version keeps the members by email (user ids differ between organizations), so both sides compare emails. A
 * reader who may not view members gets no emails: the live node lists ids without `approvers`, a version lists
 * members with empty emails. Then only the count compares, so a hidden list never reads as changed.
 */
function approverMembers(data: HumanApprovalNodeData, canViewMembers: boolean): string[] | string {
    const approvers = data.approvers ?? [];
    if (canViewMembers) return sortedStrings(approvers.map((approver) => approver.email));
    // The live node counts by id, a version (no ids) by its listed members.
    const count = Math.max(approvers.length, (data.approver_user_ids ?? []).length);
    return count === 1 ? '1 user' : `${count} users`;
}

function inputOutput(node: BaseNodeModel): Projection {
    return {
        input_map: node.input_map ?? {},
        output_variable_path: emptyToNull(storedText(node.output_variable_path ?? '')),
    };
}

/**
 * Items keyed by user data (group names, prompt keys). The object has no prototype, so a key like
 * `__proto__` or `constructor` is just a key. A repeated key gets a `#2`, `#3`… suffix.
 */
function keyedBy<TItem>(
    items: readonly TItem[],
    keyOf: (item: TItem) => string,
    project: (item: TItem, index: number) => Projection
): Record<string, Projection> {
    const collection: Record<string, Projection> = Object.create(null);
    items.forEach((item, index) => {
        collection[uniqueKey(keyOf(item), (key) => key in collection)] = project(item, index);
    });
    return collection;
}

/** `baseKey`, or with a `#2`, `#3`… suffix when it is taken already. */
function uniqueKey(baseKey: string, isTaken: (key: string) => boolean): string {
    let key = baseKey;
    for (let repeat = 2; isTaken(key); repeat++) key = `${baseKey}#${repeat}`;
    return key;
}

/**
 * The canvas area a note is linked to, in whole pixels: a drag leaves fractional flow coordinates, and a sub-pixel
 * difference is not a change anyone can see. A note saved without a region stores `null`; a new note and a version
 * older than regions have none at all: both are `null`.
 */
function wholePixelRegion(region: NoteLinkedRegion | null | undefined): Projection | null {
    if (!region) return null;
    return {
        x: Math.round(region.x),
        y: Math.round(region.y),
        width: Math.round(region.width),
        height: Math.round(region.height),
    };
}

/** Secrets are compared by their resolved names; on the version side, the names a restore re-links. */
function pythonCode(code: NodePythonCode, context: ProjectionContext): Projection {
    return {
        code: storedText(code.code),
        entrypoint: code.entrypoint,
        secret_names: sortedStrings(code.secret_names),
        execution_timeout: storedExecutionTimeout(code.execution_timeout, context),
    };
}

/**
 * The timeout the backend stores for the code: its own capped at the maximum, or the default when it has none. The
 * backend always stores one, so a missing timeout only means the value was never read back: on the canvas, code
 * created since the flow was loaded (a save does not bring the stored value back); in a version, code saved before
 * code had a timeout, which a restore gives the default. A timeout above a maximum lowered since is saved, and
 * restored, as the maximum.
 */
function storedExecutionTimeout(seconds: number | null | undefined, context: ProjectionContext): number {
    return effectiveExecutionTimeoutSeconds(seconds, context.executionTimeoutLimits);
}

/**
 * The interval and end settings as the scheduler reads them. A setting it skips is projected as `null`, so a stale
 * value the panel hides (left by an import, the flow assistant or the API) is not a change. The save path drops the
 * same settings (`buildScheduleBlock`). They are read here, not listed as `ignored`, because whether they count
 * depends on the run mode, the unit and the end type.
 */
function scheduleSettings(data: ScheduleTriggerNodeData): Projection {
    const { runMode, intervalEvery, intervalUnit, weekdays, endType, endDateTime, maxRuns } = data;
    if (runMode === 'once') {
        // A one-off run reads only its start date and time.
        return {
            interval_every: null,
            interval_unit: null,
            weekdays: null,
            end_type: null,
            end_date_time: null,
            max_runs: null,
        };
    }
    return {
        interval_every: intervalEvery,
        interval_unit: intervalUnit,
        // Only the "days" and "weeks" units read weekdays. The panel shows them for "weeks" only.
        weekdays: intervalUnit === 'days' || intervalUnit === 'weeks' ? sortWeekdays(weekdays) : null,
        end_type: endType,
        end_date_time: endType === 'on_date' ? endDateTime : null,
        max_runs: endType === 'after_n_runs' ? maxRuns : null,
    };
}

/** Storage items and knowledge are not stored in versions, so they are not compared. */
function inlineSurface(surface: InlineSurface | null | undefined): Projection | null {
    if (!surface) return null;
    return {
        instructions: storedText(surface.instructions ?? ''),
        // A version stores connections without their ids, so the ids are not compared.
        python_tools: sortByCanonicalJson(
            surface.python_tools.map((connection) => ({
                python_tool: connection.python_tool,
                mode: connection.mode,
                name: connection.name ?? '',
                description: connection.description ?? '',
                settings: connection.settings ?? {},
            }))
        ),
        mcp_tools: sortByCanonicalJson(surface.mcp_tools),
    };
}

/** Tasks run in order, so they are keyed by position; context refs become the positions of the referenced tasks. */
function agentTasks(tasks: AgentNodeModel['data']['tasks']): Record<string, Projection> {
    const positionOf = (reference: { id?: number; tempId?: string }): number | null => {
        const index = tasks.findIndex((task) =>
            reference.id != null ? task.id === reference.id : task.tempId === reference.tempId
        );
        return index === -1 ? null : index + 1;
    };
    return keyedBy(
        tasks.map((task, index) => ({ task, position: String(index + 1) })),
        ({ position }) => position,
        ({ task }) => ({
            name: storedText(task.name ?? ''),
            instructions: storedText(task.instructions ?? ''),
            output_schema: task.output_schema ?? {},
            context_tasks: sortedNumbers(
                (task.contextRefs ?? []).map(positionOf).filter((position): position is number => position !== null)
            ),
        })
    );
}

/** A condition group of a decision table, with its key in the diff. */
export interface KeyedConditionGroup<TGroup extends ConditionGroup> {
    group: TGroup;
    /**
     * Its item key in the diff (`condition_groups[name=<key>]`): its name as stored, with `#2`, `#3`… on a repeated
     * name, counted in evaluation order; `null` for a group the diff leaves out (an invalid Decision Table group: it is
     * never saved). A grid finds a group's row changes by this key, never by its name.
     */
    key: string | null;
}

/**
 * Every condition group of a decision table in evaluation order (`order`, then list position), each with its key in
 * the diff. A group's place in this list (from 1) is the row number the Decision Table grid shows.
 */
export function conditionGroupDiffKeys<TGroup extends ConditionGroup>(
    type: NodeType.TABLE | NodeType.CLASSIFICATION_TABLE,
    groups: readonly TGroup[]
): KeyedConditionGroup<TGroup>[] {
    const taken = new Set<string>();
    return sortedByOrder(groups).map((group) => {
        if (type === NodeType.TABLE && group.valid === false) return { group, key: null };
        const key = uniqueKey(group.group_name, (candidate) => taken.has(candidate));
        taken.add(key);
        return { group, key };
    });
}

/**
 * The condition groups the diff compares, in evaluation order, each with its key: their `position` in the diff is
 * their place in this list (from 1).
 */
function comparedConditionGroups<TGroup extends ConditionGroup>(
    type: NodeType.TABLE | NodeType.CLASSIFICATION_TABLE,
    groups: readonly TGroup[]
): { group: TGroup; key: string }[] {
    return conditionGroupDiffKeys(type, groups).filter(
        (keyed): keyed is { group: TGroup; key: string } => keyed.key !== null
    );
}

/** Condition groups in evaluation order (`order`, then list position). */
function sortedByOrder<TGroup extends { order?: number }>(groups: readonly TGroup[]): TGroup[] {
    return groups
        .map((group, index) => ({ group, index, order: group.order ?? Number.MAX_SAFE_INTEGER }))
        .sort((left, right) => left.order - right.order || left.index - right.index)
        .map(({ group }) => group);
}

/**
 * A prompt of a Classification Decision Table, as its kind runs it: an LLM prompt reads its text, LLM and output
 * schema; a decision model entry its config, input map and questions; both store the result under the result variable and
 * apply the variable mappings. The other kind's fields are projected as their empty values, whatever is stored, so a
 * value a kind switch left behind is not a change, and a prompt whose kind changes shows only the values it really
 * gains or loses. All fields are read up front, though: whether one counts depends on the kind (as in
 * `scheduleSettings`).
 */
function promptProjection(prompt: PromptConfig): Projection {
    const {
        kind,
        prompt_text,
        llm_config,
        output_schema,
        result_variable,
        variable_mappings,
        decision_config,
        questions,
        input_map,
    } = prompt;
    // A prompt saved before decision models has no kind: it is an LLM prompt.
    const isDecisionModel = (kind ?? 'llm') === 'decision';
    return {
        kind: isDecisionModel ? 'decision' : 'llm',
        prompt_text: isDecisionModel ? '' : storedText(prompt_text ?? ''),
        llm_config: isDecisionModel ? null : (llm_config ?? null),
        // The run reads a missing schema as an empty one (`output_schema or {}`).
        output_schema: isDecisionModel ? {} : (output_schema ?? {}),
        result_variable: storedText(result_variable ?? ''),
        variable_mappings: variable_mappings ?? {},
        decision_config: isDecisionModel ? (decision_config ?? null) : null,
        input_map: isDecisionModel ? (input_map ?? {}) : {},
        questions: isDecisionModel ? decisionModelQuestions(questions ?? {}) : {},
    };
}

/**
 * Decision model questions by name, each as the run reads it. A Choice question's options are a map, so their order does
 * not count; a Score question's levels are a list in order (the index is the score). A Noul question with no meaning
 * for true or false stores no `criteria` (or `null`, or a blank meaning): all mean the same.
 */
function decisionModelQuestions(questions: Readonly<Record<string, DecisionQuestion>>): Record<string, Projection> {
    const projected: Record<string, Projection> = Object.create(null);
    for (const [name, question] of Object.entries(questions)) {
        projected[name] = {
            type: question.type,
            instructions: question.instructions ?? '',
            criteria: questionCriteria(question),
        };
    }
    return projected;
}

function questionCriteria(question: DecisionQuestion): unknown {
    switch (question.type) {
        case 'noul':
            return Object.fromEntries(
                Object.entries(question.criteria ?? {}).filter(
                    ([, meaning]) => typeof meaning === 'string' && meaning.trim() !== ''
                )
            );
        case 'choice':
            return question.criteria ?? {};
        case 'score':
            return question.criteria ?? [];
    }
}

/** The nested computation block wins over the flat legacy columns, as in the save comparable. */
function computation(
    block: ComputationConfig | undefined,
    flat: {
        code: string | null | undefined;
        inputMap: Record<string, string> | undefined;
        outputVariablePath: string | null | undefined;
    },
    context: ProjectionContext
): Projection {
    return {
        code: emptyToNull(storedText(block?.code || flat.code || '')),
        input_map: block?.input_map || flat.inputMap || {},
        output_variable_path: emptyToNull(storedText(block?.output_variable_path || flat.outputVariablePath || '')),
        secret_names: sortedStrings(block?.secret_names),
        execution_timeout: storedExecutionTimeout(block?.execution_timeout, context),
    };
}

/**
 * Start variables that are not set (`isSetInitialState`) as `DEFAULT_INITIAL_STATE`. The two only look the same: the
 * Start dialog shows the template for unset variables (and writes it into the node on close), but at run time they
 * differ — with `{}` the keys `variables.context` and `persistent_variables` are absent, with the template they are
 * `null` and `[]`. The diff counts them equal on purpose, so the Changes tab matches what the dialog shows. A restore
 * still writes the value the version stores.
 */
function startVariables(state: unknown): Readonly<Record<string, unknown>> {
    return isSetInitialState(state) ? state : DEFAULT_INITIAL_STATE;
}
