from fastapi import APIRouter

from backend.app.api.dependencies import CurrentProfile, DbSession
from backend.app.commerce.checkout import OrderPreview, preview_order

router = APIRouter(prefix="/api/orders", tags=["orders"])


@router.post("/preview")
def create_order_preview(profile: CurrentProfile, session: DbSession) -> OrderPreview:
    preview = preview_order(session, profile.user_id)
    session.commit()
    return preview
