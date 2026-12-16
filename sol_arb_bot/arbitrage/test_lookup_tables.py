import struct
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from asgiref.sync import async_to_sync
from django.test import SimpleTestCase
from solders.address_lookup_table_account import (
    ADDRESS_LOOKUP_TABLE_ID,
    AddressLookupTableAccount,
    LookupTableStatusDeactivating,
    LookupTableStatusFieldless,
)
from solders.instruction import AccountMeta, Instruction
from solders.keypair import Keypair
from solders.pubkey import Pubkey

from .services import init_setup
from .services import lookup_tables
from .services.dex_builders import SwapHop
from spl.token.constants import WRAPPED_SOL_MINT


class LookupTableManagementTests(SimpleTestCase):
    def test_extend_instruction_uses_bincode_u64_vector_length(self):
        client = object()
        payer = Keypair()
        table_address = Pubkey.new_unique()
        new_address = Pubkey.new_unique()
        send_instruction = AsyncMock(return_value=123)

        with (
            patch(
                "arbitrage.services.lookup_tables._send_alt_instruction",
                new=send_instruction,
            ),
            patch(
                "arbitrage.services.lookup_tables._wait_until_active",
                new=AsyncMock(),
            ) as wait_until_active,
        ):
            async_to_sync(lookup_tables._extend_lookup_table)(
                client,
                payer,
                table_address,
                [new_address],
            )

        instruction = send_instruction.await_args.args[2]
        self.assertEqual(
            instruction.data,
            struct.pack("<IQ", 2, 1) + bytes(new_address),
        )
        wait_until_active.assert_awaited_once_with(client, 123)

    def test_collects_unique_nonsigner_nonprogram_accounts(self):
        program_a = Pubkey.new_unique()
        program_b = Pubkey.new_unique()
        owner = Pubkey.new_unique()
        account_a = Pubkey.new_unique()
        account_b = Pubkey.new_unique()
        instructions = [
            Instruction(
                program_a,
                b"",
                [
                    AccountMeta(account_a, False, True),
                    AccountMeta(owner, True, False),
                    AccountMeta(account_a, False, False),
                    AccountMeta(program_b, False, False),
                ],
            ),
            Instruction(
                program_b,
                b"",
                [
                    AccountMeta(account_b, False, True),
                    AccountMeta(program_a, False, False),
                ],
            ),
        ]

        self.assertEqual(
            lookup_tables.collect_lookup_table_accounts(instructions),
            [account_a, account_b],
        )

    def test_creates_table_for_new_accounts_and_persists_address(self):
        client = object()
        payer = Keypair()
        table_address = Pubkey.new_unique()
        route_accounts = [Pubkey.new_unique(), Pubkey.new_unique()]
        table = AddressLookupTableAccount(table_address, route_accounts)
        alt_addresses = []

        with TemporaryDirectory() as temp_dir:
            with (
                patch.object(lookup_tables, "ENV_FILE", Path(temp_dir) / ".env"),
                patch.dict("os.environ", {}, clear=False),
                patch(
                    "arbitrage.services.lookup_tables.load_lookup_tables",
                    new=AsyncMock(return_value=[]),
                ),
                patch(
                    "arbitrage.services.lookup_tables._create_lookup_table",
                    new=AsyncMock(return_value=table_address),
                ),
                patch(
                    "arbitrage.services.lookup_tables._extend_lookup_table",
                    new=AsyncMock(),
                ) as extend_table,
                patch(
                    "arbitrage.services.lookup_tables._load_lookup_table",
                    new=AsyncMock(return_value=table),
                ),
            ):
                loaded_tables = async_to_sync(lookup_tables.ensure_lookup_tables)(
                    client,
                    payer,
                    alt_addresses,
                    route_accounts,
                )
                env_contents = (Path(temp_dir) / ".env").read_text()

        self.assertEqual(loaded_tables, [table])
        self.assertEqual(alt_addresses, [str(table_address)])
        self.assertIn(f"BOT_ALT_ADDRESS='{table_address}'", env_contents)
        extend_table.assert_awaited_once_with(
            client,
            payer,
            table_address,
            route_accounts,
        )

    def test_extends_existing_table_with_only_missing_unique_accounts(self):
        client = object()
        payer = Keypair()
        table_address = Pubkey.new_unique()
        existing_account = Pubkey.new_unique()
        new_account = Pubkey.new_unique()
        original_table = AddressLookupTableAccount(table_address, [existing_account])
        extended_table = AddressLookupTableAccount(
            table_address,
            [existing_account, new_account],
        )
        alt_addresses = [str(table_address)]

        with TemporaryDirectory() as temp_dir:
            with (
                patch.object(lookup_tables, "ENV_FILE", Path(temp_dir) / ".env"),
                patch.dict("os.environ", {}, clear=False),
                patch(
                    "arbitrage.services.lookup_tables.load_lookup_tables",
                    new=AsyncMock(return_value=[original_table]),
                ),
                patch(
                    "arbitrage.services.lookup_tables._extend_lookup_table",
                    new=AsyncMock(),
                ) as extend_table,
                patch(
                    "arbitrage.services.lookup_tables._load_lookup_table",
                    new=AsyncMock(return_value=extended_table),
                ),
            ):
                loaded_tables = async_to_sync(lookup_tables.ensure_lookup_tables)(
                    client,
                    payer,
                    alt_addresses,
                    [existing_account, new_account, new_account],
                )
                env_contents = (Path(temp_dir) / ".env").read_text()

        self.assertEqual(loaded_tables, [extended_table])
        extend_table.assert_awaited_once_with(
            client,
            payer,
            table_address,
            [new_account],
        )
        self.assertIn(f"BOT_ALT_ADDRESS='{table_address}'", env_contents)

    def test_prepare_simulation_params_manages_accounts_from_compiled_route(self):
        payer = Keypair()
        client = SimpleNamespace(
            close=AsyncMock(),
            get_token_account_balance=AsyncMock(
                return_value=SimpleNamespace(
                    value=SimpleNamespace(amount="1000"),
                )
            ),
        )
        mint = Pubkey.new_unique()
        route_account = Pubkey.new_unique()
        program_id = Pubkey.new_unique()
        instruction = Instruction(
            program_id,
            b"",
            [
                AccountMeta(route_account, False, True),
                AccountMeta(route_account, False, False),
                AccountMeta(payer.pubkey(), True, False),
            ],
        )
        hop = SwapHop(
            "test",
            Pubkey.new_unique(),
            WRAPPED_SOL_MINT,
            mint,
            100,
            90,
            {},
        )
        call_order = []
        accounts_by_mint = {
            WRAPPED_SOL_MINT: Pubkey.new_unique(),
            mint: Pubkey.new_unique(),
        }

        class KeypairFactory:
            @staticmethod
            def from_base58_string(private_key):
                self.assertEqual(private_key, "not-used")
                return payer

        def compile_route(owner, hops, mint_to_ata, min_final_wsol_out):
            self.assertEqual(owner, payer.pubkey())
            self.assertEqual(hops, [hop])
            self.assertEqual(mint_to_ata, accounts_by_mint)
            self.assertEqual(min_final_wsol_out, 1)
            call_order.append("compile")
            return [instruction]

        async def manage_lookup_tables(*args):
            call_order.append("manage")
            self.assertEqual(args[0], client)
            self.assertEqual(args[1], payer)
            self.assertEqual(args[2], alt_addresses)
            self.assertEqual(args[3], [route_account])
            return []

        alt_addresses = []
        with (
            patch.object(init_setup, "AsyncClient", return_value=client),
            patch.object(init_setup, "Keypair", KeypairFactory),
            patch.object(
                init_setup,
                "ensure_mint_atas",
                new=AsyncMock(return_value=accounts_by_mint),
            ),
            patch.object(init_setup, "compile_route_instructions", new=compile_route),
            patch.object(
                init_setup,
                "ensure_lookup_tables",
                new=manage_lookup_tables,
            ),
        ):
            params = async_to_sync(init_setup.prepare_simulation_params)(
                rpc_url="https://rpc.invalid",
                private_key_base58="not-used",
                alt_addresses=alt_addresses,
                swap_hops=[hop],
            )

        self.assertEqual(call_order, ["compile", "manage"])
        self.assertEqual(params["instructions"][-1], instruction)

    def test_deactivates_waits_and_closes_configured_table(self):
        payer = Keypair()
        address = Pubkey.new_unique()
        alt_addresses = [str(address)]
        active_state = SimpleNamespace(
            meta=SimpleNamespace(
                authority=payer.pubkey(),
                deactivation_slot=lookup_tables.U64_MAX,
            )
        )
        deactivated_meta = SimpleNamespace(
            authority=payer.pubkey(),
            deactivation_slot=123,
            status=Mock(
                side_effect=[
                    LookupTableStatusDeactivating(remaining_blocks=5),
                    LookupTableStatusFieldless.Deactivated,
                ]
            ),
        )
        deactivated_state = SimpleNamespace(meta=deactivated_meta)

        class FakeAddressLookupTable:
            states = [
                active_state,
                deactivated_state,
                deactivated_state,
                deactivated_state,
            ]

            @classmethod
            def deserialize(cls, _data):
                return cls.states.pop(0)

        class FakeKeypair:
            @staticmethod
            def from_base58_string(_private_key):
                return payer

        class FakeSlotHashes:
            @staticmethod
            def from_bytes(_data):
                return object()

        account = SimpleNamespace(
            owner=ADDRESS_LOOKUP_TABLE_ID,
            data=b"mock-alt-state",
            lamports=2_039_280,
        )
        slot_hashes_account = SimpleNamespace(data=b"mock-slot-hashes")

        async def get_account_info(pubkey, **_kwargs):
            if pubkey == lookup_tables.SLOT_HASHES:
                return SimpleNamespace(value=slot_hashes_account)
            return SimpleNamespace(value=account)

        client = SimpleNamespace(
            close=AsyncMock(),
            get_account_info=AsyncMock(side_effect=get_account_info),
            get_slot=AsyncMock(return_value=SimpleNamespace(value=200)),
        )
        send_instruction = AsyncMock(return_value=150)
        persist_addresses = Mock()

        with (
            patch.object(lookup_tables, "AsyncClient", return_value=client),
            patch.object(lookup_tables, "Keypair", FakeKeypair),
            patch.object(lookup_tables, "AddressLookupTable", FakeAddressLookupTable),
            patch.object(lookup_tables, "SlotHashes", FakeSlotHashes),
            patch.object(
                lookup_tables,
                "_send_alt_instruction",
                new=send_instruction,
            ),
            patch.object(
                lookup_tables,
                "_write_alt_addresses",
                new=persist_addresses,
            ),
            patch.object(lookup_tables.asyncio, "sleep", new=AsyncMock()) as sleep,
        ):
            result = async_to_sync(lookup_tables.close_lookup_tables)(
                rpc_url="https://rpc.invalid",
                private_key_base58="not-used",
                alt_addresses=alt_addresses,
            )

        self.assertEqual(
            result,
            {
                "closed": 1,
                "already_closed": 0,
                "rent_reclaimed_lamports": 2_039_280,
            },
        )
        self.assertEqual(alt_addresses, [])
        self.assertEqual(
            [
                call.args[2].data
                for call in send_instruction.await_args_list
            ],
            [struct.pack("<I", 3), struct.pack("<I", 4)],
        )
        sleep.assert_awaited_once_with(5)
        persist_addresses.assert_called_once_with([])
        client.close.assert_awaited_once()
