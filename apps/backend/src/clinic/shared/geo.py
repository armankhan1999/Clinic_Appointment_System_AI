"""Distance between two points on the earth, for neutral ordering by nearness (E01-S08-AC1, E09-S03-AC1)."""

import math
from dataclasses import dataclass
from decimal import Decimal
from typing import Final

EARTH_RADIUS_KM: Final = 6371.0088  # mean radius, IUGG


@dataclass(frozen=True, slots=True)
class GeoPoint:
    """WGS 84 degrees, as `branches.latitude` and `longitude` hold them (data LLD 3.4)."""

    latitude: float
    longitude: float

    def __post_init__(self) -> None:
        if not (-90 <= self.latitude <= 90 and -180 <= self.longitude <= 180):
            raise ValueError("latitude or longitude out of range")

    @classmethod
    def of(cls, latitude: Decimal | float | None, longitude: Decimal | float | None) -> GeoPoint | None:
        if latitude is None or longitude is None:
            return None
        return cls(float(latitude), float(longitude))


def distance_km(a: GeoPoint, b: GeoPoint) -> float:
    """Great-circle distance by the haversine formula; good to about 0.5 % for ordering branches."""
    lat1, lat2 = math.radians(a.latitude), math.radians(b.latitude)
    d_lat = lat2 - lat1
    d_lon = math.radians(b.longitude - a.longitude)
    h = math.sin(d_lat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(d_lon / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(min(1.0, math.sqrt(h)))
