"""Which lifecycle actions a grant allows: one rule for the services, the API and the buttons.

A grant's actions depend on its state and on its plugin's.
"""

import pytest
from plugins.exceptions import (
    GrantNotPurgeableError,
    GrantNotSuspendableError,
    GrantNotSuspendedError,
    HookNotRetryableError,
    PluginUninstallingError,
)
from plugins.lifecycle.grant_actions import GrantAction, allowed_grant_actions, assert_grant_action
from plugins.models import GrantState, PluginState

pytestmark = [pytest.mark.django_db]

# The grant's actions while its plugin is in service (provisioning, running, failed, or in
# maintenance).
IN_SERVICE_ACTIONS = {
    GrantState.GRANTING: ["suspend", "purge"],
    GrantState.ACTIVE: ["suspend", "purge"],
    GrantState.INSTALL_FAILED: ["retry_install", "suspend", "purge"],
    GrantState.SUSPENDED: ["resume", "purge"],
    GrantState.UPGRADING: ["suspend", "purge"],
    GrantState.UPGRADE_FAILED: ["retry_upgrade", "suspend", "purge"],
    GrantState.PURGING: [],
}
UNINSTALLED_ACTIONS = {
    GrantState.GRANTING: ["purge"],
    GrantState.ACTIVE: ["purge"],
    GrantState.INSTALL_FAILED: ["purge"],
    GrantState.SUSPENDED: ["purge"],
    GrantState.UPGRADING: ["purge"],
    GrantState.UPGRADE_FAILED: ["purge"],
    GrantState.PURGING: [],
}
EXPECTED_ACTIONS = {
    PluginState.PROVISIONING: IN_SERVICE_ACTIONS,
    PluginState.RUNNING: IN_SERVICE_ACTIONS,
    PluginState.FAILED: IN_SERVICE_ACTIONS,
    PluginState.MAINTENANCE: IN_SERVICE_ACTIONS,
    PluginState.UNINSTALLING: UNINSTALLED_ACTIONS,
    PluginState.PURGING: {state: [] for state in IN_SERVICE_ACTIONS},
}


@pytest.fixture
def grant(running_plugin, grant_to, acme):
    return grant_to(running_plugin(), acme)


@pytest.mark.parametrize("plugin_state", list(EXPECTED_ACTIONS))
@pytest.mark.parametrize("state", list(GrantState))
def test_the_allowed_actions_of_each_state_are_the_ones_the_rule_lets_through(grant, state, plugin_state):
    grant.state = state
    grant.plugin.state = plugin_state

    assert allowed_grant_actions(grant) == EXPECTED_ACTIONS[plugin_state][state]
    for action in EXPECTED_ACTIONS[plugin_state][state]:
        assert_grant_action(grant, GrantAction(action))


@pytest.mark.parametrize(
    ("state", "plugin_state", "action", "error"),
    [
        (GrantState.ACTIVE, PluginState.RUNNING, GrantAction.RESUME, GrantNotSuspendedError),
        (GrantState.SUSPENDED, PluginState.RUNNING, GrantAction.SUSPEND, GrantNotSuspendableError),
        (GrantState.ACTIVE, PluginState.RUNNING, GrantAction.RETRY_INSTALL, HookNotRetryableError),
        (GrantState.ACTIVE, PluginState.RUNNING, GrantAction.RETRY_UPGRADE, HookNotRetryableError),
        (GrantState.PURGING, PluginState.RUNNING, GrantAction.PURGE, GrantNotPurgeableError),
        (GrantState.ACTIVE, PluginState.UNINSTALLING, GrantAction.SUSPEND, PluginUninstallingError),
        (GrantState.SUSPENDED, PluginState.PURGING, GrantAction.RESUME, PluginUninstallingError),
        (GrantState.INSTALL_FAILED, PluginState.UNINSTALLING, GrantAction.RETRY_INSTALL, PluginUninstallingError),
        (GrantState.ACTIVE, PluginState.PURGING, GrantAction.PURGE, GrantNotPurgeableError),
    ],
)
def test_a_refused_action_raises_its_own_conflict(grant, state, plugin_state, action, error):
    grant.state = state
    grant.plugin.state = plugin_state

    with pytest.raises(error):
        assert_grant_action(grant, action)
