import { FrontendBuild, SystemInfo } from '../models/system-info.model';
import { diagnosticsText } from './build-info.util';

const SHA = '3f9c2a1e8b7d4c5a6e9f0123456789abcdef0123';

function systemInfo(overrides: Partial<SystemInfo> = {}): SystemInfo {
    return {
        version: 'v1.6.0',
        git_ref: 'main',
        git_sha: SHA,
        commit_date: '2026-11-24T08:00:00Z',
        import_version: 6,
        timezone: 'UTC',
        features: { chats: true, plugins: false, session_audit: true, user_audit: false },
        ...overrides,
    };
}

const FRONTEND: FrontendBuild = { gitSha: SHA, commitDate: '2026-11-24T08:00:00Z' };
const PAGE = { origin: 'https://host', pathname: '/flows/12' };
const NOW = new Date('2026-11-24T12:00:00.000Z');

describe('diagnosticsText', () => {
    it('lists the build, the features, the browser and the page', () => {
        expect(diagnosticsText(systemInfo(), FRONTEND, PAGE, 'TestBrowser/1.0', NOW)).toBe(
            [
                'EpicStaff v1.6.0',
                'Branch: main',
                `Backend commit: ${SHA} (2026-11-24)`,
                `Frontend commit: ${SHA} (2026-11-24)`,
                'Import/export format: 6',
                'Chats: on · Plugins: off · Session audit: on · User audit: off',
                'Browser: TestBrowser/1.0',
                'Page: https://host/flows/12',
                'Copied: 2026-11-24T12:00:00.000Z',
            ].join('\n')
        );
    });

    it('writes unknown for a missing commit, date or branch', () => {
        const text = diagnosticsText(
            systemInfo({ version: null, git_ref: null, git_sha: null, commit_date: null }),
            { gitSha: null, commitDate: null },
            PAGE,
            'TestBrowser/1.0',
            NOW
        );

        expect(text).toContain('EpicStaff local\nBranch: unknown\n');
        expect(text).toContain('Backend commit: unknown (unknown)');
        expect(text).toContain('Frontend commit: unknown (unknown)');
    });
});
