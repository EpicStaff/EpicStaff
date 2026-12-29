import { NgTemplateOutlet } from '@angular/common';
import { ChangeDetectionStrategy, Component, computed, inject, input, signal } from '@angular/core';
import { AppSvgIconComponent, GoToButtonComponent, StatusBadgeComponent } from '@shared/components';
import { NodeType } from '@shared/models';

import { EntityTypeResult, ImportResultItem } from '../../../../../../core/models/import-result.model';
import { PermissionsService } from '../../../../../../services/auth/permissions.service';
import { ConfigService } from '../../../../../../services/config';
import { CanFunction } from '../../../../../recycle-bin/models/recycle-bin.model';
import { recycleBinSearchUrl } from '../../../../../recycle-bin/utils/recycle-bin-link.util';
import { ENTITY_DISPLAY_FIELDS } from '../../constants/import-review.constants';
import { ReviewSessionStore } from '../../review-session.store';
import { getEntityTypeLabel, getGroupIconColor } from '../../utils/entity-icon.util';
import {
    isSecretInRecycleBin,
    SECRET_ENTITY_TYPE,
    SecretOutcomePill,
    secretOutcomePill,
} from '../../utils/review-secrets.util';
import { EntityFieldEntry, EntityFieldsListComponent } from '../entity-fields-list/entity-fields-list.component';
import { EntityIconComponent } from '../entity-icon/entity-icon.component';
import { FlowReviewNodesComponent } from '../flow-review-nodes/flow-review-nodes.component';
import { ReviewStatusBadgeComponent } from '../review-status-badge/review-status-badge.component';

type ItemStatus = 'created' | 'reused';

@Component({
    selector: 'app-entity-group',
    imports: [
        NgTemplateOutlet,
        AppSvgIconComponent,
        GoToButtonComponent,
        EntityIconComponent,
        ReviewStatusBadgeComponent,
        FlowReviewNodesComponent,
        EntityFieldsListComponent,
        StatusBadgeComponent,
    ],
    templateUrl: './entity-group.component.html',
    styleUrls: ['./entity-group.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class EntityGroupComponent {
    protected readonly store = inject(ReviewSessionStore);

    public readonly entityType = input.required<string>();
    public readonly result = input.required<EntityTypeResult>();
    public readonly isSingleGroup = input<boolean>(false);
    public readonly highlighted = input<boolean>(false);
    public readonly nodeTypeLabels = input.required<Partial<Record<NodeType, string>>>();

    /** Whether this group lists the secrets the reviewed code reads, each row with what the import will do with it. */
    protected readonly isSecretGroup = computed(() => this.entityType() === SECRET_ENTITY_TYPE);

    protected readonly getEntityTypeLabel = getEntityTypeLabel;
    protected readonly getGroupIconColor = getGroupIconColor;

    private readonly expandedItems = signal<Set<string>>(new Set());
    private readonly permissionsService = inject(PermissionsService);
    private readonly configService = inject(ConfigService);

    public isRowExpandable(item: ImportResultItem): boolean {
        if (this.entityType() !== 'Flow') return false;
        return this.store.hasReviewNodes(item.name) || this.hasExpandableFields(item);
    }

    public hasFlowReviewNodes(item: ImportResultItem): boolean {
        return this.entityType() === 'Flow' && this.store.hasReviewNodes(item.name);
    }

    public isRowClickable(item: ImportResultItem, position: number): boolean {
        return (
            this.isRowExpandable(item) ||
            this.store.hasPythonCode(this.entityType(), position) ||
            this.store.isMcpTool(this.entityType(), position) ||
            this.store.hasConfigDetails(this.entityType(), position)
        );
    }

    /** Enter and Space activate a focused row as they do a button (not when they come from the badge in it). */
    public onRowKeydown(event: KeyboardEvent, item: ImportResultItem, status: ItemStatus, position: number): void {
        if (!this.isRowClickable(item, position) || event.target !== event.currentTarget) return;
        if (event.key !== 'Enter' && event.key !== ' ') return;
        event.preventDefault();
        this.onRowClick(item, status, position);
    }

    public onRowClick(item: ImportResultItem, status: ItemStatus, position: number): void {
        if (this.isRowExpandable(item)) {
            this.toggleItem(status, item.id);
            return;
        }
        this.store.openEntityDetails(this.entityType(), position);
    }

    private itemKey(status: ItemStatus, id: number | string): string {
        return `${status}__${id}`;
    }

    public toggleItem(status: ItemStatus, id: number | string): void {
        const key = this.itemKey(status, id);
        const next = new Set(this.expandedItems());
        if (next.has(key)) {
            next.delete(key);
        } else {
            next.add(key);
        }
        this.expandedItems.set(next);
    }

    public isItemExpanded(status: ItemStatus, id: number | string): boolean {
        return this.expandedItems().has(this.itemKey(status, id));
    }

    public getEntityFields(item: ImportResultItem): EntityFieldEntry[] {
        const config = ENTITY_DISPLAY_FIELDS[this.entityType()] ?? [];
        return config
            .map(({ field, label }) => {
                const val = (item as unknown as Record<string, unknown>)[field];
                if (val === null || val === undefined || val === '') return null;
                const value = typeof val === 'boolean' ? (val ? 'Yes' : 'No') : String(val);
                return { label, value };
            })
            .filter((e): e is EntityFieldEntry => e !== null);
    }

    public hasExpandableFields(item: ImportResultItem): boolean {
        return this.getEntityFields(item).length > 0;
    }

    /** What the import will do with a secret, as a state pill; null outside the Secret group or when it is not known. */
    public secretOutcomePill(item: ImportResultItem): SecretOutcomePill | null {
        return this.isSecretGroup() ? secretOutcomePill(item.name, this.store.secretOutcomes()) : null;
    }

    /**
     * The Secrets tab of the recycle bin, searched to a secret the import leaves unbound because it sits there; null for
     * any other row or when the user may not see that tab. Reads the permissions signal, so it follows them as they load.
     */
    public secretRecycleBinUrl(item: ImportResultItem): string | null {
        if (!this.isSecretGroup() || !isSecretInRecycleBin(item.name, this.store.secretOutcomes())) return null;
        const can: CanFunction = (resource, action) => this.permissionsService.can(resource, action);
        return recycleBinSearchUrl('secret', item.name, can, this.configService.isRealtimeEnabled);
    }

    public toolTransport(item: ImportResultItem): string | null {
        const val = (item as unknown as Record<string, unknown>)['transport'];
        return typeof val === 'string' && val ? val : null;
    }
}
