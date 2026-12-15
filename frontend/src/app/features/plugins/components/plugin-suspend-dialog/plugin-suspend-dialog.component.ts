import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { Component, computed, DestroyRef, inject, OnInit, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { MatTooltip } from '@angular/material/tooltip';
import { AppSvgIconComponent, ButtonComponent, LoadingSpinnerComponent } from '@shared/components';
import { UserDatePipe } from '@shared/pipes';
import { filter, finalize, Observable } from 'rxjs';

import { PluginPreviewItemView, PluginPreviewListView } from '../../models/plugin-preview-view.model';
import {
    PluginDefaultModelReference,
    PluginPreviewTrigger,
    PluginSuspendPreview,
} from '../../models/plugin-suspend-preview.model';
import {
    PLUGIN_DEFAULT_MODEL_SETTINGS_ON_SETTINGS_PAGE,
    PLUGIN_PREVIEW_TRIGGER_KIND_LABELS,
} from '../../utils/plugin-display.util';
import { toPluginErrorView } from '../../utils/plugin-error-message.util';
import {
    defaultModelsListView,
    ownedResourcesListView,
    previewNamedItem,
    previewSessionItem,
    toPreviewListView,
} from '../../utils/plugin-preview-view.util';
import { PluginPreviewSectionComponent } from '../plugin-preview-section/plugin-preview-section.component';

/**
 * `suspend`: a SuperAdmin suspends a grant on the admin pages; `remove`: someone acting in the organization removes the
 * plugin from it in the Store. Both suspend the grant and keep its data for the grace period; only the words differ.
 */
export type PluginSuspendDialogKind = 'suspend' | 'remove';

/**
 * What the dialog suspends and how: each caller passes its own endpoints, and the dialog closes with what `suspend`
 * answers.
 */
export interface PluginSuspendDialogData<Result> {
    kind: PluginSuspendDialogKind;
    pluginName: string;
    organizationName: string;
    loadPreview: () => Observable<PluginSuspendPreview>;
    suspend: () => Observable<Result>;
}

/** The words of each kind of the dialog. */
interface SuspendDialogWording {
    title: (pluginName: string, organizationName: string) => string;
    confirmLabel: string;
    /** Ends the summary: how the suspension is undone. */
    undo: string;
    /** Follows until when the data is kept. */
    keptUndo: string;
    previewFailure: string;
    suspendFailure: string;
}

const WORDINGS: Readonly<Record<PluginSuspendDialogKind, SuspendDialogWording>> = {
    suspend: {
        title: (pluginName, organizationName) => `Suspend ${pluginName} in ${organizationName}`,
        confirmLabel: 'Suspend',
        undo: 'Resume brings it all back.',
        keptUndo: 'Resuming before then restores everything.',
        previewFailure: "Couldn't load what suspending would stop.",
        suspendFailure: "Couldn't suspend the plugin.",
    },
    remove: {
        title: (pluginName, organizationName) => `Remove ${pluginName} from ${organizationName}`,
        confirmLabel: 'Remove from organization',
        undo: 'Adding it back brings it all back.',
        keptUndo: 'Adding it back before then restores everything.',
        previewFailure: "Couldn't load what removing would stop.",
        suspendFailure: "Couldn't remove the plugin.",
    },
};

/** The dialog's title element; pass it as `ariaLabelledBy` when opening the dialog. */
export const PLUGIN_SUSPEND_DIALOG_TITLE_ID = 'plugin-suspend-dialog-title';

/** Under the default-model settings that point at the plugin's configs. */
export const PLUGIN_DEFAULT_MODELS_HINT =
    'New agents and features outside runs, such as the flow assistant, keep using these settings.';

/** Added to the hint only when a listed setting is one the AI Models page can change. */
export const PLUGIN_DEFAULT_MODELS_REPOINT_HINT = 'Repoint them in Settings → AI Models.';

/**
 * Why a list shows only its count: the server counts what a removal stops for everyone, but sends the names only to a
 * role that may read them (flows, their sessions and triggers need `flows.read`; realtime agents `agents.read`; voice
 * channels `voice.read`).
 */
const HIDDEN_TEXTS = {
    flows: "names hidden: your role can't read flows",
    agents: "names hidden: your role can't read agents",
    voice: "names hidden: your role can't read voice channels",
} as const;

/** The preview as the dialog's sections show it. */
interface SuspendPreviewView {
    owned: PluginPreviewListView;
    organizationFlows: PluginPreviewListView;
    pluginFlows: PluginPreviewListView;
    sessions: PluginPreviewListView;
    triggers: PluginPreviewListView;
    realtimeAgents: PluginPreviewListView;
    voiceChannels: PluginPreviewListView;
    defaultModels: PluginPreviewListView;
    defaultModelsHint: string;
    dataKeptUntil: string;
}

/**
 * Suspends a plugin in one organization after showing what that stops: what the plugin owns there, the
 * organization's flows and the plugin's own flows that will stop, their running sessions and triggers, the realtime
 * agents and voice channels, the default-model settings that point at the plugin's configs, and until when the data is
 * kept. A list whose names the caller's role may not read shows how many it holds, and why no names. Suspension is
 * undone (Resume, or Add back in the Store), so no typed phrase is asked for. The SuperAdmin's
 * grants table and the Store's organization panel both open it, each with its own preview and suspend requests (see
 * {@link PluginSuspendDialogData}); it closes with what the suspend request answered. A click outside does not close
 * it; Escape, Cancel and the close button do, except while the suspension is under way.
 */
@Component({
    selector: 'app-plugin-suspend-dialog',
    imports: [
        MatTooltip,
        AppSvgIconComponent,
        ButtonComponent,
        UserDatePipe,
        LoadingSpinnerComponent,
        PluginPreviewSectionComponent,
    ],
    templateUrl: './plugin-suspend-dialog.component.html',
    styleUrl: './plugin-suspend-dialog.component.scss',
})
export class PluginSuspendDialogComponent implements OnInit {
    protected readonly preview = signal<PluginSuspendPreview | null>(null);
    protected readonly isLoading = signal(true);
    protected readonly loadError = signal<string | null>(null);
    protected readonly isSuspending = signal(false);
    protected readonly suspendError = signal<string | null>(null);
    protected readonly view = computed(() => {
        const preview = this.preview();
        return preview ? toPreviewView(preview) : null;
    });
    /**
     * Neither a preview still loading nor one that failed blocks the suspension: it is the way to stop a plugin, so it
     * must work when something is wrong.
     */
    protected readonly canSuspend = computed(() => !this.isSuspending());

    protected readonly data = inject<PluginSuspendDialogData<unknown>>(DIALOG_DATA);
    protected readonly wording = WORDINGS[this.data.kind];
    protected readonly title = this.wording.title(this.data.pluginName, this.data.organizationName);
    protected readonly organizationName = this.data.organizationName;
    protected readonly ownedHeading = `What ${this.data.pluginName} owns in ${this.organizationName}`;
    protected readonly organizationFlowsEmptyText = `None. No flow of ${this.organizationName} uses anything ${this.data.pluginName} owns.`;
    protected readonly pluginFlowsHeading = `${this.data.pluginName}'s own flows`;
    protected readonly defaultModelsHeading = `Default-model settings that use ${this.data.pluginName}'s model configurations`;
    protected readonly titleId = PLUGIN_SUSPEND_DIALOG_TITLE_ID;
    protected readonly hiddenTexts = HIDDEN_TEXTS;

    private readonly dialogRef = inject<DialogRef<unknown>>(DialogRef);
    private readonly destroyRef = inject(DestroyRef);

    ngOnInit(): void {
        this.dialogRef.keydownEvents
            .pipe(
                filter((event) => event.key === 'Escape'),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe(() => this.close());
        this.loadPreview();
    }

    protected loadPreview(): void {
        this.isLoading.set(true);
        this.loadError.set(null);
        this.data
            .loadPreview()
            .pipe(
                finalize(() => this.isLoading.set(false)),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe({
                next: (preview) => this.preview.set(preview),
                error: (error: unknown) =>
                    this.loadError.set(toPluginErrorView(error, this.wording.previewFailure).message),
            });
    }

    protected suspend(): void {
        if (!this.canSuspend()) return;
        this.isSuspending.set(true);
        this.suspendError.set(null);
        this.data
            .suspend()
            .pipe(
                finalize(() => this.isSuspending.set(false)),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe({
                next: (result) => this.dialogRef.close(result),
                error: (error: unknown) =>
                    this.suspendError.set(toPluginErrorView(error, this.wording.suspendFailure).message),
            });
    }

    protected close(): void {
        if (this.isSuspending()) return;
        this.dialogRef.close();
    }

    /** A section shows when it lists something, or counts what the caller may not see the names of. */
    protected hasAny(list: PluginPreviewListView): boolean {
        return list.items.length > 0 || list.moreCount > 0;
    }
}

function toPreviewView(preview: PluginSuspendPreview): SuspendPreviewView {
    return {
        owned: ownedResourcesListView(preview.owned_resources),
        organizationFlows: toPreviewListView(preview.flows.organization, previewNamedItem),
        pluginFlows: toPreviewListView(preview.flows.plugin, previewNamedItem),
        sessions: toPreviewListView(preview.running_sessions, previewSessionItem),
        triggers: toPreviewListView(preview.triggers, triggerItem),
        realtimeAgents: toPreviewListView(preview.realtime_agents, previewNamedItem),
        voiceChannels: toPreviewListView(preview.voice_channels, previewNamedItem),
        defaultModels: defaultModelsListView(preview.default_models),
        defaultModelsHint: defaultModelsHint(preview.default_models),
        dataKeptUntil: preview.data_kept_until,
    };
}

/** The pointer to the settings page only when that page can change one of the settings listed. */
function defaultModelsHint(references: readonly PluginDefaultModelReference[]): string {
    const canRepoint = references.some((reference) =>
        PLUGIN_DEFAULT_MODEL_SETTINGS_ON_SETTINGS_PAGE.has(reference.setting)
    );
    return canRepoint
        ? `${PLUGIN_DEFAULT_MODELS_HINT} ${PLUGIN_DEFAULT_MODELS_REPOINT_HINT}`
        : PLUGIN_DEFAULT_MODELS_HINT;
}

function triggerItem(trigger: PluginPreviewTrigger): PluginPreviewItemView {
    const kind = PLUGIN_PREVIEW_TRIGGER_KIND_LABELS[trigger.kind];
    return {
        key: `${trigger.kind}-${trigger.node_id}`,
        name: trigger.flow.name,
        detail: `${kind}: ${trigger.node_name}`,
    };
}
