"""Operational diagnostic sensors for Event Recording.

Strict boundary: exposes only aggregated storage, slot, and counter metrics.
Never exposes camera entity names, file paths, or event payloads.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from homeassistant.components.sensor import SensorEntity, SensorStateClass
from homeassistant.const import EntityCategory, UnitOfInformation
from homeassistant.helpers.device_registry import DeviceInfo

from .const import DATA_COORDINATOR, DATA_STORE, DOMAIN

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddEntitiesCallback


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Event Recording operational sensors from a config entry."""
    domain_data = hass.data.get(DOMAIN, {})
    store = domain_data.get(DATA_STORE)
    coordinator = domain_data.get(DATA_COORDINATOR)
    if store is None or coordinator is None:
        return

    device_info = DeviceInfo(
        identifiers={(DOMAIN, entry.entry_id)},
        name="Event Recording",
        manufacturer="Event Recording",
        model="Journal & Media Recorder",
    )

    async_add_entities(
        [
            EventRecordingStorageSensor(store, coordinator, entry.entry_id, device_info),
            EventRecordingActiveCapturesSensor(coordinator, entry.entry_id, device_info),
            EventRecordingCaptureIssuesSensor(coordinator, entry.entry_id, device_info),
        ],
        update_before_add=True,
    )


class EventRecordingStorageSensor(SensorEntity):
    """Reports committed media storage usage against the retention budget."""

    _attr_has_entity_name = True
    _attr_name = "Storage Used"
    _attr_icon = "mdi:harddisk"
    _attr_native_unit_of_measurement = UnitOfInformation.MEGABYTES
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(
        self,
        store: Any,
        coordinator: Any,
        entry_id: str,
        device_info: DeviceInfo,
    ) -> None:
        self._store = store
        self._coordinator = coordinator
        self._attr_unique_id = f"{entry_id}_storage_used"
        self._attr_device_info = device_info
        self._attr_native_value: float | None = 0.0
        self._attr_extra_state_attributes: dict[str, Any] = {}

    async def async_update(self) -> None:
        """Refresh storage metrics from StorageLedger and journal."""
        if not getattr(self._store, "is_open", False):
            return
        ledger = self._store.ledger
        committed_bytes = int(getattr(ledger, "committed_bytes", 0) or 0)
        committed_count = int(getattr(ledger, "committed_count", 0) or 0)
        in_flight_bytes = int(ledger.total_in_flight_charge()) if hasattr(ledger, "total_in_flight_charge") else 0
        policy = getattr(self._store, "storage_policy", None)
        budget_mb = int(
            getattr(policy, "retention_size_mb", 0)
            or getattr(self._coordinator, "retention_size_mb", 0)
            or 0
        )
        used_mb = round(committed_bytes / (1024 * 1024), 2)
        util_pct = round((used_mb / budget_mb) * 100.0, 1) if budget_mb > 0 else 0.0
        try:
            bookmarked = await self._store.count_bookmarked_events()
        except Exception:
            bookmarked = 0
        self._attr_native_value = used_mb
        self._attr_extra_state_attributes = {
            "committed_count": committed_count,
            "retention_budget_mb": budget_mb,
            "utilization_pct": util_pct,
            "in_flight_bytes": in_flight_bytes,
            "bookmarked_count": bookmarked,
        }


class EventRecordingActiveCapturesSensor(SensorEntity):
    """Reports currently active recording slots and queue pressure."""

    _attr_has_entity_name = True
    _attr_name = "Active Captures"
    _attr_icon = "mdi:record-rec"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(
        self,
        coordinator: Any,
        entry_id: str,
        device_info: DeviceInfo,
    ) -> None:
        self._coordinator = coordinator
        self._attr_unique_id = f"{entry_id}_active_captures"
        self._attr_device_info = device_info
        self._attr_native_value: int | None = 0
        self._attr_extra_state_attributes: dict[str, Any] = {}

    async def async_update(self) -> None:
        """Read current slot manager and quarantine counts."""
        slot_mgr = getattr(self._coordinator, "_slot_manager", None) or getattr(
            self._coordinator, "slot_manager", None
        )
        registry = getattr(self._coordinator, "registry", None)
        active = int(getattr(slot_mgr, "active_slots", 0) or 0)
        waiting = int(getattr(slot_mgr, "waiting_tasks", 0) or 0)
        capacity = int(getattr(slot_mgr, "capacity", 0) or 0)
        effective = int(getattr(slot_mgr, "effective_capacity", capacity) or 0)
        raw_quarantined = getattr(registry, "quarantined_count", 0) if registry else 0
        quarantined = int(raw_quarantined() if callable(raw_quarantined) else (raw_quarantined or 0))
        self._attr_native_value = active
        self._attr_extra_state_attributes = {
            "effective_capacity": effective,
            "max_parallel": capacity,
            "waiting_tasks": waiting,
            "quarantined_tasks": quarantined,
        }


class EventRecordingCaptureIssuesSensor(SensorEntity):
    """Reports cumulative capture admission/queue issues since startup."""

    _attr_has_entity_name = True
    _attr_name = "Capture Issues"
    _attr_icon = "mdi:alert-circle-outline"
    _attr_state_class = SensorStateClass.TOTAL_INCREASING
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(
        self,
        coordinator: Any,
        entry_id: str,
        device_info: DeviceInfo,
    ) -> None:
        self._coordinator = coordinator
        self._attr_unique_id = f"{entry_id}_capture_issues"
        self._attr_device_info = device_info
        self._attr_native_value: int | None = 0
        self._attr_extra_state_attributes: dict[str, Any] = {}

    async def async_update(self) -> None:
        """Read cumulative capture issue counters and go2rtc buffer count."""
        expired = int(getattr(self._coordinator, "expired_captures_count", 0) or 0)
        timeouts = int(getattr(self._coordinator, "queue_timeouts_count", 0) or 0)
        overflows = int(getattr(self._coordinator, "queue_overflows_count", 0) or 0)
        buffer_mgr = getattr(self._coordinator, "go2rtc_buffers", None) or getattr(
            self._coordinator, "buffer_manager", None
        )
        buf_count = 0
        if buffer_mgr is not None:
            bufs = getattr(buffer_mgr, "_buffers", None)
            if isinstance(bufs, dict):
                buf_count = len(bufs)
        self._attr_native_value = expired + timeouts + overflows
        self._attr_extra_state_attributes = {
            "expired_captures": expired,
            "queue_timeouts": timeouts,
            "queue_overflows": overflows,
            "go2rtc_buffers_configured": buf_count,
        }
