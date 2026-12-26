"""Unified AI routing package: presets, caching, repository, bundles, and legacy migration."""

from tlmc.routing.presets import (
    BUILTIN_SUBSCRIPTION_PROVIDERS,
    DEFAULT_ROLE_ROUTES,
    DEFAULT_SEED_MODELS,
    DEFAULT_SEED_PROFILES,
    METERED_PROVIDER_PRESETS,
    seed_builtin_routing,
)

__all__ = [
    "BUILTIN_SUBSCRIPTION_PROVIDERS",
    "DEFAULT_ROLE_ROUTES",
    "DEFAULT_SEED_MODELS",
    "DEFAULT_SEED_PROFILES",
    "METERED_PROVIDER_PRESETS",
    "seed_builtin_routing",
]
