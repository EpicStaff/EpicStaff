// chat.component.ts

import { ChangeDetectionStrategy, Component, effect, inject, signal, viewChild } from '@angular/core';
import { FormsModule } from '@angular/forms';

import { ChatsService } from '../../../services/chats.service';
import { ChatControlsComponent } from './chat-controls/chat-controls.component';
import { ChatHeaderComponent } from './chat-header/chat-header.component';
import { ChatMessagesComponent } from './chat-messages/chat-messages.component';

/** Space between the last message and the top of the controls bar. */
const CONTROLS_BAR_GAP_PX = 16;

@Component({
    selector: 'app-chat',
    imports: [FormsModule, ChatMessagesComponent, ChatHeaderComponent, ChatControlsComponent],
    templateUrl: './chat.component.html',
    changeDetection: ChangeDetectionStrategy.Eager,
    styleUrls: ['./chat.component.scss'],
})
export class ChatComponent {
    private readonly chatControls = viewChild(ChatControlsComponent);

    /** How much of the messages list the floating controls bar covers, from the bottom edge up. */
    protected readonly controlsBarInset = signal(0);

    // The bar changes height with the text field, its growing textarea and the wake-word hint.
    private readonly observeControlsBar = effect((onCleanup) => {
        const chatControls = this.chatControls();
        if (!chatControls) return;

        const controlsBar = chatControls.controlsBar().nativeElement;
        const observer = new ResizeObserver(() => this.controlsBarInset.set(this.measureInset(controlsBar)));
        observer.observe(controlsBar);
        onCleanup(() => observer.disconnect());
    });

    private readonly chatsService = inject(ChatsService);

    get hasSelection(): boolean {
        return this.chatsService.selectedChatAgent$() !== null;
    }

    private measureInset(controlsBar: HTMLElement): number {
        const bottomOffset = parseFloat(getComputedStyle(controlsBar).marginBottom) || 0;
        return controlsBar.offsetHeight + bottomOffset + CONTROLS_BAR_GAP_PX;
    }
}
