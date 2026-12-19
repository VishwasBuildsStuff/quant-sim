"""Minimal no-auth MCP Streamable HTTP client for NSE's public service."""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

NSE_QUOTE_ENDPOINT = "https://mcp.nseindia.in/cmmkt/mcp"
NSE_HISTORY_ENDPOINT = "https://mcp.nseindia.in/bhavcopy/cm/mcp"


class NSEMCPError(RuntimeError):
    pass


class NSEMCP:
    def __init__(self, endpoint: str = NSE_QUOTE_ENDPOINT, timeout: int = 20):
        self.endpoint, self.timeout = endpoint, timeout
        self.session_id: str | None = None
        self.protocol_version = "2024-11-05"
        self._request_id = 0

    def _post(self, body: dict[str, Any], *, notification: bool = False) -> Any:
        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
        if self.session_id:
            headers["MCP-Session-Id"] = self.session_id
        if body.get("method") != "initialize":
            headers["MCP-Protocol-Version"] = self.protocol_version
        req = urllib.request.Request(self.endpoint, data=json.dumps(body).encode(), headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as response:
                self.session_id = response.headers.get("MCP-Session-Id", self.session_id)
                raw = response.read().decode("utf-8", "replace")
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise NSEMCPError(f"NSE MCP request failed: {exc}") from exc
        if notification or not raw.strip():
            return None
        # Streamable HTTP may return JSON or an SSE stream with a JSON-RPC data frame.
        candidates = [raw.strip()]
        candidates.extend(line[5:].strip() for line in raw.splitlines() if line.startswith("data:"))
        for candidate in reversed(candidates):
            try:
                value = json.loads(candidate)
                if isinstance(value, dict):
                    if value.get("error"):
                        raise NSEMCPError(str(value["error"].get("message", value["error"])))
                    return value.get("result", value)
            except json.JSONDecodeError:
                continue
        raise NSEMCPError("NSE MCP returned an unrecognized response")

    def connect(self) -> None:
        self._request_id += 1
        result = self._post({"jsonrpc": "2.0", "id": self._request_id, "method": "initialize",
                             "params": {"protocolVersion": self.protocol_version, "capabilities": {},
                                        "clientInfo": {"name": "local-nse-research", "version": "1.0.0"}}})
        if isinstance(result, dict) and result.get("protocolVersion"):
            self.protocol_version = result["protocolVersion"]
        self._post({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}}, notification=True)

    def tools(self) -> list[dict[str, Any]]:
        self._request_id += 1
        result = self._post({"jsonrpc": "2.0", "id": self._request_id, "method": "tools/list", "params": {}})
        return result.get("tools", []) if isinstance(result, dict) else []

    def call(self, name: str, arguments: dict[str, Any]) -> Any:
        self._request_id += 1
        result = self._post({"jsonrpc": "2.0", "id": self._request_id, "method": "tools/call",
                             "params": {"name": name, "arguments": arguments}})
        if isinstance(result, dict) and result.get("isError"):
            raise NSEMCPError(str(result.get("content", "NSE MCP tool failed")))
        if isinstance(result, dict):
            structured = result.get("structuredContent")
            if structured is not None:
                return structured
            contents = result.get("content", [])
            values = []
            for item in contents:
                text = item.get("text") if isinstance(item, dict) else None
                if not text:
                    continue
                try:
                    values.append(json.loads(text))
                except json.JSONDecodeError:
                    values.append(text)
            return values[0] if len(values) == 1 else values
        return result


def select_tool(tools: list[dict[str, Any]], words: tuple[str, ...]) -> dict[str, Any]:
    candidates = [t for t in tools if all(word in (str(t.get("name", "")) + " " + str(t.get("description", ""))).lower() for word in words)]
    if not candidates:
        available = ", ".join(t.get("name", "?") for t in tools)
        raise NSEMCPError(f"No NSE MCP tool matched {words}. Available tools: {available}")
    # Prefer a concise tool name over broad documentation tools.
    return sorted(candidates, key=lambda t: (len(t.get("name", "")), t.get("name", "")))[0]


def arguments_for(tool: dict[str, Any], *, symbol: str, months: int | None = None, end_date: str | None = None) -> dict[str, Any]:
    schema = tool.get("inputSchema", {})
    properties = schema.get("properties", {})
    args: dict[str, Any] = {}
    for key in properties:
        low = key.lower()
        if low in {"symbol", "ticker", "underlying", "stock", "security", "trading_symbol", "tradingsymbol", "stock_symbol"}:
            args[key] = symbol.upper()
        elif months is not None and ("month" in low or low in {"period", "lookback"}):
            args[key] = months
        elif "end" in low and "date" in low:
            args[key] = end_date or datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat()
        elif end_date and "date" in low and "start" not in low:
            args[key] = end_date
    missing = [key for key in schema.get("required", []) if key not in args]
    if missing:
        raise NSEMCPError(f"Cannot infer required arguments for {tool.get('name')}: {', '.join(missing)}")
    return args


def freshness(timestamp: str | None, *, naive_timezone=timezone.utc) -> dict[str, Any]:
    if not timestamp:
        return {"status": "unavailable", "age_seconds": None, "observed_at_utc": None}
    observed = parse_timestamp(timestamp, naive_timezone=naive_timezone)
    if observed is None:
        return {"status": "unavailable", "age_seconds": None, "observed_at_utc": None}
    if observed.tzinfo is None:
        observed = observed.replace(tzinfo=naive_timezone)
    age = max(0, int((datetime.now(timezone.utc) - observed.astimezone(timezone.utc)).total_seconds()))
    return {"status": "available" if age <= 180 else "stale", "age_seconds": age,
            "observed_at_utc": observed.astimezone(timezone.utc).isoformat()}


def parse_timestamp(value: str, *, naive_timezone=timezone.utc) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        parsed = None
        for fmt in ("%Y-%m-%d %H:%M:%S", "%d-%b-%Y %H:%M:%S"):
            try:
                parsed = datetime.strptime(value, fmt)
                break
            except ValueError:
                continue
    if parsed is None:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=naive_timezone)


def find_timestamp(value: Any, keys: set[str]) -> str | None:
    """Find the first parseable timestamp whose normalized key matches keys."""
    normalized_keys = {key.lower().replace("_", "").replace(" ", "") for key in keys}
    if isinstance(value, dict):
        for key, item in value.items():
            normalized = str(key).lower().replace("_", "").replace(" ", "")
            if normalized in normalized_keys and isinstance(item, str):
                parsed = parse_timestamp(item, naive_timezone=ZoneInfo("Asia/Kolkata") if "latesttimestamp" in normalized_keys else timezone.utc)
                if parsed:
                    return parsed.isoformat()
        for item in value.values():
            found = find_timestamp(item, keys)
            if found:
                return found
    elif isinstance(value, list):
        for item in value:
            found = find_timestamp(item, keys)
            if found:
                return found
    return None


def quote_freshness(value: Any) -> dict[str, Any]:
    """Report NSE response age separately from the market's last-trade time."""
    response_at = find_timestamp(value, {"updatedAt", "lastUpdated", "lastUpdateTime"})
    market_at = find_timestamp(value, {"latestTimestamp", "lastTradedTime", "tradeTime", "timestamp"})
    response_status = freshness(response_at)
    market_status = freshness(market_at)
    primary = market_status if market_at else response_status
    return {**primary, "response": response_status, "market_data": market_status}


def find_observed_at(value: Any) -> str | None:
    """Find a source timestamp in common quote payload shapes."""
    return find_timestamp(value, {"updatedAt", "lastUpdated", "lastUpdateTime", "lastTradedTime", "latestTimestamp", "timestamp", "time"})
