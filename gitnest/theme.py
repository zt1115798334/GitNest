"""Centralised Xiaomi HyperOS-inspired visual theme.

All colours, radii and component styling live here so buttons, cards, icons
and text stay consistent across every page of the desktop app.
"""
from __future__ import annotations

import flet as ft

# --- Brand palette ---------------------------------------------------------
ORANGE = "#FF6900"          # Xiaomi signature orange
ORANGE_DARK = "#E85D00"
ORANGE_SOFT = "#FFF1E6"     # subtle orange tint for selected surfaces
ORANGE_WASH = "#FFF8F2"

# --- Neutral surfaces ------------------------------------------------------
BASE = "#F4F5F7"            # page canvas
SURFACE = "#FFFFFF"         # cards / panels
SURFACE_SOFT = "#F7F8FA"    # inner lists, hover areas
SURFACE_ALT = "#FBFCFD"
BORDER = "#E8EAEF"
BORDER_STRONG = "#D9DDE5"
DIVIDER = "#EDEFF3"

# --- Text ------------------------------------------------------------------
TEXT_PRIMARY = "#1A1D24"
TEXT_SECONDARY = "#5C6472"
TEXT_MUTED = "#939BA9"
TEXT_ON_ORANGE = "#FFFFFF"

# --- Semantic states -------------------------------------------------------
STATE_COLORS = {
    "queued": "#8A93A3",
    "uploading": ORANGE,
    "uploaded": "#2BA55D",
    "skipped": "#C2871B",
    "failed": "#E5484D",
    "paused": "#8A93A3",
    "running": ORANGE,
    "completed": "#2BA55D",
    "cancelled": "#8A93A3",
}

# --- Shape -----------------------------------------------------------------
RADIUS_CARD = 22
RADIUS_CONTROL = 12
RADIUS_PILL = 999
SPACE = 14

# --- Icons (all Rounded variants for a single coherent family) -------------
class Icon:
    PHOTO = ft.Icons.PHOTO_LIBRARY_ROUNDED
    GRID = ft.Icons.GRID_VIEW_ROUNDED
    GRID_SELECTED = ft.Icons.GRID_VIEW
    SETTINGS = ft.Icons.SETTINGS_ROUNDED
    HISTORY = ft.Icons.HISTORY_ROUNDED
    CLOUD_UPLOAD = ft.Icons.CLOUD_UPLOAD_ROUNDED
    CLOUD_DOWNLOAD = ft.Icons.CLOUD_DOWNLOAD_ROUNDED
    CLOUD = ft.Icons.CLOUD_ROUNDED
    ADD_IMAGE = ft.Icons.ADD_PHOTO_ALTERNATE_ROUNDED
    FOLDER = ft.Icons.FOLDER_ROUNDED
    REFRESH = ft.Icons.REFRESH_ROUNDED
    SEARCH = ft.Icons.SEARCH_ROUNDED
    SAVE = ft.Icons.SAVE_ROUNDED
    LINK = ft.Icons.LINK_ROUNDED
    DELETE = ft.Icons.DELETE_ROUNDED
    CLOSE = ft.Icons.CLOSE_ROUNDED
    CHECK = ft.Icons.CHECK_CIRCLE_ROUNDED
    INFO = ft.Icons.INFO_ROUNDED
    DOWNLOAD = ft.Icons.DOWNLOAD_ROUNDED
    COMPARE = ft.Icons.COMPARE_ARROWS_ROUNDED
    TASK = ft.Icons.TASK_ALT_ROUNDED
    EXPAND_LESS = ft.Icons.EXPAND_LESS_ROUNDED
    EXPAND_MORE = ft.Icons.EXPAND_MORE_ROUNDED
    PAUSE = ft.Icons.PAUSE_ROUNDED
    PLAY = ft.Icons.PLAY_ARROW_ROUNDED
    CANCEL = ft.Icons.CANCEL_ROUNDED
    PREVIEW = ft.Icons.VISIBILITY_ROUNDED
    BROKEN_IMAGE = ft.Icons.BROKEN_IMAGE_ROUNDED
    IMAGE = ft.Icons.IMAGE_ROUNDED


# --- Reusable component builders -------------------------------------------
def _shape(radius: int = RADIUS_CONTROL) -> ft.RoundedRectangleBorder:
    return ft.RoundedRectangleBorder(radius=radius)


def primary_button(text: str, icon, on_click, **kwargs) -> ft.Button:
    """Solid orange pill button for the main action in a group."""
    return ft.Button(
        text, icon=icon, on_click=on_click,
        style=ft.ButtonStyle(
            shape=_shape(RADIUS_PILL), bgcolor=ORANGE, color=TEXT_ON_ORANGE,
            padding=ft.Padding(20, 12, 20, 12),
        ),
        **kwargs,
    )


def secondary_button(text: str, icon, on_click, **kwargs) -> ft.OutlinedButton:
    """Neutral outlined pill button for supporting actions."""
    return ft.OutlinedButton(
        text, icon=icon, on_click=on_click,
        style=ft.ButtonStyle(
            shape=_shape(RADIUS_PILL),
            side=ft.BorderSide(1, BORDER_STRONG),
            color=TEXT_PRIMARY,
            padding=ft.Padding(18, 12, 18, 12),
        ),
        **kwargs,
    )


def text_button(text: str, icon, on_click, **kwargs) -> ft.TextButton:
    return ft.TextButton(
        text, icon=icon, on_click=on_click,
        style=ft.ButtonStyle(shape=_shape(RADIUS_PILL), color=TEXT_SECONDARY),
        **kwargs,
    )


def icon_button(icon, tooltip: str, on_click, **kwargs) -> ft.IconButton:
    return ft.IconButton(
        icon=icon, tooltip=tooltip, on_click=on_click,
        style=ft.ButtonStyle(shape=ft.CircleBorder(), color=TEXT_SECONDARY),
        **kwargs,
    )


def card(content, padding=SPACE, radius=RADIUS_CARD, **kwargs) -> ft.Container:
    """Standard elevated surface used for every panel."""
    return ft.Container(
        padding=padding, border_radius=radius, bgcolor=SURFACE,
        border=ft.Border.all(1, BORDER), content=content, **kwargs
    )


def heading(text: str, size: int = 28) -> ft.Text:
    return ft.Text(text, size=size, weight=ft.FontWeight.W_700, color=TEXT_PRIMARY)


def subtitle(text: str, size: int = 12) -> ft.Text:
    return ft.Text(text, size=size, color=TEXT_SECONDARY)


def section_title(text: str, size: int = 18) -> ft.Text:
    return ft.Text(text, size=size, weight=ft.FontWeight.W_700, color=TEXT_PRIMARY)


def field(label: str, **kwargs) -> ft.TextField:
    return ft.TextField(label=label, **kwargs)


def dropdown(label: str, options: list, value: str, width: int, **kwargs) -> ft.Dropdown:
    return ft.Dropdown(
        label=label, value=value, width=width,
        options=[ft.DropdownOption(*option) if isinstance(option, tuple) else option
                 for option in options],
        **kwargs,
    )


def format_bytes(size) -> str:
    """Format a byte count safely; Gitee can return null/unknown sizes."""
    try:
        return f"{int(size):,} bytes"
    except (TypeError, ValueError):
        return "-- bytes"


def page_theme() -> ft.Theme:
    """A warm, rounded Material 3 theme anchored on Xiaomi orange."""
    return ft.Theme(
        color_scheme_seed=ORANGE,
        use_material3=True,
        visual_density=ft.VisualDensity.COMFORTABLE,
    )
