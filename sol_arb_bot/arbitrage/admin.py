from django.contrib import admin

from .models import JitoBundleResult, WalletTradingLog


@admin.register(JitoBundleResult)
class JitoBundleResultAdmin(admin.ModelAdmin):
    list_display = (
        "bundle_id",
        "submitted_at",
        "status",
        "confirmation_status",
        "net_profit",
        "slot",
        "checked_at",
    )
    list_filter = ("confirmation_status", "status")
    search_fields = ("bundle_id",)
    readonly_fields = ("created_at", "updated_at")


@admin.register(WalletTradingLog)
class WalletTradingLogAdmin(admin.ModelAdmin):
    list_display = (
        "logged_at",
        "event_type",
        "status",
        "hops",
        "gross_profit_lamports",
        "net_profit_lamports",
        "bundle_id",
        "profitable",
    )
    list_filter = ("event_type", "status", "profitable", "live_enabled")
    search_fields = ("bundle_id", "wallet_public_key", "route_summary")
    readonly_fields = ("logged_at",)
