"""Sets up the sandbox custom-library source builds run in, once per process."""

from common.capabilities import CapabilityDropError
from common.egress_firewall import EgressFirewallUnavailableError
from loguru import logger

from manager import settings
from manager.infrastructure.providers import build_isolation

__all__ = ["isolate_source_builds"]


def isolate_source_builds() -> None:
    """Set up the source-build sandbox (build_isolation), giving up CAP_NET_ADMIN.

    Called from the composition root before the app is built, not from a startup hook:
    setting up drops CAP_NET_ADMIN from the calling thread only and fails while any
    other thread still holds it, and building the app already starts one (Litestar's
    logging queue listener). Run here, on the main thread that later runs the event
    loop, there is no other thread yet, so every thread and every child the manager
    starts afterwards, root or not, lacks CAP_NET_ADMIN, the system venvs' builds
    included. Blocks on iptables-restore; nothing is served yet.

    A sandbox that cannot be set up does not stop the start, whatever the error: only
    source builds depend on it, and they are refused until a restart sets it up; venvs,
    wheels and executions keep working. CAP_NET_ADMIN is dropped either way, and any
    error but CapabilityDropError means the drop was proven (`set_up` raises that one
    in place of the step's error otherwise).

    Raises:
        CapabilityDropError: CAP_NET_ADMIN could not be dropped for good. The manager
            must not start: every root child it starts (the build backends of PyPI
            sdists among them) would hold the capability, or could regain it, and
            could rewrite the container's firewall.
    """
    if not build_isolation.runs_as_root():
        logger.warning(
            "The manager is running as non-root; source builds run as this user, with no "
            "build user, no Landlock jail and no egress firewall. This is expected in "
            "local dev/CI but a security risk in production."
        )
        return
    try:
        build_isolation.set_up(settings.VENVS_DIR)
    except CapabilityDropError as error:
        logger.critical(
            "CAP_NET_ADMIN could not be dropped, so the manager will not start: {}", error
        )
        raise
    except (
        build_isolation.BuildSandboxUnavailableError,
        EgressFirewallUnavailableError,
        OSError,
    ) as error:
        logger.error(
            "The source-build sandbox could not be set up, so custom-library source "
            "archives will not be built (CAP_NET_ADMIN is dropped): {}",
            error,
        )
        return
    except Exception as error:
        # Broad on purpose: a bug in a setup step must cost source builds only, not the
        # venvs and executions the manager also serves. Builds stay refused because
        # `set_up` never completed. The traceback is kept, as nothing above expected it.
        logger.opt(exception=error).error(
            "The source-build sandbox failed to set up with an unexpected error, so "
            "custom-library source archives will not be built (CAP_NET_ADMIN is dropped): "
            "{}",
            error,
        )
        return
    logger.info(
        "Source builds run as uid {} in a Landlock jail behind the egress firewall; "
        "CAP_NET_ADMIN is dropped",
        build_isolation.BUILD_UID,
    )
