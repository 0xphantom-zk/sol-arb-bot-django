from django.db import models


class LiquidityPool(models.Model):
    dex = models.CharField(max_length=30, db_index=True)
    dex_type = models.CharField(max_length=32, blank=True, default="")
    pool_address = models.CharField(max_length=64)
    pair_name = models.CharField(max_length=50)
    token_a_mint = models.CharField(max_length=64, db_index=True)
    token_b_mint = models.CharField(max_length=64, db_index=True)
    price = models.FloatField(default=0.0)
    tvl = models.FloatField(default=0.0)
    volume_24h = models.FloatField(default=0.0)
    fee_bps = models.FloatField(default=0.0)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ("dex", "pool_address")

    def __str__(self):
        return f"[{self.dex}] {self.pair_name}"
