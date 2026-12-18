import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';

import { FlowFilesDialogService } from '../../../../services/flow-files-dialog.service';
import { SurfaceFileRequestNoteEntry, SurfaceFileRequestsNoteComponent } from './surface-file-requests-note.component';

const NO_ACCESS_SENTENCE = 'This flow gives the agent no access to "finance/".';
const NO_ACCESS_ASKED = 'The surface Finance asks for View, Edit.';

/** The surface Finance asks View and Edit on the folder `finance/`; the flow gives `givenActions` of it. */
function financeRequest(givenActions: SurfaceFileRequestNoteEntry['givenActions']): SurfaceFileRequestNoteEntry {
    return { path: 'finance/', surfaceName: 'Finance', requestedActions: ['read', 'update'], givenActions };
}

describe('SurfaceFileRequestsNoteComponent', () => {
    const openFlowFiles = vi.fn();

    function render(surfaceFileRequests: SurfaceFileRequestNoteEntry[]): HTMLElement {
        openFlowFiles.mockClear();
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: FlowFilesDialogService, useValue: { open: openFlowFiles } },
            ],
        });
        const fixture = TestBed.createComponent(SurfaceFileRequestsNoteComponent);
        fixture.componentRef.setInput('surfaceFileRequests', surfaceFileRequests);
        fixture.detectChanges();
        return fixture.nativeElement as HTMLElement;
    }

    const text = (element: HTMLElement): string => (element.textContent ?? '').replace(/\s+/g, ' ').trim();

    it('names a folder the flow gives nothing of, with the surface and what it asks, and offers to open the flow files', () => {
        const note = render([financeRequest([])]);

        expect(text(note)).toContain(NO_ACCESS_SENTENCE);
        expect(text(note)).toContain(NO_ACCESS_ASKED);
        const link = Array.from(note.querySelectorAll<HTMLElement>('a, button')).find(
            (element) => text(element) === 'Open flow files'
        );
        link!.click();
        expect(openFlowFiles).toHaveBeenCalledTimes(1);
    });

    it("names the node's own surface as the one that asks when the request is the local surface's", () => {
        const note = render([{ ...financeRequest([]), surfaceName: null }]);

        expect(text(note)).toContain(`${NO_ACCESS_SENTENCE} This node's own surface asks for View, Edit.`);
    });

    it('notes quietly what the agent asks and gets when the flow gives less, without the no-access sentence', () => {
        const note = render([financeRequest(['read'])]);

        expect(text(note)).toContain('In this flow the agent gets less than its surfaces ask.');
        expect(text(note)).toContain('"finance/": asks View, Edit; gets View.');
        expect(text(note)).not.toContain('This flow gives the agent no access');
    });

    it('renders nothing when the flow gives all that is asked', () => {
        const note = render([financeRequest(['read', 'update'])]);

        expect(note.children.length).toBe(0);
        expect(text(note)).toBe('');
    });
});
