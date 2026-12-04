import { ChangeDetectionStrategy, Component, DestroyRef, inject, OnInit } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { LlmConfigStorageService } from '@shared/services';
import { catchError, EMPTY, forkJoin } from 'rxjs';

import { ToastService } from '../../../../services/notifications';
import { DEFAULT_LLMS_CARDS } from '../../constants/default-llms-cards.constant';
import { DefaultLlmsCard } from '../../interfaces/default-llms-card.interface';
import { UpdateDefaultModelsRequest } from '../../models/default-models.model';
import { DefaultModelsStorageService } from '../../services/default-models-storage.service';
import { DefaultLlmsCardComponent } from '../default-llms-card/default-llms-card.component';

/** The body of the AI Models page's Default Models section: one grid of the role cards. */
@Component({
    selector: 'app-default-llms-section',
    imports: [DefaultLlmsCardComponent],
    templateUrl: './default-llms-section.component.html',
    styleUrls: ['./default-llms-section.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class DefaultLlmsSectionComponent implements OnInit {
    private readonly llmConfigStorageService = inject(LlmConfigStorageService);
    private readonly defaultModelsStorageService = inject(DefaultModelsStorageService);
    private readonly destroyRef = inject(DestroyRef);
    private readonly toast = inject(ToastService);

    public readonly cards = DEFAULT_LLMS_CARDS;
    public readonly defaultModels = this.defaultModelsStorageService.defaultModels;

    ngOnInit(): void {
        forkJoin([this.llmConfigStorageService.getAllConfigs(), this.defaultModelsStorageService.loadDefaultModels()])
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe();
    }

    public getSelectedConfigId(card: DefaultLlmsCard): number | null {
        const models = this.defaultModels();
        if (!models) return null;
        return models[card.field];
    }

    public onModelSelected(event: { cardId: string; configId: number | null }): void {
        const field = this.findCardField(event.cardId);
        if (!field) return;

        const data: UpdateDefaultModelsRequest = { [field]: event.configId };

        this.defaultModelsStorageService
            .updateDefaultModels(data)
            .pipe(
                takeUntilDestroyed(this.destroyRef),
                catchError(() => {
                    this.toast.error('Failed to update default model.');
                    return EMPTY;
                })
            )
            .subscribe();
    }

    private findCardField(cardId: string): string | null {
        return this.cards.find((card) => card.id === cardId)?.field ?? null;
    }
}
