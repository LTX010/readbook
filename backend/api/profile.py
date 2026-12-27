"""A card request never authorizes image generation."""

from typing import Literal

from fastapi import APIRouter, Request

from ..reading_agent.runtime.profile import build_card
from .schemas import Selected

router = APIRouter(prefix="/api/books/{key}/profile")


class Person(Selected):
    candidate: int | None = None


class Profile(Person):
    use_external: bool = False


class Portrait(Person):
    service: Literal["local"]
    profile_ref: str = ""


@router.post("")
async def profile(request: Request, key: str, data: Profile):
    state = request.app.state
    scope, card = await build_card(state.agent, key, data)
    return state.portraits.issue(scope, data, card)


@router.post("/portrait")
async def portrait(request: Request, key: str, data: Portrait):
    return await request.app.state.portraits.generate(key, data)
