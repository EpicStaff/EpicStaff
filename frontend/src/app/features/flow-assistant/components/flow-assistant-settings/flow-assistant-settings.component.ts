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
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { FormControl, FormGroup, ReactiveFormsModule } from '@angular/forms';
import { MatTooltip } from '@angular/material/tooltip';
import { AppSvgIconComponent } from '@shared/components';
import { GetLlmConfigRequest, noDefaultConfigHint, useDefaultConfigLabel } from '@shared/models';
import { DefaultModelsStorageService, LlmConfigStorageService } from '@shared/services';
import { catchError, EMPTY } from 'rxjs';

import { FlowAssistantService } from '../../flow-assistant.service';

@Component({
    selector: 'app-flow-assistant-settings',
    imports: [ReactiveFormsModule, MatTooltip, AppSvgIconComponent],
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
    private readonly defaultConfigId = computed<number | null>(
        () => this.defaultModelsStorage.defaultModels()?.flow_assistant_llm_config ?? null
    );
    protected readonly isDefaultUnavailable = computed<boolean>(
        () => this.defaultModelsStorage.isDefaultModelsLoaded() && this.defaultConfigId() == null
    );
    /**
     * "Use Default" can't be picked while the organization has no default. A config saved that way keeps the
     * option enabled, so the select still shows it as the value (a select may skip a disabled option when it renders),
     * and going back to what is saved changes nothing.
     */
    protected readonly isDefaultOptionDisabled = computed<boolean>(
        () => this.isDefaultUnavailable() && this.config()?.llm_config != null
    );
    protected readonly defaultOptionLabel = computed<string>(() => {
        const defaultId = this.defaultConfigId();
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

    // 6. Private fields
    private readonly assistantService = inject(FlowAssistantService);
    private readonly llmConfigStorage = inject(LlmConfigStorageService);
    private readonly defaultModelsStorage = inject(DefaultModelsStorageService);
    private readonly destroyRef = inject(DestroyRef);

    ngOnInit(): void {
        this.loadLlmConfigs();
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
