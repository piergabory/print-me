"""Local-only country lookup."""

import geoip2.database
import geoip2.errors
import maxminddb

from . import config


def country_for(ip):
    try:
        with geoip2.database.Reader(config.GEO_DB) as reader:
            if "City" in reader.metadata().database_type:
                record = reader.city(ip)
            else:
                record = reader.country(ip)
            return record.country.name or "Unknown"
    except (
        OSError,
        ValueError,
        TypeError,
        maxminddb.InvalidDatabaseError,
        geoip2.errors.GeoIP2Error,
    ):
        return "Unknown"
