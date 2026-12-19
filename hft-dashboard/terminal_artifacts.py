"""Cached reader for JSON/HTML research report pairs."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime
from pathlib import Path


class ArtifactRepository:
    def __init__(self, reports_dir: Path):
        self.reports_dir = reports_dir
        self._cache: dict[tuple[str, int, int], dict] = {}
        self._integrity_cache: dict[tuple[str, int, int, str], str] = {}

    def _json_record(self, path: Path) -> dict:
        stat = path.stat()
        key = (str(path.resolve()), stat.st_mtime_ns, stat.st_size)
        if key in self._cache:
            return self._cache[key]
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(value, dict):
                raise ValueError("report root is not an object")
            result = {"parse_error": False, "record": value}
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            result = {"parse_error": True, "error": str(exc), "record": {}}
        self._cache[key] = result
        return result

    def _verify_input(self, record: dict) -> str | None:
        source = record.get("data_source") or {}
        path = source.get("path")
        expected = source.get("sha256")
        if not path or not expected:
            return None
        try:
            source_path = Path(path)
            stat = source_path.stat()
        except OSError:
            return "source unavailable"
        key = (str(source_path.resolve()), stat.st_mtime_ns, stat.st_size, str(expected))
        if key in self._integrity_cache:
            return self._integrity_cache[key]
        try:
            actual = hashlib.sha256(source_path.read_bytes()).hexdigest()
        except OSError:
            return "source unavailable"
        result = "input hash matches" if actual == expected else "input hash mismatch"
        self._integrity_cache[key] = result
        return result

    def scan(self) -> list[dict]:
        try:
            files = list(self.reports_dir.iterdir())
        except OSError:
            return []
        groups: dict[str, dict] = {}
        for path in files:
            if path.suffix.lower() not in {".json", ".html"} or not path.is_file():
                continue
            try:
                stat = path.stat()
            except OSError:
                continue
            item = groups.setdefault(path.stem, {"run_id": path.stem, "mtime": stat.st_mtime,
                                                  "mtime_ns": stat.st_mtime_ns,
                                                  "json_path": None, "html_path": None})
            item["mtime"] = max(item["mtime"], stat.st_mtime)
            item["mtime_ns"] = max(item["mtime_ns"], stat.st_mtime_ns)
            item["json_path" if path.suffix.lower() == ".json" else "html_path"] = path
        output = []
        for item in groups.values():
            record = {}
            if item["json_path"]:
                parsed = self._json_record(item["json_path"])
                item.update(parsed)
                record = parsed.get("record", {})
            item.update({
                "symbol": record.get("symbol", "—"),
                "strategy": record.get("strategy", "—"),
                "metrics": record.get("metrics", {}),
                "date_range": ((record.get("data_source") or {}).get("evaluation_date_range_utc")
                               or (record.get("data_source") or {}).get("date_range_utc") or []),
                "input_integrity": self._verify_input(record) if record else None,
                "timestamp": datetime.fromtimestamp(item["mtime"]).astimezone(),
            })
            if item["json_path"] and item.get("parse_error"):
                item["status"] = "parse error"
            elif item["json_path"] and item["html_path"]:
                item["status"] = "JSON + HTML"
            elif item["html_path"]:
                item["status"] = "HTML only"
            else:
                item["status"] = "JSON only"
            output.append(item)
        return sorted(output, key=lambda entry: (entry["mtime"], entry["run_id"]), reverse=True)
