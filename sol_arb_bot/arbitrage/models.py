from django.db import models


class JitoBundleResult(models.Model):
    class ConfirmationStatus(models.TextChoices):
        PENDING = "pending", "Pending"
        PROCESSED = "processed", "Processed"
        CONFIRMED = "confirmed", "Confirmed"
        FINALIZED = "finalized", "Finalized"
        UNKNOWN = "unknown", "Unknown"

    bundle_id = models.CharField(max_length=128, unique=True, db_index=True)
    submitted_at = models.DateTimeField(db_index=True)
    status = models.CharField(max_length=32, default="SUBMITTED")
    confirmation_status = models.CharField(
        max_length=32,
        blank=True,
        default="",
        db_index=True,
    )
    err = models.TextField(blank=True, default="")
    transactions = models.JSONField(default=list, blank=True)
    slot = models.BigIntegerField(null=True, blank=True)
    net_profit = models.BigIntegerField(null=True, blank=True)
    gross_profit = models.BigIntegerField(null=True, blank=True)
    jito_tip = models.BigIntegerField(null=True, blank=True)
    transaction_fee = models.BigIntegerField(null=True, blank=True)
    units_consumed = models.IntegerField(null=True, blank=True)
    hops = models.PositiveSmallIntegerField(null=True, blank=True)
    reason = models.TextField(blank=True, default="")
    checked_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-submitted_at"]

    def __str__(self):
        confirmation = self.confirmation_status or "pending"
        return f"{self.bundle_id} ({confirmation})"


class WalletTradingLog(models.Model):
    class EventType(models.TextChoices):
        SIMULATION = "SIMULATION", "Simulation"
        EXECUTION = "EXECUTION", "Execution"

    logged_at = models.DateTimeField(auto_now_add=True, db_index=True)
    event_type = models.CharField(
        max_length=32,
        choices=EventType.choices,
        db_index=True,
    )
    status = models.CharField(max_length=32, blank=True, default="", db_index=True)
    wallet_public_key = models.CharField(max_length=64, blank=True, default="")
    wsol_balance_before = models.BigIntegerField(null=True, blank=True)
    trade_size_lamports = models.BigIntegerField(null=True, blank=True)
    hops = models.PositiveSmallIntegerField(null=True, blank=True)
    route_summary = models.CharField(max_length=512, blank=True, default="")
    route_detail = models.JSONField(default=dict, blank=True)
    quoted_profit_lamports = models.BigIntegerField(null=True, blank=True)
    gross_profit_lamports = models.BigIntegerField(null=True, blank=True)
    net_profit_lamports = models.BigIntegerField(null=True, blank=True)
    transaction_fee_lamports = models.BigIntegerField(null=True, blank=True)
    jito_tip_lamports = models.BigIntegerField(null=True, blank=True)
    units_consumed = models.IntegerField(null=True, blank=True)
    profitable = models.BooleanField(null=True, blank=True)
    live_enabled = models.BooleanField(default=False)
    bundle_id = models.CharField(max_length=128, blank=True, default="", db_index=True)
    reason = models.TextField(blank=True, default="")
    error = models.TextField(blank=True, default="")

    class Meta:
        ordering = ["-logged_at"]

    def __str__(self):
        return f"{self.event_type} {self.status or 'n/a'} @ {self.logged_at}"
