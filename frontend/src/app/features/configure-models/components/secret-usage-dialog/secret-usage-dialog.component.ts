import { Dialog, DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { ComponentType } from '@angular/cdk/overlay';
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
    FlowNodeListComponent,
    HelpTooltipComponent,
    HiddenItemLockComponent,
    LoadingSpinnerComponent,
    ModelConfigDialogComponent,
    ModelConfigDialogData,
    TranscriptionModelConfigDialogComponent,
    VoiceModelConfigDialogComponent,
} from '@shared/components';
import { NodeType, SecretUsageResourceType } from '@shared/models';
import {
    EmbeddingConfigStorageService,
    LlmConfigStorageService,
    RealtimeChannelService,
    RealtimeConfigStorageService,
    SecretsApiService,
    SystemOneConfigStorageService,
    TranscriptionConfigStorageService,
} from '@shared/services';
import { extractHttpErrorMessage } from '@shared/utils';
import { Observable } from 'rxjs';

import { LoadingState } from '../../../../core/enums/loading-state.enum';
import { McpToolDialogComponent } from '../../../../features/tools/components/mcp-tool-dialog/mcp-tool-dialog.component';
import { CustomToolsService } from '../../../../features/tools/services/custom-tools/custom-tools.service';
import { McpToolsService } from '../../../../features/tools/services/mcp-tools/mcp-tools.service';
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
import { SystemOneConfigDialogComponent } from '../system-one-config-dialog/system-one-config-dialog.component';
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
    ['realtime_config', 'Voice'],
    ['realtime_transcription_config', 'Transcription'],
    ['system_one_config', 'System One'],
    ['twilio_channel', 'Twilio Channel'],
    ['webhook_trigger_auth', 'Webhook Auth'],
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
    private readonly realtimeConfigStorageService = inject(RealtimeConfigStorageService);
    private readonly transcriptionConfigStorageService = inject(TranscriptionConfigStorageService);
    private readonly systemOneConfigStorageService = inject(SystemOneConfigStorageService);
    private readonly mcpToolsService = inject(McpToolsService);
    private readonly customToolsService = inject(CustomToolsService);
    private readonly realtimeChannelService = inject(RealtimeChannelService);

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
     * Twilio channels open the same Edit dialog the Voice Channels section uses, found by name.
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
                const match = channels.find((channel) => channel.name === item.name);
                if (!match) {
                    this.notFound(item.name);
                    return;
                }
                this.dialog.open<boolean, AddEditChannelDialogData>(AddEditChannelDialogComponent, {
                    disableClose: true,
                    data: { channel: match, action: 'update', voiceUrlError: match.twilio?.voice_url_error ?? null },
                });
            });
    }

    private notFound(name: string): void {
        this.toastService.error(`Couldn't find "${name}" — it may have been renamed or deleted.`);
    }

    private navigateToLlmConfig(item: SecretUsageResourceItem): void {
        const target = this.llmConfigTarget(item.type);
        if (!target) {
            this.notFound(item.name);
            return;
        }
        target
            .configs()
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe((configs) => {
                const match = configs.find((config) => config.custom_name === item.name);
                if (!match) {
                    this.notFound(item.name);
                    return;
                }
                target.open(match.id);
            });
    }

    private llmConfigTarget(
        type: SecretUsageResourceType
    ): { configs: () => Observable<{ id: number; custom_name: string }[]>; open: (configId: number) => void } | null {
        switch (type) {
            case 'llm_config':
                return {
                    configs: () => this.llmConfigStorageService.getAllConfigs(),
                    open: (configId) => this.openModelConfig({ kind: 'llm', configId }),
                };
            case 'embedding_config':
                return {
                    configs: () => this.embeddingConfigStorageService.getAllConfigs(),
                    open: (configId) => this.openModelConfig({ kind: 'embedding', configId }),
                };
            case 'realtime_config':
                return {
                    configs: () => this.realtimeConfigStorageService.getAllConfigs(),
                    open: (configId) => this.openConfigDialog(VoiceModelConfigDialogComponent, configId),
                };
            case 'realtime_transcription_config':
                return {
                    configs: () => this.transcriptionConfigStorageService.getAllConfigs(),
                    open: (configId) => this.openConfigDialog(TranscriptionModelConfigDialogComponent, configId),
                };
            case 'system_one_config':
                return {
                    configs: () => this.systemOneConfigStorageService.getAllConfigs(),
                    open: (configId) => this.openSystemOneConfig(configId),
                };
            default:
                return null;
        }
    }

    /** The shared LLM and embedding dialog sizes itself. */
    private openModelConfig(data: ModelConfigDialogData): void {
        this.dialog.open(ModelConfigDialogComponent, { autoFocus: false, data });
    }

    /** The System One dialog sizes itself. */
    private openSystemOneConfig(configId: number): void {
        this.dialog.open(SystemOneConfigDialogComponent, { autoFocus: false, data: { configId } });
    }

    private openConfigDialog(component: ComponentType<unknown>, configId: number): void {
        this.dialog.open(component, {
            height: '800px',
            maxHeight: '90vh',
            width: '560px',
            autoFocus: false,
            data: { configId },
        });
    }

    private navigateToTool(item: SecretUsageResourceItem): void {
        if (item.type === 'mcp_tool') {
            this.mcpToolsService
                .getMcpTools({ name: item.name })
                .pipe(takeUntilDestroyed(this.destroyRef))
                .subscribe((mcpTools) => {
                    const match = mcpTools.find((tool) => tool.name === item.name);
                    if (!match) {
                        this.notFound(item.name);
                        return;
                    }
                    this.dialog.open(McpToolDialogComponent, {
                        data: { selectedTool: match },
                        maxWidth: '95vw',
                        maxHeight: '90vh',
                        autoFocus: true,
                    });
                });
            return;
        }
        this.customToolsService
            .getPythonCodeTools()
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe((customTools) => {
                const match = customTools.find((tool) => tool.name === item.name);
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
