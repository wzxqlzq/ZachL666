"""vn.py application descriptor."""

from pathlib import Path

from vnpy.trader.app import BaseApp

from .base import APP_NAME
from .engine import AshareTurtleEngine


class AshareTurtleApp(BaseApp):
    app_name = APP_NAME
    app_module = "vnpy_ashare"
    app_path = Path(__file__).parent
    display_name = "A股海龟提醒"
    engine_class = AshareTurtleEngine
    widget_name = ""
    icon_name = ""
