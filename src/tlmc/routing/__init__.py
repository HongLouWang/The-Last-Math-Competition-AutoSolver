"""Unified AI routing package: presets, caching, repository, bundles, and legacy migration."""

from tlmc.routing.bundles import BUNDLE_VERSION, export_routing_bundle, import_routing_bundle
from tlmc.routing.cache import (
    ProfileSnapshot,
    ProviderModelSnapshot,
    ProviderSnapshot,
    RoleRouteSnapshot,
    RoutingSnapshot,
    RoutingSnapshotCache,
)
from tlmc.routing.presets import (
    BUILTIN_SUBSCRIPTION_PROVIDERS,
    DEFAULT_ROLE_ROUTES,
    DEFAULT_SEED_MODELS,
    DEFAULT_SEED_PROFILES,
    METERED_PROVIDER_PRESETS,
    seed_builtin_routing,
)
from tlmc.routing.repo import InUseError, RoutingRepository, RoutingValidationError

__all__ = [
    "BUILTIN_SUBSCRIPTION_PROVIDERS",
    "BUNDLE_VERSION",
    "DEFAULT_ROLE_ROUTES",
    "DEFAULT_SEED_MODELS",
    "DEFAULT_SEED_PROFILES",
    "InUseError",
    "METERED_PROVIDER_PRESETS",
    "ProfileSnapshot",
    "ProviderModelSnapshot",
    "ProviderSnapshot",
    "RoleRouteSnapshot",
    "RoutingRepository",
    "RoutingSnapshot",
    "RoutingSnapshotCache",
    "RoutingValidationError",
    "export_routing_bundle",
    "import_routing_bundle",
    "seed_builtin_routing",
]
