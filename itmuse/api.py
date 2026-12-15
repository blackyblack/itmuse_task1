import logging

from fastapi import APIRouter, HTTPException, Request

from . import users
from .models import BindRequest, User

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/users")


@router.post("/bind", status_code=202)
async def bind(request: Request, data: BindRequest) -> User:
    try:
        return await users.bind(request.app.state.pool, data)
    except users.BindingConflict as exc:
        raise HTTPException(409, "User binding already exists") from exc
    except Exception as exc:
        logger.exception("Failed to initiate user binding")
        raise HTTPException(500, "Failed to initiate user binding") from exc


@router.get("/{inn}")
async def get_user(request: Request, inn: str) -> User:
    try:
        user = await users.get_user(request.app.state.pool, inn)
    except Exception as exc:
        logger.exception("Failed to retrieve user")
        raise HTTPException(500, "Failed to retrieve user") from exc

    if user is None:
        raise HTTPException(404, "User not found")
    return user
