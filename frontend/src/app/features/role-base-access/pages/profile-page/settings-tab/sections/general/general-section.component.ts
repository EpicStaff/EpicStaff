import { Component, computed, DestroyRef, effect, inject, viewChild } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { FormControl, FormGroup, ReactiveFormsModule } from '@angular/forms';
import { ButtonComponent, ConfirmationDialogService, TimezoneSelectorComponent } from '@shared/components';
import { normalizeIana } from '@shared/utils';

import { UserPreferencesService } from '../../../../../../../services/auth/user-preferences.service';
import { confirmResetToDefaults } from '../../settings-section/confirm-reset-to-defaults';
import { SettingsRowComponent } from '../../settings-section/settings-row.component';
import { SettingsSectionComponent } from '../../settings-section/settings-section.component';
import { ListsSettingsComponent } from './lists-settings/lists-settings.component';

/**
 * Settings → General: the zone dates are shown in and how lists open. The zone is stored in the `general` section, the
 * lists' settings in the `lists` section; "Reset to defaults" in the header clears both at once. The chat send key, also
 * in `general`, is set on the Shortcuts tab and kept here.
 */
@Component({
    selector: 'app-general-section',
    templateUrl: './general-section.component.html',
    styleUrls: ['./general-section.component.scss'],
    imports: [
        ButtonComponent,
        ListsSettingsComponent,
        ReactiveFormsModule,
        SettingsRowComponent,
        SettingsSectionComponent,
        TimezoneSelectorComponent,
    ],
})
export class GeneralSectionComponent {
    private readonly listsSettings = viewChild.required(ListsSettingsComponent);

    // Declared first: the fields below read it as they are created.
    private readonly preferencesService = inject(UserPreferencesService);

    private readonly general = this.preferencesService.section('general');

    /** Whether anything on the tab differs from its default, so "Reset to defaults" has something to do. */
    protected readonly hasOverrides = computed(() => {
        return this.general().display_timezone !== null || this.listsSettings().hasOverrides();
    });

    /**
     * Shows the stored zone; `null`, a zone not chosen, shows as "Use browser timezone", so the user can tell it
     * follows the browser. Also brings the control back after a failed save.
     */
    private readonly showStoredZone = effect(() => {
        this.form.setValue({ display_timezone: storedZone(this.general().display_timezone) }, { emitEvent: false });
    });

    protected readonly form = new FormGroup({
        display_timezone: new FormControl<string | null>(null),
    });

    private readonly confirmationDialog = inject(ConfirmationDialogService);
    private readonly destroyRef = inject(DestroyRef);

    constructor() {
        this.form.controls.display_timezone.valueChanges
            .pipe(takeUntilDestroyed())
            .subscribe((zone) => this.save(zone));
    }

    protected confirmReset(): void {
        confirmResetToDefaults(
            this.confirmationDialog,
            "Dates follow your browser's timezone again, and lists open with their own page size and no preset."
        )
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe(() => this.resetToDefaults());
    }

    /** `zone` is `null` when "Use browser timezone" is picked: the preference is cleared. */
    private save(zone: string | null): void {
        if (zone === storedZone(this.general().display_timezone)) return;
        this.preferencesService.patchSection('general', { display_timezone: zone });
    }

    /** Clears the zone in one save and the lists' settings in another; the chat send key is not this tab's. */
    private resetToDefaults(): void {
        if (this.general().display_timezone !== null) {
            this.preferencesService.patchSection('general', { display_timezone: null });
        }
        this.listsSettings().resetToDefaults();
        // "Reset to defaults" hides now; without this the focus would drop to the top of the page.
        this.listsSettings().focus();
    }
}

function storedZone(preference: string | null): string | null {
    return preference === null ? null : normalizeIana(preference);
}
