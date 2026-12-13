import base64
import struct
from contextlib import redirect_stdout
from io import StringIO
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from asgiref.sync import async_to_sync
from django.test import TestCase
import httpx
from solders.hash import Hash
from solders.keypair import Keypair
from solders.pubkey import Pubkey
from spl.token.constants import (
    TOKEN_2022_PROGRAM_ID,
    TOKEN_PROGRAM_ID,
    WRAPPED_SOL_MINT,
)

from arbitrage.management.commands.simulate_execute_bot import Command
from arbitrage.quote_accounts.examples.get_swaphop import (
    QuoteLiquidityError,
    get_quote,
)
from .services.dex_builders import (
    SwapHop,
    build_meteora_dlmm_swap_ix,
    build_orca_whirlpool_swap_ix,
    build_raydium_amm_v4_swap_ix,
    build_raydium_clmm_swap_ix,
    build_raydium_cpmm_swap_ix,
    compile_route_instructions,
)
from .services.init_setup import (
    _associated_token_address,
    load_wallet_and_atas,
)
from .services.jito_bundle import close_empty_token_account_instructions


class QuoteLiquidityHandlingTests(TestCase):
    def fake_http_client(self, response):
        class FakeHttpClient:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def post(self, *_args, **_kwargs):
                return response

        return FakeHttpClient()

    def test_meteora_liquidity_422_becomes_a_specific_route_skip_error(self):
        response = httpx.Response(
            422,
            json={
                "success": False,
                "dex": "meteora",
                "error": "Insufficient liquidity in binArrays for swapQuote",
            },
            request=httpx.Request("POST", "http://localhost/api/v1/quote"),
        )

        with (
            patch.dict("os.environ", {"DJANGO_API_KEY": "x" * 32}),
            patch(
                "arbitrage.quote_accounts.examples.get_swaphop.httpx.Client",
                return_value=self.fake_http_client(response),
            ),
        ):
            with self.assertRaisesRegex(
                QuoteLiquidityError,
                "meteora pool test-pool has no liquidity for this swap direction",
            ):
                get_quote("meteora", "test-pool", 1_000_000, "mint-in", "mint-out")

    def test_quote_timeout_retries_once_then_raises(self):
        call_count = 0

        class TimeoutHttpClient:
            def __init__(self, *args, **kwargs):
                self.timeout = kwargs["timeout"]

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def post(self, *_args, **_kwargs):
                nonlocal call_count
                call_count += 1
                raise httpx.ReadTimeout("timed out")

        with (
            patch.dict("os.environ", {"DJANGO_API_KEY": "x" * 32}),
            patch(
                "arbitrage.quote_accounts.examples.get_swaphop.httpx.Client",
                TimeoutHttpClient,
            ),
        ):
            with self.assertRaisesRegex(RuntimeError, "after 2 attempts"):
                get_quote("meteora", "test-pool", 1_000_000, "mint-in", "mint-out")

        self.assertEqual(call_count, 2)

    def test_bot_skips_illiquid_route_and_attempts_the_next_route(self):
        stdout = StringIO()
        stderr = StringIO()
        command = Command(stdout=stdout, stderr=stderr)
        routes = [{"name": "illiquid"}, {"name": "next"}]
        attempted_routes = []

        def route_hops(route):
            attempted_routes.append(route["name"])
            if route["name"] == "illiquid":
                raise QuoteLiquidityError(
                    "meteora",
                    "pool-address",
                    "Insufficient liquidity in binArrays for swapQuote",
                )
            return []

        with (
            patch(
                "arbitrage.management.commands.simulate_execute_bot._find_candidate_routes",
                new=AsyncMock(return_value=routes),
            ),
            patch(
                "arbitrage.management.commands.simulate_execute_bot._route_swap_hops",
                side_effect=route_hops,
            ),
        ):
            async_to_sync(command._run)(
                rpc_url="",
                private_key="",
                alt_addresses=[],
                once=True,
                interval=1,
                limit=2,
                trade_size_lamports=1,
                quote_service_url="",
                live_enabled=False,
                min_net_profit_lamports=0,
                tip_share_bps=0,
                max_tip_lamports=1_000,
            )

        self.assertEqual(attempted_routes, ["illiquid", "next"])
        self.assertIn("Skipping route 1/2", stderr.getvalue())
        self.assertIn("Insufficient liquidity in binArrays", stderr.getvalue())


class WalletTokenAccountTests(TestCase):
    def test_creates_missing_non_wsol_accounts_as_swap_setup_instructions(self):
        payer = Keypair()
        owner = payer.pubkey()
        mint = Pubkey.new_unique()
        account_data = bytearray(72)
        account_data[64:72] = (123).to_bytes(8, "little")
        for token_program_id in (TOKEN_PROGRAM_ID, TOKEN_2022_PROGRAM_ID):
            with self.subTest(token_program_id=token_program_id):
                client = SimpleNamespace(
                    get_account_info=AsyncMock(
                        side_effect=[
                            SimpleNamespace(
                                value=SimpleNamespace(data=bytes(account_data))
                            ),
                            SimpleNamespace(
                                value=SimpleNamespace(owner=token_program_id)
                            ),
                            SimpleNamespace(value=None),
                        ]
                    ),
                    get_latest_blockhash=AsyncMock(
                        return_value=SimpleNamespace(
                            value=SimpleNamespace(blockhash=Hash.default())
                        )
                    ),
                    simulate_transaction=AsyncMock(
                        return_value=SimpleNamespace(
                            value=SimpleNamespace(
                                err=None,
                                return_data=SimpleNamespace(
                                    program_id=token_program_id,
                                    data=(200).to_bytes(8, "little"),
                                ),
                            )
                        )
                    ),
                    get_minimum_balance_for_rent_exemption=AsyncMock(
                        return_value=SimpleNamespace(value=2_000_000)
                    ),
                    get_balance=AsyncMock(
                        return_value=SimpleNamespace(value=50_000_000)
                    ),
                )

                with redirect_stdout(StringIO()) as terminal:
                    (
                        wsol_ata,
                        mint_to_ata,
                        initial_wsol_lamports,
                        setup_instructions,
                        closeable_accounts,
                    ) = async_to_sync(load_wallet_and_atas)(
                        client,
                        owner,
                        payer,
                        [mint],
                    )

                expected_ata = _associated_token_address(
                    owner,
                    mint,
                    token_program_id,
                )
                self.assertEqual(initial_wsol_lamports, 123)
                self.assertEqual(
                    mint_to_ata[WRAPPED_SOL_MINT],
                    wsol_ata,
                )
                self.assertEqual(mint_to_ata[mint], expected_ata)
                self.assertEqual(len(setup_instructions), 1)
                self.assertEqual(setup_instructions[0].accounts[1].pubkey, expected_ata)
                self.assertEqual(
                    closeable_accounts,
                    [(expected_ata, token_program_id)],
                )
                self.assertIn(
                    "rent-exempt minimum=2,000,000 lamports",
                    terminal.getvalue(),
                )
                self.assertIn(
                    "current wallet balance=50,000,000 lamports",
                    terminal.getvalue(),
                )
                client.get_minimum_balance_for_rent_exemption.assert_awaited_once_with(
                    165 if token_program_id == TOKEN_PROGRAM_ID else 200,
                    commitment="confirmed",
                )

    def test_creates_and_keeps_missing_wsol_account_then_requires_manual_funding(self):
        payer = Keypair()
        client = SimpleNamespace(
            get_account_info=AsyncMock(return_value=SimpleNamespace(value=None)),
            get_minimum_balance_for_rent_exemption=AsyncMock(
                return_value=SimpleNamespace(value=2_000_000)
            ),
            get_balance=AsyncMock(return_value=SimpleNamespace(value=50_000_000)),
            get_latest_blockhash=AsyncMock(
                return_value=SimpleNamespace(
                    value=SimpleNamespace(
                        blockhash=Hash.default(),
                        last_valid_block_height=10,
                    )
                )
            ),
            send_transaction=AsyncMock(
                return_value=SimpleNamespace(value=None)
            ),
            confirm_transaction=AsyncMock(
                return_value=SimpleNamespace(value=[SimpleNamespace(err=None)])
            ),
        )

        with self.assertRaisesRegex(ValueError, "Wrap/fund it"):
            async_to_sync(load_wallet_and_atas)(
                client,
                payer.pubkey(),
                payer,
                [],
            )

        client.send_transaction.assert_awaited_once()
        client.confirm_transaction.assert_awaited_once()

    def test_closes_only_non_wsol_accounts_empty_after_simulation(self):
        owner = Pubkey.new_unique()
        empty_ata = Pubkey.new_unique()
        funded_ata = Pubkey.new_unique()
        empty_data = bytearray(72)
        funded_data = bytearray(72)
        funded_data[64:72] = (1).to_bytes(8, "little")

        close_instructions = close_empty_token_account_instructions(
            owner,
            [
                (empty_ata, TOKEN_PROGRAM_ID),
                (funded_ata, TOKEN_PROGRAM_ID),
            ],
            [
                SimpleNamespace(data=bytes(empty_data)),
                SimpleNamespace(data=bytes(funded_data)),
            ],
        )

        self.assertEqual(len(close_instructions), 1)
        self.assertEqual(close_instructions[0].program_id, TOKEN_PROGRAM_ID)


class CompileRouteInstructionsTests(TestCase):
    def make_hops(self, first_amount_out=50, final_amount_out=100):
        middle_mint = Pubkey.new_unique()
        return [
            SwapHop(
                "meteora",
                Pubkey.new_unique(),
                WRAPPED_SOL_MINT,
                middle_mint,
                100,
                first_amount_out,
                {},
            ),
            SwapHop(
                "meteora",
                Pubkey.new_unique(),
                middle_mint,
                WRAPPED_SOL_MINT,
                50,
                final_amount_out,
                {},
            ),
        ]

    def test_rejects_intermediate_output_below_next_input(self):
        with self.assertRaises(ValueError):
            compile_route_instructions(
                Pubkey.new_unique(),
                self.make_hops(first_amount_out=49),
                {},
                90,
            )

    def test_rejects_final_minimum_above_final_quote(self):
        with self.assertRaisesRegex(
            ValueError, "exceeds the final hop's quoted output"
        ):
            compile_route_instructions(
                Pubkey.new_unique(),
                self.make_hops(final_amount_out=99),
                {},
                100,
            )

    def test_builds_orca_swap_v2_from_quote_accounts(self):
        owner = Keypair().pubkey()
        pool = Pubkey.new_unique()
        mint_a = Pubkey.new_unique()
        mint_b = Pubkey.new_unique()
        token_program_a = Pubkey.new_unique()
        token_program_b = Pubkey.new_unique()
        memo_program = Pubkey.new_unique()
        vault_a = Pubkey.new_unique()
        vault_b = Pubkey.new_unique()
        tick_arrays = [Pubkey.new_unique() for _ in range(5)]
        oracle = Pubkey.new_unique()
        user_token_in = Pubkey.new_unique()
        user_token_out = Pubkey.new_unique()
        v2_tail = bytes((1, 1, 0, 0, 0, 6, 2))
        quote_data = (
            bytes.fromhex("2b04ed0b1ac91e62")
            + struct.pack("<QQQQ??", 100, 90, 0, 0, True, True)
            + v2_tail
        )
        hop = SwapHop(
            "orca",
            pool,
            mint_a,
            mint_b,
            100,
            90,
            {
                "a_to_b": True,
                "token_program_a": str(token_program_a),
                "token_program_b": str(token_program_b),
                "memo_program": str(memo_program),
                "token_mint_a": str(mint_a),
                "token_mint_b": str(mint_b),
                "token_vault_a": str(vault_a),
                "token_vault_b": str(vault_b),
                "tick_array_0": str(tick_arrays[0]),
                "tick_array_1": str(tick_arrays[1]),
                "tick_array_2": str(tick_arrays[2]),
                "oracle": str(oracle),
                "remaining_tick_arrays": [str(key) for key in tick_arrays[3:]],
                "swap_v2_data": base64.b64encode(quote_data).decode("ascii"),
            },
        )

        instruction = build_orca_whirlpool_swap_ix(
            owner,
            hop,
            user_token_in,
            user_token_out,
            80,
        )

        self.assertEqual(len(instruction.accounts), 17)
        self.assertEqual(instruction.accounts[0].pubkey, token_program_a)
        self.assertEqual(instruction.accounts[1].pubkey, token_program_b)
        self.assertEqual(instruction.accounts[2].pubkey, memo_program)
        self.assertEqual(instruction.accounts[3].pubkey, owner)
        self.assertEqual(instruction.accounts[4].pubkey, pool)
        self.assertEqual(instruction.accounts[5].pubkey, mint_a)
        self.assertEqual(instruction.accounts[6].pubkey, mint_b)
        self.assertEqual(instruction.accounts[7].pubkey, user_token_in)
        self.assertEqual(instruction.accounts[8].pubkey, vault_a)
        self.assertEqual(instruction.accounts[9].pubkey, user_token_out)
        self.assertEqual(instruction.accounts[10].pubkey, vault_b)
        self.assertEqual(instruction.accounts[11].pubkey, tick_arrays[0])
        self.assertEqual(instruction.accounts[14].pubkey, oracle)
        self.assertEqual(instruction.accounts[15].pubkey, tick_arrays[3])
        self.assertEqual(instruction.accounts[16].pubkey, tick_arrays[4])
        self.assertEqual(int.from_bytes(instruction.data[8:16], "little"), 100)
        self.assertEqual(int.from_bytes(instruction.data[16:24], "little"), 80)
        self.assertEqual(instruction.data[24:], quote_data[24:])

    def test_meteora_builder_accepts_json_public_keys_and_bitmap_flag(self):
        owner = Keypair().pubkey()
        pool = Pubkey.new_unique()
        user_token_in = Pubkey.new_unique()
        user_token_out = Pubkey.new_unique()
        bitmap = Pubkey.new_unique()
        reserve_x = Pubkey.new_unique()
        reserve_y = Pubkey.new_unique()
        oracle = Pubkey.new_unique()
        mint_x = Pubkey.new_unique()
        mint_y = Pubkey.new_unique()
        bin_array = Pubkey.new_unique()
        hop = SwapHop(
            "meteora",
            pool,
            WRAPPED_SOL_MINT,
            Pubkey.new_unique(),
            100,
            90,
            {
                "bin_array_bitmap_ext": str(bitmap),
                "bin_array_bitmap_ext_writable": False,
                "reserve_x": str(reserve_x),
                "reserve_y": str(reserve_y),
                "token_x_mint": str(mint_x),
                "token_y_mint": str(mint_y),
                "oracle": str(oracle),
                "event_authority": str(Pubkey.new_unique()),
                "bin_arrays": [str(bin_array)],
            },
        )

        instruction = build_meteora_dlmm_swap_ix(
            owner,
            hop,
            user_token_in,
            user_token_out,
            80,
        )

        self.assertEqual(instruction.accounts[1].pubkey, bitmap)
        self.assertFalse(instruction.accounts[1].is_writable)
        self.assertEqual(instruction.accounts[2].pubkey, reserve_x)
        self.assertEqual(instruction.accounts[-1].pubkey, bin_array)

    def test_raydium_builders_accept_json_public_keys(self):
        owner = Keypair().pubkey()
        pool = Pubkey.new_unique()
        mint_in = Pubkey.new_unique()
        mint_out = Pubkey.new_unique()
        user_token_in = Pubkey.new_unique()
        user_token_out = Pubkey.new_unique()
        values = {name: str(Pubkey.new_unique()) for name in (
            "config",
            "vault_a",
            "vault_b",
            "observation",
            "token_2022",
            "memo",
            "bitmap",
            "tick_a",
            "tick_b",
            "open_orders",
            "target_orders",
            "coin_vault",
            "pc_vault",
            "market_program",
            "market",
            "bids",
            "asks",
            "event_queue",
            "market_coin_vault",
            "market_pc_vault",
            "market_signer",
            "input_token_program",
            "output_token_program",
        )}

        clmm_hop = SwapHop(
            "raydium_clmm",
            pool,
            mint_in,
            mint_out,
            100,
            90,
            {
                "amm_config": values["config"],
                "input_vault": values["vault_a"],
                "output_vault": values["vault_b"],
                "observation_state": values["observation"],
                "token_2022_program": values["token_2022"],
                "memo_program": values["memo"],
                "tick_array_bitmap_extension": values["bitmap"],
                "tick_arrays": [values["tick_a"], values["tick_b"]],
            },
        )
        clmm_ix = build_raydium_clmm_swap_ix(
            owner, clmm_hop, user_token_in, user_token_out, 80
        )
        self.assertEqual(clmm_ix.accounts[1].pubkey, Pubkey.from_string(values["config"]))
        self.assertEqual(clmm_ix.accounts[5].pubkey, Pubkey.from_string(values["vault_a"]))
        self.assertEqual(clmm_ix.accounts[-1].pubkey, Pubkey.from_string(values["tick_b"]))

        cpmm_hop = SwapHop(
            "raydium_cpmm",
            pool,
            mint_in,
            mint_out,
            100,
            90,
            {
                "amm_config": values["config"],
                "input_vault": values["vault_a"],
                "output_vault": values["vault_b"],
                "observation_state": values["observation"],
                "input_token_program": values["input_token_program"],
                "output_token_program": values["output_token_program"],
            },
        )
        cpmm_ix = build_raydium_cpmm_swap_ix(
            owner, cpmm_hop, user_token_in, user_token_out, 80
        )
        self.assertEqual(cpmm_ix.accounts[2].pubkey, Pubkey.from_string(values["config"]))
        self.assertEqual(cpmm_ix.accounts[8].pubkey, Pubkey.from_string(values["input_token_program"]))
        self.assertEqual(cpmm_ix.accounts[12].pubkey, Pubkey.from_string(values["observation"]))

        amm_hop = SwapHop(
            "raydium_amm_v4",
            pool,
            mint_in,
            mint_out,
            100,
            90,
            {
                "open_orders": values["open_orders"],
                "target_orders": values["target_orders"],
                "pool_coin_token_account": values["coin_vault"],
                "pool_pc_token_account": values["pc_vault"],
                "serum_program": values["market_program"],
                "serum_market": values["market"],
                "serum_bids": values["bids"],
                "serum_asks": values["asks"],
                "serum_event_queue": values["event_queue"],
                "serum_coin_vault": values["market_coin_vault"],
                "serum_pc_vault": values["market_pc_vault"],
                "serum_vault_signer": values["market_signer"],
            },
        )
        amm_ix = build_raydium_amm_v4_swap_ix(
            owner, amm_hop, user_token_in, user_token_out, 80
        )
        self.assertEqual(len(amm_ix.accounts), 18)
        self.assertEqual(amm_ix.accounts[3].pubkey, Pubkey.from_string(values["open_orders"]))
        self.assertEqual(amm_ix.accounts[14].pubkey, Pubkey.from_string(values["market_signer"]))
