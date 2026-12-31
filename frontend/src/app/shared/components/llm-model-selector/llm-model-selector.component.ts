import { CdkTrapFocus } from '@angular/cdk/a11y';
import { Dialog } from '@angular/cdk/dialog';
import { hasModifierKey } from '@angular/cdk/keycodes';
import { ConnectedPosition, OverlayModule } from '@angular/cdk/overlay';
import { DOCUMENT, NgTemplateOutlet } from '@angular/common';
import {
    afterNextRender,
    ChangeDetectionStrategy,
    Component,
    computed,
    DestroyRef,
    ElementRef,
    forwardRef,
    inject,
    Injector,
    Input,
    input,
    OnDestroy,
    OnInit,
    output,
    signal,
    viewChild,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { ControlValueAccessor, FormsModule, NG_VALUE_ACCESSOR } from '@angular/forms';
import { MatTooltip } from '@angular/material/tooltip';
import {
    HasPermissionDirective,
    LinkOverlayToModalDialogDirective,
    TooltipOnOverflowDirective,
} from '@shared/directives';
import {
    ActionCode,
    defaultConfigDetail,
    DefaultConfigNames,
    DefaultConfigOption,
    effectiveLlmConfigId,
    LlmConfigSelection,
    ResourceCode,
    USE_DEFAULT_CONFIG,
    USE_DEFAULT_CONFIG_LABEL,
    useDefaultConfigLabel,
} from '@shared/models';
import {
    BinnedModelConfigsService,
    DropdownManagerService,
    FullDecisionConfigService,
    FullEmbeddingConfigService,
    FullLLMConfigService,
} from '@shared/services';
import { getProviderIconPath, isFocusWithinOrLost, providerDisplayName } from '@shared/utils';
import { catchError, EMPTY, finalize, Observable } from 'rxjs';

import { AppSvgIconComponent } from '../app-svg-icon/app-svg-icon.component';
import { BinnedModelConfigNoteComponent } from '../binned-model-config-note/binned-model-config-note.component';
import { ButtonComponent } from '../buttons/button/button.component';
import { dialogShellConfig } from '../dialog-shell/dialog-shell.config';
import { ModelConfigDialogComponent, ModelConfigDialogData } from '../llm-dialogs';
import {
    getConfigReviewText,
    LlmModelItemComponent,
    ModelSelectorConfig,
} from './llm-model-item/llm-model-item.component';

export type ModelSelectorKind = 'llm' | 'embedding' | 'decision';

const BINNED_DEFAULT_HINT = "The organization's default model is in the recycle bin, so it can't be used.";

/** Search row + "Create LLM Model" need more room than a narrow trigger (e.g. side-by-side fallbacks). */
const PANEL_MIN_WIDTH_PX = 280;

const CREATE_BUTTON_LABELS: Record<ModelSelectorKind, string> = {
    llm: 'Create AI model',
    embedding: 'Create embedding model',
    decision: 'Create decision model',
};

@Component({
    selector: 'app-llm-model-selector',
    imports: [
        FormsModule,
        OverlayModule,
        CdkTrapFocus,
        AppSvgIconComponent,
        BinnedModelConfigNoteComponent,
        ButtonComponent,
        LlmModelItemComponent,
        HasPermissionDirective,
        LinkOverlayToModalDialogDirective,
        MatTooltip,
        TooltipOnOverflowDirective,
        NgTemplateOutlet,
    ],
    providers: [
        {
            provide: NG_VALUE_ACCESSOR,
            useExisting: forwardRef(() => LlmModelSelectorComponent),
            multi: true,
        },
    ],
    template: `
        <div class="llm-selector-container">
            @if (readonly()) {
                <!-- Read-only: the value as plain text, nothing to open. -->
                <div
                    class="selected-model readonly"
                    [class.placeholder]="!hasSelection()"
                    [class.loading]="isLoading"
                >
                    <ng-container *ngTemplateOutlet="selectedModel" />
                </div>
            } @else {
                <button
                    #triggerButton
                    type="button"
                    #trigger="cdkOverlayOrigin"
                    cdkOverlayOrigin
                    class="selected-model"
                    [class.placeholder]="!hasSelection()"
                    [class.loading]="isLoading"
                    [class.open]="isDropdownOpen()"
                    [disabled]="isLoading"
                    [attr.aria-expanded]="isDropdownOpen()"
                    [attr.aria-controls]="isDropdownOpen() ? listId : null"
                    [attr.id]="triggerLabelledBy() ? triggerId : null"
                    [attr.aria-labelledby]="triggerLabelledBy()"
                    matTooltipClass="multiline-tooltip"
                    [matTooltip]="selectedReviewText() || placeholder"
                    [matTooltipDisabled]="followsDefault() || !!binnedLabel()"
                    (click)="toggleDropdown($event)"
                >
                    <ng-container *ngTemplateOutlet="selectedModel" />
                    <span
                        class="dropdown-icon"
                        [class.open]="isDropdownOpen()"
                    >
                        <svg
                            width="16"
                            height="16"
                            viewBox="0 0 24 24"
                            fill="none"
                            xmlns="http://www.w3.org/2000/svg"
                        >
                            <path
                                d="M6 9L12 15L18 9"
                                stroke="currentColor"
                                stroke-width="2"
                                stroke-linecap="round"
                                stroke-linejoin="round"
                            />
                        </svg>
                    </span>
                </button>

                <!-- Dropdown Menu (rendered in an overlay so no parent overflow clips it) -->
                <ng-template
                    cdkConnectedOverlay
                    appLinkToModalDialog
                    [cdkConnectedOverlayOrigin]="trigger"
                    [cdkConnectedOverlayOpen]="isDropdownOpen()"
                    [cdkConnectedOverlayWidth]="overlayWidth()"
                    [cdkConnectedOverlayMinWidth]="panelMinWidthPx"
                    [cdkConnectedOverlayPositions]="overlayPositions"
                    [cdkConnectedOverlayFlexibleDimensions]="true"
                    [cdkConnectedOverlayPush]="true"
                    [cdkConnectedOverlayViewportMargin]="8"
                    [cdkConnectedOverlayHasBackdrop]="true"
                    cdkConnectedOverlayBackdropClass="cdk-overlay-transparent-backdrop"
                    (backdropClick)="onBackdropClick()"
                    (overlayKeydown)="onPanelKeydown($event)"
                    (attach)="focusPanel()"
                    (detach)="closeDropdown()"
                >
                    <!--
                        Takes the focus when it opens; Tab cycles inside. A pick, Escape or a click on the backdrop
                        around it closes it and hands the focus back to the trigger.
                    -->
                    <div
                        class="dropdown-menu"
                        #popupList
                        cdkTrapFocus
                        [attr.id]="listId"
                    >
                        <!-- Search Input -->
                        <div class="search-container">
                            <input
                                type="text"
                                [ngModel]="searchTerm()"
                                [ngModelOptions]="{ standalone: true }"
                                (ngModelChange)="searchTerm.set($event)"
                                data-test="llm-model-selector-search-input"
                                placeholder="Search models..."
                                aria-label="Search models"
                                (click)="$event.stopPropagation()"
                            />
                            <button
                                *appHasPermission="[ResourceCode.LlmConfigs, ActionCode.Create]"
                                type="button"
                                class="create-btn"
                                [attr.aria-label]="createButtonLabel()"
                                [matTooltip]="createButtonLabel()"
                                (click)="onCreateLlm()"
                            >
                                +
                            </button>
                        </div>

                        @if (defaultConfigOption()) {
                            <div class="default-option">
                                <button
                                    type="button"
                                    class="default-option__button"
                                    data-test="llm-model-selector-default-option"
                                    [class.selected]="followsDefault()"
                                    [attr.aria-pressed]="followsDefault()"
                                    [attr.aria-describedby]="isDefaultUnavailable() ? defaultHintId : null"
                                    [disabled]="isDefaultUnavailable()"
                                    [matTooltip]="defaultOptionLabel()"
                                    appTooltipOnOverflow
                                    (click)="selectDefault()"
                                >
                                    {{ useDefaultLabel }}
                                    @if (defaultOptionDetail(); as detail) {
                                        <span class="custom-name">{{ detail }}</span>
                                    }
                                </button>
                                @if (isDefaultUnavailable()) {
                                    <span
                                        class="default-option__hint"
                                        data-test="llm-model-selector-default-hint"
                                        [id]="defaultHintId"
                                        >{{ defaultUnavailableHint() }}</span
                                    >
                                }
                            </div>
                        }

                        <!-- Models List -->
                        <div class="models-list">
                            @if (filteredConfigs().length === 0) {
                                <div
                                    class="no-results"
                                    role="status"
                                    data-test="llm-model-selector-empty"
                                >
                                    {{ emptyListMessage() }}
                                </div>
                            }

                            @for (group of groupedConfigs(); track group.provider) {
                                <div class="provider-group-label">
                                    <app-svg-icon
                                        [icon]="getProviderIcon(group.configs[0])"
                                        size="20px"
                                    />
                                    <span>{{ providerName(group.provider) }}</span>
                                </div>
                                @for (config of group.configs; track config.id) {
                                    <app-llm-model-item
                                        data-test="llm-model-selector-option"
                                        [config]="config"
                                        [isSelected]="selectedConfigId() === config.id"
                                        (selected)="selectConfig($event)"
                                    >
                                    </app-llm-model-item>
                                }
                            }
                        </div>

                        <div class="dropdown-footer">
                            <app-button
                                type="outline-primary"
                                [disabled]="!hasSelection()"
                                (click)="deselectConfig()"
                                >Clear</app-button
                            >
                        </div>
                    </div>
                </ng-template>
            }
        </div>
        <app-binned-model-config-note
            [kind]="kind()"
            [configId]="binnedConfigId()"
            [isDefault]="followsDefault()"
            [readonly]="readonly()"
        />

        <ng-template #selectedModel>
            @if (isLoading) {
                <span class="loading-spinner"></span>
            }
            @if (followsDefault() && !isLoading) {
                <span
                    class="model-info"
                    data-test="llm-model-selector-default-value"
                >
                    <!-- The trigger's own tooltip is off here, so only this one shows; the detail is what the ellipsis cuts. -->
                    <span
                        class="model-text"
                        [matTooltip]="defaultOptionLabel()"
                        appTooltipOnOverflow=".custom-name"
                    >
                        <span class="model-name">{{ useDefaultLabel }}</span>
                        @if (defaultOptionDetail(); as detail) {
                            <span class="custom-name">{{ detail }}</span>
                        }
                    </span>
                </span>
            } @else if (binnedLabel() && !isLoading) {
                <span class="model-info">
                    <!-- The trigger's own tooltip is off here, so only this one shows, once the ellipsis cuts the name. -->
                    <span
                        class="model-text"
                        [matTooltip]="binnedLabel()"
                        appTooltipOnOverflow=".model-name"
                    >
                        <span class="model-name">{{ binnedLabel() }}</span>
                    </span>
                </span>
            } @else if (selectedConfig() && !isLoading) {
                <span class="model-info">
                    <app-svg-icon
                        [icon]="getProviderIcon(selectedConfig()!)"
                        size="20px"
                        [ariaLabel]="selectedConfig()!.providerDetails?.name || ''"
                        class="provider-icon"
                    />
                    <span class="model-text">
                        <span class="model-name">{{ selectedConfig()!.modelDetails?.name || 'Unknown Model' }}</span>
                        @if (selectedConfig()!.custom_name) {
                            <span class="custom-name">{{ selectedConfig()!.custom_name }}</span>
                        }
                    </span>
                    @if (selectedReviewText()) {
                        <!-- The trigger button shows the reasons in its own tooltip; only the read-only view needs one here. -->
                        <app-svg-icon
                            class="review-icon"
                            icon="alert-circle"
                            size="16px"
                            matTooltipClass="multiline-tooltip"
                            [matTooltip]="selectedReviewText()"
                            [matTooltipDisabled]="!readonly()"
                        />
                        <span class="visually-hidden">{{ selectedReviewText() }}</span>
                    }
                </span>
            } @else {
                @if (!isLoading) {
                    <span class="placeholder-text">
                        {{ placeholder }}
                    </span>
                }
            }
        </ng-template>
    `,
    styles: [
        `
            :host {
                width: 100%;
            }
            .llm-selector-container {
                position: relative;
                width: 100%;
            }

            .selected-model {
                position: relative;
                display: flex;
                align-items: center;
                gap: 0.5rem;
                height: var(--control-height-md);
                background-color: var(--color-input-background);
                border: 1px solid var(--color-input-border);
                border-radius: var(--radius-lg);
                padding: 0.5rem 2rem 0.5rem 1rem;
                font-size: 0.875rem;
                cursor: pointer;
                transition: border-color 0.2s ease;
                width: 100%;
                color: inherit;
                font-family: inherit;
                text-align: left;
            }

            .selected-model:is(:hover, :focus-visible):not(.loading):not(.readonly),
            .selected-model.open:not(.readonly) {
                border-color: var(--accent-color);
            }

            .selected-model.loading {
                cursor: default;
                opacity: 0.6;
            }

            .selected-model.readonly {
                cursor: default;
                background-color: transparent;
                border-color: transparent;
                padding-left: 0;
                padding-right: 0;
            }

            .loading-spinner {
                display: block;
                width: 24px;
                height: 24px;
                border: 3px solid #44474f;
                border-top: 3px solid #b0b8c1;
                border-radius: 50%;
                animation: llm-spin 1s linear infinite;
                flex-shrink: 0;
            }

            @keyframes llm-spin {
                0% {
                    transform: rotate(0deg);
                }
                100% {
                    transform: rotate(360deg);
                }
            }

            .selected-model.placeholder {
                color: var(--color-input-text-placeholder);
            }

            .model-info {
                display: flex;
                align-items: center;
                gap: 10px;
                overflow: hidden;
                text-overflow: ellipsis;
                white-space: nowrap;
                flex: 1;
            }

            .provider-icon {
                flex-shrink: 0;
            }

            .model-text {
                display: flex;
                flex-direction: row;
                align-items: center;
                gap: 6px;
                flex: 1;
                min-width: 0;
                overflow: hidden;
            }

            /* A flex container cannot draw an ellipsis itself, so each name cuts its own text. */
            .model-text .model-name,
            .model-text .custom-name {
                min-width: 0;
                overflow: hidden;
                text-overflow: ellipsis;
                white-space: nowrap;
            }

            /* The config name gives up its room first; the model name is cut only once it is gone. On the right, as in
               the list, with the review icon after it. */
            .model-text .custom-name {
                flex-shrink: 1000;
                margin-left: auto;
            }

            .model-name {
                font-size: 0.875rem;
                color: var(--color-text-primary);
            }

            .custom-name {
                font-size: 0.75rem;
                color: var(--color-text-secondary);
                opacity: 0.8;
            }

            .review-icon {
                color: var(--color-status-waiting);
            }

            .placeholder-text {
                display: block;
                flex: 1;
                min-width: 0;
                overflow: hidden;
                text-overflow: ellipsis;
                white-space: nowrap;
                color: var(--color-input-text-placeholder);
            }

            .dropdown-icon {
                position: absolute;
                top: 50%;
                right: 10px;
                display: flex;
                color: var(--color-input-text-placeholder);
                transform: translateY(-50%);
                transition: transform 0.2s ease;
            }

            .dropdown-icon.open {
                transform: translateY(-50%) rotate(180deg);
            }

            .dropdown-menu {
                width: 100%;
                background-color: var(--color-sidenav-background);
                border: 1px solid var(--color-divider-subtle);
                border-radius: 8px;
                box-shadow: 0 4px 12px rgba(0, 0, 0, 0.15);
                max-height: 400px;
                display: flex;
                flex-direction: column;
                gap: 1rem;
                padding: 1rem;
                overflow: hidden;
            }

            .search-container {
                display: flex;
                gap: 0.5rem;
                flex-shrink: 0;
            }

            .search-container input {
                flex: 1;
                min-width: 0;
                height: var(--control-height-md);
                background-color: var(--color-line);
                border: 1px solid var(--color-input-border);
                border-radius: var(--radius-lg);
                padding: 0 0.75rem;
                color: var(--color-text-primary);
                font-size: 0.875rem;
                outline: none;
            }

            .search-container input:focus {
                border-color: var(--accent-color);
            }

            .search-container button {
                flex-shrink: 0;
                width: var(--control-height-md);
                height: var(--control-height-md);
                display: inline-flex;
                align-items: center;
                justify-content: center;
                background: var(--purple-primary);
                color: var(--white);
                border: none;
                border-radius: var(--radius-lg);
                font-size: 1.125rem;
                cursor: pointer;
                transition: opacity 0.15s ease;
            }

            .search-container button:hover {
                opacity: 0.8;
            }

            .models-list {
                display: flex;
                flex-direction: column;
                gap: 0.5rem;
                overflow-y: auto;
                flex: 1;
                min-height: 0;
                scrollbar-gutter: stable;
            }

            .provider-group-label {
                display: flex;
                align-items: center;
                gap: 0.5rem;
                flex-shrink: 0;
                padding: 0.25rem 0;
                font-size: 0.875rem;
                color: var(--color-text-secondary);
            }

            .dropdown-footer {
                display: flex;
                flex-shrink: 0;
                margin: 0 -1rem -1rem;
                padding: 10px 1rem;
                border-top: 1px solid var(--color-divider-subtle);
                background-color: var(--color-modals-background);
            }

            .default-option {
                display: flex;
                flex-direction: column;
                gap: 4px;
                flex-shrink: 0;
            }

            .default-option__button {
                display: block;
                width: 100%;
                height: var(--control-height-md);
                padding: 0.25rem 1rem;
                border: 1px solid var(--color-divider-subtle);
                border-radius: var(--radius-lg);
                background-color: var(--color-line);
                color: var(--color-text-primary);
                font-size: var(--text-body-size);
                font-weight: var(--text-body-weight);
                text-align: left;
                cursor: pointer;
                overflow: hidden;
                text-overflow: ellipsis;
                white-space: nowrap;
                transition:
                    border-color 0.15s ease,
                    background-color 0.15s ease;
            }

            .default-option__button:is(:hover, :focus-visible):not(:disabled) {
                background-color: var(--color-hover-row);
            }

            .default-option__button.selected {
                border-color: var(--accent-color);
            }

            .default-option__button:disabled {
                cursor: not-allowed;
                opacity: 0.5;
            }

            .default-option__hint {
                font-size: var(--text-body-small-size);
                font-weight: var(--text-body-small-weight);
                color: var(--color-text-secondary);
            }

            .no-results {
                padding: 12px;
                text-align: center;
                color: var(--color-text-secondary);
                font-size: 0.875rem;
                font-style: italic;
            }
        `,
    ],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class LlmModelSelectorComponent implements OnInit, OnDestroy, ControlValueAccessor {
    @Input() placeholder: string = 'Select AI model';
    @Input() loading: boolean = false;

    // Which pool of model configs to offer. Defaults to 'llm' so every existing
    // consumer keeps its current behaviour unchanged.
    readonly kind = input<ModelSelectorKind>('llm');

    // Readonly mode: renders the current selection as plain text (no dropdown, no create button).
    readonly readonly = input<boolean>(false);

    // A config id left out of the dropdown options (e.g. the primary model, when picking a fallback).
    // It is not hidden from the trigger if it is already the selected value.
    readonly excludedConfigId = input<number | null>(null);

    /**
     * Offers "Use Default" above the configs, following the organization's default of one role; its value is
     * `USE_DEFAULT_CONFIG`. Disabled, with a hint, while the role has no default or it is in the recycle bin;
     * selectable without a hint while the default is not known yet. Null leaves the option out.
     */
    readonly defaultConfigOption = input<DefaultConfigOption | null>(null);

    /**
     * Id of the visible label the host draws for this field. The trigger is then labelled by that element and by its
     * own text, so the selected model is still announced (e.g. "Fallback LLM GPT-4o"). Null: by its content alone.
     */
    readonly ariaLabelledby = input<string | null>(null);

    /** The new value: a config id, `USE_DEFAULT_CONFIG`, or null once cleared. */
    readonly modelSelected = output<LlmConfigSelection>();

    // Absent in readonly mode, which draws no trigger and opens no list.
    private readonly triggerButton = viewChild<ElementRef<HTMLButtonElement>>('triggerButton');
    private readonly panelFocusTrap = viewChild(CdkTrapFocus);
    private readonly popupList = viewChild<ElementRef<HTMLElement>>('popupList');

    private readonly fullLLMConfigService = inject(FullLLMConfigService);
    private readonly fullEmbeddingConfigService = inject(FullEmbeddingConfigService);
    private readonly fullDecisionConfigService = inject(FullDecisionConfigService);
    private readonly binnedModelConfigsService = inject(BinnedModelConfigsService);
    private readonly destroyRef = inject(DestroyRef);
    private readonly dropdownManager = inject(DropdownManagerService);
    private readonly dialog = inject(Dialog);
    private readonly elementRef = inject<ElementRef<HTMLElement>>(ElementRef);
    private readonly injector = inject(Injector);
    private readonly document = inject(DOCUMENT);

    public readonly searchTerm = signal('');
    public readonly selectedConfigId = signal<LlmConfigSelection>(null);
    public readonly isDropdownOpen = signal(false);
    public readonly triggerWidth = signal(0);
    protected readonly panelMinWidthPx = PANEL_MIN_WIDTH_PX;
    public readonly overlayWidth = computed(() => Math.max(this.triggerWidth(), PANEL_MIN_WIDTH_PX));
    // Self-managed spinner during the selector's own initial pool load, OR'd with the
    // external `loading` input so consumers don't need to load the data just to drive it.
    private readonly configsLoading = signal(false);
    // The selector's own load failed. Many hosts (agent detail, node panels, voice dialogs) do not report it, so the
    // dropdown says it while the list is still empty.
    private readonly configsLoadFailed = signal(false);

    get isLoading(): boolean {
        return this.loading || this.configsLoading();
    }

    public readonly configs = computed<ModelSelectorConfig[]>(() => {
        switch (this.kind()) {
            case 'embedding':
                return this.fullEmbeddingConfigService.fullEmbeddingConfigs();
            case 'decision':
                return this.fullDecisionConfigService.fullDecisionConfigs();
            default:
                return this.fullLLMConfigService.fullLLMConfigs();
        }
    });

    public readonly createButtonLabel = computed<string>(() => CREATE_BUTTON_LABELS[this.kind()]);

    public readonly groupedConfigs = computed(() => {
        const groups = new Map<string, ModelSelectorConfig[]>();
        for (const config of this.filteredConfigs()) {
            const provider = config.providerDetails?.name || 'Other';
            groups.set(provider, [...(groups.get(provider) ?? []), config]);
        }
        return [...groups].map(([provider, configs]) => ({ provider, configs }));
    });

    public readonly selectedConfig = computed<ModelSelectorConfig | null>(() => {
        const id = this.selectedConfigId();
        if (id == null || id === USE_DEFAULT_CONFIG) return null;
        return this.configs().find((c) => c.id === id) ?? null;
    });

    protected readonly followsDefault = computed<boolean>(() => this.selectedConfigId() === USE_DEFAULT_CONFIG);
    /** The config the field runs with: the selected one, or the default it follows. */
    protected readonly effectiveConfigId = computed<number | null>(() =>
        effectiveLlmConfigId(this.selectedConfigId(), this.defaultConfigOption()?.configId ?? null)
    );
    /** The selected config's name while it is in the recycle bin, where the list lacks it; null otherwise. */
    protected readonly binnedLabel = computed<string | null>(() =>
        this.followsDefault() ? null : this.binnedLabelOf(this.effectiveConfigId())
    );
    /** The config the field runs with while it is in the recycle bin; null otherwise. */
    protected readonly binnedConfigId = computed<number | null>(() =>
        this.binnedLabelOf(this.effectiveConfigId()) === null ? null : this.effectiveConfigId()
    );
    protected readonly hasSelection = computed<boolean>(
        () => this.followsDefault() || !!this.binnedLabel() || !!this.selectedConfig()
    );
    /**
     * Why "Use Default" can't be picked: there is no default, or it is in the recycle bin (the server refuses both).
     * Null while it can.
     */
    protected readonly defaultUnavailableHint = computed<string | null>(() => {
        const option = this.defaultConfigOption();
        if (option?.configId === null) return option.unavailableHint;
        return this.binnedLabelOf(option?.configId) === null ? null : BINNED_DEFAULT_HINT;
    });
    protected readonly isDefaultUnavailable = computed<boolean>(() => this.defaultUnavailableHint() !== null);

    protected readonly useDefaultLabel = USE_DEFAULT_CONFIG_LABEL;
    /**
     * The default the "Use Default" option follows, drawn in grey after it as a config row names a config:
     * "model · config", or whichever name is known; null while the default is unknown.
     */
    protected readonly defaultOptionDetail = computed<string | null>(() =>
        defaultConfigDetail(this.defaultConfigNames())
    );
    /** The whole "Use Default" text, "Use Default · model · config", for the tooltip once the ellipsis cuts the detail. */
    protected readonly defaultOptionLabel = computed<string>(() => useDefaultConfigLabel(this.defaultConfigNames()));
    private readonly defaultConfigNames = computed<DefaultConfigNames>(() => {
        const defaultId = this.defaultConfigOption()?.configId ?? null;
        const binnedLabel = this.binnedLabelOf(defaultId);
        if (binnedLabel) return { configName: binnedLabel };
        const defaultConfig = defaultId == null ? null : this.configs().find((config) => config.id === defaultId);
        return { modelName: defaultConfig?.modelDetails?.name, configName: defaultConfig?.custom_name };
    });

    /** What the dropdown says when it lists no config: the load failed, or nothing matches the search. */
    protected readonly emptyListMessage = computed<string>(() =>
        this.configsLoadFailed() && this.configs().length === 0
            ? "Couldn't load models. Try again later."
            : 'No matching models found'
    );
    protected readonly selectedReviewText = computed(() => {
        const config = this.selectedConfig();
        return config ? getConfigReviewText(config) : '';
    });

    public readonly filteredConfigs = computed<ModelSelectorConfig[]>(() => {
        const term = this.searchTerm().trim().toLowerCase();
        const excludedId = this.excludedConfigId();
        const configs = this.configs().filter((config) => config.id !== excludedId);
        if (!term) return configs;
        return configs.filter((config) => {
            const modelName = config.modelDetails?.name?.toLowerCase() || '';
            const customName = config.custom_name?.toLowerCase() || '';
            const providerName = config.providerDetails?.name?.toLowerCase() || '';
            return modelName.includes(term) || customName.includes(term) || providerName.includes(term);
        });
    });

    // Below first; flip above or align to the trigger's end when the panel would clip on the right.
    readonly overlayPositions: ConnectedPosition[] = [
        { originX: 'start', originY: 'bottom', overlayX: 'start', overlayY: 'top', offsetY: 4 },
        { originX: 'end', originY: 'bottom', overlayX: 'end', overlayY: 'top', offsetY: 4 },
        { originX: 'start', originY: 'top', overlayX: 'start', overlayY: 'bottom', offsetY: -4 },
        { originX: 'end', originY: 'top', overlayX: 'end', overlayY: 'bottom', offsetY: -4 },
    ];

    private readonly dropdownId: string;
    protected readonly defaultHintId: string;
    protected readonly triggerId: string;
    protected readonly listId: string;
    protected readonly triggerLabelledBy = computed<string | null>(() => {
        const labelId = this.ariaLabelledby();
        return labelId ? `${labelId} ${this.triggerId}` : null;
    });

    // ControlValueAccessor implementation
    private onChange: (value: LlmConfigSelection) => void = () => {};
    private onTouched: () => void = () => {};

    constructor() {
        // Generate unique ID for this dropdown instance
        this.dropdownId = `llm-selector-${Math.random().toString(36).slice(2, 11)}`;
        this.defaultHintId = `${this.dropdownId}-default-hint`;
        this.triggerId = `${this.dropdownId}-trigger`;
        this.listId = `${this.dropdownId}-list`;
    }

    ngOnInit(): void {
        // Load the pool matching this selector's kind. Each loader is idempotent
        // (they hydrate root storage signals), so repeated instances are cheap.
        const load$: Observable<unknown> = this.loadConfigs();
        this.configsLoading.set(true);
        load$
            .pipe(
                // A failed load leaves the list empty, and the dropdown says why (see emptyListMessage).
                catchError(() => {
                    this.configsLoadFailed.set(true);
                    return EMPTY;
                }),
                finalize(() => this.configsLoading.set(false)),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe();
        this.binnedModelConfigsService.load(this.kind()).pipe(takeUntilDestroyed(this.destroyRef)).subscribe();

        // Subscribe to dropdown manager to close this dropdown when another opens
        this.dropdownManager.activeDropdown$.pipe(takeUntilDestroyed(this.destroyRef)).subscribe((activeId) => {
            if (activeId !== this.dropdownId && this.isDropdownOpen()) {
                this.closeDropdown();
            }
        });
    }

    ngOnDestroy(): void {
        if (this.isDropdownOpen()) {
            this.dropdownManager.closeDropdown(this.dropdownId);
            this.isDropdownOpen.set(false);
        }
    }

    toggleDropdown(event?: MouseEvent): void {
        if (event) {
            event.stopPropagation();
        }

        if (this.isDropdownOpen()) {
            this.closeDropdown();
        } else {
            this.openDropdown();
        }
    }

    private openDropdown(): void {
        if (this.readonly()) return;
        const container = this.elementRef.nativeElement.querySelector<HTMLElement>('.llm-selector-container');
        this.triggerWidth.set(container?.getBoundingClientRect().width ?? 0);

        this.isDropdownOpen.set(true);

        // Notify dropdown manager that this dropdown is now active
        this.dropdownManager.openDropdown(this.dropdownId);
    }

    /** A click outside lands on the backdrop, which takes the focus to the page; it goes back to the trigger. */
    onBackdropClick(): void {
        this.closeToTrigger();
    }

    closeDropdown(): void {
        if (!this.isDropdownOpen()) return;
        this.isDropdownOpen.set(false);

        // Notify dropdown manager that this dropdown is now closed
        this.dropdownManager.closeDropdown(this.dropdownId);
    }

    /** Runs once the list is in the overlay; the focus trap inside it exists only after that render. */
    focusPanel(): void {
        afterNextRender(() => this.panelFocusTrap()?.focusTrap.focusInitialElement(), { injector: this.injector });
    }

    /** The CDK closes the list on Escape itself; the focus is inside it then and would fall to the page. */
    onPanelKeydown(event: KeyboardEvent): void {
        if (event.key !== 'Escape' || hasModifierKey(event)) return;
        this.returnFocusToTrigger();
    }

    deselectConfig(): void {
        this.selectedConfigId.set(null);
        this.onChange(null);
        this.onTouched();
        this.modelSelected.emit(null);
        this.closeToTrigger();
    }

    selectConfig(config: ModelSelectorConfig): void {
        this.selectedConfigId.set(config.id);
        this.onChange(config.id);
        this.onTouched();
        this.modelSelected.emit(config.id);
        this.closeToTrigger();
    }

    selectDefault(): void {
        if (!this.defaultConfigOption() || this.isDefaultUnavailable()) return;
        this.selectedConfigId.set(USE_DEFAULT_CONFIG);
        this.onChange(USE_DEFAULT_CONFIG);
        this.onTouched();
        this.modelSelected.emit(USE_DEFAULT_CONFIG);
        this.closeToTrigger();
    }

    getProviderIcon(config: ModelSelectorConfig): string {
        if (!config || !config.providerDetails?.name) {
            return 'provider-default';
        }
        return getProviderIconPath(config.providerDetails.name);
    }

    providerName(provider: string): string {
        return providerDisplayName(provider);
    }

    onCreateLlm(): void {
        const kind = this.kind();
        const data: ModelConfigDialogData = { kind };
        this.dialog.open(ModelConfigDialogComponent, dialogShellConfig({ autoFocus: false, data }));
    }

    // ControlValueAccessor implementation
    writeValue(value: LlmConfigSelection): void {
        this.selectedConfigId.set(value);
    }

    registerOnChange(fn: (value: LlmConfigSelection) => void): void {
        this.onChange = fn;
    }

    registerOnTouched(fn: () => void): void {
        this.onTouched = fn;
    }

    setDisabledState(isDisabled: boolean): void {
        void isDisabled;
    }

    /** A config in the live list is not binned, whatever the names say: they may have been loaded before a restore. */
    private binnedLabelOf(configId: number | null | undefined): string | null {
        if (this.configs().some((config) => config.id === configId)) return null;
        return this.binnedModelConfigsService.labelOf(this.kind(), configId);
    }

    private closeToTrigger(): void {
        this.returnFocusToTrigger();
        this.closeDropdown();
    }

    /** Only when the focus is inside the list or already fell to the page; focus the user put elsewhere stays. */
    private returnFocusToTrigger(): void {
        if (isFocusWithinOrLost(this.document, this.popupList()?.nativeElement)) {
            this.triggerButton()?.nativeElement.focus();
        }
    }

    private loadConfigs(): Observable<unknown> {
        switch (this.kind()) {
            case 'embedding':
                return this.fullEmbeddingConfigService.getFullEmbeddingConfigs();
            case 'decision':
                return this.fullDecisionConfigService.getFullDecisionConfigs();
            default:
                return this.fullLLMConfigService.getFullLLMConfigs();
        }
    }

    protected readonly ResourceCode = ResourceCode;
    protected readonly ActionCode = ActionCode;
}
