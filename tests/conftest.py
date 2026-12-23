"""Общая подготовка тестов: Джей работает с временной папкой, а не с настоящей C:\\Jay."""
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("JAY_HOME", tempfile.mkdtemp(prefix="jay-test-"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
