"""Best-effort, non-trading persistence for GOLD MASTER research labs v48/v48.6/v48.7.

Uses the same existing PostgreSQL secret as SHADOW G v48.18.
Only research state dictionaries are stored; no MT4 tokens, positions or broker actions.
A bounded, coalescing asynchronous writer keeps database I/O off the webhook path.
"""
from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timezone
from zoneinfo import ZoneInfo


DDL = """CREATE TABLE IF NOT EXISTS shadow_research_snapshots (
    kind TEXT NOT NULL,
    period TEXT NOT NULL,
    payload JSONB NOT NULL,
    saved_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY(kind, period)
)"""
# A single JSON argument writes both the current and daily snapshots.
FULL_UPSERT = """INSERT INTO shadow_research_snapshots(kind, period, payload)
    SELECT %s, v.period, p.payload
    FROM (VALUES ('LATEST'), (%s)) AS v(period)
    CROSS JOIN (SELECT %s::jsonb AS payload) AS p
    WHERE TRUE
    ON CONFLICT(kind, period) DO UPDATE
      SET payload=EXCLUDED.payload, saved_at=NOW()
    RETURNING period, saved_at"""

# Apply a shallow patch to each changed top-level dictionary in one update.
# No schema changes; payload remains the complete ordinary JSONB snapshot.
# Both rows must still match the timestamp of our last committed snapshot.
PATCH_UPDATE = """UPDATE shadow_research_snapshots AS s
    SET payload = (s.payload - ARRAY(SELECT jsonb_array_elements_text(p.delta->'remove')))
      || (p.delta->'set')
      || COALESCE((
        SELECT jsonb_object_agg(m.key,
          ((s.payload->m.key) - ARRAY(SELECT jsonb_array_elements_text(m.value->'remove')))
          || (m.value->'set'))
        FROM jsonb_each(p.delta->'merge') AS m
      ), '{}'::jsonb),
      saved_at=NOW()
    FROM (SELECT %s::jsonb AS delta) AS p
    WHERE s.kind=%s AND s.period IN ('LATEST', %s) AND s.saved_at=%s
    RETURNING s.period, s.saved_at"""


def _encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def _same(a, b):
    # JSON equality without Python's bool == int coercion (including nested values).
    return _encode(a) == _encode(b)


def _mapping_patch(old, new):
    return {
        "set": {k: v for k, v in new.items() if k not in old or not _same(old[k], v)},
        "remove": [k for k in old if k not in new],
    }


def _snapshot_patch(old, new):
    patch = {"set": {}, "remove": [k for k in old if k not in new], "merge": {}}
    for key, value in new.items():
        prior = old.get(key)
        if key in old and isinstance(prior, dict) and isinstance(value, dict):
            delta = _mapping_patch(prior, value)
            if delta["set"] or delta["remove"]:
                patch["merge"][key] = delta
        elif key not in old or not _same(prior, value):
            patch["set"][key] = value
    return patch


def _committed_stamp(rows, day):
    if len(rows) != 2 or {row[0] for row in rows} != {"LATEST", day}:
        return None
    return rows[0][1] if rows[0][1] == rows[1][1] else None



def _dsn_from_existing_settings():
    value = os.getenv("SHADOW_V4818_DATABASE_URL", "").strip()
    if value:
        return value
    try:
        with open("/etc/secrets/shadow_v4818_db_url", encoding="utf-8") as fh:
            return fh.read().strip()
    except OSError:
        return ""


def _today_italy():
    return datetime.now(ZoneInfo("Europe/Rome")).strftime("%Y-%m-%d")


class ResearchSnapshotStore:
    """At most one in-flight queued snapshot per lab: latest state wins."""

    def __init__(self, dsn=None, connect_timeout=3):
        self._dsn = _dsn_from_existing_settings() if dsn is None else dsn
        self._timeout = int(connect_timeout)
        self._lock = threading.Lock()
        self._pending = {}
        self._wake = threading.Event()
        self._worker = None
        self._saved = 0
        self._errors = 0
        self._fatal_error = False
        self._failed_save_kinds = set()
        self._last_error = None
        self._last_saved = None
        self._restored = {}
        # Only the writer thread accesses the last confirmed baseline.
        self._baseline = {}
        self._payload_bytes_legacy = 0
        self._payload_bytes_sent = 0
        self._full_saves = 0
        self._delta_saves = 0
        self._delta_conflicts = 0

    def _connect(self):
        # Do not import psycopg2 unless PostgreSQL persistence is configured.
        import psycopg2
        conn = psycopg2.connect(
            self._dsn, connect_timeout=self._timeout,
            application_name="GOLD_MASTER_SHADOW_LABS"
        )
        try:
            conn.autocommit = False
            with conn.cursor() as cur:
                cur.execute("SET statement_timeout = '5000ms'")
                cur.execute(DDL)
            conn.commit()
            return conn
        except Exception:
            conn.close()
            raise

    def restore(self, kind):
        """Attempt once during application startup; never change trading logic."""
        if not self._dsn:
            return None
        conn = None
        try:
            conn = self._connect()
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT payload FROM shadow_research_snapshots "
                    "WHERE kind=%s AND period='LATEST'", (kind,)
                )
                row = cur.fetchone()
            self._restored[kind] = bool(row)
            return row[0] if row and isinstance(row[0], dict) else None
        except Exception as exc:
            self._error(exc, "RESTORE")
            return None
        finally:
            if conn is not None:
                conn.close()

    def archive(self, kind, state):
        """Non-blocking database I/O; serialization prevents mutable state races."""
        if not self._dsn or kind not in ("V48", "V487") or not isinstance(state, dict):
            return False
        try:
            payload = _encode(state)
        except (ValueError, TypeError) as exc:
            self._error(exc, "SERIALIZE")
            return False
        with self._lock:
            self._pending[kind] = (payload, _today_italy())
            if self._worker is None or not self._worker.is_alive():
                self._worker = threading.Thread(
                    target=self._write_loop, name="shadow-research-pg",
                    daemon=True
                )
                self._worker.start()
        self._wake.set()
        return True

    def _error(self, exc, phase, failed_kinds=()):
        with self._lock:
            self._errors += 1
            self._last_error = phase + ":" + type(exc).__name__
            if phase == "SAVE" and failed_kinds:
                self._failed_save_kinds.update(failed_kinds)
            else:
                # Restore/serialization errors may mean research data was lost.
                # Never auto-clear them merely because a later write succeeded.
                self._fatal_error = True
        print("[SHADOW RESEARCH PG] " + phase + " " +
              type(exc).__name__, flush=True)

    def _save_batch(self, batch):
        """Use a fresh connection, and clear only failures actually committed."""
        conn = None
        try:
            # Connections can expire while the periodic writer is idle.
            conn = self._connect()
            committed = {}
            legacy_bytes = sent_bytes = full_saves = delta_saves = conflicts = 0
            with conn.cursor() as cur:
                for kind, (payload, day) in batch.items():
                    current = json.loads(payload)
                    size = len(payload.encode("utf-8"))
                    legacy_bytes += 2 * size
                    prior = self._baseline.get(kind)
                    stamp = None
                    if prior is not None and prior[0] == day:
                        patch = _encode(_snapshot_patch(prior[2], current))
                        patch_size = len(patch.encode("utf-8"))
                        # Never send an inefficient patch. The full path also handles
                        # day changes, first writes after a restart and large changes.
                        if patch_size < size * 0.8:
                            cur.execute("SAVEPOINT research_patch")
                            cur.execute(PATCH_UPDATE, (patch, kind, day, prior[1]))
                            sent_bytes += patch_size
                            stamp = _committed_stamp(cur.fetchall(), day)
                            if stamp is None:
                                # Partial match (e.g. another instance wrote LATEST):
                                # undo ALL changes from this patch before a full save.
                                cur.execute("ROLLBACK TO SAVEPOINT research_patch")
                                conflicts += 1
                            else:
                                delta_saves += 1
                            cur.execute("RELEASE SAVEPOINT research_patch")
                    if stamp is None:
                        cur.execute(FULL_UPSERT, (kind, day, payload))
                        sent_bytes += size
                        full_saves += 1
                        stamp = _committed_stamp(cur.fetchall(), day)
                        if stamp is None:
                            raise RuntimeError("incomplete research snapshot pair")
                    committed[kind] = (day, stamp, current)
            conn.commit()
            # Never advance baseline until the entire batch has committed.
            self._baseline.update(committed)
            with self._lock:
                self._payload_bytes_legacy += legacy_bytes
                self._payload_bytes_sent += sent_bytes
                self._full_saves += full_saves
                self._delta_saves += delta_saves
                self._delta_conflicts += conflicts
                self._saved += len(batch)
                self._last_saved = datetime.now(timezone.utc).isoformat(
                    timespec="seconds"
                )
                self._failed_save_kinds.difference_update(batch)
            return True
        except Exception as exc:
            self._error(exc, "SAVE", batch)
            with self._lock:
                # Never overwrite a newer state that may have arrived meanwhile.
                for kind, value in batch.items():
                    self._pending.setdefault(kind, value)
            return False
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass

    def _write_loop(self):
        while True:
            self._wake.wait(timeout=60)
            self._wake.clear()
            with self._lock:
                batch = self._pending
                self._pending = {}
            if not batch:
                continue
            if not self._save_batch(batch):
                # Retry promptly, without blocking webhooks.
                self._wake.wait(timeout=10)
                self._wake.set()

    def status(self):
        with self._lock:
            writer_alive = bool(self._worker and self._worker.is_alive())
            return {
                "configured": bool(self._dsn),
                "entry_ready": bool(self._dsn and writer_alive and
                                    self._saved > 0 and not self._fatal_error
                                    and not self._failed_save_kinds),
                "failed_save_kinds": sorted(self._failed_save_kinds),
                "fatal_error": self._fatal_error,
                "persistence": "POSTGRES" if self._dsn else "UNCONFIGURED",
                "writer_alive": writer_alive,
                "pending_kinds": sorted(self._pending),
                "saved_batches": self._saved,
                "bandwidth_optimization": {
                    "version": "SNAPSHOT_DELTA_1",
                    "legacy_payload_bytes_equivalent": self._payload_bytes_legacy,
                    "payload_bytes_sent_committed_batches": self._payload_bytes_sent,
                    "full_saves": self._full_saves,
                    "delta_saves": self._delta_saves,
                    "delta_conflicts": self._delta_conflicts,
                    "note": "Application JSON bytes, not billed bandwidth; excludes network/SQL overhead and failed batches. Counters reset on restart."
                },
                "errors": self._errors,
                "last_error_type": self._last_error,
                "last_saved_utc": self._last_saved,
                "restored_kinds": dict(self._restored),
                "live_trading_changed": False,
                "note": "Historical errors remain counted. Entry readiness requires a successful durable save and no unresolved or fatal error. Counters reset on restart."
            }


snapshot_store = ResearchSnapshotStore()
