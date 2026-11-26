"""Top-level path shim: ``import fan_quota`` when backend/ is on sys.path."""
from app.services.fan_quota import *  # noqa: F401,F403
