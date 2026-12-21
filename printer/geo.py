"""Local-only approximate location lookup."""

import geoip2.database
import geoip2.errors
import maxminddb

from . import config


def location_for(ip):
    try:
        with geoip2.database.Reader(config.GEO_DB) as reader:
            return location_from_reader(reader, ip)
    except (
        OSError,
        ValueError,
        TypeError,
        maxminddb.InvalidDatabaseError,
        geoip2.errors.GeoIP2Error,
    ):
        return "Unknown"


def location_from_reader(reader, ip):
    if "City" in reader.metadata().database_type:
        record = reader.city(ip)
        parts = [record.city.name, record.subdivisions.most_specific.name]
    else:
        record = reader.country(ip)
        parts = []
    parts.append(record.country.name)
    return ", ".join(part for part in parts if part) or "Unknown"
