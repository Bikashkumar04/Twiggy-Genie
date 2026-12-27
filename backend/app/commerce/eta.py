from functools import lru_cache
from math import asin, ceil, cos, radians, sin, sqrt
from statistics import median

from backend.app.config import DeliverySettings
from backend.app.models import Restaurant, UserProfile

Coordinates = tuple[float, float]
EARTH_RADIUS_KM = 6371


@lru_cache
def delivery_settings() -> DeliverySettings:
    return DeliverySettings()


def delivery_destination(
    profile: UserProfile, restaurants: list[Restaurant]
) -> Coordinates | None:
    if profile.latitude is not None and profile.longitude is not None:
        return profile.latitude, profile.longitude
    if not restaurants:
        return None
    return (
        median(restaurant.latitude for restaurant in restaurants),
        median(restaurant.longitude for restaurant in restaurants),
    )


def distance_km(restaurant: Restaurant, destination: Coordinates) -> float:
    from_latitude, from_longitude = map(radians, (restaurant.latitude, restaurant.longitude))
    to_latitude, to_longitude = map(radians, destination)
    latitude_gap = to_latitude - from_latitude
    longitude_gap = to_longitude - from_longitude
    haversine = sin(latitude_gap / 2) ** 2 + (
        cos(from_latitude) * cos(to_latitude) * sin(longitude_gap / 2) ** 2
    )
    return 2 * EARTH_RADIUS_KM * asin(sqrt(min(1.0, haversine)))


def travel_minutes(restaurant: Restaurant, destination: Coordinates) -> int:
    settings = delivery_settings()
    return settings.delivery_pickup_minutes + ceil(distance_km(restaurant, destination) * 60 / settings.delivery_speed_kph)
