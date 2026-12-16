import { Provider } from '@angular/core';
import { APP_STORAGE } from '@shared/services';

import { ElevenLabsRealtimeConfigStorageService } from './services/llms/elevenlabs-realtime-config-storage.service';
import { GeminiRealtimeConfigStorageService } from './services/llms/gemini-realtime-config-storage.service';
import { OpenAIRealtimeConfigStorageService } from './services/llms/openai-realtime-config-storage.service';

export function provideConfigureModelsStorages(): Provider[] {
    return [
        { provide: APP_STORAGE, useExisting: OpenAIRealtimeConfigStorageService, multi: true },
        { provide: APP_STORAGE, useExisting: GeminiRealtimeConfigStorageService, multi: true },
        { provide: APP_STORAGE, useExisting: ElevenLabsRealtimeConfigStorageService, multi: true },
    ];
}
