import os
import sys
from pathlib import Path


def get_app_data_dir() -> Path:
    if getattr(sys, "frozen", False):
        local_app_data = os.environ.get("LOCALAPPDATA")
        if not local_app_data:
            raise RuntimeError("Environment variable LOCALAPPDATA tidak tersedia.")
        return Path(local_app_data) / "AventaPulse"
    return Path(__file__).resolve().parent.parent
