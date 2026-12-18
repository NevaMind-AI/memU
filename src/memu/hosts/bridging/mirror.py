"""Bind the Host shared mirror to one configured memory store."""

import hashlib
from pathlib import Path

from filelock import FileLock

from memu.agentic_backend import AgenticMemoryBackend
from memu.app import MemoryService
from memu.app.memorize.materialize import _atomic_write_text
from memu.cloud import CloudMemoryClient


def mirror_scope(backend: AgenticMemoryBackend) -> str | None:
    """Identify known stores without writing a DSN or credential to disk."""
    if isinstance(backend, CloudMemoryClient):
        identity = ("cloud", backend.base_url, backend.api_key)
    elif isinstance(backend, MemoryService):
        store = backend.database_config.metadata_store
        dsn = store.dsn or ""
        if store.provider == "inmemory" or dsn in {"sqlite://", "sqlite:///:memory:"}:
            return "ephemeral"
        if dsn.startswith("sqlite:///"):
            filename, sep, options = dsn.removeprefix("sqlite:///").partition("?")
            if filename.startswith("file:"):
                return "ephemeral"
            dsn = f"sqlite:///{Path(filename).expanduser().resolve()}{sep}{options}"
        identity = (store.provider, dsn, "")
    else:
        return None
    return hashlib.sha256(repr(identity).encode("utf-8")).hexdigest()


def use_shared_mirror(base: Path, scope: str | None) -> bool:
    if scope is None:
        # Custom integrations supply their own scoped mirror root.
        return True
    if scope == "ephemeral":
        return False
    marker = base / ".memorize_mirror_scope"
    base.mkdir(parents=True, exist_ok=True)
    with FileLock(str(marker) + ".lock", timeout=10):
        if not marker.exists():
            _atomic_write_text(marker, scope)
        return marker.read_text(encoding="utf-8") == scope
