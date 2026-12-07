import { HttpErrorResponse } from '@angular/common/http';
import { ChangeDetectionStrategy, Component, computed, DestroyRef, inject, OnInit, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { FormBuilder, ReactiveFormsModule, Validators } from '@angular/forms';
import { Router } from '@angular/router';
import {
    ButtonComponent,
    ConfirmationDialogData,
    ConfirmationDialogService,
    CustomInputComponent,
    ErrorBannerComponent,
    HelpTooltipComponent,
    SelectComponent,
    SelectItem,
} from '@shared/components';
import { LLMProvider, ModelTypes } from '@shared/models';
import {
    DefaultModelsStorageService,
    EmbeddingConfigStorageService,
    LlmConfigStorageService,
    LlmProvidersStorageService,
    RealtimeConfigStorageService,
    TranscriptionConfigStorageService,
} from '@shared/services';
import { extractHttpErrorMessage, getProviderIconPath, isClientError } from '@shared/utils';
import { EMPTY, filter, finalize, forkJoin, Observable, of } from 'rxjs';
import { catchError, map, switchMap, tap } from 'rxjs/operators';

import { AI_MODELS_DEFAULTS_FRAGMENT, SETTINGS_AI_MODELS_URL } from '../../../../core/guards/settings.guard';
import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ToastService } from '../../../../services/notifications';
import { QUICK_START_TOUR_ANCHORS, QuickStartResultStatus } from '../../../quick-start-tour/quick-start-tour-anchors';
import { CreateQuickstartRequest } from '../../models/quickstart.model';
import { ElevenLabsRealtimeConfigStorageService } from '../../services/llms/elevenlabs-realtime-config-storage.service';
import { GeminiRealtimeConfigStorageService } from '../../services/llms/gemini-realtime-config-storage.service';
import { OpenAIRealtimeConfigStorageService } from '../../services/llms/openai-realtime-config-storage.service';
import { QuickstartService } from '../../services/quickstart.service';

@Component({
    selector: 'app-quickstart-section',
    imports: [
        ReactiveFormsModule,
        CustomInputComponent,
        ButtonComponent,
        ErrorBannerComponent,
        HelpTooltipComponent,
        SelectComponent,
    ],
    templateUrl: './quickstart-section.component.html',
    styleUrls: ['./quickstart-section.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class QuickstartSectionComponent implements OnInit {
    private readonly fb = inject(FormBuilder);
    private readonly confirmation = inject(ConfirmationDialogService);
    private readonly providersStorageService = inject(LlmProvidersStorageService);
    private readonly llmConfigStorageService = inject(LlmConfigStorageService);
    private readonly embeddingConfigStorageService = inject(EmbeddingConfigStorageService);
    private readonly realtimeConfigStorageService = inject(RealtimeConfigStorageService);
    private readonly transcriptionConfigStorageService = inject(TranscriptionConfigStorageService);
    private readonly openaiRealtimeStorage = inject(OpenAIRealtimeConfigStorageService);
    private readonly geminiRealtimeStorage = inject(GeminiRealtimeConfigStorageService);
    private readonly elevenLabsRealtimeStorage = inject(ElevenLabsRealtimeConfigStorageService);
    private readonly quickstartService = inject(QuickstartService);
    private readonly defaultModelsStorageService = inject(DefaultModelsStorageService);
    private readonly destroyRef = inject(DestroyRef);
    private readonly toast = inject(ToastService);
    private readonly permissionService = inject(PermissionsService);
    private readonly router = inject(Router);

    public readonly quickStartForm = this.fb.group({
        apiKey: ['', [Validators.required]],
        provider: this.fb.control<string | null>(null, Validators.required),
    });

    public readonly quickstartCards = {
        activated: {
            title: 'Quickstart successfully activated',
            showIcon: true,
            text1: `Your Quick Start provider has been applied to recommended default LLMs.`,
            text2: `To ensure optimal performance, please review and assign models for the remaining tasks.`,
            actionText: 'Review default models',
            requiresApplyPermission: false,
            action: () => this.onReviewDefaults(),
        },
        updated: {
            title: 'Update default models?',
            showIcon: false,
            text1: `Would you like to use it as the default model across all supported tasks?`,
            text2: `This will replace the currently assigned default models.`,
            actionText: 'Update default models',
            requiresApplyPermission: true,
            action: () => this.onUpdateDefaults(),
        },
        synced: {
            title: 'Default models successfully updated',
            showIcon: true,
            text1: `Your new AI model has been successfully applied as the default across all supported tasks.`,
            text2: `You can review or adjust these assignments at any time.`,
            actionText: 'Review default models',
            requiresApplyPermission: false,
            action: () => this.onReviewDefaults(),
        },
    } as const;

    public isSaving = signal(false);
    /** Why the server refused an Activate or an Update default models; shown above the form. */
    public readonly errorMessage = signal<string | null>(null);
    public providers = signal<LLMProvider[]>([]);
    public quickstartStatus = signal<'activated' | 'updated' | 'synced' | null>(null);

    public providerItems = computed<SelectItem[]>(() => {
        return this.providers().map((provider) => ({
            name: provider.name.replace(/[_-]+/g, ' ').replace(/\b\w/g, (char) => char.toUpperCase()),
            value: provider.name,
            icon: getProviderIconPath(provider.name),
        }));
    });

    protected readonly canApplyQuickstart = computed<boolean>(() => this.permissionService.canApplyQuickstart());
    /**
     * Set only by a successful Activate on this visit to the tab (the component is created per route activation);
     * exposes the result card to the Quick Start tour.
     */
    protected readonly hasActivatedInThisVisit = signal(false);
    protected readonly tourAnchors = QUICK_START_TOUR_ANCHORS;
    /**
     * The tour's status attribute on the result card, set only after a successful Activate. A repeated activation
     * that left every default synced reads to the tour as 'activated': nothing is left to apply.
     */
    protected readonly tourResultStatus = computed<QuickStartResultStatus | null>(() => {
        if (!this.hasActivatedInThisVisit()) return null;
        const status = this.quickstartStatus();
        if (status === 'synced') return 'activated';
        return status;
    });

    protected readonly canRunActiveCardAction = computed<boolean>(() => {
        const status = this.quickstartStatus();
        return !status || !this.quickstartCards[status].requiresApplyPermission || this.canApplyQuickstart();
    });

    get activeCard() {
        const status = this.quickstartStatus();
        return status ? this.quickstartCards[status] : null;
    }

    public ngOnInit(): void {
        this.loadData();
    }

    private loadData(): void {
        forkJoin({
            providers: this.providersStorageService.getProvidersByType(ModelTypes.LLM),
            config: this.quickstartService.getQuickstart(),
        })
            .pipe(
                takeUntilDestroyed(this.destroyRef),
                tap(({ config }) => {
                    if (config.last_config) {
                        this.quickstartStatus.set(config.is_synced ? 'synced' : 'updated');
                    }
                }),
                map(({ providers, config }) => {
                    const providersMap = new Map(providers.map((p) => [p.name, p]));

                    return config.supported_providers
                        .map((name) => providersMap.get(name))
                        .filter((p): p is LLMProvider => !!p);
                }),
                tap((filteredProviders) => this.providers.set(filteredProviders)),
                catchError((error) => {
                    console.error('[Quickstart] Error loading data:', error);
                    this.providers.set([]);
                    return of([]);
                })
            )
            .subscribe();
    }

    public onQuickStart(): void {
        const { apiKey, provider } = this.quickStartForm.value;

        if (!apiKey || !provider) return;

        const data: CreateQuickstartRequest = {
            api_key: apiKey,
            provider,
        };

        this.isSaving.set(true);
        this.errorMessage.set(null);
        const isFirstActivation = this.quickstartStatus() === null;
        let isQuickstartCreated = false;

        this.quickstartService
            .createQuickstart(data)
            .pipe(
                tap(() => (isQuickstartCreated = true)),
                // Every activation fills only the defaults nobody has chosen yet; replacing the chosen ones is left
                // to "Update default models".
                switchMap(() => this.quickstartService.applyQuickstart({ overwrite: false })),
                tap((models) => this.defaultModelsStorageService.updateModelsInStorage(models)),
                switchMap(() => this.loadResultAfterActivation(isFirstActivation)),
                tap((status) => {
                    this.onReset();
                    this.quickstartStatus.set(status);
                    this.hasActivatedInThisVisit.set(true);
                    this.toast.success(isFirstActivation ? 'Quickstart created successfully.' : 'Quickstart updated.');
                }),
                catchError((error: HttpErrorResponse) => {
                    console.error(error);
                    // The configs may have been created even though the apply failed; read the defaults again.
                    this.defaultModelsStorageService.markDefaultModelsOutdated();
                    // The server now keeps the new provider as its quickstart, so an earlier result card would describe
                    // the previous one; offer to apply the new one instead, as the tab shows it on its next visit.
                    if (isQuickstartCreated) this.quickstartStatus.set('updated');
                    this.showError(error, 'Failed to create/apply quickstart.');
                    return EMPTY;
                }),
                finalize(() => {
                    this.llmConfigStorageService
                        .getAllConfigs(true)
                        .pipe(takeUntilDestroyed(this.destroyRef))
                        .subscribe();
                    this.embeddingConfigStorageService
                        .getAllConfigs(true)
                        .pipe(takeUntilDestroyed(this.destroyRef))
                        .subscribe();
                    this.realtimeConfigStorageService
                        .getAllConfigs(true)
                        .pipe(takeUntilDestroyed(this.destroyRef))
                        .subscribe();
                    this.transcriptionConfigStorageService
                        .getAllConfigs(true)
                        .pipe(takeUntilDestroyed(this.destroyRef))
                        .subscribe();
                    this.openaiRealtimeStorage
                        .getAllConfigs(true)
                        .pipe(takeUntilDestroyed(this.destroyRef))
                        .subscribe();
                    this.geminiRealtimeStorage
                        .getAllConfigs(true)
                        .pipe(takeUntilDestroyed(this.destroyRef))
                        .subscribe();
                    this.elevenLabsRealtimeStorage
                        .getAllConfigs(true)
                        .pipe(takeUntilDestroyed(this.destroyRef))
                        .subscribe();
                    this.isSaving.set(false);
                }),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe();
    }

    public onReset(): void {
        this.quickStartForm.reset({ apiKey: '' });
    }

    public getProviderIcon(provider: LLMProvider | null): string {
        return getProviderIconPath(provider?.name || null);
    }

    public onReviewDefaults(): void {
        this.router.navigate([SETTINGS_AI_MODELS_URL], { fragment: AI_MODELS_DEFAULTS_FRAGMENT });
    }

    public onUpdateDefaults(): void {
        const data: ConfirmationDialogData = {
            title: 'Are you sure?',
            message: 'This will apply Quickstart as a default model for all default LLMs',
            type: 'info',
        };
        this.confirmation
            .confirm(data)
            .pipe(
                takeUntilDestroyed(this.destroyRef),
                filter((result) => result === true),
                tap(() => this.errorMessage.set(null)),
                switchMap(() => this.quickstartService.applyQuickstart({ overwrite: true })),
                tap((models) => {
                    this.defaultModelsStorageService.updateModelsInStorage(models);
                    this.quickstartStatus.set('synced');
                    this.toast.success('Models updated successfully.');
                }),
                catchError((error: HttpErrorResponse) => {
                    console.error(error);
                    this.showError(error, 'Failed to update default models.');
                    return EMPTY;
                })
            )
            .subscribe();
    }

    /**
     * The result card after an activation filled the empty defaults, read from the server: when every default the
     * quickstart fills now uses its configs, 'activated' on the first activation and 'synced' on a later one;
     * otherwise 'updated', which offers to replace the rest. If the server cannot be asked, 'updated' still offers the
     * replacement, which is harmless when everything is already synced.
     */
    private loadResultAfterActivation(isFirstActivation: boolean): Observable<'activated' | 'synced' | 'updated'> {
        return this.quickstartService.getQuickstart().pipe(
            map((config): 'activated' | 'synced' | 'updated' => {
                if (!config.is_synced) return 'updated';
                return isFirstActivation ? 'activated' : 'synced';
            }),
            catchError((error: unknown) => {
                console.error('[Quickstart] Error reading the sync state:', error);
                return of('updated' as const);
            })
        );
    }

    /**
     * A refusal of the request (4xx) goes to the banner in the server's words; anything else keeps a generic toast.
     * The quickstart endpoint answers its own refusals as `{detail: 'Error quickstart', error: <reason>}`, so the
     * reason is read from `error` before the generic extraction, which would show only the `detail`.
     */
    private showError(error: HttpErrorResponse, fallback: string): void {
        if (!isClientError(error)) {
            this.toast.error(fallback);
            return;
        }
        const reason: unknown = error.error?.error;
        this.errorMessage.set(typeof reason === 'string' && reason ? reason : extractHttpErrorMessage(error, fallback));
    }
}
