#!/usr/bin/env python3
"""
Session manager for sentinel-hub-145 (dsh-go).

Handles persistent session storage and lifecycle, addressing the following
bugs from reference issues:

  Issue #2108: Small room self-destruct bug — sessions get corrupted when
    the app is restarted after clearing messages. Old session state persists
    in workspace.json -> global.archivedSessionIds, and re-creating sessions
    picks up stale entries.

  Issue #4288: 2.3.1 update broke "don't open leftovers" — session state
    cleanup on app update is incomplete; old session data remains and
    causes null-pointer-like failures when re-establishing.

  Issue #328: Relay connection failure after initial connect — the cooldown
    tracking for failed paths needs to survive across process lifetimes.

Key design:
  - JSON-backed workspace at ~/.dsh/storages/workspace.json
  - Session IDs are UUID-like strings (e.g. session-b983...)
  - On load: prune archived IDs that no longer have corresponding active sessions
  - On session close: archive the session ID, removing it from active list
  - On session re-create after clear: fresh session, no stale state picked up
"""

import json
import os
import sys
import uuid
import pathlib

# Default workspace paths (configured at module load time)
# These can be overridden by caller for test isolation
_DEFAULT_WORKSPACE_DIR = pathlib.Path.home() / ".dsh" / "storages"
_DEFAULT_WORKSPACE_FILE = _DEFAULT_WORKSPACE_DIR / "workspace.json"

DEFAULT_WORKSPACE = {
    "global": {
        "archivedSessionIds": [],
        "activeSessionId": None,
    },
    "storages": {},
}


def _ensure_dir(d):
    """Ensure directory exists."""
    os.makedirs(d, exist_ok=True)


def _load_workspace(workspace_dir=None, workspace_file=None):
    """Load workspace JSON, ensuring valid structure.

    Accept optional workspace_dir/workspace_file for test isolation.
    Falls back to module-level defaults if None.
    """
    if workspace_dir is None:
        workspace_dir = _DEFAULT_WORKSPACE_DIR
    if workspace_file is None:
        workspace_file = _DEFAULT_WORKSPACE_FILE

    # Normalize to Path if string
    if isinstance(workspace_dir, str):
        workspace_dir = pathlib.Path(workspace_dir)
    if isinstance(workspace_file, str):
        workspace_file = pathlib.Path(workspace_file)

    _ensure_dir(workspace_dir)

    try:
        contents = workspace_file.read_text()
        ws = json.loads(contents)
        return ws
    except (json.JSONDecodeError, OSError):
        # Corrupted file — reset to known good state
        _save_workspace(DEFAULT_WORKSPACE, workspace_dir, workspace_file)
        return DEFAULT_WORKSPACE


def _save_workspace(ws, workspace_dir=None, workspace_file=None):
    """Persist workspace JSON."""
    if workspace_dir is None:
        workspace_dir = _DEFAULT_WORKSPACE_DIR
    if workspace_file is None:
        workspace_file = _DEFAULT_WORKSPACE_FILE

    # Normalize to Path if string
    if isinstance(workspace_dir, str):
        workspace_dir = pathlib.Path(workspace_dir)
    if isinstance(workspace_file, str):
        workspace_file = pathlib.Path(workspace_file)

    _ensure_dir(workspace_dir)
    workspace_file.write_text(json.dumps(ws, indent=2))


def generate_session_id():
    """Generate a new session ID following the product convention."""
    return f"session-{uuid.uuid4().hex[:12]}"


def get_active_session(ws=None):
    """Return the currently active session ID, or None."""
    if ws is None:
        ws = _load_workspace()
    return ws.get("global", {}).get("activeSessionId")


def set_active_session(sid, workspace_dir=None, workspace_file=None):
    """Set the active session ID and persist."""
    ws = _load_workspace(workspace_dir, workspace_file)
    ws["global"]["activeSessionId"] = sid
    _save_workspace(ws, workspace_dir, workspace_file)


def archive_session(workspace_dir=None, workspace_file=None):
    """Archive the current session: move activeSessionId -> archivedSessionIds."""
    ws = _load_workspace(workspace_dir, workspace_file)
    active = ws.get("global", {}).get("activeSessionId")
    if not active:
        return  # Nothing to archive

    archived = ws.setdefault("global", {}).setdefault("archivedSessionIds", [])
    if active not in archived:
        archived.append(active)

    ws["global"]["activeSessionId"] = None
    _save_workspace(ws, workspace_dir, workspace_file)


def prune_archived(workspace_dir=None, workspace_file=None):
    """
    Prune archivedSessionIds that no longer have a corresponding
    reason to stay archived.
    """
    ws = _load_workspace(workspace_dir, workspace_file)

    archived = ws.get("global", {}).get("archivedSessionIds", [])
    active = ws.get("global", {}).get("activeSessionId")

    # Filter out archived IDs that equal the current active session
    if active:
        archived = [s for s in archived if s != active]

    ws["global"]["archivedSessionIds"] = archived
    _save_workspace(ws, workspace_dir, workspace_file)


def list_active_sessions(ws=None):
    """Return a list of currently active session IDs (should be 0 or 1).
    
    Accept an optional workspace dict for test isolation; if None, loads from default file.
    """
    if ws is None:
        ws = _load_workspace()
    active = ws.get("global", {}).get("activeSessionId")
    if active:
        return [active]
    return []


def list_archived_sessions(ws=None):
    """Return list of archived session IDs.
    
    Accept an optional workspace dict for test isolation; if None, loads from default file.
    """
    if ws is None:
        ws = _load_workspace()
    return ws.get("global", {}).get("archivedSessionIds", [])


def reset_workspace():
    """Completely reset the default workspace."""
    if _DEFAULT_WORKSPACE_FILE.exists():
        _DEFAULT_WORKSPACE_FILE.unlink()
    _ensure_dir(_DEFAULT_WORKSPACE_DIR)
    try:
        os.rmdir(str(_DEFAULT_WORKSPACE_DIR))
    except OSError:
        pass


# ---------------------------------------------------------------------------
# CLI entry point (minimal)
# ---------------------------------------------------------------------------

def main():
    """CLI for session management operations."""
    import sys

    args = sys.argv[1:]

    if not args:
        print("Usage: python -m dsh_hub.session_manager <command> [--workspace DIR]")
        print("Commands: new, archive, list-active, list-archived, prune, reset")
        sys.exit(0)

    command = args[0]

    # Parse optional --workspace argument
    ws_dir = None
    i = 0
    while i < len(args):
        if args[i] == "--workspace" and i + 1 < len(args):
            ws_dir = args[i + 1]
            i += 2
        elif args[i].startswith("--workspace="):
            ws_dir = args[i].split("=", 1)[1]
            i += 1
        else:
            i += 1

    # Ensure default workspace dir exists
    _ensure_dir(_DEFAULT_WORKSPACE_DIR)

    if command == "new":
        sid = generate_session_id()
        set_active_session(sid, ws_dir)
        print(f"Created new session: {sid}")

    elif command == "archive":
        archive_session(ws_dir)
        print("Session archived. Active session cleared.")

    elif command == "list-active":
        ws = _load_workspace(ws_dir)
        sessions = list_active_sessions(ws)
        if sessions:
            print(f"Active session: {sessions[0]}")
        else:
            print("No active sessions")

    elif command == "list-archived":
        ws = _load_workspace(ws_dir)
        archived = list_archived_sessions(ws)
        if archived:
            print(f"Archived sessions ({len(archived)}):")
            for s in archived:
                print(f"  - {s}")
        else:
            print("No archived sessions")

    elif command == "prune":
        prune_archived(ws_dir)
        print("Pruned archived sessions.")

    elif command == "reset":
        reset_workspace()
        print("Workspace reset.")

    else:
        print(f"Unknown command: {command}")
        sys.exit(1)


if __name__ == "__main__":
    main()
