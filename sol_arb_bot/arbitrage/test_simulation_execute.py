import struct
from types import SimpleNamespace
from unittest.mock import AsyncMock

from asgiref.sync import async_to_sync
from django.test import SimpleTestCase
from solders.hash import Hash
from solders.instruction import Instruction
from solders.keypair import Keypair
from solders.pubkey import Pubkey

from .services.simulate_execute import simulate_arb_route


class SimulateTransactionAccountsTests(SimpleTestCase):
    def test_requests_simulation_accounts_as_pubkeys(self):
        payer = Keypair()
        wsol_ata = Pubkey.new_unique()
        token_account_data = bytearray(72)
        struct.pack_into("<Q", token_account_data, 64, 110)
        client = SimpleNamespace(
            get_latest_blockhash=AsyncMock(
                return_value=SimpleNamespace(
                    value=SimpleNamespace(blockhash=Hash.default())
                )
            ),
            simulate_transaction=AsyncMock(
                return_value=SimpleNamespace(
                    value=SimpleNamespace(
                        units_consumed=1,
                        logs=[],
                        err=None,
                        accounts=[SimpleNamespace(data=bytes(token_account_data))],
                    )
                )
            ),
        )

        async_to_sync(simulate_arb_route)(
            client=client,
            payer=payer,
            wsol_ata=wsol_ata,
            instructions=[Instruction(Pubkey.new_unique(), b"", [])],
            lookup_tables=[],
            initial_wsol_lamports=100,
        )

        addresses = client.simulate_transaction.await_args.kwargs["accounts_addresses"]
        self.assertEqual(addresses, [wsol_ata])
        self.assertIsInstance(addresses[0], Pubkey)
