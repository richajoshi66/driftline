# canary-module: driftline.ml.train
# canary-rule: env-only-in-settings
import os as system

MODEL = system.getenv("DRIFTLINE_MODEL", "fast")
