import struct

from django.test import SimpleTestCase
from solders.keypair import Keypair
from solders.pubkey import Pubkey
from spl.token.constants import TOKEN_2022_PROGRAM_ID, TOKEN_PROGRAM_ID, WRAPPED_SOL_MINT

from .services.dex_builders import (
    METEORA_MEMO_PROGRAM_ID,
    SwapHop,
    build_meteora_dlmm_swap_ix,
)


class MeteoraSwap2InstructionTests(SimpleTestCase):
    def test_builds_swap2_with_token_programs_and_empty_remaining_accounts(self):
        owner = Keypair().pubkey()
        pool = Pubkey.new_unique()
        reserve_x = Pubkey.new_unique()
        reserve_y = Pubkey.new_unique()
        mint_x = Pubkey.new_unique()
        mint_y = Pubkey.new_unique()
        oracle = Pubkey.new_unique()
        event_authority = Pubkey.new_unique()
        bin_array = Pubkey.new_unique()
        bitmap = Pubkey.new_unique()
        token_in = Pubkey.new_unique()
        token_out = Pubkey.new_unique()
        hop = SwapHop(
            "meteora",
            pool,
            WRAPPED_SOL_MINT,
            mint_y,
            100,
            90,
            {
                "bin_array_bitmap_ext": str(bitmap),
                "bin_array_bitmap_ext_writable": False,
                "reserve_x": str(reserve_x),
                "reserve_y": str(reserve_y),
                "token_x_mint": str(mint_x),
                "token_y_mint": str(mint_y),
                "token_x_program": str(TOKEN_2022_PROGRAM_ID),
                "token_y_program": str(TOKEN_PROGRAM_ID),
                "oracle": str(oracle),
                "event_authority": str(event_authority),
                "bin_arrays": [str(bin_array)],
            },
        )

        instruction = build_meteora_dlmm_swap_ix(
            owner,
            hop,
            token_in,
            token_out,
            80,
        )

        self.assertEqual(instruction.data[:8], bytes.fromhex("414b3f4ceb5b5b88"))
        self.assertEqual(
            instruction.data[8:],
            struct.pack("<QQI", 100, 80, 0),
        )
        self.assertEqual(instruction.accounts[11].pubkey, TOKEN_2022_PROGRAM_ID)
        self.assertEqual(instruction.accounts[12].pubkey, TOKEN_PROGRAM_ID)
        self.assertEqual(instruction.accounts[13].pubkey, METEORA_MEMO_PROGRAM_ID)
        self.assertEqual(instruction.accounts[14].pubkey, event_authority)
        self.assertEqual(instruction.accounts[15].pubkey, instruction.program_id)
        self.assertEqual(instruction.accounts[-1].pubkey, bin_array)
