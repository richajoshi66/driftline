# canary-module: driftline.features.cases.service
# canary-rule: no-relative-imports
from ..shipments import repository

rows = repository.all()
