import type { TransferJobMainEntity } from '../../core/models/transfer-job.model';
import { ToastPosition, ToastService } from '../../services/notifications';
import { EXPORT_WARNING_DURATION_MS } from '../constants/export-warning.constants';
import { ExcludedExportEntity, ExcludedExportItem } from '../models/export-result.model';

const ENTITY_LABELS: Record<string, { singular: string; plural: string }> = {
    AgentDefinition: { singular: 'agent', plural: 'agents' },
    PythonCodeTool: { singular: 'Python tool', plural: 'Python tools' },
    MCPTool: { singular: 'MCP tool', plural: 'MCP tools' },
    Flow: { singular: 'subflow', plural: 'subflows' },
    SourceCollection: { singular: 'knowledge collection', plural: 'knowledge collections' },
};

// The most names listed per type, as many as the synchronous export's header carried.
const MAX_NAMES_PER_TYPE = 5;

const UNKNOWN_ENTITY_LABEL = { singular: 'item', plural: 'items' };

// A session export leaves out the sub-sessions of a flow the user may not export; the job names that flow.
const SESSION_EXPORT_FLOW_LABEL = { singular: 'flow', plural: 'flows' };

/**
 * One sentence telling the user which child entities an export left out for lack of export permission.
 * Returns null when nothing was excluded. `mainEntity` is what the job exported (`'Session'` words it for
 * sessions: what they leave out are the sub-sessions of flows).
 *
 *  [{ type: 'AgentDefinition', count: 3, names: ['A', 'B', 'C'] }, { type: 'PythonCodeTool', count: 2, names: [] }]
 *    → 'Exported without 3 agents (A, B, C) and 2 Python tools. You do not have permission to export these. Re-assign them after import.'
 *  [{ type: 'Flow', count: 1, names: ['Payroll'] }], 'Session'
 *    → 'Exported without the sub-sessions of 1 flow (Payroll). You do not have permission to export this flow.'
 */
export function formatExportExclusionWarning(
    excluded: ExcludedExportEntity[],
    mainEntity?: TransferJobMainEntity
): string | null {
    if (excluded.length === 0) {
        return null;
    }
    if (mainEntity === 'Session') {
        const flowCount = excluded.reduce((sum, entry) => sum + entry.count, 0);
        const parts = excluded.map((entry) => formatEntry(entry, SESSION_EXPORT_FLOW_LABEL));
        const flows = flowCount === 1 ? 'this flow' : 'these flows';
        return `Exported without the sub-sessions of ${joinParts(parts)}. You do not have permission to export ${flows}.`;
    }
    const parts = excluded.map((entry) => formatEntry(entry, ENTITY_LABELS[entry.type] ?? UNKNOWN_ENTITY_LABEL));
    return `Exported without ${joinParts(parts)}. You do not have permission to export these. Re-assign them after import.`;
}

export function showExportExclusionWarning(
    toastService: ToastService,
    excluded: ExcludedExportEntity[],
    mainEntity?: TransferJobMainEntity,
    position?: ToastPosition
): void {
    const warning = formatExportExclusionWarning(excluded, mainEntity);
    if (warning) {
        toastService.warning(warning, EXPORT_WARNING_DURATION_MS, position);
    }
}

/**
 * Groups the per-item exclusions an export job reports into one entry per type, in the order
 * the types first appear. An item the user cannot open (`entity_id` null) is named too.
 *
 *  [{ entity_type: 'Flow', entity_id: 4, name: 'Child' }, { entity_type: 'Flow', entity_id: null, name: 'Other' }]
 *    → [{ type: 'Flow', count: 2, names: ['Child', 'Other'] }]
 */
export function groupExcludedExportItems(items: ExcludedExportItem[]): ExcludedExportEntity[] {
    const byType = new Map<string, ExcludedExportEntity>();
    for (const item of items) {
        const entry = byType.get(item.entity_type) ?? { type: item.entity_type, count: 0, names: [] };
        entry.count += 1;
        if (item.name && entry.names.length < MAX_NAMES_PER_TYPE) {
            entry.names.push(item.name);
        }
        byType.set(item.entity_type, entry);
    }
    return [...byType.values()];
}

function formatEntry(entry: ExcludedExportEntity, label: { singular: string; plural: string }): string {
    const subject = `${entry.count} ${entry.count === 1 ? label.singular : label.plural}`;
    if (entry.names.length === 0) {
        return subject;
    }
    const remaining = entry.count - entry.names.length;
    const more = remaining > 0 ? ` +${remaining} more` : '';
    return `${subject} (${entry.names.join(', ')}${more})`;
}

function joinParts(parts: string[]): string {
    if (parts.length === 1) {
        return parts[0];
    }
    return `${parts.slice(0, -1).join(', ')} and ${parts[parts.length - 1]}`;
}
