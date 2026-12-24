"""The live queue of shipments ranked by risk, and the stream that keeps it current."""

from driftline.features.shipments.router import router

__all__ = ["router"]
