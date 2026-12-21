"""
Start the engine service:   python -m service      (from the project folder; Ctrl+C stops it)

It reads where to listen from the service: section of autotrade.yaml (127.0.0.1:8765 by default).
"""
import sys

import uvicorn

from service.app import DEFAULT_CONFIG, create_app
from utils.config_loader import ConfigError, load_config


def main() -> int:
    try:
        settings = load_config(DEFAULT_CONFIG).service
    except ConfigError as e:
        print(f"Can't start: {e}")
        return 1
    print(f"AutoTrade engine service on http://{settings.host}:{settings.port}  (API docs at /docs, Ctrl+C to stop)")
    uvicorn.run(create_app(), host=settings.host, port=settings.port, log_level="warning")
    return 0


if __name__ == "__main__":
    sys.exit(main())
