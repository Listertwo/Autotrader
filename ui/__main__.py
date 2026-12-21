"""
Start the UI:   python -m ui          (from the project folder; needs the engine service running)
Options:        --no-browser          don't open a browser tab

It reads both addresses from the service: section of autotrade.yaml.
"""
import sys

from nicegui import ui

from config import PROJECT_ROOT
from ui.api import EngineClient
from ui.app import register_pages
from utils.config_loader import ConfigError, load_config


def main() -> int:
    try:
        settings = load_config(PROJECT_ROOT / "autotrade.yaml").service
    except ConfigError as e:
        print(f"Can't start: {e}")
        return 1
    register_pages(EngineClient(f"http://{settings.host}:{settings.port}"))
    print(f"AutoTrade UI on http://{settings.host}:{settings.ui_port}  (Ctrl+C to stop)")
    ui.run(host=settings.host, port=settings.ui_port, title="AutoTrade", reload=False,
           show="--no-browser" not in sys.argv, show_welcome_message=False)
    return 0


if __name__ in {"__main__", "__mp_main__"}:
    sys.exit(main())
