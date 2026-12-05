"""Papéis usados na API de admin e no catálogo MCP."""

from typing import Literal, get_args

Role = Literal["leitura", "total", "convite_compra"]
API_KEY_ROLES = get_args(Role)
PURCHASE_INVITATION = "convite_compra"


def allows(role: str, required: str) -> bool:
    """O papel total inclui os demais. Leitura e emissão têm permissões distintas."""
    if required not in API_KEY_ROLES:
        raise ValueError(f"papel desconhecido: {required!r}")
    return role == required or role == "total"
