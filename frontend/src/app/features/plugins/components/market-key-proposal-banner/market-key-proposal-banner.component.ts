import { DatePipe } from '@angular/common';
import { Component, computed, input, output } from '@angular/core';
import { ButtonComponent } from '@shared/components';

import { MarketProposedKey, MarketSource } from '../../models/market.model';
import { endorsementOf } from '../../utils/market-key.util';

/**
 * The Sources page's notice that a market proposed a new signing key: which market, the key id and its full
 * fingerprint, which trusted key endorsed it, and that it should be confirmed only when the market's operator gave the
 * fingerprint through another channel. It stays until the key is confirmed or the market stops proposing it; there is
 * no decline. Confirm opens the confirmation dialog.
 */
@Component({
    selector: 'app-market-key-proposal-banner',
    imports: [ButtonComponent, DatePipe],
    templateUrl: './market-key-proposal-banner.component.html',
    styleUrl: './market-key-proposal-banner.component.scss',
})
export class MarketKeyProposalBannerComponent {
    readonly source = input.required<MarketSource>();
    readonly key = input.required<MarketProposedKey>();
    readonly review = output<void>();

    protected readonly endorsement = computed(() => endorsementOf(this.source(), this.key()));
    protected readonly titleId = computed(() => `market-key-proposal-${this.source().id}-${this.key().key_id}`);
    protected readonly reviewLabel = computed(() => `Confirm new key for ${this.source().name}`);
}
