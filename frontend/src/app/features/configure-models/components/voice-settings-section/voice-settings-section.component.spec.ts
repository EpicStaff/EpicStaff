import { Dialog, DialogRef } from '@angular/cdk/dialog';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter, Router } from '@angular/router';
import { ConfirmationDialogService } from '@shared/components';
import { RealtimeChannel } from '@shared/models';
import { RealtimeChannelService } from '@shared/services';
import { of, Subject } from 'rxjs';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ToastService } from '../../../../services/notifications';
import { AgentDefinitionsApiService } from '../../../agent-definitions/services/agent-definitions-api.service';
import { AddEditChannelDialogComponent } from './add-edit-channel-dialog/add-edit-channel-dialog.component';
import { VoiceSettingsSectionComponent } from './voice-settings-section.component';

const CHANNEL: RealtimeChannel = {
    id: 8,
    name: 'Support line 8',
    channel_type: 'twilio',
    token: 'token-8',
    realtime_agent: null,
    realtime_agent_definition: null,
    is_enabled: true,
    created_by: null,
    created_at: null,
    last_edited_by: null,
    last_edited_at: null,
};

// jsdom has no ResizeObserver; the overflow directive behind the header's <app-button> only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

describe('VoiceSettingsSectionComponent', () => {
    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => vi.unstubAllGlobals());

    async function openAt(
        url: string,
        canWrite: boolean
    ): Promise<{
        open: ReturnType<typeof vi.spyOn>;
        router: Router;
        fixture: ComponentFixture<VoiceSettingsSectionComponent>;
    }> {
        TestBed.configureTestingModule({
            providers: [
                provideRouter([]),
                {
                    provide: RealtimeChannelService,
                    useValue: { getChannels: () => of([CHANNEL]), channelsChanged$: new Subject<void>() },
                },
                { provide: AgentDefinitionsApiService, useValue: { getAgentDefinitions: () => of([]) } },
                { provide: ConfirmationDialogService, useValue: {} },
                { provide: ToastService, useValue: {} },
                { provide: PermissionsService, useValue: { can: () => canWrite } },
            ],
        });
        const open = vi
            .spyOn(TestBed.inject(Dialog), 'open')
            .mockReturnValue({ closed: of(false) } as unknown as DialogRef<unknown, unknown>);
        const router = TestBed.inject(Router);
        await router.navigateByUrl(url);
        const fixture = TestBed.createComponent(VoiceSettingsSectionComponent);
        fixture.detectChanges();
        await fixture.whenStable();
        return { open, router, fixture };
    }

    it('opens the channel for editing for a user who may edit, and opens nothing for a viewer', async () => {
        const editor = await openAt(`/?channelId=${CHANNEL.id}`, true);

        expect(editor.open).toHaveBeenCalledExactlyOnceWith(
            AddEditChannelDialogComponent,
            expect.objectContaining({ data: { channel: CHANNEL, action: 'update', voiceUrlError: null } })
        );
        expect(editor.router.url).toBe('/');

        TestBed.resetTestingModule();
        const viewer = await openAt(`/?channelId=${CHANNEL.id}`, false);

        expect(viewer.open).not.toHaveBeenCalled();
    });

    it('shows Edit and Delete on a channel card only to a user who may change voice channels', async () => {
        const editor = (await openAt('/', true)).fixture.nativeElement as HTMLElement;

        expect(editor.querySelector('[aria-label="Edit Support line 8"]')).not.toBeNull();
        expect(editor.querySelector('[aria-label="Delete Support line 8"]')).not.toBeNull();

        TestBed.resetTestingModule();
        const viewer = (await openAt('/', false)).fixture.nativeElement as HTMLElement;

        expect(viewer.querySelector('[aria-label="Edit Support line 8"]')).toBeNull();
        expect(viewer.querySelector('[aria-label="Delete Support line 8"]')).toBeNull();
    });
});
