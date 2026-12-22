# canary-module: driftline.features.cases.service
# canary-rule: no-dynamic-imports
import importlib

repository = importlib.import_module("driftline.features.shipments.repository")
