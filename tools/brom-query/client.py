# -*- coding: utf-8 -*-
"""Shared Brom client for working KA (IBServer_* from .dev.env)."""
from __future__ import annotations

import re
from pathlib import Path

from brom_client import Profile
from brom_client.transport import connect, patch_basic_auth_utf8

_WS_SUFFIX_RE = re.compile(r"/ws/brom_api(?:\?wsdl)?/?$", re.IGNORECASE)


class BromConfigError(Exception):
    """Missing or invalid IBServer_* / publication settings."""


class BromDependencyError(Exception):
    """pybrom is not installed."""


def load_dev_env(path: Path) -> dict[str, str]:
    """Parse KEY=VALUE lines from .dev.env (UTF-8). Comments and blanks skipped."""
    vars_: dict[str, str] = {}
    text = path.read_text(encoding="utf-8")
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        vars_[key.strip()] = value.strip()
    return vars_


def normalize_publication_url(url: str) -> str:
    """Return publication base without /ws/brom_api(?wsdl); БромКлиент appends it."""
    cleaned = url.strip().rstrip("/")
    cleaned = _WS_SUFFIX_RE.sub("", cleaned).rstrip("/")
    if not cleaned:
        raise BromConfigError("IBServer_PUBLISH_URL is empty after normalization")
    return cleaned


def resolve_repo_root(explicit: Path | None) -> Path:
    """Repo root: --repo-root, else walk up from this file looking for .dev.env."""
    if explicit is not None:
        root = explicit.resolve()
        if not (root / ".dev.env").is_file():
            raise BromConfigError(f".dev.env not found under --repo-root: {root}")
        return root

    root = Path(__file__).resolve().parents[2]
    if (root / ".dev.env").is_file():
        return root
    raise BromConfigError(
        "Cannot find .dev.env (pass --repo-root pointing at the project root)"
    )


def create_client(
    repo_root: Path,
    timeout_sec: float,
    *,
    publish_url: str | None = None,
    user: str | None = None,
    password: str | None = None,
):
    """Build read-oriented БромКлиент.

    Default target is working KA via IBServer_*. Pass publish_url to aim at a
    local publication; local credentials then come from user/password or IB_*.
    """
    env_path = repo_root / ".dev.env"
    if not env_path.is_file():
        raise BromConfigError(f".dev.env not found: {env_path}")

    env = load_dev_env(env_path)
    if publish_url:
        publication = normalize_publication_url(publish_url)
        login = user if user is not None else env.get("IB_USER", "")
        secret = password if password is not None else env.get("IB_PASSWORD", "")
        if not login:
            raise BromConfigError(
                "Local publication needs --user or IB_USER in .dev.env"
            )
    else:
        required = ("IBServer_PUBLISH_URL", "IBServer_USER", "IBServer_PASSWORD")
        missing = [k for k in required if not env.get(k)]
        if missing:
            raise BromConfigError(
                "Missing keys in .dev.env: "
                + ", ".join(missing)
                + " (use IBServer_*, not IB_USER / INFOBASE_*)"
            )
        publication = normalize_publication_url(env["IBServer_PUBLISH_URL"])
        login = env["IBServer_USER"]
        secret = env["IBServer_PASSWORD"]

    connect_timeout = min(30.0, max(3.0, timeout_sec / 20.0))
    read = max(1.0, float(timeout_sec))
    timeouts = (connect_timeout, read)

    try:
        return connect(Profile("local" if publish_url else "work", publication, login, secret, read),
                       timeouts=timeouts)
    except ImportError as ex:
        raise BromDependencyError(
            "pybrom is not installed. Run: "
            "python -m pip install -r tools/requirements-brom.txt"
        ) from ex
