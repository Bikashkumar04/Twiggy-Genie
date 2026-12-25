from typing import Annotated

from fastapi import APIRouter, HTTPException, Query

from backend.app.api.dependencies import CurrentProfile, DbSession
from backend.app.commerce.catalogue import (
    MenuFilters,
    RestaurantMatch,
    RestaurantMenu,
    SearchFilters,
    get_menu,
    search_restaurants,
)

router = APIRouter(prefix="/api/restaurants", tags=["catalogue"])


@router.get("")
def list_restaurants(
    filters: Annotated[SearchFilters, Query()], profile: CurrentProfile, session: DbSession
) -> list[RestaurantMatch]:
    return search_restaurants(session, profile, filters)


@router.get("/{restaurant_id}/menu")
def read_menu(
    restaurant_id: str,
    filters: Annotated[MenuFilters, Query()],
    profile: CurrentProfile,
    session: DbSession,
) -> RestaurantMenu:
    menu = get_menu(session, profile, restaurant_id, filters)
    if menu is None:
        raise HTTPException(status_code=404, detail="Restaurant not found in your city")
    return menu
