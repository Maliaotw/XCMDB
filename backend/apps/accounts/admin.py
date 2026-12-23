from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin

from .models import LoginLog, User


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    fieldsets = BaseUserAdmin.fieldsets + (("XCMDB", {"fields": ("display_name",)}),)
    list_display = ("username", "display_name", "email", "is_active", "is_superuser")


@admin.register(LoginLog)
class LoginLogAdmin(admin.ModelAdmin):
    list_display = ("created_at", "username", "success", "ip")
    list_filter = ("success",)
    readonly_fields = [f.name for f in LoginLog._meta.fields]
