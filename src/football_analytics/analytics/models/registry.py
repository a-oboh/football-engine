"""Central registry for pluggable forecasting models and their metadata."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from football_analytics.analytics.domain.ports import ForecastingModel
from football_analytics.analytics.domain.types import ModelSpec

from .sequential_poisson import (
    SEQUENTIAL_POISSON_ID,
    SEQUENTIAL_POISSON_SPEC,
    SequentialPoissonModel,
)


@dataclass(frozen=True)
class RegisteredModel:
    spec: ModelSpec
    factory: Callable[..., ForecastingModel]


class ModelRegistry:
    """Thread-safe-by-convention registry mapping model IDs to factories and specs."""

    def __init__(self, *, default_model_id: str | None = None) -> None:
        self._models: dict[str, RegisteredModel] = {}
        self._default_model_id = default_model_id

    @property
    def default_model_id(self) -> str:
        if self._default_model_id and self._default_model_id in self._models:
            return self._default_model_id
        if not self._models:
            raise LookupError("No forecasting models are registered.")
        return next(iter(self._models))

    def register(
        self,
        spec: ModelSpec,
        factory: Callable[..., ForecastingModel],
        *,
        is_default: bool = False,
    ) -> None:
        self._models[spec.id] = RegisteredModel(spec=spec, factory=factory)
        if is_default or self._default_model_id is None:
            self._default_model_id = spec.id

    def has(self, model_id: str) -> bool:
        return model_id in self._models

    def get_spec(self, model_id: str | None = None) -> ModelSpec:
        resolved = model_id or self.default_model_id
        entry = self._models.get(resolved)
        if entry is None:
            available = ", ".join(sorted(self._models))
            raise ValueError(
                f"Unsupported model_version '{resolved}'. Available: {available}"
            )
        return entry.spec

    def list_specs(self) -> list[ModelSpec]:
        return [entry.spec for entry in self._models.values()]

    def create(
        self,
        model_id: str | None = None,
        **kwargs: Any,
    ) -> ForecastingModel:
        resolved = model_id or self.default_model_id
        entry = self._models.get(resolved)
        if entry is None:
            available = ", ".join(sorted(self._models))
            raise ValueError(
                f"Unsupported model_version '{resolved}'. Available: {available}"
            )
        return entry.factory(**kwargs)


def build_default_registry() -> ModelRegistry:
    registry = ModelRegistry(default_model_id=SEQUENTIAL_POISSON_ID)
    registry.register(
        SEQUENTIAL_POISSON_SPEC,
        SequentialPoissonModel,
        is_default=True,
    )
    return registry


default_registry = build_default_registry()
