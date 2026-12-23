import { CdkTrapFocus } from '@angular/cdk/a11y';
import { Dialog } from '@angular/cdk/dialog';
import { OverlayModule } from '@angular/cdk/overlay';
import { Component, computed, DestroyRef, inject, OnInit, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { MatTooltip } from '@angular/material/tooltip';
import { Router } from '@angular/router';
import {
    AppSvgIconComponent,
    dialogShellConfig,
    FetchErrorStateComponent,
    LabelSidebarComponent,
    LoadingSpinnerComponent,
    SidebarSlideComponent,
    SidebarToggleButtonComponent,
} from '@shared/components';
import { LABELS_STORE } from '@shared/services';

import { ExampleFlowCardComponent } from '../../../../components/example-flow-card/example-flow-card.component';
import {
    SaveExampleAsFlowDialogComponent,
    SaveExampleAsFlowDialogData,
} from '../../../../components/save-example-as-flow-dialog/save-example-as-flow-dialog.component';
import { ExampleFlowListItem } from '../../../../models/example-flow.model';
import { ExampleFlowLabelsStorageService } from '../../../../services/example-flow-labels-storage.service';
import { ExampleFlowsStorageService } from '../../../../services/example-flows-storage.service';
import { FlowsStorageService } from '../../../../services/flows-storage.service';

type TemplatesSortOrder = 'catalog' | 'name';

const SORT_OPTIONS: readonly { value: TemplatesSortOrder; label: string }[] = [
    { value: 'catalog', label: 'Catalog order' },
    { value: 'name', label: 'Name A–Z' },
];

@Component({
    selector: 'app-flow-templates',
    imports: [
        OverlayModule,
        CdkTrapFocus,
        MatTooltip,
        AppSvgIconComponent,
        LabelSidebarComponent,
        SidebarSlideComponent,
        SidebarToggleButtonComponent,
        LoadingSpinnerComponent,
        FetchErrorStateComponent,
        ExampleFlowCardComponent,
    ],
    templateUrl: './flow-templates.component.html',
    styleUrls: ['./flow-templates.component.scss'],
    providers: [{ provide: LABELS_STORE, useExisting: ExampleFlowLabelsStorageService }],
})
export class FlowTemplatesComponent implements OnInit {
    protected readonly showSidebar = signal(true);
    protected readonly sortMenuOpen = signal(false);
    protected readonly sortOrder = signal<TemplatesSortOrder>('catalog');
    protected readonly loadFailed = signal(false);

    protected readonly examples = computed(() => this.examplesStorage.examples());
    protected readonly isLoaded = computed(() => this.examplesStorage.isLoaded());
    protected readonly activeLabelFilter = computed(() => this.labelsStorage.activeLabelFilter());
    protected readonly activeLabelName = computed<string | null>(() => {
        const filter = this.activeLabelFilter();
        if (filter === 'all') return null;
        if (filter === 'unlabeled') return 'Unlabeled';
        return this.labelsStorage.labels().find((label) => label.id === filter)?.name ?? null;
    });
    protected readonly sortTriggerLabel = computed(() => {
        const order = this.sortOrder();
        if (order === 'catalog') return 'Sort';
        return SORT_OPTIONS.find((option) => option.value === order)?.label ?? 'Sort';
    });
    protected readonly visibleExamples = computed<ExampleFlowListItem[]>(() => {
        const term = this.flowsStorage.filter().searchTerm.trim().toLowerCase();
        const labelFilter = this.activeLabelFilter();
        const matching = this.examples().filter(
            (example) => matchesLabel(example, labelFilter) && example.name.toLowerCase().includes(term)
        );
        return this.sortOrder() === 'name'
            ? [...matching].sort((first, second) => first.name.localeCompare(second.name))
            : matching;
    });

    protected readonly sortOptions = SORT_OPTIONS;

    private readonly examplesStorage = inject(ExampleFlowsStorageService);
    private readonly labelsStorage = inject(ExampleFlowLabelsStorageService);
    private readonly flowsStorage = inject(FlowsStorageService);
    private readonly dialog = inject(Dialog);
    private readonly router = inject(Router);
    private readonly destroyRef = inject(DestroyRef);

    ngOnInit(): void {
        this.loadExamples();
        // The cards' chips need the labels even while the sidebar is closed.
        this.labelsStorage.loadLabels().pipe(takeUntilDestroyed(this.destroyRef)).subscribe();
    }

    protected loadExamples(): void {
        this.loadFailed.set(false);
        this.examplesStorage
            .loadExamples()
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({ error: () => this.loadFailed.set(true) });
    }

    protected selectAllLabels(): void {
        this.labelsStorage.setActiveLabelFilter('all');
    }

    protected selectSort(order: TemplatesSortOrder): void {
        this.sortOrder.set(order);
        this.sortMenuOpen.set(false);
    }

    protected openExample(example: ExampleFlowListItem): void {
        this.router.navigate(['/flows/templates', example.slug]);
    }

    protected saveAsFlow(example: ExampleFlowListItem): void {
        this.dialog.open(
            SaveExampleAsFlowDialogComponent,
            dialogShellConfig({ data: { slug: example.slug } satisfies SaveExampleAsFlowDialogData })
        );
    }
}

function matchesLabel(example: ExampleFlowListItem, filter: 'all' | 'unlabeled' | number): boolean {
    if (filter === 'all') return true;
    if (filter === 'unlabeled') return example.label_ids.length === 0;
    return example.label_ids.includes(filter);
}
