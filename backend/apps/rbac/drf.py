"""DRF glue: every ViewSet that lists business data goes through ScopedViewSetMixin."""

from rest_framework import exceptions, permissions

from . import services


class ScopedPermission(permissions.BasePermission):
    """Needs the action's permission code somewhere (list) and on the object's node (detail)."""

    message = "沒有這個操作的權限"

    def has_permission(self, request, view):
        code = view.required_permission()
        return code is None or services.has_any(request.user, code)

    def has_object_permission(self, request, view, obj):
        code = view.required_permission()
        if code is None:
            return True
        if view.scope_field is None and request.method in permissions.SAFE_METHODS:
            # Platform-level objects (機房、機櫃…) are readable with the code anywhere;
            # changing them needs the code on the root node.
            return services.has_any(request.user, code)
        return services.has_on_node(request.user, code, view.scope_node_of(obj))


class ScopedViewSetMixin:
    """
    - `scope_field`: lookup from the model to its BusinessNode (e.g. "node"). `None` means a
      platform-level object (機房、機櫃、vCenter…): viewing needs the code anywhere, changing
      needs it on the root node.
    - `view_permission` filters every queryset, so list/detail never leak rows.
    - `change_permission` / `delete_permission` are checked on the object and on the target
      node of a create/update.
    """

    scope_field: str | None = "node"
    view_permission: str = "resource.view"
    change_permission: str = "resource.change"
    delete_permission: str | None = None
    action_permissions: dict[str, str] = {}
    permission_classes = [permissions.IsAuthenticated, ScopedPermission]

    def required_permission(self) -> str | None:
        action = getattr(self, "action", None)
        if action in self.action_permissions:
            return self.action_permissions[action]
        if self.request.method in permissions.SAFE_METHODS:
            return self.view_permission
        if self.request.method == "DELETE":
            return self.delete_permission or self.change_permission
        return self.change_permission

    def scope_node_of(self, obj):
        if self.scope_field is None:
            return None
        if self.scope_field == "":
            return obj
        target = obj
        for part in self.scope_field.split("__"):
            target = getattr(target, part, None)
            if target is None:
                return None
        return target

    #: serializer fields that point at a BusinessNode; defaults to the scope field
    node_fields: tuple[str, ...] | None = None

    def get_serializer(self, *args, **kwargs):
        """Limit node fields to nodes the caller can see, so an out-of-scope id gets the same
        400 "object does not exist" as an id that really doesn't exist (no existence oracle)."""
        from apps.org.models import BusinessNode

        serializer = super().get_serializer(*args, **kwargs)
        names = self.node_fields
        if names is None:
            names = (self.scope_field,) if self.scope_field and "__" not in self.scope_field else ()
        fields = getattr(serializer, "fields", None)
        if fields and names:
            visible = BusinessNode.objects.filter(services.scope_for(self.request.user, "business.view").q(""))
            for name in names:
                field = fields.get(name)
                if field is not None and getattr(field, "queryset", None) is not None:
                    field.queryset = visible
        return serializer

    def get_queryset(self):
        qs = super().get_queryset()
        if self.scope_field is None:
            return qs
        return services.scoped(qs, self.request.user, self.view_permission, self.scope_field)

    # --- write checks on the *target* node -------------------------------------------------
    def _check_target(self, serializer):
        if not self.scope_field or "__" in self.scope_field:
            return
        if self.scope_field not in serializer.validated_data:
            return
        node = serializer.validated_data[self.scope_field]
        if not services.has_on_node(self.request.user, self.change_permission, node):
            target = node.name if node is not None else "未歸屬"
            raise exceptions.PermissionDenied(f"你不能把資源指派到「{target}」")

    def perform_create(self, serializer):
        if self.scope_field is None and not services.has_on_node(self.request.user, self.change_permission, None):
            # Platform-level objects (機房、機櫃…) belong to everyone: creating one, like changing one,
            # needs the permission on the 公司 node.
            raise exceptions.PermissionDenied("平台層級的資料只有綁在公司節點的人能新增")
        field = self.scope_field
        if field and "__" not in field and field not in serializer.validated_data:
            serializer.validated_data[field] = None
        self._check_target(serializer)
        self.audited_save(serializer)

    def perform_update(self, serializer):
        self._check_target(serializer)
        self.audited_save(serializer)

    # --- 稽核: every write through a ViewSet leaves an AuditLog row ---------------------------
    #: what the audit trail calls this kind of object; defaults to the model name
    audit_target_type: str | None = None

    def audit_type(self, obj) -> str:
        return self.audit_target_type or obj._meta.model_name

    def audited_save(self, serializer, **kwargs):
        from apps.audit import services as audit

        instance = serializer.instance
        before = audit.snapshot(instance) if instance is not None else None
        old_node = self.scope_node_of(instance) if instance is not None else None
        obj = serializer.save(**kwargs)
        after = audit.snapshot(obj)
        if before is None:
            audit.record(
                self.request,
                audit.AuditAction.CREATE,
                target_type=self.audit_type(obj),
                target_id=obj.pk,
                target_name=str(obj),
                node=self.scope_node_of(obj),
                changes=audit.created(after),
            )
        else:
            changes = audit.diff(before, after)
            new_node = self.scope_node_of(obj)
            if changes:
                audit.record(
                    self.request,
                    audit.AuditAction.UPDATE,
                    target_type=self.audit_type(obj),
                    target_id=obj.pk,
                    target_name=str(obj),
                    node=new_node,
                    # Moved out of a line: that line still sees who moved it (and not where to).
                    prev_node=old_node if getattr(old_node, "pk", None) != getattr(new_node, "pk", None) else None,
                    changes=changes,
                )
        return obj

    def perform_destroy(self, instance):
        from apps.audit import services as audit

        node = self.scope_node_of(instance)
        pk, name, kind = instance.pk, str(instance), self.audit_type(instance)
        instance.delete()
        audit.record(
            self.request, audit.AuditAction.DELETE, target_type=kind, target_id=pk, target_name=name, node=node
        )
