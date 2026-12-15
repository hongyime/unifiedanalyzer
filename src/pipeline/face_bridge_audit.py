"""Shim: canonical implementation lives in src/util/face_bridge_audit.py (T06)."""

from src.util.face_bridge_audit import *  # noqa: F401,F403
from src.util.face_bridge_audit import (
    _UNSAFE_CLUSTER_METHODS,
    _as_list,
    _cluster_sample,
    _face_sample,
    _iso,
    audit_face_bridge_collisions,
)
