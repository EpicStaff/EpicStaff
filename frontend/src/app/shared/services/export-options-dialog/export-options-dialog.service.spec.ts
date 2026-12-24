import { Dialog } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { ApplicationRef } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { ExportEntityLabels, ExportOptions } from '@shared/models';

import { ExportOptionsDialogService } from './export-options-dialog.service';

const AGENTS: ExportEntityLabels = { singular: 'agent', plural: 'agents' };

class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

describe('ExportOptionsDialogService', () => {
    beforeEach(() => {
        // jsdom has no ResizeObserver; the dialog's footer buttons collapse on overflow and need one.
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        TestBed.configureTestingModule({
            providers: [provideHttpClient(), provideHttpClientTesting()],
        });
    });

    afterEach(() => {
        TestBed.inject(Dialog).closeAll();
        vi.unstubAllGlobals();
    });

    /** Opens the dialog and returns what it emitted so far, whether it completed, and the dialog element. */
    async function ask(
        count: number,
        labels: ExportEntityLabels
    ): Promise<{ answers: ExportOptions[]; completed: () => boolean; dialog: HTMLElement }> {
        const answers: ExportOptions[] = [];
        let completed = false;
        TestBed.inject(ExportOptionsDialogService)
            .ask(count, labels)
            .subscribe({ next: (answer) => answers.push(answer), complete: () => (completed = true) });
        await settle();
        const dialog = document.querySelector<HTMLElement>('[role="dialog"]')!;
        return { answers, completed: () => completed, dialog };
    }

    async function settle(): Promise<void> {
        await TestBed.inject(ApplicationRef).whenStable();
    }

    async function click(element: HTMLElement | null): Promise<void> {
        element!.click();
        await settle();
    }

    function button(dialog: HTMLElement, label: string): HTMLButtonElement | null {
        return (
            [...dialog.querySelectorAll<HTMLButtonElement>('button')].find(
                (candidate) => candidate.textContent?.trim() === label
            ) ?? null
        );
    }

    it.each([
        { action: 'leaves the box checked', clearBox: false, includeKnowledge: true },
        { action: 'clears the box', clearBox: true, includeKnowledge: false },
    ])(
        'exports with includeKnowledge $includeKnowledge when the user $action',
        async ({ clearBox, includeKnowledge }) => {
            const { answers, completed, dialog } = await ask(3, AGENTS);

            if (clearBox) await click(dialog.querySelector<HTMLInputElement>('input[type="checkbox"]'));
            await click(button(dialog, 'Export'));

            expect(answers).toEqual([{ includeKnowledge }]);
            expect(completed()).toBe(true);
        }
    );
});
