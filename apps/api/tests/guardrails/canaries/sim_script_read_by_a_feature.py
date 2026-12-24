# canary-module: driftline.features.shipments.service
# canary-rule: sim-script-private
from driftline.sim.tables import ReplayOrder

delivered = ReplayOrder.delivered_at
