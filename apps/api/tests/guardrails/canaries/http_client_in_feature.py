# canary-module: driftline.features.shipments.service
# canary-rule: http-only-in-adapters
import httpx


def fetch(url: str) -> bytes:
    return httpx.get(url).content
