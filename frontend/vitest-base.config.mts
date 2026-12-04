import { defineConfig } from 'vitest/config';

// Vitest's default of one worker per CPU, each heap free to grow to ~2 GB before collecting,
// exhausts RAM on many-core machines; 2 workers with a 1 GB heap keep a full run under ~5.5 GB.
export default defineConfig({
    test: {
        maxWorkers: 2,
        execArgv: ['--max-old-space-size=1024'],
    },
});
