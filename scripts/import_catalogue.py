import argparse
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Literal, TypeVar

from pydantic import BaseModel, Field, TypeAdapter, ValidationError
from sqlalchemy import Connection, Table
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError

from backend.app.config import Settings
from backend.app.db import create_database_engine
from backend.app.models import Dish, Restaurant

DEFAULT_DATASET = Path(__file__).resolve().parents[1] / "twiggy_genie_v1"
Allergen = Annotated[str, Field(min_length=1, max_length=40)]


class RestaurantRow(BaseModel):
    id: str = Field(min_length=1, max_length=20)
    name: str = Field(min_length=1, max_length=200)
    city: str = Field(min_length=1, max_length=100)
    cuisine: str = Field(min_length=1, max_length=100)
    description: str
    latitude: float = Field(alias="lat", ge=-90, le=90)
    longitude: float = Field(alias="lng", ge=-180, le=180)
    rating: float = Field(ge=0, le=5)
    open_hours: str = Field(min_length=1, max_length=100)
    is_open: bool
    price_band: int = Field(ge=1, le=4)


class DishRow(BaseModel):
    id: str = Field(min_length=1, max_length=20)
    restaurant_id: str = Field(min_length=1, max_length=20)
    name: str = Field(min_length=1, max_length=200)
    veg_type: Literal["veg", "egg", "nonveg"]
    jain_friendly: bool
    spice_level: int = Field(ge=0, le=5)
    allergens: list[Allergen]
    price: Decimal = Field(ge=0, decimal_places=2, max_digits=9)
    prep_minutes: int = Field(ge=0)
    rating: float = Field(ge=0, le=5)


CatalogueRow = TypeVar("CatalogueRow", RestaurantRow, DishRow)


def read_rows(path: Path, row_type: type[CatalogueRow]) -> list[CatalogueRow]:
    try:
        rows = TypeAdapter(list[row_type]).validate_json(path.read_bytes(), strict=True)
    except ValidationError as error:
        issue = error.errors(include_input=False)[0]
        location = ".".join(map(str, issue["loc"])) or "root"
        raise ValueError(f"{path} ({location}): {issue['msg']}") from error

    if not rows:
        raise ValueError(f"{path} must contain at least one record")
    seen_ids = set()
    for row in rows:
        if row.id in seen_ids:
            raise ValueError(f"{path} contains duplicate ID {row.id}")
        seen_ids.add(row.id)
    return sorted(rows, key=lambda row: row.id)


def upsert_rows(connection: Connection, table: Table, records: list[dict], *, preserve_existing: bool = False) -> None:
    statement = insert(table)
    if preserve_existing:
        connection.execute(statement.on_conflict_do_nothing(index_elements=[table.c.id]), records)
        return
    update_values = {
        column.name: statement.excluded[column.name]
        for column in table.columns
        if column.name != "id"
    }
    statement = statement.on_conflict_do_update(
        index_elements=[table.c.id], set_=update_values
    )
    connection.execute(statement, records)


def load_catalogue(dataset: Path) -> tuple[list[dict], list[dict]]:
    restaurants = read_rows(dataset / "restaurants.json", RestaurantRow)
    dishes = read_rows(dataset / "dishes.json", DishRow)

    restaurant_ids = {restaurant.id for restaurant in restaurants}
    dish_records = []
    for dish in dishes:
        if dish.restaurant_id not in restaurant_ids:
            raise ValueError(f"Dish {dish.id} refers to unknown restaurant {dish.restaurant_id}")
        record = dish.model_dump(exclude={"price"})
        record["price_paise"] = int(dish.price * 100)
        dish_records.append(record)

    return [restaurant.model_dump() for restaurant in restaurants], dish_records


def import_catalogue(dataset: Path, settings: Settings) -> tuple[int, int]:
    restaurants, dishes = load_catalogue(dataset)
    engine = create_database_engine(settings)
    try:
        with engine.begin() as connection:
            upsert_rows(connection, Restaurant.__table__, restaurants)
            upsert_rows(connection, Dish.__table__, dishes)
    finally:
        engine.dispose()

    return len(restaurants), len(dishes)


def main() -> None:
    parser = argparse.ArgumentParser(description="Import the Twiggy restaurant and dish catalogue.")
    parser.add_argument("--dataset-dir", type=Path, default=DEFAULT_DATASET)
    args = parser.parse_args()

    try:
        restaurants, dishes = import_catalogue(args.dataset_dir, Settings())
    except (OSError, ValueError) as error:
        parser.exit(1, f"Import failed: {error}\n")
    except SQLAlchemyError as error:
        parser.exit(
            1,
            f"Database import failed ({type(error).__name__}). Check the connection and migrations.\n",
        )

    print(f"Imported {restaurants} restaurants and {dishes} dishes.")


if __name__ == "__main__":
    main()
