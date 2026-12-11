import json
from collections.abc import AsyncIterator
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, status
from fastapi.responses import StreamingResponse

from app.api.schemas import CompleteRequest, CompleteResponse, UsageResponse
from app.auth import authenticate
from app.providers import ProviderError
from app.service import QuotaExceeded, complete, open_stream, usage_summary

router = APIRouter()


def _quota_error(exc: QuotaExceeded) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        detail="monthly budget exhausted",
        headers={"Retry-After": str(exc.retry_after_seconds)},
    )


@router.post("/v1/complete", response_model=CompleteResponse)
async def complete_endpoint(
    body: CompleteRequest,
    tenant_id: UUID = Depends(authenticate),  # noqa: B008 — идиома FastAPI
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> CompleteResponse:
    try:
        result = await complete(
            tenant_id=tenant_id,
            prompt=body.prompt,
            idempotency_key=idempotency_key,
        )
    except QuotaExceeded as exc:
        raise _quota_error(exc) from exc
    except ProviderError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="provider request failed",
        ) from exc
    return CompleteResponse(**result)


@router.post("/v1/complete/stream")
async def complete_stream_endpoint(
    body: CompleteRequest,
    tenant_id: UUID = Depends(authenticate),  # noqa: B008 — идиома FastAPI
) -> StreamingResponse:
    try:
        stream = await open_stream(tenant_id=tenant_id, prompt=body.prompt)
    except QuotaExceeded as exc:
        raise _quota_error(exc) from exc
    except ProviderError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="provider request failed",
        ) from exc

    async def events() -> AsyncIterator[str]:
        try:
            async for delta in stream:
                yield f"data: {json.dumps({'delta': delta}, ensure_ascii=False)}\n\n"
        except ProviderError:
            yield 'data: {"error": "provider request failed"}\n\n'
        yield "data: [DONE]\n\n"

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


@router.get("/v1/usage", response_model=UsageResponse)
async def usage_endpoint(
    tenant_id: UUID = Depends(authenticate),  # noqa: B008 — идиома FastAPI
) -> UsageResponse:
    return UsageResponse(**await usage_summary(tenant_id))
