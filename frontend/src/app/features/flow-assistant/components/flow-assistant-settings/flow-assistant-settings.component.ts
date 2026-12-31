import {
    ChangeDetectionStrategy,
    Component,
    computed,
    DestroyRef,
    inject,
    OnInit,
    output,
    signal,
} from '@angular/core';
import { takeUntilDestroyed, toSignal } from '@angular/core/rxjs-interop';
import { FormControl, FormGroup, ReactiveFormsModule } from '@angular/forms';
import { MatTooltip } from '@angular/material/tooltip';
import { AppSvgIconComponent, BinnedModelConfigNoteComponent } from '@shared/components';
import { GetLlmConfigRequest, noDefaultConfigHint, useDefaultConfigLabel } from '@shared/models';
import { BinnedModelConfigsService, DefaultModelsStorageService, LlmConfigStorageService } from '@shared/services';
import { catchError, EMPTY } from 'rxjs';

import { FlowAssistantService } from '../../flow-assistant.service';

@Component({
    selector: 'app-flow-assistant-settings',
    imports: [ReactiveFormsModule, MatTooltip, AppSvgIconComponent, BinnedModelConfigNoteComponent],
    templateUrl: './flow-assistant-settings.component.html',
    styleUrls: ['./flow-assistant-settings.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class FlowAssistantSettingsComponent implements OnInit {
    // 1. Inputs / Outputs
    readonly closed = output<void>();

    // 3. Signals & Computed
    readonly llmConfigs = signal<GetLlmConfigRequest[]>([]);
    readonly isLoadingConfigs = signal(false);
    readonly isSaving = signal(false);

    readonly config = computed(() => this.assistantService.config());

    /** The organization's default Flow Assistant model, which a config left empty (`llm_config: null`) runs with. */
    protected readonly defaultConfigId = computed<number | null>(
        () => this.defaultModelsStorage.defaultModels()?.flow_assistant_llm_config ?? null
    );
    protected readonly isDefaultUnavailable = computed<boolean>(
        () => this.defaultModelsStorage.isDefaultModelsLoaded() && this.defaultConfigId() == null
    );
    /**
     * "Use Default" can't be picked while the organization has no default, or while it is in the recycle bin (the
     * server refuses both). A config saved that way keeps the option enabled, so the select still shows it as the value
     * (a select may skip a disabled option when it renders), and going back to what is saved changes nothing.
     */
    protected readonly isDefaultOptionDisabled = computed<boolean>(
        () =>
            (this.isDefaultUnavailable() || this.binnedLabelOf(this.defaultConfigId()) !== null) &&
            this.config()?.llm_config != null
    );
    protected readonly defaultOptionLabel = computed<string>(() => {
        const defaultId = this.defaultConfigId();
        const binnedLabel = this.binnedLabelOf(defaultId);
        if (binnedLabel) return useDefaultConfigLabel({ configName: binnedLabel });
        const defaultConfig = this.llmConfigs().find((config) => config.id === defaultId);
        return useDefaultConfigLabel({ modelName: defaultConfig?.model_name, configName: defaultConfig?.custom_name });
    });
    /** The save button's label, and its tooltip with it. */
    protected readonly saveLabel = computed(() => (this.isSaving() ? 'Saving…' : 'Save'));

    // 5. Public template-bound
    /** Shown under the select while the organization has no default Flow Assistant model. */
    protected readonly noDefaultHint = noDefaultConfigHint('Flow Assistant');
    readonly form = new FormGroup({
        llm_config: new FormControl<number | null>(null),
    });

    /** The model picked in the form; null while it follows the organization's default. */
    protected readonly selectedConfigId = toSignal(this.form.controls.llm_config.valueChanges, { initialValue: null });
    /** The picked model while it is in the recycle bin, where the list lacks it. */
    protected readonly binnedOptions = computed(() =>
        this.binnedLabelOf(this.selectedConfigId()) === null
            ? []
            : this.binnedModelConfigs.selectedItems('llm', this.selectedConfigId())
    );
    /** The config the assistant would run with while it is in the recycle bin; null otherwise. */
    protected readonly binnedConfigId = computed<number | null>(() => {
        const configId = this.selectedConfigId() ?? this.defaultConfigId();
        return this.binnedLabelOf(configId) === null ? null : configId;
    });

    // 6. Private fields
    private readonly assistantService = inject(FlowAssistantService);
    private readonly llmConfigStorage = inject(LlmConfigStorageService);
    private readonly defaultModelsStorage = inject(DefaultModelsStorageService);
    private readonly binnedModelConfigs = inject(BinnedModelConfigsService);
    private readonly destroyRef = inject(DestroyRef);

    ngOnInit(): void {
        this.loadLlmConfigs();
        this.binnedModelConfigs.load('llm').pipe(takeUntilDestroyed(this.destroyRef)).subscribe();
        // A failed load leaves the defaults unknown: "Use Default" stays usable and shows no hint.
        this.defaultModelsStorage
            .loadDefaultModels()
            .pipe(
                catchError(() => EMPTY),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe();

        const cfg = this.config();
        if (cfg) {
            this.form.patchValue({
                llm_config: cfg.llm_config,
            });
        }

        this.form.markAsPristine();
    }

    get isDirty(): boolean {
        return this.form.dirty;
    }

    save(): void {
        if (!this.isDirty || this.isSaving()) return;

        this.isSaving.set(true);
        const value = this.form.getRawValue();

        const graphId = this.assistantService.currentGraphId();
        if (!graphId) {
            this.isSaving.set(false);
            return;
        }

        this.assistantService.updateConfig({
            llm_config: value.llm_config ?? null,
        });

        this.form.markAsPristine();
        this.isSaving.set(false);
        this.closed.emit();
    }

    closePanel(): void {
        this.closed.emit();
    }

    /** A config in the live list is not binned, whatever the names say: they may have been loaded before a restore. */
    private binnedLabelOf(configId: number | null): string | null {
        if (this.llmConfigs().some((config) => config.id === configId)) return null;
        return this.binnedModelConfigs.labelOf('llm', configId);
    }

    private loadLlmConfigs(): void {
        this.isLoadingConfigs.set(true);
        this.llmConfigStorage
            .getAllConfigs()
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({
                next: (configs) => {
                    this.llmConfigs.set(configs);
                    this.isLoadingConfigs.set(false);
                },
                error: () => {
                    this.isLoadingConfigs.set(false);
                },
            });
    }
}
