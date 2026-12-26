"""Validasi identifier SQL dinamis (nama tabel/kolom).

Nilai data selalu memakai parameter terikat (``?``). Hanya nama tabel/kolom
yang kadang dirangkai lewat f-string; semuanya wajib lewat :func:`ident`
dengan allowlist eksplisit supaya tidak bisa disisipi SQL.
"""

from __future__ import annotations

import re
from typing import Iterable

_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def ident(name: str, allowed: Iterable[str]) -> str:
    """Kembalikan ``name`` bila identifier valid dan ada di ``allowed``."""

    text = str(name or "")
    allowed_set = {str(item) for item in allowed}
    if not _IDENT_RE.match(text) or text not in allowed_set:
        raise ValueError(f"Identifier SQL tidak diizinkan: {name!r}")
    return text


def column(name: str, allowed: Iterable[str]) -> str:
    """Alias :func:`ident` untuk nama kolom."""

    return ident(name, allowed)
