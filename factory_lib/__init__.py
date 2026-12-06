# -*- coding: utf-8 -*-
"""Auto-Factory 共享工厂基础库。"""
from __future__ import annotations

from .projects_config import (
    DEFAULT_DAILY_REPORT_UTC,
    DEFAULT_TIMEZONE,
    SUPPORTED_TASK_TYPES,
    add_task,
    archive_task,
    get_task,
    load_projects_config,
    normalize_projects_config,
    normalize_task,
    remove_task,
    save_projects_config,
    set_task_enabled,
    update_task_time,
    utc_to_shanghai_hm,
    validate_projects_config,
)
from .mac_connection import (
    MacConnection,
    ensure_ed25519_key,
    load_mac_connection,
    ssh_base_args,
)
from .release_builder import BuiltRelease, build_private_release
from .runtime_resolver import MAX_CONCURRENT_TASKS, active_task, find_node_binary, list_active_tasks, resolve_task_command

__all__ = [
    "DEFAULT_DAILY_REPORT_UTC",
    "DEFAULT_TIMEZONE",
    "SUPPORTED_TASK_TYPES",
    "BuiltRelease",
    "build_private_release",
    "MAX_CONCURRENT_TASKS",
    "active_task",
    "find_node_binary",
    "list_active_tasks",
    "resolve_task_command",
    "MacConnection",
    "ensure_ed25519_key",
    "load_mac_connection",
    "ssh_base_args",
    "add_task",
    "archive_task",
    "get_task",
    "load_projects_config",
    "normalize_projects_config",
    "normalize_task",
    "remove_task",
    "save_projects_config",
    "set_task_enabled",
    "update_task_time",
    "utc_to_shanghai_hm",
    "validate_projects_config",
]
