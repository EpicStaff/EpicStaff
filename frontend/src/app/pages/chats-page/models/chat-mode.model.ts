// `listen`: the agent stays silent until it hears its wake word. `conversation`: it answers every turn.
export type ChatMode = 'listen' | 'conversation';

// The realtime service's `chat_mode.updated` event: sent once when the session starts and again on each change.
export interface ChatModeUpdatedEvent {
    type: 'chat_mode.updated';
    mode: ChatMode;
    wake_word: string | null;
}

// How a chat is started: `audio: false` connects without touching the microphone ("Start Typing").
export interface ConnectConversationOptions {
    audio: boolean;
}
