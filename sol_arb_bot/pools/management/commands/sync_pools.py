import time

from django.core.management.base import BaseCommand
from django.db import OperationalError, transaction

from pools.fetchers import DEX_REGISTRY
from pools.models import LiquidityPool


class Command(BaseCommand):
    help = "Fetches Meteora, Orca, and Raydium pools every 100 seconds"

    def handle(self, *args, **options):
        self.stdout.write(f"Active Fetchers: {list(DEX_REGISTRY.keys())}")

        while True:
            for dex_name, fetcher in DEX_REGISTRY.items():
                try:
                    pools = fetcher.fetch_pools()
                    saved = 0
                    try:
                        with transaction.atomic():
                            for item in pools:
                                if not item["pool_address"]:
                                    continue
                                LiquidityPool.objects.update_or_create(
                                    dex=item["dex"],
                                    pool_address=item["pool_address"],
                                    defaults={
                                        "dex_type": item["dex_type"],
                                        "pair_name": item["pair_name"],
                                        "token_a_mint": item["token_a_mint"],
                                        "token_b_mint": item["token_b_mint"],
                                        "price": item["price"],
                                        "tvl": item["tvl"],
                                        "volume_24h": item["volume_24h"],
                                        "fee_bps": item["fee_bps"],
                                    },
                                )
                                saved += 1
                    except OperationalError as e:
                        if "locked" not in str(e).lower():
                            raise
                        self.stdout.write(
                            self.style.WARNING(
                                f"[{dex_name}] Database busy; retry on next cycle."
                            )
                        )
                        continue
                    self.stdout.write(
                        self.style.SUCCESS(f"[{dex_name}] Saved/Updated {saved} pools.")
                    )
                except Exception as e:
                    self.stdout.write(self.style.ERROR(f"[{dex_name}] Error: {e}"))
                finally:
                    fetcher.close()

            self.stdout.write("Waiting 100 seconds before next fetch...\n")
            time.sleep(30)
