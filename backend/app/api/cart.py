from fastapi import APIRouter

from backend.app.api.dependencies import CurrentProfile, DbSession
from backend.app.commerce.cart import CartEdit, CartView, edit_cart, view_cart

router = APIRouter(prefix="/api/cart", tags=["cart"])


@router.get("")
def read_cart(profile: CurrentProfile, session: DbSession) -> CartView:
    return view_cart(session, profile)


@router.post("/items")
def update_cart(data: CartEdit, profile: CurrentProfile, session: DbSession) -> CartView:
    result = edit_cart(session, profile.user_id, data)
    session.commit()
    return result
