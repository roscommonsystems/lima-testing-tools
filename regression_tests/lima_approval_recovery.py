"""Guard the whole suite against an unresolved approval config restore."""

from pathlib import Path

from lima_test_errors import TestCleanupError


def approval_recovery_path(install_path):
    return Path(install_path, "data", ".lima-approval-backup")


def require_clean_approval_config(install_path):
    recovery = approval_recovery_path(install_path)
    if not recovery.exists():
        return
    if (recovery / "snapshot-ready").is_file():
        instruction = (
            "Close LIMA and restore config.json from this directory (or delete the live "
            "config if config-was-missing exists), then remove the backup directory.")
    else:
        instruction = (
            "This backup is unverified and may be incomplete. Do not copy it over the "
            "live config; verify the original settings manually before removing the directory.")
    raise TestCleanupError(
        f"CLEANUP FAILED: unresolved approval config backup at {recovery}. {instruction}")
