"""Inspect and remove legacy OS bridging schedules; never install new schedules.

All hosts now trigger memorization through host hooks or extensions rather than
OS-scheduled tasks. This package retains only legacy Task Scheduler / macOS
inspection and removal helpers used during upgrade and uninstall cleanup.
"""

from __future__ import annotations

from memu.hosts.scheduling.windows import cleanup, uninstall

__all__ = ["cleanup", "uninstall"]
