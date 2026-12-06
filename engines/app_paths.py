import os
import shutil
from pathlib import Path


def get_app_data_dir() -> Path:
    local_app_data = os.environ.get("LOCALAPPDATA")
    if not local_app_data:
        raise RuntimeError("Environment variable LOCALAPPDATA tidak tersedia.")
    return Path(local_app_data) / "AventaPulse3.0"


def migrate_legacy_app_data(
    legacy_dir: Path,
    app_data_dir: Path,
    file_names: tuple[str, ...],
) -> tuple[Path, ...]:
    """Copy legacy source-folder state without overwriting or deleting it."""
    legacy_dir = Path(legacy_dir)
    app_data_dir = Path(app_data_dir)
    if legacy_dir.resolve() == app_data_dir.resolve():
        return ()

    copied = []
    for file_name in file_names:
        source = legacy_dir / file_name
        destination = app_data_dir / file_name
        if source.is_file() and not destination.exists():
            app_data_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, destination)
            copied.append(destination)
    return tuple(copied)
