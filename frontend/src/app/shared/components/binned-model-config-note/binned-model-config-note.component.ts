import { Component, computed, inject, input } from '@angular/core';

import {
    BinnedModelConfigKind,
    BinnedModelConfigsService,
} from '../../services/binned-model-configs/binned-model-configs.service';
import { WarningNoteComponent } from '../warning-note/warning-note.component';

/**
 * Says, under a model configuration picker, that the selected one is in the recycle bin and how to fix it. The names
 * have to be loaded by the picker (`BinnedModelConfigsService.load`).
 */
@Component({
    selector: 'app-binned-model-config-note',
    imports: [WarningNoteComponent],
    templateUrl: './binned-model-config-note.component.html',
    styleUrls: ['./binned-model-config-note.component.scss'],
})
export class BinnedModelConfigNoteComponent {
    readonly kind = input.required<BinnedModelConfigKind>();
    readonly configId = input<number | null | undefined>(null);
    /** `configId` is the organization's default, which the field follows. */
    readonly isDefault = input<boolean>(false);
    /** Read-only viewers can't restore or pick, so they only get the first sentence. */
    readonly readonly = input<boolean>(false);

    protected readonly isBinned = computed(
        () => this.binnedModelConfigsService.nameOf(this.kind(), this.configId()) !== null
    );

    private readonly binnedModelConfigsService = inject(BinnedModelConfigsService);
}
