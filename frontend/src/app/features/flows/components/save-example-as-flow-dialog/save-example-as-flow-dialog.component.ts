import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { HttpErrorResponse } from '@angular/common/http';
import { Component, computed, DestroyRef, inject, OnInit, signal } from '@angular/core';
import { takeUntilDestroyed, toSignal } from '@angular/core/rxjs-interop';
import { FormControl, FormsModule, ReactiveFormsModule, Validators } from '@angular/forms';
import { MatTooltip } from '@angular/material/tooltip';
import { Router, RouterLink } from '@angular/router';
import {
    AppSvgIconComponent,
    ButtonComponent,
    ErrorBannerComponent,
    HintMessageComponent,
    LabelDropdownComponent,
    LlmModelSelectorComponent,
    SelectComponent,
    SelectItem,
    ValidationErrorsComponent,
} from '@shared/components';
import { EnterSubmitDirective } from '@shared/directives';
import { notWhitespaceValidator } from '@shared/form-validators';
import { DefaultConfigOption, HttpStatus, LlmConfigSelection, USE_DEFAULT_CONFIG } from '@shared/models';
import { LABELS_STORE } from '@shared/services';
import { extractServerMessage, httpFailureReason } from '@shared/utils';
import { catchError, finalize, forkJoin, Observable, of } from 'rxjs';

import { ActiveOrgService } from '../../../../services/auth/active-org.service';
import { ProfileService } from '../../../../services/auth/profile.service';
import { ToastService } from '../../../../services/notifications';
import {
    ExampleFlowDetail,
    ExampleFlowSaveOptions,
    ExampleKnowledgeChoice,
    ExampleKnowledgeSlot,
    ExampleLlmSlot,
    ExampleLlmSlotKind,
    ExampleModelChoice,
    ExampleRagType,
    SaveExampleAsFlowRequest,
    SaveExampleAsFlowResponse,
} from '../../models/example-flow.model';
import { ExampleFlowsApiService } from '../../services/example-flows-api.service';
import { LabelsStorageService } from '../../services/labels-storage.service';

export interface SaveExampleAsFlowDialogData {
    slug: string;
}

interface LlmSlotRow {
    slot: ExampleLlmSlot;
    kindLabel: string;
    defaultOption: DefaultConfigOption;
    choice: ExampleModelChoice | null;
}

interface KnowledgeSlotRow {
    slot: ExampleKnowledgeSlot;
    ragLabel: string;
    items: SelectItem<ExampleKnowledgeChoice>[];
    choice: ExampleKnowledgeChoice | null;
}

const NAME_MAX_LENGTH = 255;
const NO_DEFAULT_HINT = 'No default model is ready to use. Set one in Settings > AI Models.';
const CHOICE_REMOVED_MESSAGE = 'Something you picked is no longer available. The lists were refreshed.';
const SAVE_FAILED_MESSAGE = 'Could not save the flow. Try again.';
const ENVIRONMENT_NOTE = 'The first run may take longer while its virtual environment is prepared.';
const SLOT_KIND_LABELS: Record<ExampleLlmSlotKind, string> = {
    agent: 'Agent',
    cdt: 'Classification Decision Table',
};
const RAG_TYPE_LABELS: Record<ExampleRagType, string> = { naive: 'Naive RAG', graph: 'Graph RAG' };

@Component({
    selector: 'app-save-example-as-flow-dialog',
    imports: [
        ReactiveFormsModule,
        FormsModule,
        RouterLink,
        MatTooltip,
        AppSvgIconComponent,
        ButtonComponent,
        ErrorBannerComponent,
        HintMessageComponent,
        LabelDropdownComponent,
        LlmModelSelectorComponent,
        SelectComponent,
        ValidationErrorsComponent,
        EnterSubmitDirective,
    ],
    templateUrl: './save-example-as-flow-dialog.component.html',
    styleUrls: ['./save-example-as-flow-dialog.component.scss'],
    // The organization's own flow labels, whoever opens it: the Templates tab's injector holds the catalog's labels.
    providers: [{ provide: LABELS_STORE, useExisting: LabelsStorageService }],
})
export class SaveExampleAsFlowDialogComponent implements OnInit {
    // Declared first: the name's status signal below reads it.
    protected readonly nameControl = new FormControl('', {
        nonNullable: true,
        validators: [Validators.required, notWhitespaceValidator(), Validators.maxLength(NAME_MAX_LENGTH)],
    });

    protected readonly example = signal<ExampleFlowDetail | null>(null);
    protected readonly options = signal<ExampleFlowSaveOptions | null>(null);
    protected readonly labelIds = signal<number[]>([]);
    protected readonly sharedChoice = signal<LlmConfigSelection>(null);
    protected readonly slotOverrides = signal<Record<string, ExampleModelChoice>>({});
    protected readonly knowledgeChoices = signal<Record<string, ExampleKnowledgeChoice | null>>({});
    protected readonly showSlots = signal(false);
    protected readonly isLoadingOptions = signal(true);
    protected readonly isSaving = signal(false);
    private readonly loadError = signal<string | null>(null);
    private readonly optionsError = signal<string | null>(null);
    private readonly saveError = signal<string | null>(null);
    private readonly nameStatus = toSignal(this.nameControl.statusChanges, { initialValue: this.nameControl.status });

    protected readonly banner = computed(() => this.loadError() ?? this.saveError() ?? this.optionsError());
    protected readonly organizationName = computed(() => {
        const orgId = this.activeOrg.activeOrgId();
        const membership = this.profile
            .currentUserSignal()
            ?.memberships.find((candidate) => candidate.organization.id === orgId);
        return membership?.organization.name ?? null;
    });
    protected readonly llmSlots = computed(() => this.example()?.requirements.llm_slots ?? []);
    // configId null: a role the example uses has no usable default; undefined: the roles' defaults differ.
    protected readonly sharedDefaultOption = computed<DefaultConfigOption>(() => {
        const defaults = this.options()?.default_llm_config_ids;
        const ids = [...new Set(this.llmSlots().map((slot) => (defaults ? defaults[slot.kind] : undefined)))];
        const configId = ids.includes(null) ? null : ids.length === 1 ? ids[0] : undefined;
        return { configId, unavailableHint: NO_DEFAULT_HINT };
    });
    protected readonly slotRows = computed<LlmSlotRow[]>(() => {
        const defaults = this.options()?.default_llm_config_ids;
        const overrides = this.slotOverrides();
        return this.llmSlots().map((slot) => ({
            slot,
            kindLabel: SLOT_KIND_LABELS[slot.kind],
            defaultOption: { configId: defaults?.[slot.kind], unavailableHint: NO_DEFAULT_HINT },
            choice: overrides[slot.key] ?? null,
        }));
    });
    protected readonly knowledgeRows = computed<KnowledgeSlotRow[]>(() => {
        const candidates = this.options()?.knowledge ?? {};
        const choices = this.knowledgeChoices();
        return (this.example()?.requirements.knowledge_slots ?? []).map((slot) => ({
            slot,
            ragLabel: RAG_TYPE_LABELS[slot.rag_type],
            items: (candidates[slot.key] ?? []).map((candidate) => ({
                name: `${candidate.collection_name} · ${candidate.embedder_name}`,
                value: toKnowledgeChoice(candidate),
            })),
            choice: choices[slot.key] ?? null,
        }));
    });
    /** "AI model for all agents" is needed while a slot follows it, having no choice of its own. */
    protected readonly isSharedChoiceRequired = computed(() => {
        const overrides = this.slotOverrides();
        return this.llmSlots().some((slot) => overrides[slot.key] === undefined);
    });
    protected readonly canSave = computed(() => {
        if (!this.example() || !this.options() || this.isLoadingOptions() || this.isSaving()) return false;
        if (this.nameStatus() !== 'VALID') return false;
        if (this.isSharedChoiceRequired() && this.sharedChoice() === null) return false;
        return this.knowledgeRows().every((row) => row.choice !== null);
    });

    protected readonly sharedPickerLabelId = 'save-example-shared-model-label';

    private readonly data = inject<SaveExampleAsFlowDialogData>(DIALOG_DATA);
    private readonly dialogRef = inject(DialogRef);
    private readonly api = inject(ExampleFlowsApiService);
    private readonly toast = inject(ToastService);
    private readonly router = inject(Router);
    private readonly profile = inject(ProfileService);
    private readonly activeOrg = inject(ActiveOrgService);
    private readonly destroyRef = inject(DestroyRef);

    ngOnInit(): void {
        forkJoin({ example: this.api.get(this.data.slug), options: this.loadOptions() })
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({
                next: ({ example, options }) => {
                    this.example.set(example);
                    this.nameControl.setValue(example.name);
                    if (options) this.applyOptions(options, { keepChoices: false });
                },
                error: (error: unknown) => this.loadError.set(httpFailureReason(error)),
            });
    }

    protected setSlotChoice(slotKey: string, choice: LlmConfigSelection): void {
        if (choice === null) {
            this.resetSlot(slotKey);
            return;
        }
        this.slotOverrides.update((overrides) => ({ ...overrides, [slotKey]: choice }));
    }

    protected resetSlot(slotKey: string): void {
        this.slotOverrides.update((overrides) => {
            const remaining = { ...overrides };
            delete remaining[slotKey];
            return remaining;
        });
    }

    protected setKnowledgeChoice(slotKey: string, choice: ExampleKnowledgeChoice | null): void {
        this.knowledgeChoices.update((choices) => ({ ...choices, [slotKey]: choice }));
    }

    protected close(): void {
        this.dialogRef.close();
    }

    protected save(): void {
        if (!this.canSave()) return;
        const body = this.buildRequest();
        if (body === null) return;
        this.saveError.set(null);
        this.isSaving.set(true);
        this.dialogRef.disableClose = true;
        this.api
            .saveAsFlow(this.data.slug, body)
            .pipe(
                finalize(() => {
                    this.isSaving.set(false);
                    this.dialogRef.disableClose = false;
                }),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe({
                next: (saved) => this.openSavedFlow(saved),
                error: (error: unknown) => this.showSaveFailure(error),
            });
    }

    private loadOptions(): Observable<ExampleFlowSaveOptions | null> {
        this.isLoadingOptions.set(true);
        this.optionsError.set(null);
        return this.api.saveOptions(this.data.slug).pipe(
            catchError((error: unknown) => {
                this.optionsError.set(httpFailureReason(error));
                return of(null);
            }),
            finalize(() => this.isLoadingOptions.set(false))
        );
    }

    private applyOptions(options: ExampleFlowSaveOptions, { keepChoices }: { keepChoices: boolean }): void {
        this.options.set(options);
        const sharedDefaultId = this.sharedDefaultOption().configId;
        const isOffered = (choice: LlmConfigSelection, defaultId: number | null | undefined): boolean =>
            choice === USE_DEFAULT_CONFIG
                ? defaultId !== null
                : choice !== null && options.llm_config_ids.includes(choice);

        if (!keepChoices) {
            this.sharedChoice.set(sharedDefaultId === null ? null : USE_DEFAULT_CONFIG);
        } else if (!isOffered(this.sharedChoice(), sharedDefaultId)) {
            this.sharedChoice.set(null);
        }

        const slotKinds = new Map(this.llmSlots().map((slot) => [slot.key, slot.kind]));
        this.slotOverrides.update((overrides) =>
            Object.fromEntries(
                Object.entries(overrides).filter(([slotKey, choice]) => {
                    const kind = slotKinds.get(slotKey);
                    return kind !== undefined && isOffered(choice, options.default_llm_config_ids[kind]);
                })
            )
        );

        this.knowledgeChoices.update((choices) =>
            Object.fromEntries(
                (this.example()?.requirements.knowledge_slots ?? []).map((slot) => {
                    const candidates = (options.knowledge[slot.key] ?? []).map(toKnowledgeChoice);
                    const current = choices[slot.key] ?? null;
                    const kept = current && candidates.find((candidate) => isSameKnowledge(candidate, current));
                    const preselected = !keepChoices && candidates.length === 1 ? candidates[0] : null;
                    return [slot.key, kept ?? preselected];
                })
            )
        );
    }

    private buildRequest(): SaveExampleAsFlowRequest | null {
        const example = this.example();
        if (!example) return null;
        const knowledge: Record<string, ExampleKnowledgeChoice> = {};
        for (const row of this.knowledgeRows()) {
            if (row.choice === null) return null;
            knowledge[row.slot.key] = row.choice;
        }
        const sharedChoice = this.sharedChoice();
        const hasLlmSlots = example.requirements.llm_slots.length > 0;
        if (this.isSharedChoiceRequired() && sharedChoice === null) return null;
        return {
            name: this.nameControl.value.trim(),
            label_ids: this.labelIds(),
            ...(hasLlmSlots && sharedChoice !== null ? { llm_config: sharedChoice } : {}),
            llm_overrides: this.slotOverrides(),
            knowledge,
        };
    }

    private openSavedFlow(saved: SaveExampleAsFlowResponse): void {
        const confirmation = `Flow "${saved.name}" created.`;
        if (saved.needs_environment_build) {
            this.toast.success(`${confirmation} ${ENVIRONMENT_NOTE}`, undefined, undefined, { fullText: true });
        } else {
            this.toast.success(confirmation);
        }
        this.dialogRef.close();
        this.router.navigate(['/flows', saved.flow_id]);
    }

    private showSaveFailure(error: unknown): void {
        if (!(error instanceof HttpErrorResponse) || error.status === 0 || error.status >= 500) {
            this.saveError.set(SAVE_FAILED_MESSAGE);
            return;
        }
        if (error.status === HttpStatus.NotFound) {
            // A model, collection, index, label or default went away meanwhile.
            this.saveError.set(CHOICE_REMOVED_MESSAGE);
            this.loadOptions()
                .pipe(takeUntilDestroyed(this.destroyRef))
                .subscribe((options) => {
                    if (options) {
                        this.applyOptions(options, { keepChoices: true });
                        return;
                    }
                    // The lists were not refreshed: let the reload's own failure reason show instead.
                    this.options.set(null);
                    this.saveError.set(null);
                });
            return;
        }
        this.saveError.set(extractServerMessage(error) ?? SAVE_FAILED_MESSAGE);
    }
}

function toKnowledgeChoice({ collection_id, rag_id }: ExampleKnowledgeChoice): ExampleKnowledgeChoice {
    return { collection_id, rag_id };
}

function isSameKnowledge(first: ExampleKnowledgeChoice, second: ExampleKnowledgeChoice): boolean {
    return first.collection_id === second.collection_id && first.rag_id === second.rag_id;
}
