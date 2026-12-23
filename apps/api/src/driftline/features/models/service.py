"""The released artefacts, checked against their manifest, and the model in service.

The model in service at an instant is the latest monthly model whose
``in_service_from`` is at or before it: the model the walk-forward evaluation
would have deployed then. Instants are in the dataset's own local time, which is
how every Olist timestamp is recorded.

The registry refuses to load if any artefact differs from the SHA-256 the
release recorded, so the service cannot start with a model nobody released.
"""

import bisect
import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from driftline.core.errors import AppError
from driftline.ml import paths
from driftline.ml.artefact import Artefact

MANIFEST = "manifest.json"


class RegistryError(RuntimeError):
    """The released artefacts cannot be trusted; the service does not start."""


class NoModelInServiceError(AppError):
    status_code = 404
    code = "no_model_in_service"


class UnknownMomentError(AppError):
    status_code = 404
    code = "unknown_moment"


@dataclass(frozen=True)
class InService:
    artefact: Artefact
    sha256: str
    metrics: Mapping[str, Any]
    model_card: str


@dataclass(frozen=True)
class Registry:
    by_moment: Mapping[str, list[tuple[datetime, str, Artefact]]]
    """Per moment, (in service from, sha256, artefact), oldest first."""
    metrics: Mapping[str, Mapping[str, Any]]
    model_card: str

    def in_service(self, moment: str, at: datetime | None = None) -> InService:
        if moment not in self.by_moment:
            raise UnknownMomentError(
                f"no models for moment {moment!r}", extra={"moments": sorted(self.by_moment)}
            )
        models = self.by_moment[moment]
        if at is None:
            index = len(models) - 1
        else:
            index = bisect.bisect_right([start for start, _, _ in models], at) - 1
            if index < 0:
                raise NoModelInServiceError(
                    f"no {moment} model was in service at {at.isoformat()}",
                    extra={"first_in_service_from": models[0][0].isoformat()},
                )
        _, sha, artefact = models[index]
        return InService(artefact, sha, self.metrics.get(moment, {}), self.model_card)


def load_registry(directory: Path | None = None) -> Registry:
    directory = directory or paths.models_dir()
    try:
        manifest = json.loads((directory / MANIFEST).read_text(encoding="utf-8"))
    except FileNotFoundError as missing:
        raise RegistryError(f"no {MANIFEST} in {directory}") from missing
    by_moment: dict[str, list[tuple[datetime, str, Artefact]]] = {}
    for entry in manifest["models"]:
        path = directory / entry["file"]
        if not path.exists():
            raise RegistryError(f"{entry['file']} is in the manifest but missing")
        content = path.read_bytes()
        sha = hashlib.sha256(content).hexdigest()
        if sha != entry["sha256"]:
            raise RegistryError(f"{entry['file']} does not match its SHA-256 in the manifest")
        artefact = Artefact.from_json(json.loads(content))
        if artefact.version != entry["version"]:
            raise RegistryError(f"{entry['file']} holds {artefact.version}, not {entry['version']}")
        start = datetime.fromisoformat(artefact.in_service_from)
        by_moment.setdefault(artefact.moment, []).append((start, sha, artefact))
    for models in by_moment.values():
        models.sort(key=lambda m: m[0])
    return Registry(by_moment, manifest["metrics"], manifest["model_card"])
