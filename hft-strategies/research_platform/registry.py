"""Append-only local experiment ledger with canonical SHA-256 provenance."""
from __future__ import annotations

import hashlib
import json
import sqlite3
import sys
from importlib.metadata import PackageNotFoundError, version
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


GENESIS_HASH = "0" * 64


def _version(name: str) -> str | None:
    try:
        return version(name)
    except PackageNotFoundError:
        return None


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def experiment_manifest(record: dict[str, Any]) -> dict[str, Any]:
    source = record.get("data_source") or {}
    costs = record.get("costs") or {}
    params = record.get("parameters")
    if params is None:
        params = {"strategies": record.get("strategies", [])}
    source_root = Path(__file__).parent.parent
    engine_files = [source_root / "research_platform" / "core.py",
                    source_root / "research_platform" / "strategies.py",
                    source_root / "research_platform" / "orderbook.py",
                    source_root / "research_platform" / "validation.py",
                    source_root / "research_platform" / "corporate_actions.py",
                    source_root / "market_replay.py"]
    engine_sources = {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in engine_files if path.is_file()
    }
    return {
        "manifest_version": 1,
        "product": "EXCHEQUER",
        "engine_version": "research-platform/1",
        "engine_sources_sha256": hashlib.sha256(canonical_json(engine_sources).encode("utf-8")).hexdigest(),
        "runtime": {"python": sys.version.split()[0], "pandas": _version("pandas")},
        "experiment_kind": record.get("kind"),
        "symbol": str(record.get("symbol", "")).upper(),
        "strategy": record.get("strategy", record.get("strategies")),
        "strategy_definition": record.get("strategy_definition"),
        "parameters": params,
        "data": {
            "kind": source.get("kind"),
            "sha256": source.get("sha256"),
            "rows": source.get("rows"),
            "date_range_utc": source.get("date_range_utc"),
        },
        "costs": costs,
        "assumptions": record.get("assumptions", {}),
        "data_validation": record.get("data_validation"),
        "corporate_actions": record.get("corporate_actions"),
        "initial_equity": (record.get("metrics") or {}).get(
            "initial_equity", (record.get("assumptions") or {}).get("initial_capital", costs.get("capital"))
        ),
    }


def prepare_experiment(record: dict[str, Any]) -> dict[str, Any]:
    manifest = experiment_manifest(record)
    manifest_json = canonical_json(manifest)
    source = record.get("data_source") or {}
    return {
        "manifest": manifest,
        "manifest_json": manifest_json,
        "experiment_id": hashlib.sha256(manifest_json.encode("utf-8")).hexdigest(),
        "data_path": source.get("path"),
    }


def _connect(path: str | Path) -> sqlite3.Connection:
    db_path = Path(path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(db_path, timeout=10)
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA synchronous = FULL")
    connection.executescript(
        """
        CREATE TABLE IF NOT EXISTS experiment_ledger (
            sequence INTEGER PRIMARY KEY AUTOINCREMENT,
            experiment_id TEXT NOT NULL,
            manifest_json TEXT NOT NULL,
            data_path TEXT,
            report_path TEXT NOT NULL,
            report_sha256 TEXT NOT NULL,
            previous_hash TEXT NOT NULL,
            entry_hash TEXT NOT NULL,
            created_at_utc TEXT NOT NULL
        );
        CREATE TRIGGER IF NOT EXISTS experiment_ledger_no_update
        BEFORE UPDATE ON experiment_ledger
        BEGIN SELECT RAISE(ABORT, 'experiment ledger is append-only'); END;
        CREATE TRIGGER IF NOT EXISTS experiment_ledger_no_delete
        BEFORE DELETE ON experiment_ledger
        BEGIN SELECT RAISE(ABORT, 'experiment ledger is append-only'); END;
        """
    )
    return connection


def _entry_hash(entry: dict[str, Any]) -> str:
    return hashlib.sha256(canonical_json(entry).encode("utf-8")).hexdigest()


def append_experiment(identity: dict[str, Any], report_path: str | Path, registry_path: str | Path) -> dict[str, Any]:
    report = Path(report_path).resolve()
    report_sha256 = hashlib.sha256(report.read_bytes()).hexdigest()
    created_at = datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")
    manifest_json = identity["manifest_json"]
    experiment_id = identity["experiment_id"]

    connection = _connect(registry_path)
    try:
        with connection:
            previous = connection.execute(
                "SELECT sequence, entry_hash FROM experiment_ledger ORDER BY sequence DESC LIMIT 1"
            ).fetchone()
            sequence = (previous[0] + 1) if previous else 1
            previous_hash = previous[1] if previous else GENESIS_HASH
            entry = {
                "sequence": sequence,
                "experiment_id": experiment_id,
                "manifest_json": manifest_json,
                "data_path": identity.get("data_path"),
                "report_path": str(report),
                "report_sha256": report_sha256,
                "previous_hash": previous_hash,
                "created_at_utc": created_at,
            }
            entry_hash = _entry_hash(entry)
            connection.execute(
                """INSERT INTO experiment_ledger
                   (sequence, experiment_id, manifest_json, data_path, report_path, report_sha256,
                    previous_hash, entry_hash, created_at_utc)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (sequence, experiment_id, manifest_json, identity.get("data_path"), str(report), report_sha256,
                 previous_hash, entry_hash, created_at),
            )
        return {**entry, "entry_hash": entry_hash}
    finally:
        connection.close()


def list_experiments(registry_path: str | Path, limit: int = 50) -> list[dict[str, Any]]:
    if limit < 1 or limit > 1000:
        raise ValueError("Registry list limit must be between 1 and 1000")
    connection = _connect(registry_path)
    try:
        rows = connection.execute(
            """SELECT sequence, experiment_id, manifest_json, data_path, report_path, report_sha256,
                      previous_hash, entry_hash, created_at_utc
               FROM experiment_ledger ORDER BY sequence DESC LIMIT ?""",
            (limit,),
        ).fetchall()
        return [
            {
                "sequence": row[0], "experiment_id": row[1], "manifest": json.loads(row[2]),
                "data_path": row[3], "report_path": row[4], "report_sha256": row[5],
                "previous_hash": row[6], "entry_hash": row[7], "created_at_utc": row[8],
            }
            for row in rows
        ]
    finally:
        connection.close()


def verify_registry(registry_path: str | Path, *, verify_files: bool = True) -> dict[str, Any]:
    if not Path(registry_path).is_file():
        return {"valid": False, "entries_checked": 0, "error": "Registry does not exist"}
    connection = _connect(registry_path)
    checked = 0
    previous_hash = GENESIS_HASH
    problems: list[str] = []
    try:
        rows = connection.execute(
            """SELECT sequence, experiment_id, manifest_json, data_path, report_path, report_sha256,
                      previous_hash, entry_hash, created_at_utc
               FROM experiment_ledger ORDER BY sequence"""
        ).fetchall()
        for row in rows:
            sequence, experiment_id, manifest_json, data_path, report_path, report_sha, prev, entry_hash, created_at = row
            checked += 1
            try:
                manifest = json.loads(manifest_json)
                if canonical_json(manifest) != manifest_json:
                    problems.append(f"entry {sequence}: manifest is not canonical")
                expected_id = hashlib.sha256(manifest_json.encode("utf-8")).hexdigest()
                if expected_id != experiment_id:
                    problems.append(f"entry {sequence}: experiment hash mismatch")
            except (TypeError, ValueError, json.JSONDecodeError):
                problems.append(f"entry {sequence}: manifest is invalid")
                manifest = {}

            entry = {
                "sequence": sequence, "experiment_id": experiment_id,
                "manifest_json": manifest_json, "data_path": data_path, "report_path": report_path,
                "report_sha256": report_sha, "previous_hash": prev,
                "created_at_utc": created_at,
            }
            if prev != previous_hash:
                problems.append(f"entry {sequence}: previous hash mismatch")
            if _entry_hash(entry) != entry_hash:
                problems.append(f"entry {sequence}: entry hash mismatch")
            previous_hash = entry_hash

            if verify_files:
                report = Path(report_path)
                if not report.is_file():
                    problems.append(f"entry {sequence}: report file is missing")
                elif hashlib.sha256(report.read_bytes()).hexdigest() != report_sha:
                    problems.append(f"entry {sequence}: report file hash mismatch")
                data = manifest.get("data", {})
                data_sha = data.get("sha256")
                if data_path and data_sha:
                    source = Path(data_path)
                    if not source.is_file():
                        problems.append(f"entry {sequence}: source data file is missing")
                    elif hashlib.sha256(source.read_bytes()).hexdigest() != data_sha:
                        problems.append(f"entry {sequence}: source data hash mismatch")
                actions = manifest.get("corporate_actions") or {}
                action_path, action_sha = actions.get("input_path"), actions.get("input_sha256")
                if action_path and action_sha:
                    action_file = Path(action_path)
                    if not action_file.is_file():
                        problems.append(f"entry {sequence}: corporate-action file is missing")
                    elif hashlib.sha256(action_file.read_bytes()).hexdigest() != action_sha:
                        problems.append(f"entry {sequence}: corporate-action file hash mismatch")
                calendar = (manifest.get("data_validation") or {}).get("calendar", {})
                calendar_path, calendar_sha = calendar.get("calendar_path"), calendar.get("calendar_sha256")
                if calendar_path and calendar_sha:
                    calendar_file = Path(calendar_path)
                    if not calendar_file.is_file():
                        problems.append(f"entry {sequence}: calendar file is missing")
                    elif hashlib.sha256(calendar_file.read_bytes()).hexdigest() != calendar_sha:
                        problems.append(f"entry {sequence}: calendar file hash mismatch")
        return {"valid": not problems, "entries_checked": checked, "head_hash": previous_hash,
                "problems": problems}
    finally:
        connection.close()
