import { Dialog, DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { CommonModule } from '@angular/common';
import { HttpErrorResponse } from '@angular/common/http';
import {
    ChangeDetectionStrategy,
    Component,
    DestroyRef,
    ElementRef,
    inject,
    OnInit,
    signal,
    viewChildren,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { MatTooltip } from '@angular/material/tooltip';
import { Router } from '@angular/router';
import {
    AppIconComponent,
    AppSvgIconComponent,
    ButtonComponent,
    dialogShellConfig,
    FlowNodeListComponent,
    HelpTooltipComponent,
    HiddenItemLockComponent,
    LoadingSpinnerComponent,
    ModelConfigDialogComponent,
    ModelConfigDialogData,
} from '@shared/components';
import { NodeType, SecretUsageResourceType } from '@shared/models';
import {
    DecisionConfigStorageService,
    EmbeddingConfigStorageService,
    LlmConfigStorageService,
    RealtimeChannelService,
    SecretsApiService,
} from '@shared/services';
import { extractHttpErrorMessage } from '@shared/utils';
import { Observable } from 'rxjs';

import { LoadingState } from '../../../../core/enums/loading-state.enum';
import { wasHandledByForbiddenInterceptor } from '../../../../core/interceptors/forbidden-interceptor-handled.util';
import { McpToolDialogComponent } from '../../../../features/tools/components/mcp-tool-dialog/mcp-tool-dialog.component';
import { CustomToolsService } from '../../../../features/tools/services/custom-tools/custom-tools.service';
import { McpToolsService } from '../../../../features/tools/services/mcp-tools/mcp-tools.service';
import { ConfigService } from '../../../../services/config';
import { ToastService } from '../../../../services/notifications';
import { CreateCustomToolDialogComponent } from '../../../../user-settings-page/tools/custom-tool-editor/create-custom-tool-dialog/create-custom-tool-dialog.component';
import {
    SecretUsageFlowItem,
    SecretUsageFlowNode,
    SecretUsageResourceItem,
    SecretUsageSimpleCategory,
    SecretUsageSummary,
    toSecretUsageSummary,
} from '../../models/secret-usage.model';
import { ElevenLabsRealtimeConfigStorageService } from '../../services/llms/elevenlabs-realtime-config-storage.service';
import { GeminiRealtimeConfigStorageService } from '../../services/llms/gemini-realtime-config-storage.service';
import { OpenAIRealtimeConfigStorageService } from '../../services/llms/openai-realtime-config-storage.service';
import {
    RealtimeConfigDialogComponent,
    RealtimeConfigDialogData,
} from '../realtime-config-dialog/realtime-config-dialog.component';
import {
    AddEditChannelDialogComponent,
    AddEditChannelDialogData,
} from '../voice-settings-section/add-edit-channel-dialog/add-edit-channel-dialog.component';

export interface SecretUsageDialogData {
    secretId: number;
    secretName: string;
}

const NODE_TYPE_LABELS: Partial<Record<NodeType, string>> = {
    [NodeType.PYTHON]: 'Python Node',
    [NodeType.CLASSIFICATION_TABLE]: 'Classification Decision Table',
    [NodeType.WEBHOOK_TRIGGER]: 'Webhook Node',
    [NodeType.TELEGRAM_TRIGGER]: 'Telegram Node',
};

const CONFIG_TYPE_LABELS = new Map<SecretUsageResourceType, string>([
    ['llm_config', 'LLM'],
    ['embedding_config', 'Embedding'],
    ['decision_config', 'Decision'],
    ['twilio_channel', 'Twilio Channel'],
    ['webhook_trigger_auth', 'Webhook Auth'],
    ['openai_realtime_config', 'Voice'],
    ['openai_realtime_transcription_config', 'Transcription'],
    ['elevenlabs_realtime_config', 'Voice'],
    ['gemini_realtime_config', 'Voice'],
]);

/** Rows that open from a voice setting, which the server has only while voice is on. */
const VOICE_RESOURCE_TYPES = new Set<SecretUsageResourceType>([
    'twilio_channel',
    'openai_realtime_config',
    'openai_realtime_transcription_config',
    'elevenlabs_realtime_config',
    'gemini_realtime_config',
]);

@Component({
    selector: 'app-secret-usage-dialog',
    templateUrl: './secret-usage-dialog.component.html',
    styleUrls: ['./secret-usage-dialog.component.scss'],
    imports: [
        CommonModule,
        AppSvgIconComponent,
        AppIconComponent,
        FlowNodeListComponent,
        LoadingSpinnerComponent,
        ButtonComponent,
        HelpTooltipComponent,
        HiddenItemLockComponent,
        MatTooltip,
    ],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class SecretUsageDialogComponent implements OnInit {
    private readonly categoryTitles = viewChildren<ElementRef<HTMLElement>>('categoryTitle');

    private readonly dialogRef = inject(DialogRef<void>);
    private readonly data = inject<SecretUsageDialogData>(DIALOG_DATA);
    private readonly router = inject(Router);
    private readonly secretsApiService = inject(SecretsApiService);
    private readonly destroyRef = inject(DestroyRef);
    private readonly dialog = inject(Dialog);
    private readonly toastService = inject(ToastService);
    private readonly llmConfigStorageService = inject(LlmConfigStorageService);
    private readonly embeddingConfigStorageService = inject(EmbeddingConfigStorageService);
    private readonly decisionConfigStorageService = inject(DecisionConfigStorageService);
    private readonly openaiRealtimeConfigStorageService = inject(OpenAIRealtimeConfigStorageService);
    private readonly elevenLabsRealtimeConfigStorageService = inject(ElevenLabsRealtimeConfigStorageService);
    private readonly geminiRealtimeConfigStorageService = inject(GeminiRealtimeConfigStorageService);
    private readonly mcpToolsService = inject(McpToolsService);
    private readonly customToolsService = inject(CustomToolsService);
    private readonly realtimeChannelService = inject(RealtimeChannelService);
    private readonly isRealtimeEnabled = inject(ConfigService).isRealtimeEnabled;

    public readonly secretName = this.data.secretName;
    public readonly nodeTypeLabels = NODE_TYPE_LABELS;

    public readonly status = signal<LoadingState>(LoadingState.LOADING);
    public readonly errorMessage = signal<string | null>(null);
    public readonly usage = signal<SecretUsageSummary | null>(null);

    public readonly expandedFlowName = signal<string | null>(null);

    ngOnInit(): void {
        this.loadUsage();
    }

    public loadUsage(): void {
        this.status.set(LoadingState.LOADING);
        this.secretsApiService
            .getSecretUsage(this.data.secretId)
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({
                next: (response) => {
                    this.usage.set(toSecretUsageSummary(response));
                    this.status.set(LoadingState.LOADED);
                },
                error: (err: HttpErrorResponse) => {
                    this.errorMessage.set(extractHttpErrorMessage(err));
                    this.status.set(LoadingState.ERROR);
                },
            });
    }

    public readonly hiddenUsageTooltip = "You don't have permission to view some of this secret's uses.";

    public readableCount(summary: SecretUsageSummary): number {
        return summary.categories.reduce((sum, category) => sum + category.items.length, 0);
    }

    public toggleFlow(flowName: string): void {
        this.expandedFlowName.set(this.expandedFlowName() === flowName ? null : flowName);
    }

    public isFlowExpanded(flowName: string): boolean {
        return this.expandedFlowName() === flowName;
    }

    public configTypeLabel(type: SecretUsageResourceType): string {
        return CONFIG_TYPE_LABELS.get(type) ?? '';
    }

    /** Twilio channels and voice configs open from voice settings, which the server has only while voice is on. */
    protected canOpen(item: SecretUsageResourceItem): boolean {
        return !VOICE_RESOURCE_TYPES.has(item.type) || this.isRealtimeEnabled;
    }

    public scrollToCategory(key: string): void {
        document.getElementById(`secret-usage-category-${key}`)?.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }

    /** A chip scrolls to its category; the focus follows, so Tab goes on from there rather than from the chips. */
    public focusCategory(index: number): void {
        this.categoryTitles()[index]?.nativeElement.focus({ preventScroll: true });
    }

    public navigateToFlow(flow: SecretUsageFlowItem): void {
        const urlTree = this.router.createUrlTree(['/flows', flow.id]);
        window.open(this.router.serializeUrl(urlTree), '_blank');
    }

    /** Opens the flow with this node's panel expanded; the flow page finds the node by its backend id. */
    public navigateToNode(flow: SecretUsageFlowItem, node: SecretUsageFlowNode): void {
        const urlTree = this.router.createUrlTree(['/flows', flow.id], { queryParams: { nodeId: node.id } });
        window.open(this.router.serializeUrl(urlTree), '_blank');
    }

    public navigateToNamedItem(category: SecretUsageSimpleCategory, item: SecretUsageResourceItem): void {
        if (category.key === 'llm_configs') {
            this.navigateToLlmConfig(item);
        } else if (category.key === 'channels') {
            this.navigateToChannel(item);
        } else {
            this.navigateToTool(item);
        }
    }

    /**
     * Twilio channels open the same Edit dialog the Voice Channels section uses, found by id.
     * Webhook-trigger auth is edited inside the Webhooks section rather than from a
     * channel of its own, so point the user there with a toast instead of failing silently.
     */
    private navigateToChannel(item: SecretUsageResourceItem): void {
        if (item.type !== 'twilio_channel') {
            this.toastService.info('Open from the Webhooks section.');
            return;
        }
        this.realtimeChannelService
            .getChannels()
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe((channels) => {
                const match = channels.find((channel) => channel.id === item.id);
                if (!match) {
                    this.notFound(item.name);
                    return;
                }
                this.dialog.open<boolean, AddEditChannelDialogData>(
                    AddEditChannelDialogComponent,
                    dialogShellConfig({
                        disableClose: true,
                        data: {
                            channel: match,
                            action: 'update',
                            voiceUrlError: match.twilio?.voice_url_error ?? null,
                        } satisfies AddEditChannelDialogData,
                    })
                );
            });
    }

    private notFound(name: string): void {
        this.toastService.error(`Couldn't find "${name}" — it may have been renamed or deleted.`);
    }

    /** Opens the config the row names, found by id: same-named configs are separate rows. */
    private navigateToLlmConfig(item: SecretUsageResourceItem): void {
        switch (item.type) {
            case 'llm_config':
                this.openListedConfig(item, this.llmConfigStorageService.getAllConfigs(), (config) =>
                    this.openModelConfig({ kind: 'llm', configId: config.id })
                );
                return;
            case 'embedding_config':
                this.openListedConfig(item, this.embeddingConfigStorageService.getAllConfigs(), (config) =>
                    this.openModelConfig({ kind: 'embedding', configId: config.id })
                );
                return;
            case 'decision_config':
                this.openListedConfig(item, this.decisionConfigStorageService.getAllConfigs(), (config) =>
                    this.openModelConfig({ kind: 'decision', configId: config.id })
                );
                return;
            // One OpenAI voice config holds both the voice and the transcription key.
            case 'openai_realtime_config':
            case 'openai_realtime_transcription_config':
                this.openFetched(item, this.openaiRealtimeConfigStorageService.getConfig(item.id), (config) =>
                    this.openVoiceConfig({ provider: 'openai', config })
                );
                return;
            case 'elevenlabs_realtime_config':
                this.openFetched(item, this.elevenLabsRealtimeConfigStorageService.getConfig(item.id), (config) =>
                    this.openVoiceConfig({ provider: 'elevenlabs', config })
                );
                return;
            case 'gemini_realtime_config':
                this.openFetched(item, this.geminiRealtimeConfigStorageService.getConfig(item.id), (config) =>
                    this.openVoiceConfig({ provider: 'gemini', config })
                );
                return;
            default:
                this.notFound(item.name);
        }
    }

    private openListedConfig<T extends { id: number }>(
        item: SecretUsageResourceItem,
        configs: Observable<T[]>,
        open: (config: T) => void
    ): void {
        configs.pipe(takeUntilDestroyed(this.destroyRef)).subscribe((loaded) => {
            const match = loaded.find((config) => config.id === item.id);
            if (!match) {
                this.notFound(item.name);
                return;
            }
            open(match);
        });
    }

    /** Opens a record fetched by id, so one created after its list was cached opens too. */
    private openFetched<T>(item: SecretUsageResourceItem, record$: Observable<T>, open: (record: T) => void): void {
        record$.pipe(takeUntilDestroyed(this.destroyRef)).subscribe({
            next: open,
            error: (error: HttpErrorResponse) => this.openFailed(item.name, error),
        });
    }

    /** Only a 404 means the record is gone; a 403 the forbidden interceptor has already toasted. */
    private openFailed(name: string, error: HttpErrorResponse): void {
        if (error.status === 404) {
            this.notFound(name);
            return;
        }
        if (wasHandledByForbiddenInterceptor(error)) return;
        this.toastService.error(extractHttpErrorMessage(error, `Couldn't open "${name}".`));
    }

    private openModelConfig(data: ModelConfigDialogData): void {
        this.dialog.open(ModelConfigDialogComponent, dialogShellConfig({ autoFocus: false, data }));
    }

    /** Opens the voice config in the dialog the AI Models page edits it in. */
    private openVoiceConfig(data: RealtimeConfigDialogData): void {
        this.dialog.open(RealtimeConfigDialogComponent, dialogShellConfig({ disableClose: true, data }));
    }

    private navigateToTool(item: SecretUsageResourceItem): void {
        if (item.type === 'mcp_tool') {
            this.openFetched(item, this.mcpToolsService.getMcpToolById(item.id), (mcpTool) =>
                this.dialog.open(McpToolDialogComponent, dialogShellConfig({ data: { selectedTool: mcpTool } }))
            );
            return;
        }
        this.customToolsService
            .getPythonCodeTools()
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe((customTools) => {
                const match = customTools.find((tool) => tool.id === item.id);
                if (!match) {
                    this.notFound(item.name);
                    return;
                }
                this.dialog.open(CreateCustomToolDialogComponent, {
                    data: { pythonTools: customTools, selectedTool: match },
                });
            });
    }

    public onClose(): void {
        this.dialogRef.close();
    }
}
