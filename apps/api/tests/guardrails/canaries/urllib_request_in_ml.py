# canary-module: driftline.ml.features
# canary-rule: http-only-in-adapters
from urllib import request


def fetch(url: str) -> bytes:
    return request.urlopen(url).read()
