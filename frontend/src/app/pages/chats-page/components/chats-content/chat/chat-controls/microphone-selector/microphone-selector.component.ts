import { FocusableOption, FocusKeyManager } from '@angular/cdk/a11y';
import { CdkConnectedOverlay, ConnectedPosition, OverlayModule } from '@angular/cdk/overlay';
import { DOCUMENT } from '@angular/common';
import {
    Component,
    computed,
    effect,
    ElementRef,
    inject,
    Injector,
    input,
    output,
    signal,
    untracked,
    viewChild,
    viewChildren,
} from '@angular/core';
import { MatTooltip } from '@angular/material/tooltip';
import { AppSvgIconComponent } from '@shared/components';
import { TooltipOnOverflowDirective } from '@shared/directives';
import { takeUntil } from 'rxjs/operators';

import { SELECTED_MICROPHONE_STORAGE_KEY, WavRecorderService } from '../../../../../services/wav-recorder.service';

/** `split`: the chevron end of the Start Speaking button. `toolbar`: a button of the active conversation's bar. */
export type MicrophoneSelectorAppearance = 'split' | 'toolbar';

interface MicrophoneOption {
    readonly deviceId: string;
    readonly label: string;
}

// Over the whole bar it belongs to, edge to edge with it (it takes the bar's width), so the menu never sticks out past
// the bar. Above it, as the bar sits at the bottom of the chat; below only when there is no room above.
const ABOVE_ANCHOR: ConnectedPosition[] = [
    { originX: 'start', originY: 'top', overlayX: 'start', overlayY: 'bottom', offsetY: -8 },
    { originX: 'start', originY: 'bottom', overlayX: 'start', overlayY: 'top', offsetY: 8 },
];

let nextMicrophoneSelectorId = 0;

/**
 * A chevron button and the microphones it opens. The devices are listed only on the first open, under that click: the
 * browser asks for the microphone only from a user gesture, and a chat started by typing must not ask before the user
 * opens this. A blocked or missing microphone marks the button with a dot and the menu says why; opening it again
 * retries. Picking a microphone saves it for the next recording and emits `deviceChanged`.
 */
@Component({
    selector: 'app-microphone-selector',
    templateUrl: './microphone-selector.component.html',
    styleUrls: ['./microphone-selector.component.scss'],
    imports: [OverlayModule, MatTooltip, AppSvgIconComponent, TooltipOnOverflowDirective],
    host: {
        '[class.microphone-selector--split]': "appearance() === 'split'",
        '[class.microphone-selector--toolbar]': "appearance() === 'toolbar'",
    },
})
export class MicrophoneSelectorComponent {
    readonly appearance = input<MicrophoneSelectorAppearance>('split');
    /** Shown but not usable, e.g. while the conversation connects; the button keeps the focus. */
    readonly disabled = input<boolean>(false);
    /** The bar the menu lines up with and takes the width of (cdkConnectedOverlayMatchWidth). */
    readonly menuAnchor = input.required<HTMLElement>();
    readonly deviceChanged = output<string>();

    private readonly trigger = viewChild.required<ElementRef<HTMLButtonElement>>('trigger');
    private readonly connectedOverlay = viewChild.required(CdkConnectedOverlay);
    private readonly menu = viewChild<ElementRef<HTMLElement>>('menu');
    private readonly unavailableNote = viewChild<ElementRef<HTMLElement>>('unavailableNote');
    private readonly items = viewChildren<ElementRef<HTMLButtonElement>>('item');

    protected readonly isOpen = signal<boolean>(false);
    protected readonly selectedDeviceId = signal<string | null>(null);

    protected readonly options = computed<MicrophoneOption[]>(() =>
        this.wavRecorderService
            .audioDevices()
            .filter((device) => device.kind === 'audioinput' && device.deviceId)
            .map((device) => ({ deviceId: device.deviceId, label: device.label || 'Unnamed microphone' }))
    );

    protected readonly isLoading = computed(() => this.wavRecorderService.isLoadingDevices());

    /** Why there is nothing to pick, once the devices were asked for; null otherwise. */
    protected readonly unavailableMessage = computed(() => {
        if (this.wavRecorderService.permissionBlocked()) {
            return 'Microphone blocked — allow it in the browser';
        }
        if (this.wavRecorderService.isInitialized() && !this.isLoading() && this.options().length === 0) {
            return 'No microphones found';
        }
        return null;
    });

    // The list can arrive without this menu (Start Speaking lists it) or change (a device plugged in or out).
    private readonly syncSelectionWithOptions = effect(() => {
        const options = this.options();
        untracked(() => this.syncSelection(options));
    });

    protected readonly positions = ABOVE_ANCHOR;
    protected readonly label = 'Choose microphone';
    protected readonly unavailableMessageId = `microphone-selector-unavailable-${nextMicrophoneSelectorId++}`;

    private readonly wavRecorderService = inject(WavRecorderService);
    private readonly document = inject(DOCUMENT);
    /** Up/Down (wrapping) and Home/End walk the microphones while the menu is open. */
    private readonly keyManager = new FocusKeyManager<FocusableOption>(
        computed(() =>
            this.items().map(({ nativeElement }) => ({
                // The menu is focused before its first positioning; scrolling to it then would jump the page.
                focus: () => nativeElement.focus({ preventScroll: true }),
            }))
        ),
        inject(Injector)
    )
        .withWrap()
        .withHomeAndEnd();

    protected toggle(): void {
        if (this.disabled()) {
            return;
        }
        if (this.isOpen()) {
            this.isOpen.set(false);
            return;
        }
        this.isOpen.set(true);
        if (this.options().length === 0 && !this.isLoading()) {
            // Synchronously under this click: getUserMedia runs before the first await, so it keeps the user gesture.
            void this.wavRecorderService.ensureDevicesReady();
        }
    }

    protected close(): void {
        this.isOpen.set(false);
    }

    /**
     * The menu is in an overlay, outside the trigger's DOM: it takes the focus on open, on the chosen microphone (else
     * on why there is none, else on itself while the list loads). From then on any click outside it closes it. The
     * overlay's own outside click is not enough: it skips its whole origin, which is the bar, so a click on Start
     * Speaking, Mute or the keyboard toggle would leave the menu open.
     */
    protected onMenuAttached(): void {
        this.focusMenu();
        const overlay = this.connectedOverlay();
        overlay.overlayRef
            .outsidePointerEvents()
            .pipe(takeUntil(overlay.detach))
            .subscribe((event) => {
                // The chevron's own click toggles the menu.
                const target = event.composedPath()[0];
                if (target instanceof Node && this.trigger().nativeElement.contains(target)) {
                    return;
                }
                this.close();
            });
    }

    /**
     * Keys while open (the overlay receives them wherever the focus is): the arrows and Home/End move between the
     * microphones, Enter and Space pick the focused one (its own click). Escape (which the overlay handles too) and Tab
     * close it, back to the chevron; Tab then goes on from it, as if the menu came right after it.
     */
    protected onMenuKeydown(event: KeyboardEvent): void {
        if (event.key === 'Escape' || event.key === 'Tab') {
            // Shift+Tab stops on the chevron itself: the menu comes right after it.
            if (event.key === 'Tab' && event.shiftKey) {
                event.preventDefault();
            }
            this.closeToTrigger();
            return;
        }
        const focusedIndex = this.items().findIndex(
            ({ nativeElement }) => nativeElement === this.document.activeElement
        );
        this.keyManager.updateActiveItem(focusedIndex);
        this.keyManager.onKeydown(event);
    }

    protected choose(option: MicrophoneOption): void {
        this.closeToTrigger();
        if (option.deviceId === this.selectedDeviceId()) {
            return;
        }
        this.select(option.deviceId);
    }

    private focusMenu(): void {
        const selectedIndex = this.options().findIndex((option) => option.deviceId === this.selectedDeviceId());
        if (this.items().length > 0) {
            this.keyManager.setActiveItem(Math.max(selectedIndex, 0));
            return;
        }
        (this.unavailableNote() ?? this.menu())?.nativeElement.focus({ preventScroll: true });
    }

    private closeToTrigger(): void {
        this.trigger().nativeElement.focus();
        this.isOpen.set(false);
    }

    /** Saves the pick for the next recording and tells the conversation, which moves to it. */
    private select(deviceId: string): void {
        this.selectedDeviceId.set(deviceId);
        localStorage.setItem(SELECTED_MICROPHONE_STORAGE_KEY, deviceId);
        this.deviceChanged.emit(deviceId);
    }

    /**
     * Keeps the shown choice on a listed device: the current one, else the saved one, else the default or the first.
     * When the chosen one goes (unplugged), the one taken instead is emitted like a pick, so a conversation recording
     * from the one gone moves to it. A first choice, made before anything was chosen, is only saved.
     */
    private syncSelection(options: MicrophoneOption[]): void {
        if (!options.length) {
            this.selectedDeviceId.set(null);
            return;
        }

        const isListed = (deviceId: string | null): deviceId is string =>
            deviceId !== null && options.some((option) => option.deviceId === deviceId);

        const previous = this.selectedDeviceId();
        if (isListed(previous)) {
            return;
        }

        const saved = localStorage.getItem(SELECTED_MICROPHONE_STORAGE_KEY);
        const next = isListed(saved)
            ? saved
            : (options.find((option) => option.deviceId === 'default')?.deviceId ?? options[0].deviceId);

        if (previous !== null) {
            this.select(next);
            return;
        }
        this.selectedDeviceId.set(next);
        localStorage.setItem(SELECTED_MICROPHONE_STORAGE_KEY, next);
    }
}
