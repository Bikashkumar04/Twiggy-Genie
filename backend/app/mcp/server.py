from typing import Annotated, Literal

from mcp.server.fastmcp import Context, FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.app.commerce import cart, catalogue, checkout
from backend.app.commerce.errors import CommerceError
from backend.app.config import Settings
from backend.app.mcp.tools import run_commerce
from backend.app.models import UserProfile
from backend.app.profiles import Budget, Diet

NonnegativeInt = Annotated[int, Field(ge=0)]
SpiceLevel = Annotated[int, Field(ge=0, le=5)]
DishOrRestaurantId = Annotated[str, Field(min_length=1, max_length=20)]


class SearchResults(BaseModel):
    restaurants: list[catalogue.RestaurantMatch]


def create_mcp_server(settings: Settings) -> FastMCP:
    server = FastMCP(
        "Twiggy Commerce",
        stateless_http=True,
        json_response=True,
        transport_security=TransportSecuritySettings(
            allowed_hosts=[host.strip() for host in settings.mcp_allowed_hosts.split(",") if host.strip()],
            allowed_origins=[origin.strip() for origin in settings.mcp_allowed_origins.split(",") if origin.strip()],
        ),
    )

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True))
    async def search_restaurants(
        ctx: Context,
        query: catalogue.SearchText | None = None,
        diet: Diet | None = None,
        max_price: NonnegativeInt | None = None,
        max_eta_minutes: NonnegativeInt | None = None,
        min_spice: SpiceLevel = 0,
        cuisine: catalogue.SearchText | None = None,
        min_rating: Annotated[float, Field(ge=0, le=5)] = 0,
        limit: Annotated[int, Field(ge=1, le=50)] = 20,
    ) -> SearchResults:
        """Find open restaurants in your city. Price filters use whole rupees."""
        filters = catalogue.SearchFilters(
            query=query, diet=diet, max_price=max_price, max_eta_minutes=max_eta_minutes,
            min_spice=min_spice, cuisine=cuisine, min_rating=min_rating, limit=limit,
        )
        restaurants = await run_commerce(
            ctx, lambda session, profile: catalogue.search_restaurants(session, profile, filters)
        )
        return SearchResults(restaurants=restaurants)

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True))
    async def get_menu(
        ctx: Context,
        restaurant_id: DishOrRestaurantId,
        query: catalogue.SearchText | None = None,
        diet: Diet | None = None,
        max_price: NonnegativeInt | None = None,
        max_eta_minutes: NonnegativeInt | None = None,
        min_spice: SpiceLevel = 0,
    ) -> catalogue.RestaurantMenu:
        """Read a menu and its open status, using your profile's food constraints."""
        filters = catalogue.MenuFilters(
            query=query, diet=diet, max_price=max_price,
            max_eta_minutes=max_eta_minutes, min_spice=min_spice,
        )

        def read_menu(session: Session, profile: UserProfile) -> catalogue.RestaurantMenu:
            menu = catalogue.get_menu(session, profile, restaurant_id, filters)
            if menu is None:
                raise CommerceError("restaurant_not_found", "Restaurant not found in your city", 404)
            return menu

        return await run_commerce(ctx, read_menu)

    @server.tool(annotations=ToolAnnotations(destructiveHint=True))
    async def add_to_cart(
        ctx: Context,
        dish_id: DishOrRestaurantId,
        quantity: Annotated[int, Field(strict=True, ge=1, le=cart.MAX_QUANTITY)] | None = None,
        operation: Literal["add", "set", "remove", "replace"] = "add",
        replacement_dish_id: DishOrRestaurantId | None = None,
        max_total: Budget | None = None,
    ) -> cart.CartView:
        """Edit your cart. Use max_total in rupees, including delivery. A swap uses replacement_dish_id."""
        edit = cart.CartEdit(
            dish_id=dish_id, operation=operation, quantity=quantity,
            replacement_dish_id=replacement_dish_id, max_total=max_total,
        )
        return await run_commerce(
            ctx, lambda session, profile: cart.edit_cart(session, profile.user_id, edit), write=True
        )

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True))
    async def view_cart(ctx: Context) -> cart.CartView:
        """Read your cart, totals in paise, current version, and ETA."""
        return await run_commerce(ctx, cart.view_cart)

    @server.tool(annotations=ToolAnnotations(destructiveHint=False))
    async def preview_order(ctx: Context) -> checkout.OrderPreview:
        """Quote your cart and issue a five-minute confirmation ID. Show the quote before asking for approval."""
        return await run_commerce(
            ctx, lambda session, profile: checkout.preview_order(session, profile.user_id), write=True
        )

    return server
