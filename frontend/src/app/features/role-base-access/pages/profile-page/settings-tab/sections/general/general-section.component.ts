import { Component, effect, inject } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { FormControl, FormGroup, ReactiveFormsModule } from '@angular/forms';
import { TimezoneSelectorComponent } from '@shared/components';
import { normalizeIana } from '@shared/utils';

import { UserPreferencesService } from '../../../../../../../services/auth/user-preferences.service';
import { SettingsRowComponent } from '../../settings-section/settings-row.component';
import { SettingsSectionComponent } from '../../settings-section/settings-section.component';

/** Settings → General: the zone dates are shown in. */
@Component({
    selector: 'app-general-section',
    templateUrl: './general-section.component.html',
    styleUrls: ['./general-section.component.scss'],
    imports: [ReactiveFormsModule, TimezoneSelectorComponent, SettingsSectionComponent, SettingsRowComponent],
})
export class GeneralSectionComponent {
    // Declared first: the fields below read it as they are created.
    private readonly preferencesService = inject(UserPreferencesService);

    private readonly general = this.preferencesService.section('general');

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

    constructor() {
        this.form.controls.display_timezone.valueChanges
            .pipe(takeUntilDestroyed())
            .subscribe((zone) => this.save(zone));
    }

    /** `zone` is `null` when "Use browser timezone" is picked: the preference is cleared. */
    private save(zone: string | null): void {
        if (zone === storedZone(this.general().display_timezone)) return;
        this.preferencesService.patchSection('general', { display_timezone: zone });
    }
}

function storedZone(preference: string | null): string | null {
    return preference === null ? null : normalizeIana(preference);
}
