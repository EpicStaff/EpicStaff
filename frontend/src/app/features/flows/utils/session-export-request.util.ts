import { DateRangeFilter } from '@shared/models';

import { ExportFormat } from '../../../core/models/transfer-job.model';
import { ExportJobRequests, SessionExportFilters } from '../../../core/services/transfer-jobs.service';
import { DurationFilter, SessionRunType, TriggerType } from '../services/flows-sessions.service';

/** The filters of a sessions list that an export of every matching session can apply. */
export interface SessionListExportFilters {
    graphId?: number | null;
    graphNames?: string[] | null;
    /** Session statuses; none or empty for every status. */
    statuses?: string[] | null;
    triggerTypes?: TriggerType[] | null;
    runTypes?: SessionRunType[] | null;
    errorCauseOnly?: boolean;
    idSearch?: string | null;
    durationFilter?: DurationFilter | null;
    dateFilter?: DateRangeFilter | null;
}

export function sessionExportRequest(
    selectedIds: ReadonlySet<number>,
    filters: SessionListExportFilters,
    format: ExportFormat
): ExportJobRequests['sessions'] {
    if (selectedIds.size > 0) {
        return { ids: [...selectedIds], export_format: format };
    }
    const body: SessionExportFilters = {};
    if (filters.graphId != null) {
        body.graph_id = filters.graphId;
    } else if (filters.graphNames && filters.graphNames.length > 0) {
        body.graph_name = filters.graphNames;
    }
    if (filters.statuses && filters.statuses.length > 0) body.status = filters.statuses;
    if (filters.triggerTypes && filters.triggerTypes.length > 0) body.trigger_type = filters.triggerTypes;
    if (filters.runTypes && filters.runTypes.length > 0) {
        const isTestRun = runTypeFlag(filters.runTypes);
        if (isTestRun !== null) body.is_test_run = isTestRun;
    }
    if (filters.errorCauseOnly) body.is_error_cause = true;
    if (filters.idSearch) body.id_search = filters.idSearch;
    if (filters.dateFilter) {
        if (filters.dateFilter.after) body.created_at_after = filters.dateFilter.after;
        if (filters.dateFilter.before) body.created_at_before = filters.dateFilter.before;
    }
    if (filters.durationFilter) {
        applyDurationFields(body, filters.durationFilter);
    }
    return { ...body, export_format: format };
}

function runTypeFlag(runTypes: SessionRunType[]): boolean | null {
    const wantsTest = runTypes.includes('test');
    const wantsLive = runTypes.includes('live');
    if (wantsTest === wantsLive) return null;
    return wantsTest;
}

function applyDurationFields(body: SessionExportFilters, filter: DurationFilter): void {
    if (filter.operator === 'lessThan') {
        body.duration_lt = filter.value;
        return;
    }
    if (filter.operator === 'greaterThan') {
        body.duration_gt = filter.value;
        return;
    }
    if (filter.operator === 'equal') {
        body.duration_gte = filter.value;
        body.duration_lte = filter.value;
        return;
    }
    if (filter.operator === 'between') {
        body.duration_gte = filter.value;
        if (filter.value2 != null) body.duration_lte = filter.value2;
    }
}
