from decimal import Decimal
import logging
import time

import httpx

logger = logging.getLogger(__name__)

FALLBACK_LKR_TO_USD = 0.0033
RATE_CACHE_TTL = 60 * 60  # 1 hour

_cached_rate: float | None = None
_cached_at: float = 0.0


def clear_rate_cache() -> None:
    global _cached_rate, _cached_at
    _cached_rate = None
    _cached_at = 0.0


async def get_lkr_to_usd_rate() -> float:
    """Return the live LKR -> USD exchange rate, cached in memory for one hour.

    Falls back to FALLBACK_LKR_TO_USD if the rate service is unreachable.
    """
    global _cached_rate, _cached_at
    now = time.monotonic()
    if _cached_rate is not None and (now - _cached_at) < RATE_CACHE_TTL:
        return _cached_rate

    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get("https://open.er-api.com/v6/latest/LKR")
            resp.raise_for_status()
            data = resp.json()
            rate = float(data["rates"]["USD"])
            _cached_rate = rate
            _cached_at = now
            return rate
    except Exception as exc:
        logger.warning("Failed to fetch live LKR->USD rate, using fallback: %s", exc)
        return FALLBACK_LKR_TO_USD


async def convert_lkr_to_usd(amount_lkr: Decimal | float | int, rate: float | None = None) -> float:
    if rate is None:
        rate = await get_lkr_to_usd_rate()
    return round(float(amount_lkr) * rate, 2)
