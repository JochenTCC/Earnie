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
MAX_LOSSES = 2


@dataclass
class Place:
    """Documents that may be stored there (True: confirmed by the broker) and connections lost over them."""

    broker: str
    base: str
    documents: dict[str, bool] = field(default_factory=dict)
    losses: int = 0

    @property
    def is_refused(self) -> bool:
        """True after ``MAX_LOSSES`` connections in a row that ended with a document unconfirmed."""
        return self.losses >= MAX_LOSSES

    def confirmed(self) -> list[str]:
        """Documents the broker surely holds; the plan is the first one."""
        return [name for name in contract.STATE_DOCUMENTS if self.documents.get(name)]

    def to_remove(self, *, wanted: bool) -> list[str]:
        """Documents to remove next; ``wanted``: they are sent there as long as the broker takes them."""
        if wanted:
            return self.confirmed() if self.losses == MAX_LOSSES else []
        if self.is_refused:
            return []
        return self.confirmed() or list(self.documents)

    def topics_left(self, *, wanted: bool) -> list[str]:
        """Topics that may still be stored after giving up."""
        names = self.confirmed() if wanted else self.documents
        return [contract.state_topic(self.base, n) for n in contract.STATE_DOCUMENTS if n in names]


def _record_path() -> str:
    return runtime_path(RECORD_FILENAME)


def load_places() -> list[Place]:
    """Places with documents from the last run of the service."""
    try:
        with open(_record_path(), encoding="utf-8") as handle:
            rows = json.load(handle)["published"]
        return [
            Place(str(row["broker"]), str(row["base_topic"]),
                  {str(name): bool(ok) for name, ok in row["documents"].items()})
            for row in rows
        ]
    except FileNotFoundError:
        return []
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        logger.warning(
            "%s nicht lesbar (%s): Zustand und Plan unter einem früheren Topic-Präfix bleiben "
            "eventuell am Broker gespeichert.",
            RECORD_FILENAME,
            exc,
        )
        return []


def save_places(places: list[Place]) -> None:
    """Write the places that may hold documents."""
    rows = [
        {"broker": place.broker, "base_topic": place.base, "documents": place.documents}
        for place in places
        if place.documents
    ]
    write_json_atomic(_record_path(), {"published": rows})
