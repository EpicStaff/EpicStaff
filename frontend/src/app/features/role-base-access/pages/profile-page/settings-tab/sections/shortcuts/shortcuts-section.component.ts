import { Component, computed, inject } from '@angular/core';
import { rxResource } from '@angular/core/rxjs-interop';
import { ButtonComponent, RadioButtonComponent } from '@shared/components';
import { ChatSendKey } from '@shared/models';
import { chatSendKeyLabel } from '@shared/utils';
import { catchError, of } from 'rxjs';

import { PLATFORM_IS_MAC } from '../../../../../../../core/services/platform-is-mac.token';
import { ActiveOrgService } from '../../../../../../../services/auth/active-org.service';
import { UserPreferencesService } from '../../../../../../../services/auth/user-preferences.service';
import { ShortcutsEditorComponent } from '../../../../../../../visual-programming/components/shortcuts-editor/shortcuts-editor.component';
import { GetGraphLightRequest } from '../../../../../../flows/models/graph.model';
import { FlowsApiService } from '../../../../../../flows/services/flows-api.service';
import { SettingsRowComponent } from '../../settings-section/settings-row.component';
import { SettingsSectionComponent } from '../../settings-section/settings-section.component';

let nextShortcutsSectionId = 0;

/**
 * Settings → Shortcuts: the key that sends a chat message, stored in the `general` section, and the flow editor's
 * shortcuts, edited outside any flow. "Reset to defaults" and "Add shortcut" sit in the section header and call the
 * shortcuts editor, which owns what they do; they leave the send key alone, a choice of two always in sight.
 */
@Component({
    selector: 'app-shortcuts-section',
    templateUrl: './shortcuts-section.component.html',
    styleUrls: ['./shortcuts-section.component.scss'],
    imports: [
        ButtonComponent,
        RadioButtonComponent,
        SettingsRowComponent,
        SettingsSectionComponent,
        ShortcutsEditorComponent,
    ],
})
export class ShortcutsSectionComponent {
    // Declared first: the fields below read them as they are created.
    private readonly flowsApi = inject(FlowsApiService);
    private readonly activeOrgService = inject(ActiveOrgService);
    private readonly preferencesService = inject(UserPreferencesService);
    private readonly isMac = inject(PLATFORM_IS_MAC);

    // Subgraph shortcuts name a flow of the active org; reloaded when the user switches org.
    private readonly flowsResource = rxResource({
        params: () => this.activeOrgService.activeOrgId() ?? undefined,
        stream: () => this.flowsApi.getGraphsLight().pipe(catchError(() => of([] as GetGraphLightRequest[]))),
    });

    protected readonly flows = computed<readonly GetGraphLightRequest[]>(() =>
        this.flowsResource.hasValue() ? this.flowsResource.value() : []
    );

    protected readonly sendKey = this.preferencesService.chatSendKey;

    /** Ctrl+Enter sends with either choice; the hint says so, and which key adds a line, as the chat does. */
    protected readonly sendKeyHint = computed(() =>
        this.sendKey() === 'enter'
            ? `Sends a chat message, as ${chatSendKeyLabel('ctrl_enter', this.isMac)} does. Shift+Enter adds a new line`
            : 'Sends a chat message. Enter adds a new line'
    );

    protected readonly sendKeyOptions: { value: ChatSendKey; label: string }[] = [
        { value: 'enter', label: chatSendKeyLabel('enter', this.isMac) },
        { value: 'ctrl_enter', label: chatSendKeyLabel('ctrl_enter', this.isMac) },
    ];
    protected readonly chatTitleId = `shortcuts-chat-title-${++nextShortcutsSectionId}`;

    protected saveSendKey(value: unknown): void {
        const option = this.sendKeyOptions.find((candidate) => candidate.value === value);
        if (option && option.value !== this.sendKey()) {
            this.preferencesService.patchSection('general', { chat_send_key: option.value });
        }
    }
}
