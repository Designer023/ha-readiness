"""Product lookups for barcode scanning (Open Food Facts, then Open Pet Food Facts).

Free and keyless. Each unknown barcode is looked up once in the background,
so scanning never waits on the network, and sorted barcodes work offline.
Open Food Facts allows 15 product reads a minute and asks for an identifying
User-Agent (no personal data is sent).
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import aiohttp

from .barcode import OFF_FIELDS, summarise
from .const import VERSION

_LOGGER = logging.getLogger(__name__)

USER_AGENT = f"HomeAssistant-Readiness/{VERSION} (+https://github.com/Designer023/ha-readiness)"
SOURCES = (
    ("off", "https://world.openfoodfacts.org"),
    ("opff", "https://world.openpetfoodfacts.org"),
)
# Seconds between lookups: stays under Open Food Facts' 15 reads/minute
LOOKUP_INTERVAL = 4.5


async def async_fetch_product(session: aiohttp.ClientSession, code: str) -> dict[str, Any] | None:
    """Summary of the product with this barcode, or None if no source knows it.

    Raises aiohttp.ClientError / TimeoutError when a source can't be reached,
    so the caller can mark the lookup to retry rather than "not found".
    """
    for source, base in SOURCES:
        async with session.get(
            f"{base}/api/v2/product/{code}.json",
            params={"fields": OFF_FIELDS},
            headers={"User-Agent": USER_AGENT},
            timeout=aiohttp.ClientTimeout(total=15),
        ) as resp:
            if resp.status == 404:
                continue
            resp.raise_for_status()
            data = await resp.json(content_type=None)
        if data.get("status") == 1 and data.get("product"):
            return summarise(data["product"], source)
    return None


async def async_lookup_worker(queue: asyncio.Queue[str], lookup, report) -> None:
    """Look up queued barcodes one at a time, spaced out for the rate limit."""
    while True:
        code = await queue.get()
        try:
            try:
                product = await lookup(code)
                status = "found" if product else "not_found"
            except (aiohttp.ClientError, asyncio.TimeoutError) as err:
                _LOGGER.debug("Product lookup for %s failed: %s", code, err)
                product, status = None, "error"
            await report(code, status, product)
        except Exception:  # noqa: BLE001 - keep the worker alive for the next barcode
            _LOGGER.exception("Product lookup for %s failed", code)
        finally:
            queue.task_done()
        await asyncio.sleep(LOOKUP_INTERVAL)
