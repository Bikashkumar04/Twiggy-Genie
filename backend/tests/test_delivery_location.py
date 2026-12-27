from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException
from pydantic import ValidationError

from backend.app.api.identity import Coordinates, reverse_lookup
from backend.app.profiles import DeliveryProfile


class DeliveryLocationTests(IsolatedAsyncioTestCase):
    async def test_reverse_lookup_normalizes_city_and_keeps_coordinates(self):
        position = Coordinates(latitude=12.97, longitude=77.59)
        address = {"city": "Bangalore", "country_code": "in", "road": "MG Road", "postcode": "560001"}
        with patch("backend.app.api.identity.geocode", AsyncMock(return_value={"address": address})):
            found = await reverse_lookup(position, request=None, profile=None)
        self.assertEqual((found.city, found.street, found.pin), ("Bengaluru", "MG Road", "560001"))
        self.assertEqual((found.latitude, found.longitude), (position.latitude, position.longitude))

    async def test_unsupported_city_cannot_be_detected_or_saved(self):
        position = Coordinates(latitude=26.92, longitude=75.79)
        address = {"city": "Jaipur", "country_code": "in"}
        with patch("backend.app.api.identity.geocode", AsyncMock(return_value={"address": address})):
            with self.assertRaises(HTTPException) as error:
                await reverse_lookup(position, request=None, profile=None)
        self.assertEqual(error.exception.status_code, 422)
        with self.assertRaises(ValidationError):
            DeliveryProfile(address="Example address", city="Jaipur", diet="veg", allergens=[], budget=500)
