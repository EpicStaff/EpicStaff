import { Component, computed, input } from '@angular/core';
import { Spinner2Component } from '@shared/components';
import { UserDatePipe } from '@shared/pipes';

import {
    PluginDetail,
    PluginPurgeProgress,
    PluginRestore,
    PluginUpgrade,
    PluginUpgradeStage,
} from '../../models/plugin-admin.model';
import {
    lowerFirst,
    PLUGIN_PURGE_NODE_LABELS,
    PLUGIN_RESTORE_STEP_LABELS,
    PLUGIN_UPGRADE_STEP_LABELS,
    pluginDaysLeftText,
} from '../../utils/plugin-display.util';

/** How a line of the banner reads at a glance. */
type BannerTone = 'progress' | 'offline' | 'failed' | 'done';

interface BannerLine {
    tone: BannerTone;
    text: string;
    /** What the node is doing; `null` when there is nothing to add. */
    detail: string | null;
    /** How long the plugin has been offline; `null` when it is not. */
    elapsed: string | null;
    /** Work still under way: a spinner leads the line. */
    working: boolean;
}

/**
 * A line's parenthesis, "(Running migrations · offline for 3 min)", in the parts a screen reader hears (`announced`,
 * `closing`) and the part it does not (`unannounced`): the time offline changes every minute, and the banner is a live
 * region, so it would be read out again each time.
 */
interface BannerDetail {
    announced: string;
    unannounced: string;
    closing: string;
}

/** A banner line as the template shows it. */
interface BannerLineView extends BannerLine {
    parenthesis: BannerDetail | null;
}

/** What a failure is said to have happened while doing, when the node named no step. */
const STAGE_ACTIVITIES: Readonly<Record<PluginUpgradeStage, string>> = {
    preparing: 'preparing the new version',
    maintenance: 'stopping the plugin',
    migrating: 'running migrations',
    done: 'finishing',
    cancelled: 'cancelling',
    abandoned: 'finishing',
};

/**
 * What a plugin's page says above its tabs, as the server reports it:
 * - uninstalled: since when, and until when its data is kept ("in 30 days");
 * - deleting: how far the deletion has come (organizations left, data removals waiting and failed, the plugin node);
 * - an open upgrade: preparing while the plugin keeps running, upgrading while it is offline (the node's step, for
 *   how long), or failed (while doing what, why, and whether the database already holds the new version's changes);
 *   that EpicStaff started it by itself, when the market source updates automatically; and its latest restore while
 *   it is the latest news;
 * - after an upgrade, the organizations still upgrading and those whose upgrade failed;
 * - a refresh that failed, so the progress shown may be old.
 */
@Component({
    selector: 'app-plugin-lifecycle-banner',
    imports: [UserDatePipe, Spinner2Component],
    templateUrl: './plugin-lifecycle-banner.component.html',
    styleUrl: './plugin-lifecycle-banner.component.scss',
})
export class PluginLifecycleBannerComponent {
    readonly plugin = input.required<PluginDetail>();
    /** Why the last refresh failed; `null` when it did not. */
    readonly pollError = input<string | null>(null);

    protected readonly daysLeft = computed(() => {
        const purgeAfter = this.plugin().purge_after;
        return purgeAfter ? pluginDaysLeftText(purgeAfter) : null;
    });
    protected readonly progressText = computed(() => {
        const plugin = this.plugin();
        return purgeProgressText(plugin.name, plugin.purge_progress);
    });
    protected readonly upgradeLines = computed<BannerLineView[]>(() =>
        upgradeLines(this.plugin()).map((line) => ({ ...line, parenthesis: bannerDetail(line) }))
    );
    protected readonly hooksText = computed(() => {
        const plugin = this.plugin();
        const hooks = plugin.upgrade_hooks;
        if (plugin.open_upgrade || (hooks.upgrading === 0 && hooks.upgrade_failed === 0)) return null;
        return `Organizations upgrading: ${hooks.upgrading} · failed: ${hooks.upgrade_failed}`;
    });
    protected readonly staleText = computed(() => {
        const error = this.pollError();
        return error ? `Couldn't refresh: ${error.replace(/\.$/, '')}. Showing the last known progress.` : null;
    });
}

/**
 * "Deleting Weather: 1 organization left · 1 data removal waiting · 0 failed · Plugin node: Waiting"; the node part
 * only for a plugin with a backend, with the node's error when it failed.
 */
function purgeProgressText(pluginName: string, progress: PluginPurgeProgress | null): string {
    if (!progress) return `Deleting ${pluginName}…`;
    const parts = [
        countText(progress.grants_left, 'organization left', 'organizations left'),
        countText(progress.data_removals_waiting, 'data removal waiting', 'data removals waiting'),
        `${progress.data_removals_failed} failed`,
    ];
    const node = PLUGIN_PURGE_NODE_LABELS[progress.node];
    if (node) {
        const error = progress.node === 'failed' && progress.node_error ? `: ${progress.node_error}` : '';
        parts.push(`Plugin node: ${node}${error}`);
    }
    return `Deleting ${pluginName}: ${parts.join(' · ')}`;
}

function countText(count: number, one: string, many: string): string {
    return `${count} ${count === 1 ? one : many}`;
}

function upgradeLines(plugin: PluginDetail): BannerLine[] {
    const upgrade = plugin.open_upgrade;
    if (!upgrade) return [];
    const version = upgrade.to_version;
    const restore = latestRestoreNews(upgrade);
    const lines: BannerLine[] = [];
    if (!upgrade.failed) {
        lines.push(workingLine(plugin, upgrade));
    } else if (restore?.state === 'succeeded') {
        lines.push({
            tone: 'failed',
            text: `The upgrade to ${version} is stopped.`,
            detail: null,
            elapsed: null,
            working: false,
        });
    } else {
        const activity = upgrade.step
            ? lowerFirst(PLUGIN_UPGRADE_STEP_LABELS[upgrade.step])
            : STAGE_ACTIVITIES[upgrade.stage];
        const error = upgrade.last_error ?? 'no reason was given';
        lines.push({
            tone: 'failed',
            text: `The upgrade to ${version} failed while ${activity}: ${error}`,
            detail: null,
            elapsed: null,
            working: false,
        });
        if (upgrade.database_changed) {
            lines.push({
                tone: 'failed',
                text: `The database already holds changes of ${version}. Restore the backup to go back.`,
                detail: null,
                elapsed: null,
                working: false,
            });
        }
    }
    if (upgrade.automatic) lines.push(automaticLine(plugin, upgrade));
    if (restore) lines.push(restoreLine(restore, version));
    return lines;
}

/**
 * An upgrade the market source's automatic update policy started. EpicStaff cancels a failed one by itself within a
 * few minutes, unless the server refuses the cancel, which the plugin's allowed actions tell. An automatic update adds
 * no backend and no migration, so the cancel is refused only once a person started a restore of the upgrade (it runs,
 * or failed after changing the database); then EpicStaff leaves the upgrade to a SuperAdmin.
 */
function automaticLine(plugin: PluginDetail, upgrade: PluginUpgrade): BannerLine {
    return { tone: 'progress', text: automaticLineText(plugin, upgrade), detail: null, elapsed: null, working: false };
}

function automaticLineText(plugin: PluginDetail, upgrade: PluginUpgrade): string {
    if (!upgrade.failed) {
        return 'Started automatically: the market source updates this plugin when a version asks for nothing new.';
    }
    if (plugin.allowed_actions.includes('cancel_upgrade')) {
        return (
            `Started automatically. EpicStaff cancels it by itself within a few minutes, and ${upgrade.from_version} ` +
            'runs again.'
        );
    }
    return (
        'Started automatically. A restore of it was started, so EpicStaff does not cancel it by itself and leaves it ' +
        'to a SuperAdmin.'
    );
}

/** Preparing while the plugin keeps running, or upgrading while it is offline (or while it gets its first backend). */
function workingLine(plugin: PluginDetail, upgrade: PluginUpgrade): BannerLine {
    const version = upgrade.to_version;
    const step = upgrade.step ? PLUGIN_UPGRADE_STEP_LABELS[upgrade.step] : null;
    if (upgrade.stage === 'preparing') {
        return {
            tone: 'progress',
            text: `Preparing ${version} — ${plugin.name} keeps running`,
            detail: step,
            elapsed: null,
            working: true,
        };
    }
    if (plugin.state !== 'maintenance') {
        return {
            tone: 'progress',
            text: `Upgrading to ${version} — ${plugin.name} keeps running`,
            detail: step,
            elapsed: null,
            working: true,
        };
    }
    const since = upgrade.maintenance_started_at;
    return {
        tone: 'offline',
        text: `Upgrading to ${version} — ${plugin.name} is offline`,
        detail: step,
        elapsed: since ? `offline for ${elapsedText(since)}` : null,
        working: true,
    };
}

/**
 * The upgrade's latest restore while it is news: under way, or finished after the upgrade's latest failure. A restore
 * from before a Retry that failed again is history.
 */
function latestRestoreNews(upgrade: PluginUpgrade): PluginRestore | null {
    const restore = upgrade.restore;
    if (!restore) return null;
    if (restore.state === 'pending' || restore.state === 'running') return restore;
    if (!restore.finished_at || !upgrade.failed_at) return null;
    return Date.parse(restore.finished_at) >= Date.parse(upgrade.failed_at) ? restore : null;
}

function restoreLine(restore: PluginRestore, version: string): BannerLine {
    const source = restoreSourceText(restore, version);
    switch (restore.state) {
        case 'pending':
        case 'running':
            return {
                tone: 'progress',
                text: `Restoring the database from ${source}`,
                detail: restore.step ? PLUGIN_RESTORE_STEP_LABELS[restore.step] : 'Waiting for the plugin node',
                elapsed: null,
                working: true,
            };
        case 'succeeded':
            return {
                tone: 'done',
                text: `Database restored from ${source}`,
                detail: null,
                elapsed: null,
                working: false,
            };
        case 'failed': {
            const activity = restore.step ? ` while ${lowerFirst(PLUGIN_RESTORE_STEP_LABELS[restore.step])}` : '';
            const outcome =
                restore.pre_restore_backup_id === null
                    ? 'Nothing was changed.'
                    : 'Restore the backup taken before the restore to undo it.';
            return {
                tone: 'failed',
                text: `The restore failed${activity}: ${restore.last_error ?? 'no reason was given'}. ${outcome}`,
                detail: null,
                elapsed: null,
                working: false,
            };
        }
    }
}

/** Which backup a restore uses: by why it was taken, else by its file name. */
function restoreSourceText(restore: PluginRestore, version: string): string {
    switch (restore.backup.reason) {
        case 'pre_upgrade':
            return `the backup taken before the upgrade to ${version}`;
        case 'pre_restore':
            return 'the backup taken before the last restore';
        case null:
            return `the backup ${restore.backup.file_name}`;
    }
}

function bannerDetail(line: BannerLine): BannerDetail | null {
    const { detail, elapsed } = line;
    if (detail && elapsed) return { announced: `(${detail}`, unannounced: ` · ${elapsed}`, closing: ')' };
    if (detail) return { announced: `(${detail})`, unannounced: '', closing: '' };
    if (elapsed) return { announced: '', unannounced: `(${elapsed})`, closing: '' };
    return null;
}

/** "less than a minute", "3 min", "1 h 5 min" since `since`. */
function elapsedText(since: string): string {
    const minutes = Math.floor(Math.max(0, Date.now() - Date.parse(since)) / 60_000);
    if (minutes < 1) return 'less than a minute';
    if (minutes < 60) return `${minutes} min`;
    const rest = minutes % 60;
    return rest === 0 ? `${Math.floor(minutes / 60)} h` : `${Math.floor(minutes / 60)} h ${rest} min`;
}
