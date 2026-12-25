from typing import Annotated

from mcp.server.fastmcp import Context, FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.app.commerce import catalogue
from backend.app.commerce.errors import CommerceError
from backend.app.config import Settings
from backend.app.mcp.tools import run_commerce
from backend.app.models import UserProfile
from backend.app.profiles import Diet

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

    return server
