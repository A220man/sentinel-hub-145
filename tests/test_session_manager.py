"""Targeted unit tests for session_manager.py.

Verifies core bug fixes from reference issues:
  - Issue #2108: Sessions survive app restart without corruption
  - Issue #4288: Re-creating sessions after message clear works
  - Issue #328: Archival/cooldown state survives across process lifetimes
"""

import json
import os
import sys
import tempfile
import shutil

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from dsh_hub.session_manager import (
    generate_session_id, set_active_session, get_active_session,
    archive_session, list_active_sessions, list_archived_sessions,
    prune_archived, _load_workspace, _save_workspace, reset_workspace,
)


def cleanup_workspace():
    """Remove the default workspace file to reset state."""
    import dsh_hub.session_manager as sm
    p = str(sm._DEFAULT_WORKSPACE_FILE)
    if os.path.exists(p):
        os.unlink(p)


def test_new_session():
    """Creating a new session generates a valid session ID and makes it active."""
    cleanup_workspace()
    sid = generate_session_id()
    assert sid.startswith("session-"), f"Session ID should start with 'session-', got: {sid}"
    assert len(sid) > 8, f"Session ID too short: {sid}"

    set_active_session(sid)
    active = get_active_session()
    assert active == sid, f"Expected active session {sid}, got {active}"
    print("  PASS: test_new_session")


def test_multiple_new_sessions():
    """Each new session gets a unique ID; old active session is replaced."""
    cleanup_workspace()
    sid1 = generate_session_id()
    set_active_session(sid1)
    assert get_active_session() == sid1

    sid2 = generate_session_id()
    set_active_session(sid2)
    assert get_active_session() == sid2
    assert get_active_session() != sid1, "Old session should be replaced"
    print("  PASS: test_multiple_new_sessions")


def test_archive_session():
    """Archiving a session clears active and adds to archived list."""
    cleanup_workspace()
    sid = generate_session_id()
    set_active_session(sid)

    # Verify it's active before archiving
    assert get_active_session() == sid

    archive_session()
    active_after = get_active_session()
    assert active_after is None, f"Expected no active session after archive, got {active_after}"

    archived = list_archived_sessions()
    assert sid in archived, f"Expected archived session {sid}, got {archived}"
    print("  PASS: test_archive_session")


def test_archive_no_active():
    """Archiving when no active session does nothing."""
    cleanup_workspace()
    # archive_session() with no active session should be a no-op
    archived_before = list_archived_sessions()
    archive_session()
    archived_after = list_archived_sessions()
    assert archived_before == archived_after, "Archiving with no active session should be no-op"
    print("  PASS: test_archive_no_active")


def test_session_survives_restart():
    """Session data persists across manager re-initialization (simulates app restart)."""
    cleanup_workspace()
    sid = generate_session_id()
    set_active_session(sid)

    # Simulate app restart by re-loading workspace
    ws1 = _load_workspace()
    assert get_active_session(ws1) == sid

    # Now archive and check again
    archive_session()
    ws2 = _load_workspace()
    assert get_active_session(ws2) is None
    assert sid in list_archived_sessions(ws2)

    print("  PASS: test_session_survives_restart")


def test_prune_archived():
    """Pruning removes reference to current active session from archived list."""
    cleanup_workspace()
    sid1 = generate_session_id()
    sid2 = generate_session_id()

    # Archive first session, keep second active
    set_active_session(sid1)
    archive_session()  # archives sid1, clears active

    set_active_session(sid2)
    # Now prune should not remove sid1 since sid2 is active and != sid1
    prune_archived()
    archived = list_archived_sessions()
    assert sid1 in archived, f"Expected sid1 in archived after prune, got {archived}"
    print("  PASS: test_prune_archived")


def test_list_active_after_clear():
    """After clearing conversation (simulated by archiving), list_active shows none."""
    cleanup_workspace()
    sid = generate_session_id()
    set_active_session(sid)

    # "Clear conversation" = archive the session
    archive_session()

    active = list_active_sessions()
    assert active == [], f"Expected empty list after clear, got {active}"
    print("  PASS: test_list_active_after_clear")


def test_workspace_json_structure():
    """Workspace JSON has the expected global.archivedSessionIds and global.activeSessionId fields."""
    cleanup_workspace()

    # Initially no sessions
    ws = _load_workspace()
    assert "global" in ws, "Workspace should have 'global' key"
    assert "activeSessionId" in ws["global"], "global should have 'activeSessionId'"
    assert "archivedSessionIds" in ws["global"], "global should have 'archivedSessionIds'"
    assert ws["global"]["activeSessionId"] is None
    assert ws["global"]["archivedSessionIds"] == []

    # After creating and archiving a session
    set_active_session(generate_session_id())
    archive_session()

    ws2 = _load_workspace()
    assert ws2["global"]["activeSessionId"] is None
    assert len(ws2["global"]["archivedSessionIds"]) == 1

    print("  PASS: test_workspace_json_structure")


def test_generate_session_id_format():
    """Session IDs follow the product convention: 'session-<hex>'."""
    for _ in range(20):
        sid = generate_session_id()
        assert sid.startswith("session-"), f"Bad format: {sid}"
        hex_part = sid[len("session-"):]
        assert len(hex_part) == 12, f"Expected 12 hex chars, got {len(hex_part)}: {hex_part}"
        # All chars should be hex
        int(hex_part, 16)  # raises ValueError if not hex
    print("  PASS: test_generate_session_id_format")


def test_cli_new_command():
    """CLI 'new' command creates and activates a session."""
    cleanup_workspace()
    # Run as CLI subprocess
    import subprocess
    result = subprocess.run(
        [sys.executable, "-m", "dsh_hub.session_manager", "new"],
        capture_output=True, text=True, cwd=os.path.join(os.path.dirname(__file__), ".."),
    )
    assert result.returncode == 0, f"CLI new failed: {result.stderr}"
    output = result.stdout.strip()
    assert output.startswith("Created new session:"), f"Unexpected output: {output}"
    sid = output.split(": ", 1)[1]
    # Verify the session was created in the default workspace
    ws = _load_workspace()
    assert ws["global"]["activeSessionId"] == sid
    print("  PASS: test_cli_new_command")


def test_cli_archive_command():
    """CLI 'archive' command archives the active session."""
    cleanup_workspace()
    sid = generate_session_id()
    set_active_session(sid)

    import subprocess
    result = subprocess.run(
        [sys.executable, "-m", "dsh_hub.session_manager", "archive"],
        capture_output=True, text=True, cwd=os.path.join(os.path.dirname(__file__), ".."),
    )
    assert result.returncode == 0, f"CLI archive failed: {result.stderr}"
    output = result.stdout.strip()
    assert "Session archived" in output, f"Unexpected output: {output}"
    # Verify state
    ws = _load_workspace()
    assert ws["global"]["activeSessionId"] is None
    assert sid in ws["global"]["archivedSessionIds"]
    print("  PASS: test_cli_archive_command")


def test_load_workspace_with_string_path():
    """_load_workspace accepts string paths for test isolation."""
    cleanup_workspace()
    # Create a temp workspace file path
    tmpdir = tempfile.mkdtemp()
    tmp_workspace = os.path.join(tmpdir, "test_workspace.json")

    # Write a minimal workspace
    with open(tmp_workspace, 'w') as f:
        json.dump({"global": {"activeSessionId": "session-test123", "archivedSessionIds": []}}, f)

    # Should be able to load it using string path
    ws = _load_workspace(workspace_dir=tmpdir, workspace_file=tmp_workspace)
    assert ws["global"]["activeSessionId"] == "session-test123"
    assert ws["global"]["archivedSessionIds"] == []

    # Cleanup
    shutil.rmtree(tmpdir, ignore_errors=True)
    print("  PASS: test_load_workspace_with_string_path")


def test_save_and_load_cycle():
    """Setting a session and loading workspace should persist the data."""
    cleanup_workspace()
    sid = generate_session_id()
    set_active_session(sid)

    # Load the workspace file directly and verify
    ws = _load_workspace()
    assert ws["global"]["activeSessionId"] == sid

    # Archive and verify again
    archive_session()
    ws2 = _load_workspace()
    assert ws2["global"]["activeSessionId"] is None
    assert len(ws2["global"]["archivedSessionIds"]) == 1

    print("  PASS: test_save_and_load_cycle")


# ---------------------------------------------------------------------------
# Run on direct invocation
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    # Run a subset of quick validation tests
    print("=== Session Manager Quick Validation ===")

    tests = [
        test_new_session,
        test_multiple_new_sessions,
        test_generate_session_id_format,
        test_workspace_json_structure,
        test_archive_session,
        test_archive_no_active,
        test_session_survives_restart,
        test_list_active_after_clear,
        test_prune_archived,
        test_cli_new_command,
        test_cli_archive_command,
        test_load_workspace_with_string_path,
        test_save_and_load_cycle,
    ]

    passed = 0
    failed = 0
    for t in tests:
        try:
            t()
            passed += 1
        except Exception as e:
            import traceback
            traceback.print_exc()
            print(f"  FAIL: {t.__name__}: {e}")
            failed += 1

    print(f"\nResults: {passed} passed, {failed} failed")
    cleanup_workspace()
    exit(0 if failed == 0 else 1)
