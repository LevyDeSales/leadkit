"""Referência ao pedido pela capacidade emitida fora do formulário público."""

import hashlib
import hmac
import re
from dataclasses import dataclass
from datetime import UTC, datetime

from app.models import utcnow
from app.tokens import TokenError, TokenSigner

PILOT_FORM_SLUG = "ficha-reforma-sem-surto"
PILOT_ACCOUNT_ID = 3
INVITATION_PREFIX = "lkp1-"
ORDER_KEY_PREFIX = "purchase:alltius:"
MAX_ID = 2**63 - 1
_PAYLOAD = re.compile(r"lkp1-([1-9][0-9]{0,18})-([1-9][0-9]{0,18})-([0-9]{1,10})")
_VERSIONED_INVITATION = re.compile(r"lkp[0-9]+-[1-9][0-9]*-[1-9][0-9]*-[0-9]+\.")


@dataclass(frozen=True)
class OrderReference:
    account_id: int
    order_id: int

    def __post_init__(self) -> None:
        if not (0 < self.account_id <= MAX_ID and 0 < self.order_id <= MAX_ID):
            raise ValueError("identificador de pedido fora do limite")

    @property
    def key(self) -> str:
        return f"{ORDER_KEY_PREFIX}{self.account_id}:{self.order_id}"


@dataclass(frozen=True)
class _Claim:
    public_id: str
    expires_at: datetime
    token_version: int = 1


def _signer(signer: TokenSigner, slug: str) -> TokenSigner:
    message = f"leadkit:purchase-invitation:v1:{slug}".encode()
    return TokenSigner(
        tuple(
            hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()
            for secret in signer.secrets_
        )
    )


def issue(signer: TokenSigner, slug: str, reference: OrderReference, expires_at: datetime) -> str:
    payload = f"{INVITATION_PREFIX}{reference.account_id}-{reference.order_id}-{int(expires_at.timestamp())}"
    return _signer(signer, slug).issue(payload, 1)


def is_invitation_field(value: object) -> bool:
    """Reconhece o marcador reservado de convites renderizados antes do campo explícito."""
    if not isinstance(value, str):
        return False
    text = value.lstrip()
    return text.startswith(INVITATION_PREFIX) or bool(_VERSIONED_INVITATION.match(text))


def verify(
    signer: TokenSigner, slug: str, token: str, now: datetime | None = None
) -> OrderReference:
    payload = TokenSigner.public_id_of(token)
    match = _PAYLOAD.fullmatch(payload)
    if not match:
        raise TokenError("malformed")
    try:
        account_id, order_id, expiry = map(int, match.groups())
        reference = OrderReference(account_id, order_id)
        claim = _Claim(payload, datetime.fromtimestamp(expiry, UTC))
    except (ValueError, OverflowError, OSError):
        raise TokenError("malformed") from None
    _signer(signer, slug).verify(token, claim, now or utcnow())
    return reference
