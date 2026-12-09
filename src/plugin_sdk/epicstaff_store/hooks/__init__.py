"""The plugin side of EpicStaff's lifecycle hooks: registering handlers, verifying calls.

A plugin backend registers one async handler per hook kind on `hook_registry`, at import
time of its entrypoint module; `python -m epicstaff_store.serve` answers EpicStaff's hook
calls with them (`HookDispatchMiddleware`). Install and upgrade handlers take the request and
an `OrgClient` (`OrgHookHandler`); an organization removed handler takes the request alone
(`OrgRemovedHookHandler`).
"""

from epicstaff_store.hooks.assertion_verifier import (
    HookAssertionRejected,
    HookAssertionVerifier,
    VerifiedHook,
    verify_hook_assertion,
)
from epicstaff_store.hooks.hook_dispatch import HookDispatchMiddleware
from epicstaff_store.hooks.hook_registry import (
    HookHandler,
    HookRegistry,
    OrgHookHandler,
    OrgRemovedHookHandler,
    hook_registry,
)

__all__ = [
    "HookAssertionRejected",
    "HookAssertionVerifier",
    "HookDispatchMiddleware",
    "HookHandler",
    "HookRegistry",
    "OrgHookHandler",
    "OrgRemovedHookHandler",
    "VerifiedHook",
    "hook_registry",
    "verify_hook_assertion",
]
