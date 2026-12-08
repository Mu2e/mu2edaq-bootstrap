"""Access paths: how the fleet tools reach an account on a host (DESIGN C.1 "Access modes").

- ``login``: ssh in as the account itself (``login = account``).
- ``root``: ssh in as root and run the account's work through ``runuser -u <account> -- env -i ...``
  (``payload`` root mode); no rc file of the account is read.

``--access`` (``settings.access``) chooses the policy:

- ``login`` or ``root``: only that mode, for every host;
- ``auto`` (the default): the per-host-class order in ``access_order`` of ``config/fleet.yaml``, for example
  ``mgr: [login, root]``, ``mc1-worker: [login, root]`` and ``[login]`` for the other classes. A class missing from
  the table gets ``("login",)``; a class listed with an empty list gets ``()``, meaning "no access path"
  (the deploy plan blocks such targets).

The next mode in the order is tried only after ``auth_denied`` (:func:`may_fall_back`); a timeout, a dead jump or
any other failure never triggers the root path. The jump account is ``settings.jump_user`` (``--jump-user``) when
set, otherwise the host's ``jump_user`` from ``jump_users`` in fleet.yaml (:func:`jump_login`).
"""

from __future__ import annotations

from typing import Any, Optional, Tuple

from .classify import may_fall_back_to_root
from .inventory import Host

__all__ = ["DEFAULT_ORDER", "MODES", "access_order", "jump_login", "login_user", "may_fall_back"]

#: Access modes, as used by ``payload.build_payload(mode=...)``.
MODES = ("login", "root")
#: Order for a host class that ``access_order`` does not list.
DEFAULT_ORDER: Tuple[str, ...] = ("login",)


def access_order(host: Host, settings: Any) -> Tuple[str, ...]:
    """Return the access modes to try for ``host``, in order.

    Reads ``settings.access`` (``auto``/``login``/``root``, default ``auto``) and ``settings.access_order``
    (host class -> list of modes). Duplicates are dropped, keeping the first.

    :raises ValueError: for an unknown access policy or an unknown mode in ``access_order``.
    """
    policy = getattr(settings, "access", None) or "auto"
    if policy in MODES:
        return (policy,)
    if policy != "auto":
        raise ValueError("access must be auto, login or root, got %r" % (policy,))
    table = getattr(settings, "access_order", None) or {}
    if host.host_class not in table:
        return DEFAULT_ORDER
    configured = table[host.host_class]
    if isinstance(configured, str):
        configured = [configured]
    order = []
    for mode in configured or ():
        if mode not in MODES:
            raise ValueError("access_order[%s]: unknown access mode %r" % (host.host_class, mode))
        if mode not in order:
            order.append(mode)
    return tuple(order)


def may_fall_back(reach: str) -> bool:
    """True only for ``auth_denied``: the next access mode may be tried."""
    return may_fall_back_to_root(reach)


def login_user(mode: str, account: str) -> str:
    """The ssh login for ``mode``: the account itself, or ``root``."""
    if mode not in MODES:
        raise ValueError("unknown access mode %r" % (mode,))
    return "root" if mode == "root" else account


def jump_login(host: Host, settings: Any) -> Optional[str]:
    """The account for the jump hop: ``settings.jump_user`` if set, else ``host.jump_user``; ``None`` if direct."""
    if not host.jump:
        return None
    return getattr(settings, "jump_user", None) or host.jump_user
