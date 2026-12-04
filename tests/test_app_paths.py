import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from engines.app_paths import get_app_data_dir


class AppDataDirectoryTests(unittest.TestCase):
    def test_frozen_app_uses_local_app_data(self):
        with patch.object(sys, "frozen", True, create=True):
            with patch.dict(os.environ, {"LOCALAPPDATA": "TestLocalAppData"}):
                self.assertEqual(
                    get_app_data_dir(),
                    Path("TestLocalAppData") / "AventaPulse",
                )

    def test_frozen_app_requires_local_app_data(self):
        with patch.object(sys, "frozen", True, create=True):
            with patch.dict(os.environ, {}, clear=True):
                with self.assertRaisesRegex(RuntimeError, "LOCALAPPDATA"):
                    get_app_data_dir()


if __name__ == "__main__":
    unittest.main()
