from django.test import TestCase
from solders.pubkey import Pubkey
from spl.token.constants import WRAPPED_SOL_MINT

from .services.dex_builders import SwapHop, compile_route_instructions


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
