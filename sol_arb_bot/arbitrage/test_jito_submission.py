from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
from asgiref.sync import async_to_sync
from django.test import SimpleTestCase
from solders.hash import Hash
from solders.keypair import Keypair
from solders.pubkey import Pubkey
from spl.token.constants import WRAPPED_SOL_MINT

from .services.dex_builders import SwapHop
from .services.jito_bundle import evaluate_and_execute_route


class JitoSubmissionTimeoutTests(SimpleTestCase):
    def test_jito_connect_timeout_returns_failed_without_retrying(self):
        payer = Keypair()
        wsol_ata = Pubkey.new_unique()
        output_mint = Pubkey.new_unique()
        hop = SwapHop(
            "meteora",
            Pubkey.new_unique(),
            WRAPPED_SOL_MINT,
            output_mint,
            100,
            1_000_000,
            {},
        )
        token_data = bytearray(72)
        token_data[64:72] = (1_000_000).to_bytes(8, "little")
        initial_simulation = SimpleNamespace(
            value=SimpleNamespace(
                err=None,
                accounts=[SimpleNamespace(data=bytes(token_data))],
                units_consumed=100_000,
                logs=[],
            )
        )
        final_simulation = SimpleNamespace(
            value=SimpleNamespace(err=None, units_consumed=100_000, logs=[])
        )
        rpc_client = SimpleNamespace(
            get_latest_blockhash=AsyncMock(
                return_value=SimpleNamespace(
                    value=SimpleNamespace(blockhash=Hash.default())
                )
            ),
            simulate_transaction=AsyncMock(
                side_effect=[
                    initial_simulation,
                    final_simulation,
                    final_simulation,
                ]
            ),
            get_fee_for_message=AsyncMock(return_value=SimpleNamespace(value=1)),
        )
        http_client = SimpleNamespace(
            post=AsyncMock(
                side_effect=httpx.ConnectTimeout(
                    "timed out",
                    request=httpx.Request(
                        "POST",
                        "https://mainnet.block-engine.jito.wtf/api/v1/bundles",
                    ),
                )
            )
        )

        class FakeTransaction:
            def __bytes__(self):
                return b"signed-transaction"

        with (
            patch(
                "arbitrage.services.jito_bundle.compile_route_instructions",
                return_value=[],
            ),
            patch(
                "arbitrage.services.jito_bundle.MessageV0.try_compile",
                return_value=object(),
            ),
            patch(
                "arbitrage.services.jito_bundle.VersionedTransaction",
                return_value=FakeTransaction(),
            ),
        ):
            result = async_to_sync(evaluate_and_execute_route)(
                rpc_client=rpc_client,
                http_client=http_client,
                payer=payer,
                hops=[hop],
                wsol_ata=wsol_ata,
                mint_to_ata={
                    WRAPPED_SOL_MINT: wsol_ata,
                    output_mint: Pubkey.new_unique(),
                },
                pre_trade_wsol_lamports=0,
                lookup_tables=[],
                min_net_profit_lamports=0,
                tip_share_bps=0,
                max_tip_lamports=5_000,
                live_execution_enabled=True,
            )

        self.assertEqual(result["status"], "FAILED")
        self.assertFalse(result["executed"])
        self.assertIn("bundle was not submitted", result["reason"])
        self.assertIn("will not be retried automatically", result["reason"])
        http_client.post.assert_awaited_once()
