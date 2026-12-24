# canary-module: driftline.agents.policy
# canary-rule: policy-is-pure
from sqlalchemy import select

from driftline.events import Shipment

query = select(Shipment)
