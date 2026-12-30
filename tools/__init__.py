"""Offline development helpers. Not part of either runtime process."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "out"      # Build products for developers and delivery.
WORK = ROOT / ".work"   # Private compiler caches, test fixtures and scratch space.
