"""Firestore-backed event store for streamlit_analytics2 (survives Streamlit Cloud restarts).

Events are bucketed into one doc per UTC hour so the full history loads in a few
thousand doc reads per year, and only once per container.
"""
import json
import logging
import threading
from datetime import datetime, timezone

from google.cloud import firestore
from google.oauth2 import service_account
from streamlit_analytics2.events import Event

log = logging.getLogger("streamlit_analytics2")


class FirestoreEventStore:
    def __init__(self, key_json, project, collection):
        creds = service_account.Credentials.from_service_account_info(json.loads(key_json))
        self._col = firestore.Client(credentials=creds, project=project).collection(collection)
        self._lock = threading.Lock()
        self._cache = None

    def _load(self):
        events = []
        for doc in self._col.stream():
            for d in doc.to_dict().get("events", []):
                try:
                    events.append(Event.from_dict(d))
                except (ValueError, TypeError):
                    log.warning("Bad event in %s, skipped", doc.id)
        return events

    def append(self, events):
        events = list(events)
        if not events:
            return
        bucket = datetime.now(timezone.utc).strftime("%Y-%m-%d-%H")
        try:
            self._col.document(bucket).set(
                {"events": firestore.ArrayUnion([e.to_dict() for e in events])},
                merge=True,
            )
        except Exception as exc:
            log.error("Firestore event append failed: %s", exc)
        with self._lock:
            if self._cache is not None:
                self._cache.extend(events)

    def read(self):
        with self._lock:
            if self._cache is None:
                try:
                    self._cache = self._load()
                except Exception as exc:
                    log.error("Firestore event load failed: %s", exc)
                    return []
            return list(self._cache)
