from math import asin, ceil, cos, radians, sin, sqrt
from statistics import median

from backend.app.models import Restaurant, UserProfile

Coordinates = tuple[float, float]
EARTH_RADIUS_KM = 6371
COURIER_SPEED_KPH = 25
PICKUP_BUFFER_MINUTES = 5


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


def travel_minutes(restaurant: Restaurant, destination: Coordinates) -> int:
    from_latitude, from_longitude = map(radians, (restaurant.latitude, restaurant.longitude))
    to_latitude, to_longitude = map(radians, destination)
    latitude_gap = to_latitude - from_latitude
    longitude_gap = to_longitude - from_longitude
    haversine = sin(latitude_gap / 2) ** 2 + (
        cos(from_latitude) * cos(to_latitude) * sin(longitude_gap / 2) ** 2
    )
    distance_km = 2 * EARTH_RADIUS_KM * asin(sqrt(min(1.0, haversine)))
    return PICKUP_BUFFER_MINUTES + ceil(distance_km * 60 / COURIER_SPEED_KPH)
