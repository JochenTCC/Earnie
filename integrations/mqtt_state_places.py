"""Places (broker, base topic) that hold retained documents of this install (internal doc ``mqtt-backend``)."""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field

from integrations import mqtt_contract as contract
from runtime_store.persist_paths import runtime_path
from settings.json_io import write_json_atomic

logger = logging.getLogger(__name__)

RECORD_FILENAME = "mqtt_state_topics.json"
PRICE_RECORD_FILENAME = "mqtt_price_topics.json"
MAX_LOSSES = 2


@dataclass(frozen=True)
class DocumentGroup:
    """Retained documents that are switched on, refused and removed together."""

    kind: str
    label: str
    names: tuple[str, ...]
    record_filename: str
    availability: tuple[str, ...] = ()


STATE_GROUP = DocumentGroup(
    "state", "Zustand und Plan", tuple(contract.STATE_DOCUMENTS), RECORD_FILENAME
)
PRICE_GROUP = DocumentGroup(
    "prices",
    "Preise",
    contract.PRICE_DOCUMENTS,
    PRICE_RECORD_FILENAME,
    availability=tuple(name for name in contract.PRICE_DOCUMENTS if name.endswith("/availability")),
)


@dataclass
class Place:
    """Documents that may be stored there (True: confirmed by the broker) and tries lost over them."""

    group: DocumentGroup
    broker: str
    base: str
    documents: dict[str, bool] = field(default_factory=dict)
    losses: int = 0
    offline: set[str] = field(default_factory=set)

    @property
    def is_refused(self) -> bool:
        """True after ``MAX_LOSSES`` connections in a row that the broker cut on a document."""
        return self.losses >= MAX_LOSSES

    def stored(self) -> list[str]:
        """Documents that may be stored, in the order of their removal."""
        return [name for name in self.group.names if name in self.documents]

    def confirmed(self) -> list[str]:
        """Documents the broker surely holds, in the order of their removal."""
        return [name for name in self.stored() if self.documents[name]]

    def availability(self) -> list[str]:
        """Availability topics to set to ``offline`` before a removal."""
        names = self.confirmed() if self.is_refused else self.confirmed() or self.stored()
        return [name for name in names if name in self.group.availability]

    def availability_at_sign_off(self) -> list[str]:
        """Availability topics to set to ``offline`` at the end of a connection."""
        names = self.confirmed() if self.is_refused else self.stored()
        return [name for name in names if name in self.group.availability]

    def to_remove(self, *, wanted: bool, keeps_offline: bool | None = None) -> list[str]:
        """Documents to remove next; ``wanted``: they are sent there as long as the broker takes them."""
        keeps = wanted if keeps_offline is None else keeps_offline
        confirmed = self._without_offline(self.confirmed(), keeps)
        if wanted:
            return confirmed if self.losses == MAX_LOSSES else []
        if self.is_refused:
            return []
        return confirmed or self._without_offline(self.stored(), keeps)

    def _without_offline(self, names: list[str], is_kept: bool) -> list[str]:
        return [name for name in names if not (is_kept and name in self.group.availability)]

    def topics_left(self, *, wanted: bool, keeps_offline: bool | None = None) -> list[str]:
        """Topics that may still be stored after giving up."""
        names = self.confirmed() if wanted else self.stored()
        keeps = wanted if keeps_offline is None else keeps_offline
        return [
            contract.document_topic(self.base, name)
            for name in names
            if not (keeps and name in self.offline)
        ]

    def sending(self, name: str) -> None:
        """A message for the topic is on the way."""
        self.offline.discard(name)

    def confirm(self, name: str, text: str) -> None:
        """The broker confirmed the message for the topic (empty text: removed)."""
        if text:
            self.documents[name] = True
        else:
            self.documents.pop(name, None)
        if text == contract.OFFLINE and name in self.group.availability:
            self.offline.add(name)


def load_places(group: DocumentGroup) -> list[Place]:
    """Places with documents of the group from the last run of the service."""
    try:
        with open(runtime_path(group.record_filename), encoding="utf-8") as handle:
            rows = json.load(handle)["published"]
        return [
            Place(group, str(row["broker"]), str(row["base_topic"]),
                  {str(name): bool(ok) for name, ok in row["documents"].items()})
            for row in rows
        ]
    except FileNotFoundError:
        return []
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        logger.warning(
            "%s nicht lesbar (%s): %s unter einem früheren Topic-Präfix bleiben "
            "eventuell am Broker gespeichert.",
            group.record_filename,
            exc,
            group.label,
        )
        return []


def save_places(group: DocumentGroup, places: list[Place]) -> None:
    """Write the places that may hold documents of the group."""
    rows = [
        {"broker": place.broker, "base_topic": place.base, "documents": place.documents}
        for place in places
        if place.documents
    ]
    write_json_atomic(runtime_path(group.record_filename), {"published": rows})
