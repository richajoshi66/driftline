# canary-module: driftline.features.shipments.config
# canary-rule: env-only-in-settings
from pydantic_settings import BaseSettings


class ShipmentSettings(BaseSettings):
    page_size: int = 50
