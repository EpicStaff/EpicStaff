import { Dialog } from '@angular/cdk/dialog';
import {
    ChangeDetectionStrategy,
    Component,
    computed,
    ElementRef,
    inject,
    input,
    output,
    viewChild,
} from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatTooltipModule } from '@angular/material/tooltip';
import {
    AppSvgIconComponent,
    dialogShellConfig,
    LlmModelSelectorComponent,
    ModelConfigDialogComponent,
    ModelConfigDialogData,
    ModelSelectorKind,
} from '@shared/components';
import { HasPermissionDirective } from '@shared/directives';
import { ActionCode, LlmConfigSelection, ModelTypes, ResourceCode } from '@shared/models';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { DefaultLlmsCard, DefaultLlmsCardConfigType } from '../../interfaces/default-llms-card.interface';

/** The kind of config each card type picks from and creates; the model selector and the config dialog share it. */
const MODEL_CONFIG_KINDS: Record<DefaultLlmsCardConfigType, ModelSelectorKind> = {
    [ModelTypes.LLM]: 'llm',
    [ModelTypes.EMBEDDING]: 'embedding',
};

@Component({
    selector: 'app-default-llms-card',
    imports: [AppSvgIconComponent, LlmModelSelectorComponent, FormsModule, MatTooltipModule, HasPermissionDirective],
    templateUrl: './default-llms-card.component.html',
    styleUrls: ['./default-llms-card.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class DefaultLlmsCardComponent {
    public readonly card = input.required<DefaultLlmsCard>();
    public readonly selectedConfigId = input<number | null>(null);
    public readonly modelSelected = output<{ cardId: string; configId: number | null }>();

    private readonly addButton = viewChild<ElementRef<HTMLButtonElement>>('addButton');

    /** Names the card's select: the card title is its label. */
    protected readonly titleId = computed(() => `default-llms-card-title-${this.card().id}`);
    protected readonly modelKind = computed<ModelSelectorKind>(() => MODEL_CONFIG_KINDS[this.card().configType]);

    protected readonly permissionService = inject(PermissionsService);
    private readonly dialog = inject(Dialog);

    /** The selector's own Clear emits null too, so both ways of clearing save the same. */
    public selectConfig(selection: LlmConfigSelection): void {
        // No "Use Default" option is offered here, so the selection is a config id or null.
        const configId = typeof selection === 'number' ? selection : null;
        this.modelSelected.emit({ cardId: this.card().id, configId });
    }

    public onResetConfig(): void {
        this.modelSelected.emit({ cardId: this.card().id, configId: null });
        this.addButton()?.nativeElement.focus();
    }

    public onAddModel(): void {
        const data: ModelConfigDialogData = { kind: this.modelKind() };
        this.dialog.open(ModelConfigDialogComponent, dialogShellConfig({ autoFocus: false, data }));
    }

    protected readonly ResourceCode = ResourceCode;
    protected readonly ActionCode = ActionCode;
}
