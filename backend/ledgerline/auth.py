"""Who is calling the API.

The caller is identified by a bearer token looked up in a server-side user list (LEDGERLINE_USERS_FILE), never by
a user ID or org the browser sends. No new infrastructure: the list is a JSON file, read when it changes.
"""
from __future__ import annotations

import hmac
import json
import logging
from dataclasses import dataclass
from pathlib import Path

from fastapi import Header, HTTPException

from .config import get_settings

log = logging.getLogger("ledgerline.auth")

ROLES = {"approver", "clerk"}


@dataclass(frozen=True)
class User:
    user_id: str
    name: str
    role: str
    org_id: str

    @property
    def can_decide(self) -> bool:
        return self.role == "approver"


_cache: dict[tuple[str, float], list[tuple[str, User]]] = {}


def _load(path: Path) -> list[tuple[str, User]]:
    try:
        key = (str(path), path.stat().st_mtime)
    except FileNotFoundError:
        log.error("users file %s not found: every request will be refused", path)
        return []
    if key not in _cache:
        raw = json.loads(path.read_text(encoding="utf-8"))
        users = []
        for entry in raw.get("users", []):
            if entry.get("role") not in ROLES or not entry.get("token"):
                raise ValueError(f"invalid user entry for {entry.get('user_id')!r} in {path}")
            users.append((entry["token"], User(entry["user_id"], entry.get("name", entry["user_id"]),
                                               entry["role"], entry["org_id"])))
        _cache.clear()
        _cache[key] = users
    return _cache[key]


def user_for_token(token: str) -> User | None:
    match = None
    for known, user in _load(get_settings().users_file):
        if hmac.compare_digest(known.encode(), token.encode()):  # constant time
            match = user
    return match


def current_user(authorization: str | None = Header(default=None)) -> User:
    """FastAPI dependency: the authenticated user, or 401."""
    scheme, _, token = (authorization or "").partition(" ")
    user = user_for_token(token.strip()) if scheme.lower() == "bearer" and token.strip() else None
    if user is None:
        raise HTTPException(status_code=401, detail="Sign in required", headers={"WWW-Authenticate": "Bearer"})
    return user


def approver(user: User) -> User:
    if not user.can_decide:
        raise HTTPException(status_code=403, detail="Only approvers can approve or reject documents")
    return user
