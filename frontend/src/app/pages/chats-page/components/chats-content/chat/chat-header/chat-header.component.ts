import { ChangeDetectionStrategy, Component, inject } from '@angular/core';

import { ChatAgentVM } from '../../../../models/chat-agent.model';
import { ChatsService } from '../../../../services/chats.service';
import { ConsoleService } from '../../../../services/console.service';
import { TinyAudioVisualizerComponent } from '../chat-controls/frequency-circle/frequency-circle.component';

@Component({
    selector: 'app-chat-header',
    imports: [TinyAudioVisualizerComponent],
    templateUrl: './chat-header.component.html',
    styleUrls: ['./chat-header.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ChatHeaderComponent {
    readonly chatsService = inject(ChatsService);
    readonly consoleService = inject(ConsoleService);

    get vm(): ChatAgentVM | null {
        return this.chatsService.selectedAgentVM$();
    }
}
