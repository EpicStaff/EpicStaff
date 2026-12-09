import { TestBed } from '@angular/core/testing';

import { TourRect, TourTargetGeometry } from './tour-target-geometry';

/** What a browser's checkVisibility() reports hidden; jsdom computes no styles, so the specs hide with these. */
const HIDDEN_BY_DOM = '[hidden], .collapsed, [style*="visibility: hidden"]';

interface Layout {
    moveTo(next: TourRect): void;
}

/** Gives an element the box and visibility jsdom cannot compute. */
function layOut(element: Element, rect: TourRect): Layout {
    let current = rect;
    Object.assign(element, {
        getBoundingClientRect: () => ({
            ...current,
            right: current.left + current.width,
            bottom: current.top + current.height,
        }),
        checkVisibility: () => !element.closest(HIDDEN_BY_DOM),
    });
    return {
        moveTo: (next) => {
            current = next;
        },
    };
}

const BOX: TourRect = { top: 100, left: 40, width: 120, height: 32 };

/** Lets attribute changes reach the geometry: MutationObserver reports them in a microtask. */
async function flushMutations(): Promise<void> {
    await Promise.resolve();
}

/** jsdom has no ResizeObserver; this one remembers what it observes, so a spec can report an element's resize. */
class FakeResizeObserver {
    static readonly instances: FakeResizeObserver[] = [];
    private readonly observed = new Set<Element>();

    constructor(private readonly callback: () => void) {
        FakeResizeObserver.instances.push(this);
    }

    /** What the browser does when `element` changes size. */
    static reportResize(element: Element): void {
        FakeResizeObserver.instances
            .filter((observer) => observer.observed.has(element))
            .forEach((observer) => observer.callback());
    }

    observe(element: Element): void {
        this.observed.add(element);
    }

    disconnect(): void {
        this.observed.clear();
    }
}

describe('TourTargetGeometry', () => {
    let page: HTMLElement;
    let scrollContainer: HTMLElement;
    let section: HTMLElement;
    let targetElement: HTMLElement;
    let changeCount: number;
    let geometry: TourTargetGeometry;

    /** Runs the frames measured after a step starts, so a spec sees only what its own event makes the geometry do. */
    function letLayoutSettle(): void {
        vi.advanceTimersByTime(5000);
    }

    beforeEach(() => {
        vi.useFakeTimers({ toFake: ['requestAnimationFrame', 'cancelAnimationFrame', 'performance'] });
        FakeResizeObserver.instances.length = 0;
        vi.stubGlobal('ResizeObserver', FakeResizeObserver);
        // page > scroll container > section (as tall as its content) > target
        page = document.createElement('div');
        scrollContainer = document.createElement('div');
        scrollContainer.style.overflowY = 'auto';
        section = document.createElement('section');
        targetElement = document.createElement('button');
        section.appendChild(targetElement);
        scrollContainer.appendChild(section);
        page.appendChild(scrollContainer);
        document.body.appendChild(page);
        changeCount = 0;
        geometry = TestBed.runInInjectionContext(() => new TourTargetGeometry(() => changeCount++));
    });

    afterEach(() => {
        geometry.dispose();
        page.remove();
        vi.unstubAllGlobals();
        vi.useRealTimers();
    });

    it('follows a target moved by a nested scroll or a resize, reporting one change per frame', () => {
        const layout = layOut(targetElement, BOX);
        geometry.track(targetElement);
        letLayoutSettle();

        layout.moveTo({ ...BOX, top: 60 });
        scrollContainer.dispatchEvent(new Event('scroll'));
        scrollContainer.dispatchEvent(new Event('scroll'));
        vi.advanceTimersToNextFrame();
        const afterScroll = geometry.rect();
        const changesAfterScroll = changeCount;

        // Content loaded above the target pushes it down without a scroll.
        layout.moveTo({ ...BOX, top: 180 });
        FakeResizeObserver.reportResize(section);
        vi.advanceTimersToNextFrame();

        expect(afterScroll).toEqual({ ...BOX, top: 60 });
        expect(changesAfterScroll).toBe(1);
        expect(geometry.rect()).toEqual({ ...BOX, top: 180 });
        expect(changeCount).toBe(2);
    });

    it('notices a target revealed by an attribute taken off an ancestor, and reports nothing after dispose', async () => {
        const layout = layOut(targetElement, BOX);
        scrollContainer.setAttribute('hidden', '');
        geometry.track(targetElement);
        letLayoutSettle();
        const whileHidden = geometry.rect();

        scrollContainer.removeAttribute('hidden');
        await flushMutations();
        vi.advanceTimersToNextFrame();
        const revealed = geometry.rect();

        geometry.dispose();
        layout.moveTo({ ...BOX, top: 0 });
        scrollContainer.dispatchEvent(new Event('scroll'));
        letLayoutSettle();

        expect(whileHidden).toBeNull();
        expect(revealed).toEqual(BOX);
        expect(changeCount).toBe(1);
    });
});
