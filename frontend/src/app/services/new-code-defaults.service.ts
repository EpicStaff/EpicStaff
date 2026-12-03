import { computed, inject, Injectable, Signal } from '@angular/core';
import { DEFAULT_MCP_INIT_TIMEOUT, DEFAULT_MCP_TIMEOUT } from '@shared/constants';

import { UserPreferencesService } from './auth/user-preferences.service';

/** What new Python nodes and new MCP tools start with, from the user's preferences. */
@Injectable({
    providedIn: 'root',
})
export class NewCodeDefaultsService {
    private readonly preferencesService = inject(UserPreferencesService);

    private readonly code = this.preferencesService.section('code');

    /** The user's template for a new Python node's code; `null` leaves it to the app default. */
    readonly pythonTemplate: Signal<string | null> = computed(() => this.code().python_template);

    /** Seconds a new MCP tool waits for the answer to a request. */
    readonly mcpTimeout: Signal<number> = computed(() => this.code().mcp_timeout ?? DEFAULT_MCP_TIMEOUT);

    /** Seconds a new MCP tool waits for its server session to start. */
    readonly mcpInitTimeout: Signal<number> = computed(() => this.code().mcp_init_timeout ?? DEFAULT_MCP_INIT_TIMEOUT);
}
