"""RBAC × 業務線範圍.

A role says *what* you may do (permission codes); the node it is bound to says *where*
(that node and its whole subtree). A binding on the root (公司) node covers everything,
including resources not yet assigned to any business node ("未歸屬").
"""

from __future__ import annotations

from dataclasses import dataclass, field

from django.db import models

from .registry import BUILTIN_ROLES, PERMISSIONS


@dataclass(frozen=True)
class Scope:
    everything: bool = False
    paths: tuple[str, ...] = field(default_factory=tuple)

    @property
    def empty(self) -> bool:
        return not self.everything and not self.paths

    def covers_path(self, path: str | None) -> bool:
        if self.everything:
            return True
        if path is None:
            return False
        return any(path.startswith(p) for p in self.paths)

    def intersect(self, other: Scope) -> Scope:
        """Both scopes at once (an API token's limit on its owner's grants, a reader's view of someone else's)."""
        if self.everything:
            return other
        if other.everything:
            return self
        kept: set[str] = set()
        for p in self.paths:
            for o in other.paths:
                if p.startswith(o):
                    kept.add(p)
                elif o.startswith(p):
                    kept.add(o)
        return Scope(paths=_minimal(kept))

    def q_path(self, field_name: str) -> models.Q:
        """Like `q`, for a column that stores a node path snapshot ("" = platform-level / 未歸屬)."""
        if self.everything:
            return models.Q()
        if not self.paths:
            return models.Q(pk__in=[])
        q = models.Q()
        for p in self.paths:
            q |= models.Q(**{f"{field_name}__startswith": p})
        return q

    def q(self, field_name: str) -> models.Q:
        """Q object that keeps rows whose `field_name` node is inside this scope."""
        if self.everything:
            return models.Q()
        if not self.paths:
            return models.Q(pk__in=[])
        lookup = f"{field_name}__path__startswith" if field_name else "path__startswith"
        q = models.Q()
        for p in self.paths:
            q |= models.Q(**{lookup: p})
        return q


def _minimal(paths) -> tuple[str, ...]:
    """Drop paths already covered by a shorter one."""
    kept: list[str] = []
    for p in sorted(paths, key=len):
        if not any(p.startswith(k) for k in kept):
            kept.append(p)
    return tuple(sorted(kept))


EVERYTHING = Scope(everything=True)
NOTHING = Scope()


def _bindings(user):
    from .models import RoleBinding

    return RoleBinding.objects.filter(models.Q(user=user) | models.Q(group__in=user.groups.all()))


def _grants(user) -> dict[str, Scope]:
    """All permission codes for a user → scope. Cached on the user object per request."""
    cached = getattr(user, "_xcmdb_grants", None)
    if cached is not None:
        return cached

    raw: dict[str, set[str]] = {}
    root_codes: set[str] = set()
    rows = _bindings(user).values_list("role__permissions__code", "node__path", "node__parent_id")
    for code, path, parent_id in rows:
        if code is None:
            continue
        if parent_id is None:
            root_codes.add(code)
        raw.setdefault(code, set()).add(path)

    grants: dict[str, Scope] = {}
    for code, paths in raw.items():
        if code in root_codes:
            grants[code] = EVERYTHING
        else:
            grants[code] = Scope(paths=_minimal(paths))
    user._xcmdb_grants = grants
    return grants


def scope_for(user, code: str) -> Scope:
    if not user or not user.is_authenticated:
        return NOTHING
    scope = EVERYTHING if user.is_superuser else _grants(user).get(code, NOTHING)
    token = getattr(user, "_xcmdb_token", None)
    if token is not None:
        # An API token never does more than its owner can, and only what it was issued for.
        scope = scope.intersect(token.limit_for(code))
    return scope


def has_any(user, code: str) -> bool:
    return not scope_for(user, code).empty


def has_on_node(user, code: str, node) -> bool:
    """`node=None` means 未歸屬 / platform-level: only a root (公司) binding covers it."""
    return scope_for(user, code).covers_path(node.path if node is not None else None)


def scoped(queryset, user, code: str, field_name: str = "node"):
    return queryset.filter(scope_for(user, code).q(field_name))


def visible_node_ids(user, code: str = "business.view") -> tuple[set[int], set[int]]:
    """(nodes inside scope, ancestor nodes shown only for context) for drawing the tree."""
    from apps.org.models import BusinessNode

    scope = scope_for(user, code)
    if scope.everything:
        return set(BusinessNode.objects.values_list("pk", flat=True)), set()
    inside = set(BusinessNode.objects.subtree_of(scope.paths).values_list("pk", flat=True))
    ancestors: set[int] = set()
    for p in scope.paths:
        ancestors.update(int(x) for x in p.strip("/").split("/")[:-1])
    return inside, ancestors - inside


def grants_summary(user) -> dict:
    from .registry import CODES

    return summarize({code: scope_for(user, code) for code in sorted(CODES)})


def summarize(scopes: dict[str, Scope]) -> dict:
    from apps.org.models import BusinessNode

    out = {}
    for code, scope in sorted(scopes.items()):
        if scope.empty:
            continue
        ids = [int(p.strip("/").split("/")[-1]) for p in scope.paths]
        out[code] = {"everything": scope.everything, "node_ids": sorted(ids)}
    # keep only nodes that still exist
    existing = set(BusinessNode.objects.values_list("pk", flat=True))
    for v in out.values():
        v["node_ids"] = [i for i in v["node_ids"] if i in existing]
    return out


def sync_registry() -> None:
    from .models import Permission, Role

    for code, name, group in PERMISSIONS:
        Permission.objects.update_or_create(code=code, defaults={"name": name, "group": group})
    for code, spec in BUILTIN_ROLES.items():
        role, _ = Role.objects.update_or_create(
            code=code, defaults={"name": spec["name"], "description": spec["description"], "builtin": True}
        )
        role.permissions.set(Permission.objects.filter(code__in=spec["permissions"]))
