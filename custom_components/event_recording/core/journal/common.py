"""Common types, constants, and base store definition for JournalStore modules.

Strict boundary: Pure Python, zero Home Assistant imports, zero AI imports.
"""

from __future__ import annotations

import asyncio
import logging
import sqlite3
import threading
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..media import MediaProbe
from ..storage_ledger import StorageLedger, StoragePolicy

if TYPE_CHECKING:
    from ..models import Incident, RecordedEvent

_LOGGER = logging.getLogger(__name__)

SQLITE_IN_CHUNK_SIZE = 400


def chunked[T](items: Sequence[T], size: int = SQLITE_IN_CHUNK_SIZE) -> Iterator[Sequence[T]]:
    """Yield bounded slices so SQLite IN (...) queries stay well below variable limits."""
    for idx in range(0, len(items), size):
        yield items[idx : idx + size]

SCHEMA_VERSION = 5
MAX_PIN_LEASE_SECONDS = 900.0
DEFAULT_PIN_LEASE_SECONDS = 300.0


@dataclass(slots=True)
class CommitEffects:
    """Encapsulates post-commit side effects executed safely on the event loop."""

    result: Any
    unlinked_bytes: int = 0
    unlinked_count: int = 0
    incident_notifications: list[tuple[str, int]] = field(default_factory=list)


def _dict_factory(cursor: sqlite3.Cursor, row: tuple[Any, ...]) -> dict[str, Any]:
    """Convert SQLite row tuple to string-keyed dictionary."""
    fields = [col[0] for col in cursor.description]
    return dict(zip(fields, row, strict=False))


class JournalStoreBase:
    """Base class declaring internal storage state and subscriber dispatch.

    Cross-mixin method signatures are declared here so callers can use direct
    method calls instead of getattr(), enabling type checking and IDE support.
    Concrete implementations live in the domain mixins.
    """

    _db_path: Path
    _media_root: Path
    _allowed_media_roots: list[Path]
    _probe: MediaProbe | None
    _lock: threading.RLock
    _conn: sqlite3.Connection | None
    _is_open: bool
    _subscribers: set[Callable[[str, int], None]]
    _incident_subscribers: set[Callable[[str, int], None]]
    _active_promotion_futures: set[asyncio.Future[Any]]
    ledger: StorageLedger
    _storage_policy: StoragePolicy

    # Backup metadata
    _backup_in_progress: bool
    _last_backup_path: Path | None
    _last_backup_size_bytes: int
    _last_backup_created_at: str | None
    _last_backup_from_version: int | None
    _last_backup_to_version: int | None

    # --- Cross-mixin method signatures (implemented by domain mixins) ---

    def _sync_hydrate_event(
        self, cur: sqlite3.Cursor, event_row: dict[str, Any]
    ) -> RecordedEvent:
        """Hydrate a single event row. Implemented by EventsMixin."""
        raise NotImplementedError

    def _sync_hydrate_events(
        self, cur: sqlite3.Cursor, rows: list[dict[str, Any]]
    ) -> list[RecordedEvent]:
        """Batch-hydrate event rows. Implemented by EventsMixin."""
        raise NotImplementedError

    def _sync_hydrate_incident(
        self, cur: sqlite3.Cursor, incident_id: str
    ) -> Incident | None:
        """Hydrate a single incident. Implemented by IncidentsMixin."""
        raise NotImplementedError

    def _sync_compute_incident_input_tokens_batch(
        self,
        cur: sqlite3.Cursor,
        incident_ids: list[str],
        input_namespaces: list[str] | None = None,
        *,
        membership_revs: dict[str, int] | None = None,
        pairs: list[tuple[str, str]] | None = None,
    ) -> dict[tuple[str, str], str]:
        """Batch-compute input tokens for (incident, namespace) pairs. Implemented by IncidentsMixin."""
        raise NotImplementedError

    def _sync_hydrate_incidents_batch(
        self, cur: sqlite3.Cursor, incident_ids: list[str]
    ) -> dict[str, Incident]:
        """Batch-hydrate incidents. Implemented by IncidentsMixin."""
        raise NotImplementedError

    def _sync_recompute_incident_span(
        self, cur: sqlite3.Cursor, incident_id: str
    ) -> None:
        """Recompute incident span. Implemented by IncidentsMixin."""
        raise NotImplementedError

    def _sync_create_or_join_incident(
        self,
        cur: sqlite3.Cursor,
        incident_id: str,
        event_id: str,
        reason: str | None = None,
    ) -> tuple[Incident, bool, tuple[str, int] | None]:
        """Create or join an incident. Implemented by IncidentsMixin."""
        raise NotImplementedError

    def _sync_evaluate_auto_association(
        self,
        cur: sqlite3.Cursor,
        event_id: str,
        *,
        correlation_group: str | None = None,
        zone: str | None = None,
        adjacent_zones: Any = None,
        source_clock_offset_seconds: float = 0.0,
        source_time_uncertainty_seconds: float = 0.0,
        global_tolerance_seconds: float = 10.0,
        max_incident_span_seconds: float = 300.0,
    ) -> Incident | None:
        """Evaluate auto-association for an event. Implemented by IncidentsMixin."""
        raise NotImplementedError

    def _notify_subscribers(self, event_id: str, revision: int) -> None:
        """Dispatch revision notification to all registered event subscribers."""
        for cb in list(self._subscribers):
            try:
                cb(event_id, revision)
            except Exception as err:
                _LOGGER.warning("Error notifying store subscriber for %s: %s", event_id, err)

    def _notify_incident_subscribers(self, incident_id: str, revision: int) -> None:
        """Dispatch revision notification to all registered incident subscribers."""
        for cb in list(self._incident_subscribers):
            try:
                cb(incident_id, revision)
            except Exception as err:
                _LOGGER.warning("Error notifying incident subscriber for %s: %s", incident_id, err)
