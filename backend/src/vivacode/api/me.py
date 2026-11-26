from fastapi import APIRouter

from vivacode.api.deps import CurrentUser
from vivacode.errors import ErrorResponse
from vivacode.schemas.auth import Me

router = APIRouter(tags=["me"])


@router.get(
    "/me",
    response_model=Me,
    responses={401: {"model": ErrorResponse}},
)
def read_me(current_user: CurrentUser) -> Me:
    """Return the signed-in user's profile and renew the sliding session cookie."""
    return Me.model_validate(current_user)
