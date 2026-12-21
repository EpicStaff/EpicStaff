import { Dialog } from '@angular/cdk/dialog';
import { CdkMenu, CdkMenuItem, CdkMenuTrigger } from '@angular/cdk/menu';
import { ConnectedPosition } from '@angular/cdk/overlay';
import {
    afterNextRender,
    ChangeDetectionStrategy,
    Component,
    computed,
    DestroyRef,
    inject,
    Injector,
    OnInit,
    signal,
    viewChild,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { MatTooltip } from '@angular/material/tooltip';
import { ActivatedRoute, Router } from '@angular/router';
import {
    AuthorshipDetailsDialogService,
    ButtonComponent,
    ConfirmationDialogService,
    dialogShellConfig,
    FetchErrorStateComponent,
    HintMessageComponent,
    LoadingSpinnerComponent,
} from '@shared/components';
import { HasPermissionDirective } from '@shared/directives';
import { ActionCode, RealtimeChannel, ResourceCode } from '@shared/models';
import { RealtimeChannelService } from '@shared/services';
import { movedToRecycleBinMessage, takeQueryParams } from '@shared/utils';

import { LoadingState } from '../../../../core/enums/loading-state.enum';
import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ToastService } from '../../../../services/notifications';
import { RecycleBinSettingsService } from '../../../../services/recycle-bin';
import { AgentDefinition } from '../../../agent-definitions/models/agent-definition.model';
import { AgentDefinitionsApiService } from '../../../agent-definitions/services/agent-definitions-api.service';
import {
    AddEditChannelDialogComponent,
    AddEditChannelDialogData,
} from './add-edit-channel-dialog/add-edit-channel-dialog.component';
import { ChannelEnabledSwitchComponent } from './channel-enabled-switch/channel-enabled-switch.component';

@Component({
    selector: 'app-voice-settings-tab',
    templateUrl: './voice-settings-section.component.html',
    styleUrls: ['./voice-settings-section.component.scss'],
    imports: [
        ButtonComponent,
        LoadingSpinnerComponent,
        HasPermissionDirective,
        FetchErrorStateComponent,
        HintMessageComponent,
        CdkMenuTrigger,
        CdkMenu,
        CdkMenuItem,
        MatTooltip,
        ChannelEnabledSwitchComponent,
    ],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class VoiceSettingsSectionComponent implements OnInit {
    private readonly addButton = viewChild('addButton', { read: ButtonComponent });

    private channelService = inject(RealtimeChannelService);
    private agentDefinitionsApi = inject(AgentDefinitionsApiService);
    private dialog = inject(Dialog);
    private confirmationDialogService = inject(ConfirmationDialogService);
    private readonly authorshipDetailsDialog = inject(AuthorshipDetailsDialogService);
    private toastService = inject(ToastService);
    private destroyRef = inject(DestroyRef);
    private readonly recycleBinSettings = inject(RecycleBinSettingsService);
    private readonly injector = inject(Injector);
    private readonly permissions = inject(PermissionsService);
    private readonly route = inject(ActivatedRoute);
    private readonly router = inject(Router);
    // `?channelId=`, taken from the URL at init and opened after the first load
    private linkedChannelId: string | undefined;

    status = signal<LoadingState>(LoadingState.IDLE);

    channels = signal<RealtimeChannel[]>([]);
    private agentDefinitions = signal<AgentDefinition[]>([]);

    agentDefinitionMap = computed<Map<number, string>>(
        () => new Map(this.agentDefinitions().map((d) => [d.id, d.name]))
    );

    /**
     * Why Twilio cannot reach this server's voice addresses, in the server's words; `null` when it can. The verdict is
     * the same for every channel, so the first Twilio channel speaks for all; with none there is nothing to warn about.
     */
    protected readonly voiceUrlError = computed<string | null>(
        () => this.channels().find((channel) => channel.twilio)?.twilio?.voice_url_error ?? null
    );

    protected readonly canUpdateChannels = computed(() => this.permissions.can(ResourceCode.Voice, ActionCode.Update));

    // Below the ⋮ button, right edges aligned; flips above when there is no room.
    protected readonly menuPositions: ConnectedPosition[] = [
        { originX: 'end', originY: 'bottom', overlayX: 'end', overlayY: 'top', offsetY: 4 },
        { originX: 'end', originY: 'top', overlayX: 'end', overlayY: 'bottom', offsetY: -4 },
    ];

    ngOnInit(): void {
        this.linkedChannelId = takeQueryParams(this.route, this.router, ['channelId']).channelId;
        this.loadAll();

        this.channelService.channelsChanged$
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe(() => this.refreshChannels());
    }

    retry(): void {
        this.loadAll();
    }

    private loadAll(): void {
        this.status.set(LoadingState.LOADING);

        this.channelService
            .getChannels()
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({
                next: (channels) => {
                    this.channels.set(channels);
                    this.status.set(LoadingState.LOADED);
                    this.openLinkedChannel();
                },
                error: () => this.status.set(LoadingState.ERROR),
            });

        this.agentDefinitionsApi
            .getAgentDefinitions()
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({ next: (defs) => this.agentDefinitions.set(defs), error: () => {} });
    }

    /**
     * `?channelId=` opens that channel as its Edit button does, once, after the first load. A viewer without that button
     * gets the list only. An unknown id is ignored.
     */
    private openLinkedChannel(): void {
        const channelId = this.linkedChannelId;
        this.linkedChannelId = undefined;
        const channel = this.channels().find((candidate) => candidate.id === Number(channelId));
        if (channel && this.permissions.can(ResourceCode.Voice, ActionCode.Update)) this.onEditChannel(channel);
    }

    getStreamUrl(channel: RealtimeChannel): string | null {
        const voiceUrl = channel.twilio?.voice_url;
        if (!voiceUrl) return null;
        // Only the host: the stream is always secure, whatever scheme the voice address has.
        try {
            return `wss://${new URL(voiceUrl).host}/voice/${channel.token}/stream`;
        } catch {
            return null;
        }
    }

    onAddChannel(): void {
        const ref = this.dialog.open<boolean, AddEditChannelDialogData>(
            AddEditChannelDialogComponent,
            dialogShellConfig({
                disableClose: true,
                data: {
                    channel: null,
                    action: 'create',
                    voiceUrlError: this.voiceUrlError(),
                } satisfies AddEditChannelDialogData,
            })
        );
        ref.closed.pipe(takeUntilDestroyed(this.destroyRef)).subscribe((saved) => {
            if (saved) this.refreshChannels();
        });
    }

    onEditChannel(channel: RealtimeChannel): void {
        const ref = this.dialog.open<boolean, AddEditChannelDialogData>(
            AddEditChannelDialogComponent,
            dialogShellConfig({
                disableClose: true,
                data: {
                    channel,
                    action: 'update',
                    voiceUrlError: this.voiceUrlError(),
                } satisfies AddEditChannelDialogData,
            })
        );
        ref.closed.pipe(takeUntilDestroyed(this.destroyRef)).subscribe((saved) => {
            if (saved) this.refreshChannels();
        });
    }

    /**
     * The menu item closes the menu itself once this returns, focusing its trigger; the details
     * dialog has already recorded the focused menu item by then, so it is told to close back to
     * the ⋮ button instead.
     */
    protected onViewDetails(channel: RealtimeChannel, menuTriggerButton: HTMLElement): void {
        this.authorshipDetailsDialog.open('Channel Details', channel, menuTriggerButton);
    }

    /**
     * Escape must close only the menu, not the Configure Models dialog under it: CdkMenu lets
     * Escape bubble on to the overlay keyboard dispatcher after destroying the menu view, so the
     * focused item intercepts it first and closes the menu the way CdkMenu would.
     */
    protected onMenuItemEscape(event: Event, menuTrigger: CdkMenuTrigger, menuTriggerButton: HTMLElement): void {
        event.stopPropagation();
        menuTrigger.close();
        menuTriggerButton.focus();
    }

    onDeleteChannel(channel: RealtimeChannel): void {
        this.confirmationDialogService
            .confirmMoveToRecycleBin(channel.name, this.recycleBinSettings.retentionDays())
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe((result) => {
                if (result === true) {
                    this.channelService
                        .deleteChannel(channel.id)
                        .pipe(takeUntilDestroyed(this.destroyRef))
                        .subscribe({
                            next: () => {
                                this.channels.update((chs) => chs.filter((c) => c.id !== channel.id));
                                // The card took its focused Delete button along.
                                afterNextRender(() => this.addButton()?.focus(), { injector: this.injector });
                                this.toastService.success(
                                    movedToRecycleBinMessage(1, 'voice channel', 'voice channels')
                                );
                            },
                            error: () => this.toastService.error('Failed to delete channel'),
                        });
                }
            });
    }

    /** Shows the channel the card's switch took online or offline as the backend returned it, without a reload. */
    protected onChannelSwitched(updated: RealtimeChannel): void {
        this.channels.update((list) => list.map((channel) => (channel.id === updated.id ? updated : channel)));
    }

    private refreshChannels(): void {
        this.channelService
            .getChannels()
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({ next: (channels) => this.channels.set(channels), error: () => {} });
    }

    protected readonly ResourceCode = ResourceCode;
    protected readonly ActionCode = ActionCode;
}
