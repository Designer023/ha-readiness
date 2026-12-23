"""Constants for the Readiness integration."""

from __future__ import annotations

from pathlib import Path

DOMAIN = "readiness"
NAME = "Readiness"

STORAGE_KEY = DOMAIN
# Data format version. Bump the minor version (and add a step to ops.upgrade_state) for compatible
# additions; bump the major version only for changes an older Readiness couldn't read.
STORAGE_VERSION = 1
STORAGE_MINOR_VERSION = 3

DATA_DIR = Path(__file__).parent / "data"
REGIONS_DIR = DATA_DIR / "regions"
FRONTEND_DIR = Path(__file__).parent / "frontend"
FRONTEND_URL = f"/{DOMAIN}_static"
PANEL_URL_PATH = DOMAIN
PANEL_TITLE = "Readiness"
PANEL_ICON = "mdi:shield-home"
PANEL_COMPONENT = "readiness-panel"
VERSION = "1.4.0"
PANEL_VERSION = VERSION

EVENT_READINESS = "readiness_event"
SIGNAL_KITS_CHANGED = f"{DOMAIN}_kits_changed"

# Options
CONF_NOTIFY_ENABLED = "notify_enabled"
CONF_NOTIFY_ENTITIES = "notify_entities"
CONF_MOBILE_SERVICES = "mobile_services"
CONF_ALERT_TIME = "alert_time"
CONF_DIGEST_WEEKDAY = "digest_weekday"
CONF_WARN_DAYS = "warn_days"
CONF_REGION = "region"  # a pack code, or "auto": Home Assistant's country

DEFAULT_ALERT_TIME = "09:00:00"
DEFAULT_DIGEST_WEEKDAY = "6"  # Sunday (Mon = 0)
DEFAULT_WARN_DAYS = 30
DEFAULT_REGION = "auto"

# Categories that report days; the rest report coverage %
DAY_CATEGORIES = ("water", "food", "pet", "meds", "power", "cooking")
PERCENT_CATEGORIES = ("heat", "light", "comms", "first_aid", "hygiene", "cash", "docs", "tools")

# Mobile notification action prefix
ACTION_PREFIX = "READINESS"
