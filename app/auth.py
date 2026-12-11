import hashlib
from uuid import UUID

from fastapi import Header, HTTPException, status
from sqlalchemy import text

from app.config import get_settings
from app.db import system_session

_API_KEY_ERROR = HTTPException(
    status_code=status.HTTP_401_UNAUTHORIZED,
    detail="invalid or missing API key",
)


def hash_api_key(raw_key: str) -> str:
    pepper = get_settings().api_key_pepper
    return hashlib.sha256(f"{pepper}{raw_key}".encode()).hexdigest()


async def authenticate(x_api_key: str | None = Header(default=None, alias="X-API-Key")) -> UUID:
    """tenant_id берётся только из проверенного ключа, никогда из тела запроса.

    Чтение идёт через `resolve_api_tenant()` с SECURITY DEFINER: у app_user нет
    прямого SELECT на api_keys, поэтому перебор ключей через БД невозможен.
    """
    if not x_api_key:
        raise _API_KEY_ERROR

    async with system_session() as session:
        tenant_id = await session.scalar(
            text("SELECT resolve_api_tenant(:key_hash)"),
            {"key_hash": hash_api_key(x_api_key)},
        )

    if tenant_id is None:
        raise _API_KEY_ERROR
    return tenant_id
