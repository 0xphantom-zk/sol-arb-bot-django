from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from asgiref.sync import async_to_sync
from django.test import SimpleTestCase
from solana.rpc.commitment import Confirmed
from solana.rpc.core import RPCException
from solders.keypair import Keypair
from solders.pubkey import Pubkey
from spl.token.constants import WRAPPED_SOL_MINT

from .services import init_setup
from .services.dex_builders import SwapHop


class PrepareSimulationParamsTests(SimpleTestCase):
    def test_uses_current_wsol_token_balance_as_initial_balance(self):
        payer = Keypair()
        wsol_ata = Pubkey.new_unique()
        balance = "1234567890"
        client = SimpleNamespace(
            get_token_account_balance=AsyncMock(
                return_value=SimpleNamespace(
                    value=SimpleNamespace(amount=balance),
                )
            )
        )

        with (
            patch.object(init_setup, "AsyncClient", return_value=client),
            patch.object(init_setup, "Keypair") as keypair_class,
            patch.object(
                init_setup,
                "ensure_mint_atas",
                new_callable=AsyncMock,
                return_value={WRAPPED_SOL_MINT: wsol_ata},
            ),
            patch.object(
                init_setup,
                "ensure_lookup_tables",
                new_callable=AsyncMock,
                return_value=[],
            ),
        ):
            keypair_class.from_base58_string.return_value = payer
            params = async_to_sync(init_setup.prepare_simulation_params)(
                rpc_url="https://rpc.example",
                private_key_base58="test-key",
                alt_addresses=[],
                route_swap_instructions=[],
            )

        self.assertEqual(params["initial_wsol_lamports"], int(balance))
        client.get_token_account_balance.assert_awaited_once_with(
            wsol_ata,
            commitment=Confirmed,
        )

    def test_rejects_route_input_above_current_wsol_balance(self):
        payer = Keypair()
        wsol_ata = Pubkey.new_unique()
        client = SimpleNamespace(
            get_token_account_balance=AsyncMock(
                return_value=SimpleNamespace(
                    value=SimpleNamespace(amount="99"),
                )
            ),
            close=AsyncMock(),
        )
        hop = SwapHop(
            dex="meteora",
            pool_address=Pubkey.new_unique(),
            mint_in=WRAPPED_SOL_MINT,
            mint_out=Pubkey.new_unique(),
            quoted_amount_in=100,
            quoted_amount_out=1,
            pool_accounts={},
        )

        with (
            patch.object(init_setup, "AsyncClient", return_value=client),
            patch.object(init_setup, "Keypair") as keypair_class,
            patch.object(
                init_setup,
                "ensure_mint_atas",
                new_callable=AsyncMock,
                return_value={WRAPPED_SOL_MINT: wsol_ata},
            ),
            patch.object(
                init_setup,
                "ensure_lookup_tables",
                new_callable=AsyncMock,
            ) as ensure_lookup_tables,
        ):
            keypair_class.from_base58_string.return_value = payer
            with self.assertRaisesRegex(
                init_setup.InsufficientWsolBalanceError,
                "route requires 100 lamports.*wallet has 99",
            ):
                async_to_sync(init_setup.prepare_simulation_params)(
                    rpc_url="https://rpc.example",
                    private_key_base58="test-key",
                    alt_addresses=[],
                    swap_hops=[hop],
                )

        client.close.assert_awaited_once()
        ensure_lookup_tables.assert_not_awaited()


class GetWsolBalanceTests(SimpleTestCase):
    def test_returns_raw_lamports_instead_of_ui_wsol(self):
        payer = Keypair()
        wsol_ata = Pubkey.new_unique()

        class FakeAsyncClient:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *_args):
                return False

            get_token_account_balance = AsyncMock(
                return_value=SimpleNamespace(
                    value=SimpleNamespace(
                        amount="123456789",
                        ui_amount_string="0.123456789",
                    )
                )
            )

        client = FakeAsyncClient()
        with (
            patch.object(init_setup, "AsyncClient", return_value=client),
            patch.object(init_setup, "Keypair") as keypair_class,
            patch.object(
                init_setup,
                "get_associated_token_address",
                return_value=wsol_ata,
            ),
        ):
            keypair_class.from_base58_string.return_value = payer
            balance = async_to_sync(init_setup.get_wsol_balance)(
                rpc_url="https://rpc.example",
                private_key="test-key",
            )

        self.assertEqual(balance, 123456789)
        self.assertIsInstance(balance, int)
        keypair_class.from_base58_string.assert_called_once_with("test-key")
        client.get_token_account_balance.assert_awaited_once_with(wsol_ata)


class AtaCleanupScanRetryTests(SimpleTestCase):
    def test_retries_rpc_internal_error_for_read_only_scan(self):
        payer = Keypair()
        client = SimpleNamespace(
            get_token_accounts_by_owner_json_parsed=AsyncMock(
                side_effect=[
                    RPCException("Internal error"),
                    SimpleNamespace(value=[]),
                    SimpleNamespace(value=[]),
                ]
            ),
            close=AsyncMock(),
        )

        with (
            patch.object(init_setup, "AsyncClient", return_value=client),
            patch.object(init_setup, "Keypair") as keypair_class,
            patch(
                "arbitrage.services.init_setup.asyncio.sleep",
                new_callable=AsyncMock,
            ) as sleep,
        ):
            keypair_class.from_base58_string.return_value = payer
            result = async_to_sync(init_setup.close_empty_atas)(
                rpc_url="https://rpc.example",
                private_key_base58="test-key",
            )

        self.assertEqual(result["scanned"], 0)
        self.assertEqual(
            client.get_token_accounts_by_owner_json_parsed.await_count,
            3,
        )
        sleep.assert_awaited_once_with(0.5)
        client.close.assert_awaited_once()

    def test_raises_specific_error_after_three_scan_failures(self):
        payer = Keypair()
        client = SimpleNamespace(
            get_token_accounts_by_owner_json_parsed=AsyncMock(
                side_effect=[RPCException("Internal error") for _ in range(3)]
            ),
            close=AsyncMock(),
        )

        with (
            patch.object(init_setup, "AsyncClient", return_value=client),
            patch.object(init_setup, "Keypair") as keypair_class,
            patch(
                "arbitrage.services.init_setup.asyncio.sleep",
                new_callable=AsyncMock,
            ),
        ):
            keypair_class.from_base58_string.return_value = payer
            with self.assertRaisesRegex(
                init_setup.AtaCleanupScanError,
                "failed after 3 RPC attempts",
            ):
                async_to_sync(init_setup.close_empty_atas)(
                    rpc_url="https://rpc.example",
                    private_key_base58="test-key",
                )

        self.assertEqual(
            client.get_token_accounts_by_owner_json_parsed.await_count,
            3,
        )
        client.close.assert_awaited_once()
