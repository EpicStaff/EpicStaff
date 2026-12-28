import { Component, computed, inject } from '@angular/core';
import { ActionCode, ResourceCode } from '@shared/models';

import { PermissionsService } from '../../../../../../../../services/auth/permissions.service';
import { UsageBucket } from '../../../../../../../tools/models/tool-filter.model';
import {
    ExplorerFilterComponent,
    ExplorerFilterTab,
} from '../../../../../../components/labels/explorer-filter.component';
import {
    ExplorerToolsStore,
    TOOL_TYPE_OPTIONS,
    ToolTypeValue,
} from '../../../../../../services/explorer-tools-store.service';

/** The Tools page's Usage options (tools-filter-menu), with the same buckets. */
const USAGE_OPTIONS: { bucket: UsageBucket; label: string }[] = [
    { bucket: 'agent_surface', label: 'Used as Agent Tools' },
    { bucket: 'shared_surface', label: 'Used as Shared Tools' },
    { bucket: 'inline_surface', label: 'Used locally in Flows' },
];
const NOT_USED = 'unused';

/** The Tools section's filter: tabs Type (Custom Python, Built-in, MCP), Usage (the Tools page's) and Labels. */
@Component({
    selector: 'app-tools-filter',
    imports: [ExplorerFilterComponent],
    template: `<app-explorer-filter
        noun="tools"
        [scope]="tools.labels"
        [tabs]="tabs()"
        [canCreate]="canCreate()"
    />`,
})
export class ToolsFilterComponent {
    protected readonly tabs = computed<ExplorerFilterTab[]>(() => {
        const types = this.tools.typeFilter();
        const buckets = this.tools.usageBuckets();
        const unused = this.tools.unusedOnly();
        return [
            {
                id: 'type',
                label: 'Type',
                options: TOOL_TYPE_OPTIONS.map((option) => ({
                    value: option.value,
                    label: option.label,
                    checked: types.includes(option.value),
                })),
                activeCount: types.length,
                toggle: (value) => this.toggleType(value as ToolTypeValue),
                clear: () => this.tools.typeFilter.set([]),
            },
            {
                id: 'usage',
                label: 'Usage',
                options: [
                    ...USAGE_OPTIONS.map((option) => ({
                        value: option.bucket,
                        label: option.label,
                        checked: buckets.includes(option.bucket),
                    })),
                    { value: NOT_USED, label: 'Not Used', checked: unused },
                ],
                activeCount: buckets.length + (unused ? 1 : 0),
                toggle: (value) => (value === NOT_USED ? this.toggleUnused() : this.toggleBucket(value as UsageBucket)),
                clear: () => {
                    this.tools.usageBuckets.set([]);
                    this.tools.unusedOnly.set(false);
                },
            },
        ];
    });
    protected readonly canCreate = computed<boolean>(
        () => !this.tools.readOnly() && this.permissions.can(ResourceCode.Tools, ActionCode.Update)
    );

    protected readonly tools = inject(ExplorerToolsStore);
    private readonly permissions = inject(PermissionsService);

    private toggleType(value: ToolTypeValue): void {
        this.tools.typeFilter.update((values) =>
            values.includes(value) ? values.filter((item) => item !== value) : [...values, value]
        );
    }

    /** As on the Tools page: a usage bucket and "Not Used" exclude each other. */
    private toggleBucket(bucket: UsageBucket): void {
        this.tools.usageBuckets.update((buckets) =>
            buckets.includes(bucket) ? buckets.filter((item) => item !== bucket) : [...buckets, bucket]
        );
        if (this.tools.usageBuckets().length > 0) this.tools.unusedOnly.set(false);
    }

    private toggleUnused(): void {
        const next = !this.tools.unusedOnly();
        this.tools.unusedOnly.set(next);
        if (next) this.tools.usageBuckets.set([]);
    }
}
