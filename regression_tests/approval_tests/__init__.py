"""
LIMA approval tests
Tests for LIMA 2.x's step-through approval loop: when the app asks before an action, when it
waits, how a No ends the turn, what a replacement instruction does, and the ways the user can
answer (buttons, Y/N keys, the Ctrl+Alt+Y/N hotkeys).

Each module enables ``ask_before_every_action`` before launching LIMA, so opening Notepad
is gated even when navigation normally runs without approval. The original config is
restored after the module, including failures. Setup failures are not retried. Shutdown
failures stop the run; config is never changed while shutdown is unconfirmed, and the process
manager retains its handle for another shutdown attempt. Restore failures also stop the run
and retain the original in data/.lima-approval-backup; the suite
checks for that directory immediately after installation discovery, before launch or sweeps.
Snapshots are flushed and verified before the recovery directory is published. To recover
when snapshot-ready exists, close LIMA, copy its backed-up
config.json over data/config.json (or delete data/config.json if config-was-missing exists),
then remove the backup directory. Successful cleanup removes the backup automatically.
Without snapshot-ready, the backup may be incomplete: verify the original settings manually
instead of copying an unverified snapshot over the live config.

Each test is one module in this package with a ``run(executor)`` function. Modules are found
by discovery (see ``lima_test_packages.py``, sorted by module name), so adding a test means
adding one file - no edits to this file or to the executor. Files are numbered
(``test_10_...``, ``test_20_...``) to keep the order stable; modules starting with an
underscore (``_common``) are shared helpers and are not run.
"""
