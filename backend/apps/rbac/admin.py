from django.contrib import admin

from .models import Permission, Role, RoleBinding


@admin.register(Permission)
class PermissionAdmin(admin.ModelAdmin):
    list_display = ("code", "name", "group")


@admin.register(Role)
class RoleAdmin(admin.ModelAdmin):
    list_display = ("code", "name", "builtin")
    filter_horizontal = ("permissions",)


@admin.register(RoleBinding)
class RoleBindingAdmin(admin.ModelAdmin):
    list_display = ("user", "group", "role", "node")
    list_select_related = ("user", "group", "role", "node")
