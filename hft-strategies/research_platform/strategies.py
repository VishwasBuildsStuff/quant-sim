"""Built-in and user-authored daily-candle strategy definitions."""
from __future__ import annotations

import hashlib
import importlib.util
import inspect
import json
import re
import shutil
from pathlib import Path
from typing import Any

import pandas as pd


BUILTINS = ("ma-crossover", "mean-reversion", "tsmom")
STRATEGY_ROOT = Path(__file__).resolve().parents[1] / "custom_strategies"
PYTHON_ROOT = STRATEGY_ROOT / "python"
RULE_ROOT = STRATEGY_ROOT / "rules"
POSITION_VALUES = {-1, 0, 1}
PYTHON_TEMPLATE = '''"""EXCHEQUER custom daily-candle strategy template."""

def generate_positions(candles, params):
    """Return one position signal per candle: -1, 0, or 1.

    Signals are computed from candle data. EXCHEQUER fills a changed position
    at the next candle open and applies its configured fees and slippage.
    """
    lookback = int(params.get("lookback", 20))
    if lookback < 1:
        raise ValueError("lookback must be positive")
    momentum = candles["close"].pct_change(lookback)
    return [1 if value > 0 else 0 for value in momentum.fillna(0)]
'''
OPERATORS = {">": lambda left, right: left > right,
             ">=": lambda left, right: left >= right,
             "<": lambda left, right: left < right,
             "<=": lambda left, right: left <= right}


def _slug(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.strip().lower()).strip("-")
    if not slug or len(slug) > 48:
        raise ValueError("Strategy name must contain 1–48 letters or numbers.")
    return slug


def builtin_signals(df: pd.DataFrame, name: str, params: dict[str, Any]) -> list[int]:
    close = df.close
    out = [0] * len(df)
    if name == "buy-and-hold":
        return [1] * len(df)
    if name == "ma-crossover":
        fast, slow = int(params.get("fast", 20)), int(params.get("slow", 50))
        if fast < 1 or slow <= fast:
            raise ValueError("MA crossover requires 1 <= fast < slow")
        f, s = close.rolling(fast, min_periods=fast).mean(), close.rolling(slow, min_periods=slow).mean()
        return [1 if pd.notna(a) and pd.notna(b) and a > b else 0 for a, b in zip(f, s)]
    if name == "mean-reversion":
        window, deviations = int(params.get("window", 20)), float(params.get("deviations", 2.0))
        if window < 2 or deviations <= 0:
            raise ValueError("Mean reversion requires window >= 2 and deviations > 0")
        mean = close.rolling(window, min_periods=window).mean()
        std = close.rolling(window, min_periods=window).std(ddof=0)
        held = 0
        for i, (price, average, deviation) in enumerate(zip(close, mean, std)):
            if pd.isna(average) or pd.isna(deviation):
                continue
            if not held and price <= average - deviations * deviation:
                held = 1
            elif held and price >= average:
                held = 0
            out[i] = held
        return out
    if name == "tsmom":
        lookback = int(params.get("lookback", 20))
        if lookback < 1:
            raise ValueError("TSMOM lookback must be positive")
        momentum = close.pct_change(lookback)
        return [1 if pd.notna(value) and value > 0 else (-1 if pd.notna(value) and value < 0 else 0)
                for value in momentum]
    raise ValueError(f"Unknown built-in strategy: {name}")


def _indicator(df: pd.DataFrame, definition: dict[str, Any]) -> pd.Series:
    kind = str(definition.get("indicator", "")).lower()
    period = int(definition.get("period", 14))
    close = df.close
    if period < 2 or period > 1000:
        raise ValueError("Indicator period must be between 2 and 1000")
    if kind == "sma":
        return close.rolling(period, min_periods=period).mean()
    if kind == "ema":
        return close.ewm(span=period, min_periods=period, adjust=False).mean()
    if kind == "momentum":
        return close.pct_change(period) * 100
    if kind == "rsi":
        change = close.diff()
        gain = change.clip(lower=0).ewm(alpha=1 / period, min_periods=period, adjust=False).mean()
        loss = -change.clip(upper=0).ewm(alpha=1 / period, min_periods=period, adjust=False).mean()
        relative = gain / loss.replace(0, float("nan"))
        return (100 - 100 / (1 + relative)).fillna(100).where(loss != 0, 100)
    if kind == "bollinger-percent":
        deviations = float(definition.get("deviations", 2.0))
        if not 0.1 <= deviations <= 10:
            raise ValueError("Bollinger deviations must be between 0.1 and 10")
        average = close.rolling(period, min_periods=period).mean()
        spread = close.rolling(period, min_periods=period).std(ddof=0) * deviations
        width = 2 * spread
        return ((close - (average - spread)) / width.replace(0, float("nan")))
    raise ValueError("Indicator must be sma, ema, rsi, momentum, or bollinger-percent")


def rule_signals(df: pd.DataFrame, definition: dict[str, Any]) -> list[int]:
    indicator = _indicator(df, definition)
    enter_op, exit_op = definition.get("entry_operator"), definition.get("exit_operator")
    if enter_op not in OPERATORS or exit_op not in OPERATORS:
        raise ValueError("Entry and exit operators must be >, >=, <, or <=")
    entry, exit_ = float(definition["entry_value"]), float(definition["exit_value"])
    held, result = 0, []
    for value in indicator:
        if pd.isna(value):
            result.append(held)
            continue
        if held == 0 and OPERATORS[enter_op](float(value), entry):
            held = 1
        elif held == 1 and OPERATORS[exit_op](float(value), exit_):
            held = 0
        result.append(held)
    return result


def validate_positions(values: Any, expected: int) -> list[int]:
    if isinstance(values, (str, bytes)):
        raise ValueError("Strategy must return a sequence of -1, 0, or 1 signals")
    try:
        positions = list(values)
    except TypeError as exc:
        raise ValueError("Strategy must return a sequence of -1, 0, or 1 signals") from exc
    if len(positions) != expected:
        raise ValueError(f"Strategy returned {len(positions)} signals for {expected} candles")
    checked = []
    for value in positions:
        if isinstance(value, bool) or value not in POSITION_VALUES:
            raise ValueError("Strategy signals may only be -1, 0, or 1")
        checked.append(int(value))
    return checked


def _load_plugin(path: Path):
    spec = importlib.util.spec_from_file_location("exchequer_user_strategy", path)
    if spec is None or spec.loader is None:
        raise ValueError("Could not load strategy Python file")
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except Exception as exc:
        raise ValueError(f"Could not load Python strategy {path.name}: {exc}") from exc
    generate = getattr(module, "generate_positions", None)
    if not callable(generate):
        raise ValueError("Strategy file must define generate_positions(candles, params)")
    try:
        inspect.signature(generate).bind(None, {})
    except (TypeError, ValueError) as exc:
        raise ValueError("generate_positions must accept candles and params arguments") from exc
    return module, generate


def import_python_strategy(source: str | Path, name: str | None = None) -> dict[str, Any]:
    source_path = Path(source).expanduser().resolve()
    if not source_path.is_file() or source_path.suffix.lower() != ".py":
        raise ValueError("Choose an existing Python .py strategy file")
    _load_plugin(source_path)
    display_name = (name or source_path.stem).strip()
    slug = _slug(display_name)
    PYTHON_ROOT.mkdir(parents=True, exist_ok=True)
    target = PYTHON_ROOT / f"{slug}.py"
    if source_path == target.resolve():
        target = source_path
    else:
        if target.exists():
            raise ValueError(f"A Python strategy named {display_name!r} already exists")
        shutil.copy2(source_path, target)
    return {"id": f"custom-python-{slug}", "name": display_name, "kind": "python",
            "path": str(target), "sha256": hashlib.sha256(target.read_bytes()).hexdigest()}


def write_python_template(destination: str | Path) -> Path:
    target = Path(destination).expanduser()
    if target.suffix.lower() != ".py":
        raise ValueError("Template output path must end in .py")
    if target.exists():
        raise ValueError(f"Refusing to overwrite existing file: {target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(PYTHON_TEMPLATE, encoding="utf-8")
    return target.resolve()


def create_rule_strategy(definition: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(definition, dict):
        raise ValueError("Strategy definition must be a JSON object")
    display_name = str(definition.get("name", "")).strip()
    slug = _slug(display_name)
    normalized = {**definition, "schema_version": 1, "name": display_name}
    # Evaluate once on a small valid frame to validate all rule fields.
    sample = pd.DataFrame({"close": [float(i + 10) for i in range(40)]})
    rule_signals(sample, normalized)
    RULE_ROOT.mkdir(parents=True, exist_ok=True)
    target = RULE_ROOT / f"{slug}.json"
    if target.exists():
        existing = json.loads(target.read_text(encoding="utf-8"))
        if existing == normalized:
            return strategy_info(f"custom-rules-{slug}")
        raise ValueError(f"A rule strategy named {display_name!r} already exists")
    target.write_text(json.dumps(normalized, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return strategy_info(f"custom-rules-{slug}")


def strategy_info(strategy_id: str) -> dict[str, Any]:
    if strategy_id in BUILTINS or strategy_id == "buy-and-hold":
        return {"id": strategy_id, "name": strategy_id, "kind": "built-in", "sha256": None}
    prefix, root, suffix = ("custom-python-", PYTHON_ROOT, ".py") if strategy_id.startswith("custom-python-") else ("custom-rules-", RULE_ROOT, ".json")
    slug = strategy_id.removeprefix(prefix)
    path = root / f"{slug}{suffix}"
    if not slug or not path.is_file():
        raise ValueError(f"Unknown strategy: {strategy_id}")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if suffix == ".json":
        definition = json.loads(path.read_text(encoding="utf-8"))
        name = definition.get("name", slug)
    else:
        name = slug.replace("-", " ").title()
    return {"id": strategy_id, "name": name, "kind": "rules" if suffix == ".json" else "python",
            "path": str(path), "sha256": digest}


def list_strategies() -> list[dict[str, Any]]:
    result = [strategy_info(name) for name in (*BUILTINS, "buy-and-hold")]
    for path in sorted(PYTHON_ROOT.glob("*.py")) if PYTHON_ROOT.is_dir() else []:
        result.append(strategy_info(f"custom-python-{path.stem}"))
    for path in sorted(RULE_ROOT.glob("*.json")) if RULE_ROOT.is_dir() else []:
        result.append(strategy_info(f"custom-rules-{path.stem}"))
    return result


def generate_signals(df: pd.DataFrame, strategy_id: str, params: dict[str, Any]) -> tuple[list[int], dict[str, Any]]:
    info = strategy_info(strategy_id)
    if info["kind"] == "built-in":
        positions = builtin_signals(df, strategy_id, params)
    elif info["kind"] == "rules":
        definition = json.loads(Path(info["path"]).read_text(encoding="utf-8"))
        positions = rule_signals(df, definition)
    else:
        _, generate = _load_plugin(Path(info["path"]))
        try:
            positions = generate(df.copy(deep=True), dict(params))
        except Exception as exc:
            raise ValueError(f"Custom strategy {info['name']} failed: {exc}") from exc
    return validate_positions(positions, len(df)), info
