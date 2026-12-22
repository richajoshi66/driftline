# canary-module: driftline.features.cases.service
# canary-rule: feature-isolation
# canary-public-api: shipments=router,get_shipment
from driftline.features.shipments import repository

rows = repository.all()
