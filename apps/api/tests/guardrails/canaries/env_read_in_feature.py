# canary-module: driftline.features.shipments.service
# canary-rule: env-only-in-settings
import os

BUCKET = os.environ["DRIFTLINE_ARTEFACT_BUCKET"]
