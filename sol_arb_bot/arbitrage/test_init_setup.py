from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from asgiref.sync import async_to_sync
from django.test import SimpleTestCase
from solana.rpc.commitment import Confirmed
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
