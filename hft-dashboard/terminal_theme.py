"""Treasury Obsidian design tokens and terminal color capability detection."""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass

from rich.color import Color
from rich.console import Console
from rich.style import Style
from rich.theme import Theme


TOKENS = {
    "bg_canvas": "#0D1117",
    "bg_surface": "#14181F",
    "bg_elevated": "#1A2029",
    "bg_row_alt": "#12161C",
    "bg_row_selected": "#1F2733",
    "bg_dim_backdrop": "#080B0F",
    "border_subtle": "#2C3542",
    "border_focus": "#C9A962",
    "border_muted": "#202731",
    "accent_brass": "#C9A962",
    "accent_brass_soft": "#8F7A46",
    "text_primary": "#E6EAF0",
    "text_secondary": "#9CA3AF",
    "text_muted": "#6B7280",
    "status_positive": "#3FB950",
    "status_negative": "#F85149",
    "status_warning_bg": "#D9822B",
    "status_warning_fg": "#D9822B",
    "status_info": "#58A6FF",
    "badge_text_dark": "#0D1117",
}

XTERM_FALLBACKS = {
    "bg_canvas": 233, "bg_surface": 234, "bg_elevated": 235,
    "bg_row_alt": 234, "bg_row_selected": 237, "bg_dim_backdrop": 232,
    "border_subtle": 237, "border_focus": 179, "border_muted": 236,
    "accent_brass": 179, "accent_brass_soft": 137,
    "text_primary": 254, "text_secondary": 247, "text_muted": 243,
    "status_positive": 71, "status_negative": 203,
    "status_warning_bg": 172, "status_warning_fg": 172,
    "status_info": 75, "badge_text_dark": 233,
}


@dataclass(frozen=True)
class TerminalCapabilities:
    color_system: str | None
    label: str
    no_color: bool


def detect_capabilities(env: dict[str, str] | None = None, is_tty: bool | None = None) -> TerminalCapabilities:
    env = os.environ if env is None else env
    is_tty = sys.stdout.isatty() if is_tty is None else is_tty
    if "NO_COLOR" in env:
        return TerminalCapabilities(None, "NO_COLOR · monochrome", True)
    if env.get("COLORTERM", "").lower() in {"truecolor", "24bit"} or env.get("WT_SESSION"):
        return TerminalCapabilities("truecolor", "TrueColor", False)
    term = env.get("TERM", "").lower()
    if "256color" in term or (os.name == "nt" and is_tty):
        return TerminalCapabilities("256", "256-color", False)
    if is_tty:
        return TerminalCapabilities("standard", "ANSI 16-color", False)
    return TerminalCapabilities(None, "monochrome", True)


CAPABILITIES = detect_capabilities()


def token_color(name: str, capabilities: TerminalCapabilities = CAPABILITIES):
    if capabilities.no_color or capabilities.color_system is None:
        return None
    if capabilities.color_system == "256":
        return Color.from_ansi(XTERM_FALLBACKS[name])
    value = TOKENS[name].lstrip("#")
    return Color.from_rgb(int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16))


def token_style(name: str, *, bold: bool = False, dim: bool = False,
                reverse: bool = False, underline: bool = False,
                background: str | None = None,
                capabilities: TerminalCapabilities = CAPABILITIES) -> Style:
    return Style(color=token_color(name, capabilities),
                 bgcolor=token_color(background, capabilities) if background else None,
                 bold=bold, dim=dim, reverse=reverse, underline=underline)


def build_rich_theme(capabilities: TerminalCapabilities = CAPABILITIES) -> Theme:
    def token(name: str, **options) -> Style:
        return token_style(name, **options, capabilities=capabilities)

    styles = {
        "brand": token("accent_brass", bold=True),
        "title": token("text_primary", bold=True),
        "heading": token("accent_brass", bold=True),
        "label": token("text_secondary"),
        "value": token("text_primary"),
        "muted": token("text_muted"),
        "border": token("border_subtle"),
        "focus": token("border_focus", bold=True),
        "positive": token("status_positive", bold=True),
        "negative": token("status_negative", bold=True),
        "warning": token("status_warning_fg"),
        "warning.pill": token("badge_text_dark", bold=True, background="status_warning_bg"),
        "info": token("status_info"),
        "selected": token("text_primary", background="bg_row_selected"),
        "surface": token("text_primary", background="bg_surface"),
        "elevated": token("text_primary", background="bg_elevated"),
        "accent_brass": token("accent_brass"),
        "brass": token("accent_brass"),
        "text_primary": token("text_primary"),
        "text_secondary": token("text_secondary"),
        "text_muted": token("text_muted"),
        "border_subtle": token("border_subtle"),
        "border_focus": token("border_focus"),
        "border_muted": token("border_muted"),
        "status_info": token("status_info"),
        "bg_surface": token("text_primary", background="bg_surface"),
        "bg_elevated": token("text_primary", background="bg_elevated"),
        "text_secondary.bold": token("text_secondary", bold=True),
        "text_primary.bold": token("text_primary", bold=True),
    }
    return Theme(styles, inherit=False)


RICH_THEME = build_rich_theme()


def make_console(*, capabilities: TerminalCapabilities = CAPABILITIES, **kwargs) -> Console:
    kwargs.setdefault("theme", build_rich_theme(capabilities))
    kwargs.setdefault("color_system", capabilities.color_system)
    kwargs.setdefault("highlight", False)
    kwargs.setdefault("style", token_style("text_primary", background="bg_canvas", capabilities=capabilities))
    return Console(**kwargs)
