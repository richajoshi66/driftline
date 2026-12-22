# canary-module: driftline.events.worker
# canary-rule: env-only-in-settings
from os import getenv

CONCURRENCY = int(getenv("DRIFTLINE_SCORERS", "2"))
