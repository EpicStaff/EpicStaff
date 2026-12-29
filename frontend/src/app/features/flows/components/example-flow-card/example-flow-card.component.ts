import { Component, computed, inject, input, output } from '@angular/core';
import { MatTooltip } from '@angular/material/tooltip';
import { ButtonComponent } from '@shared/components';
import { TooltipOnOverflowDirective } from '@shared/directives';
import { getLabelColorOption } from '@shared/models';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ExampleFlowListItem } from '../../models/example-flow.model';
import { ExampleFlowLabelsStorageService } from '../../services/example-flow-labels-storage.service';
import { exampleSaveRefusal } from '../../utils/example-save-refusal.util';

interface LabelChip {
    id: number;
    name: string;
    background: string;
    color: string;
}

@Component({
    selector: 'app-example-flow-card',
    imports: [ButtonComponent, MatTooltip, TooltipOnOverflowDirective],
    templateUrl: './example-flow-card.component.html',
    styleUrls: ['./example-flow-card.component.scss'],
})
export class ExampleFlowCardComponent {
    readonly example = input.required<ExampleFlowListItem>();
    readonly opened = output<void>();
    readonly saveAsFlow = output<void>();

    protected readonly labelChips = computed<LabelChip[]>(() => {
        const labelIds = this.example().label_ids;
        return this.labelsStorage
            .labels()
            .filter((label) => labelIds.includes(label.id))
            .map((label) => {
                const option = getLabelColorOption(label.metadata.color);
                return { id: label.id, name: label.name, background: option.chipBg, color: option.chipColor };
            });
    });
    protected readonly saveRefusal = computed(() => exampleSaveRefusal(this.permissions, this.example()));

    private readonly labelsStorage = inject(ExampleFlowLabelsStorageService);
    private readonly permissions = inject(PermissionsService);

    protected onSaveAsFlow(event: MouseEvent): void {
        // The button is not a way into the canvas.
        event.stopPropagation();
        if (this.saveRefusal() !== null) return;
        this.saveAsFlow.emit();
    }
}
