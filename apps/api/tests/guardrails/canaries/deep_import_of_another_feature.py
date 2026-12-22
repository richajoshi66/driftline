# canary-module: driftline.features.cases.service
# canary-rule: feature-isolation
from driftline.features.shipments.repository import ShipmentRepository

repository = ShipmentRepository()
