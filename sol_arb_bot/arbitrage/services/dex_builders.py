import struct
from dataclasses import dataclass

from solders.instruction import AccountMeta, Instruction
from solders.pubkey import Pubkey
from spl.token.constants import TOKEN_PROGRAM_ID, WRAPPED_SOL_MINT

METEORA_DLMM_PROGRAM_ID = Pubkey.from_string(
    "LBUZKhRxPF3XUpBCjp4YzTKgLccjZhTSDM9YuVaPwxo"
)
ORCA_WHIRLPOOL_PROGRAM_ID = Pubkey.from_string(
    "whirLbMiicVdio4qvUfM5KAg6Ct8VwpYzGff3uctyCc"
)
RAYDIUM_CLMM_PROGRAM_ID = Pubkey.from_string(
    "CAMMCzo5YL8w4VFF8KVHrK22GGUsp5VTaW7grrKgrWqK"
)
RAYDIUM_AMM_V4_PROGRAM_ID = Pubkey.from_string(
    "675kPX9MHTjS2zt1qfr1NYHuzeLXfQM9H24wFSUt1Mp8"
)
RAYDIUM_AMM_V4_AUTHORITY = Pubkey.from_string(
    "5Q544fKrFoe6tsEbD7S8EmxGTJYAKtTVhAW5Q5pge4j1"
)
RAYDIUM_CPMM_PROGRAM_ID = Pubkey.from_string(
    "CPMMoo8L3F4NbTegBCKVNunggL7H1ZpdTHKxQB5qKP1C"
)
RAYDIUM_CPMM_AUTHORITY = Pubkey.find_program_address(
    [b"vault_and_lp_mint_auth_seed"], RAYDIUM_CPMM_PROGRAM_ID
)[0]


@dataclass
class SwapHop:
    dex: str  # "meteora", "orca", "raydium_clmm", "raydium_amm_v4", or "raydium_cpmm"
    pool_address: Pubkey
    mint_in: Pubkey
    mint_out: Pubkey
    quoted_amount_in: int
    quoted_amount_out: int
    pool_accounts: dict  # Pre-fetched vaults, tick/bin arrays, oracles, or configs


def normalize_raydium_dex(pooltype: list[str]) -> str:
    """Maps Raydium API `pooltype` list to the internal SwapHop.dex identifier."""
    types = set(pooltype)
    if "Clmm" in types:
        return "raydium_clmm"
    if "Cpmm" in types:
        return "raydium_cpmm"
    if "Amm" in types:
        return "raydium_amm_v4"
    raise ValueError(f"Unsupported Raydium pooltype: {pooltype}")


def build_meteora_dlmm_swap_ix(
    owner: Pubkey,
    hop: SwapHop,
    user_token_in: Pubkey,
    user_token_out: Pubkey,
    min_amount_out: int,
) -> Instruction:
    # Anchor discriminator for Meteora DLMM `swap`: sha256("global:swap")[:8]
    discriminator = bytes.fromhex("f8c69e91e17587c8")
    data = discriminator + struct.pack("<QQ", hop.quoted_amount_in, min_amount_out)

    p = hop.pool_accounts
    metas = [
        AccountMeta(hop.pool_address, is_signer=False, is_writable=True),
        AccountMeta(
            p["bin_array_bitmap_ext"],
            is_signer=False,
            is_writable=False,
        ),
        AccountMeta(p["reserve_x"], is_signer=False, is_writable=True),
        AccountMeta(p["reserve_y"], is_signer=False, is_writable=True),
        AccountMeta(user_token_in, is_signer=False, is_writable=True),
        AccountMeta(user_token_out, is_signer=False, is_writable=True),
        AccountMeta(p["token_x_mint"], is_signer=False, is_writable=False),
        AccountMeta(p["token_y_mint"], is_signer=False, is_writable=False),
        AccountMeta(p["oracle"], is_signer=False, is_writable=True),
        # Anchor optional accounts must retain their positional slot. The program
        # ID is the standard sentinel when no host-fee account is supplied.
        AccountMeta(
            p.get("host_fee_in") or METEORA_DLMM_PROGRAM_ID,
            is_signer=False,
            is_writable=True,
        ),
        AccountMeta(owner, is_signer=True, is_writable=False),
        AccountMeta(
            p.get("token_x_program", TOKEN_PROGRAM_ID),
            is_signer=False,
            is_writable=False,
        ),
        AccountMeta(
            p.get("token_y_program", TOKEN_PROGRAM_ID),
            is_signer=False,
            is_writable=False,
        ),
        AccountMeta(p["event_authority"], is_signer=False, is_writable=False),
        AccountMeta(METEORA_DLMM_PROGRAM_ID, is_signer=False, is_writable=False),
        *[AccountMeta(ba, is_signer=False, is_writable=True) for ba in p["bin_arrays"]],
    ]
    return Instruction(METEORA_DLMM_PROGRAM_ID, data, metas)


def build_orca_whirlpool_swap_ix(
    owner: Pubkey,
    hop: SwapHop,
    user_token_in: Pubkey,
    user_token_out: Pubkey,
    min_amount_out: int,
) -> Instruction:
    """Builds swap instruction for both Orca Whirlpools and Orca Splash Pools."""
    # Anchor discriminator for Orca Whirlpool `swap`: sha256("global:swap")[:8]
    discriminator = bytes.fromhex("f8c69e91e17587c8")
    p = hop.pool_accounts
    a_to_b = p["a_to_b"]
    sqrt_price_limit = 4295048016 if a_to_b else 79226673515401279992447579055

    low = sqrt_price_limit & ((1 << 64) - 1)
    high = sqrt_price_limit >> 64
    data = discriminator + struct.pack(
        "<QQQQ??",
        hop.quoted_amount_in,
        min_amount_out,
        low,
        high,
        True,
        a_to_b,
    )

    owner_ata_a = user_token_in if a_to_b else user_token_out
    owner_ata_b = user_token_out if a_to_b else user_token_in

    metas = [
        AccountMeta(TOKEN_PROGRAM_ID, is_signer=False, is_writable=False),
        AccountMeta(owner, is_signer=True, is_writable=False),
        AccountMeta(hop.pool_address, is_signer=False, is_writable=True),
        AccountMeta(owner_ata_a, is_signer=False, is_writable=True),
        AccountMeta(p["token_vault_a"], is_signer=False, is_writable=True),
        AccountMeta(owner_ata_b, is_signer=False, is_writable=True),
        AccountMeta(p["token_vault_b"], is_signer=False, is_writable=True),
        AccountMeta(p["tick_array_0"], is_signer=False, is_writable=True),
        AccountMeta(p["tick_array_1"], is_signer=False, is_writable=True),
        AccountMeta(p["tick_array_2"], is_signer=False, is_writable=True),
        AccountMeta(p["oracle"], is_signer=False, is_writable=False),
    ]
    return Instruction(ORCA_WHIRLPOOL_PROGRAM_ID, data, metas)


def build_raydium_clmm_swap_ix(
    owner: Pubkey,
    hop: SwapHop,
    user_token_in: Pubkey,
    user_token_out: Pubkey,
    min_amount_out: int,
) -> Instruction:
    """Builds swap_v2 instruction for all Raydium CLMM subtypes (Clmm, Stables, RWA, LSTs)."""
    # Anchor discriminator for Raydium CLMM `swap_v2`: sha256("global:swap_v2")[:8]
    discriminator = bytes.fromhex("2b04ed0b1ac91e62")
    p = hop.pool_accounts
    data = discriminator + struct.pack(
        "<QQQQ?", hop.quoted_amount_in, min_amount_out, 0, 0, True
    )

    metas = [
        AccountMeta(owner, is_signer=True, is_writable=False),
        AccountMeta(p["amm_config"], is_signer=False, is_writable=False),
        AccountMeta(hop.pool_address, is_signer=False, is_writable=True),
        AccountMeta(user_token_in, is_signer=False, is_writable=True),
        AccountMeta(user_token_out, is_signer=False, is_writable=True),
        AccountMeta(p["input_vault"], is_signer=False, is_writable=True),
        AccountMeta(p["output_vault"], is_signer=False, is_writable=True),
        AccountMeta(p["observation_state"], is_signer=False, is_writable=True),
        AccountMeta(TOKEN_PROGRAM_ID, is_signer=False, is_writable=False),
        AccountMeta(p["token_2022_program"], is_signer=False, is_writable=False),
        AccountMeta(p["memo_program"], is_signer=False, is_writable=False),
        AccountMeta(hop.mint_in, is_signer=False, is_writable=False),
        AccountMeta(hop.mint_out, is_signer=False, is_writable=False),
        *(
            [
                AccountMeta(
                    p["tick_array_bitmap_extension"],
                    is_signer=False,
                    is_writable=True,
                )
            ]
            if p.get("tick_array_bitmap_extension") is not None
            else []
        ),
        *[
            AccountMeta(ta, is_signer=False, is_writable=True)
            for ta in p["tick_arrays"]
        ],
    ]
    return Instruction(RAYDIUM_CLMM_PROGRAM_ID, data, metas)


def build_raydium_amm_v4_swap_ix(
    owner: Pubkey,
    hop: SwapHop,
    user_token_in: Pubkey,
    user_token_out: Pubkey,
    min_amount_out: int,
) -> Instruction:
    """Builds SwapBaseIn (ix = 9) for Raydium AMM v4 (`["Amm", "OpenBookMarket"]`)."""
    # Non-Anchor program: 1-byte enum (9 = SwapBaseIn) + amount_in (u64) + min_amount_out (u64)
    data = struct.pack("<BQQ", 9, hop.quoted_amount_in, min_amount_out)
    p = hop.pool_accounts

    # Do not fabricate OpenBook accounts. Raydium AMM v4 still expects the
    # complete 18-account layout; placeholder pubkeys can produce failed swaps.
    required_accounts = (
        "open_orders",
        "target_orders",
        "pool_coin_token_account",
        "pool_pc_token_account",
        "serum_program",
        "serum_market",
        "serum_bids",
        "serum_asks",
        "serum_event_queue",
        "serum_coin_vault",
        "serum_pc_vault",
        "serum_vault_signer",
    )
    missing = [key for key in required_accounts if key not in p]
    if missing:
        raise ValueError("Missing Raydium AMM v4 pool_accounts: " + ", ".join(missing))

    metas = [
        AccountMeta(TOKEN_PROGRAM_ID, is_signer=False, is_writable=False),
        AccountMeta(hop.pool_address, is_signer=False, is_writable=True),
        AccountMeta(RAYDIUM_AMM_V4_AUTHORITY, is_signer=False, is_writable=False),
        AccountMeta(p["open_orders"], is_signer=False, is_writable=True),
        AccountMeta(p["target_orders"], is_signer=False, is_writable=True),
        AccountMeta(p["pool_coin_token_account"], is_signer=False, is_writable=True),
        AccountMeta(p["pool_pc_token_account"], is_signer=False, is_writable=True),
        AccountMeta(p["serum_program"], is_signer=False, is_writable=False),
        AccountMeta(p["serum_market"], is_signer=False, is_writable=True),
        AccountMeta(p["serum_bids"], is_signer=False, is_writable=True),
        AccountMeta(p["serum_asks"], is_signer=False, is_writable=True),
        AccountMeta(p["serum_event_queue"], is_signer=False, is_writable=True),
        AccountMeta(p["serum_coin_vault"], is_signer=False, is_writable=True),
        AccountMeta(p["serum_pc_vault"], is_signer=False, is_writable=True),
        AccountMeta(p["serum_vault_signer"], is_signer=False, is_writable=False),
        AccountMeta(user_token_in, is_signer=False, is_writable=True),
        AccountMeta(user_token_out, is_signer=False, is_writable=True),
        AccountMeta(owner, is_signer=True, is_writable=False),
    ]
    return Instruction(RAYDIUM_AMM_V4_PROGRAM_ID, data, metas)


def build_raydium_cpmm_swap_ix(
    owner: Pubkey,
    hop: SwapHop,
    user_token_in: Pubkey,
    user_token_out: Pubkey,
    min_amount_out: int,
) -> Instruction:
    # Anchor discriminator for `swap_base_input`: sha256("global:swap_base_input")[:8]
    discriminator = bytes.fromhex("8fbe5adac41e33de")
    data = discriminator + struct.pack("<QQ", hop.quoted_amount_in, min_amount_out)
    p = hop.pool_accounts

    metas = [
        AccountMeta(owner, is_signer=True, is_writable=False),
        AccountMeta(RAYDIUM_CPMM_AUTHORITY, is_signer=False, is_writable=False),
        AccountMeta(p["amm_config"], is_signer=False, is_writable=False),
        AccountMeta(hop.pool_address, is_signer=False, is_writable=True),
        AccountMeta(user_token_in, is_signer=False, is_writable=True),
        AccountMeta(user_token_out, is_signer=False, is_writable=True),
        AccountMeta(p["input_vault"], is_signer=False, is_writable=True),
        AccountMeta(p["output_vault"], is_signer=False, is_writable=True),
        AccountMeta(
            p.get("input_token_program", TOKEN_PROGRAM_ID),
            is_signer=False,
            is_writable=False,
        ),
        AccountMeta(
            p.get("output_token_program", TOKEN_PROGRAM_ID),
            is_signer=False,
            is_writable=False,
        ),
        AccountMeta(hop.mint_in, is_signer=False, is_writable=False),
        AccountMeta(hop.mint_out, is_signer=False, is_writable=False),
        AccountMeta(p["observation_state"], is_signer=False, is_writable=True),
    ]
    return Instruction(RAYDIUM_CPMM_PROGRAM_ID, data, metas)


def compile_route_instructions(
    owner: Pubkey,
    hops: list[SwapHop],
    mint_to_ata: dict[Pubkey, Pubkey],
    min_final_wsol_out: int,
) -> list[Instruction]:
    if not hops:
        raise ValueError("A swap route must contain at least one hop.")
    if hops[0].mint_in != WRAPPED_SOL_MINT:
        raise ValueError("A swap route must start with wSOL.")
    if hops[-1].mint_out != WRAPPED_SOL_MINT:
        raise ValueError("A swap route must end with wSOL.")

    for idx, hop in enumerate(hops):
        if hop.quoted_amount_in <= 0:
            raise ValueError(f"Hop {idx + 1} must have a positive quoted_amount_in.")
        if hop.quoted_amount_in >= 1 << 64:
            raise ValueError(f"Hop {idx + 1} quoted_amount_in exceeds u64.")
        if hop.quoted_amount_out < 0 or hop.quoted_amount_out >= 1 << 64:
            raise ValueError(f"Hop {idx + 1} quoted_amount_out is outside u64.")
        if idx > 0 and hops[idx - 1].mint_out != hop.mint_in:
            raise ValueError(
                f"Route is disconnected between hops {idx} and {idx + 1}: "
                "the previous output mint must equal the next input mint."
            )
        if idx < len(hops) - 1:
            next_hop = hops[idx + 1]
            if hop.quoted_amount_out < next_hop.quoted_amount_in:
                raise ValueError(f"Hop {idx + 1} output is below next hop input.")

    if min_final_wsol_out < 0 or min_final_wsol_out >= 1 << 64:
        raise ValueError("min_final_wsol_out must be a valid u64 value.")
    if min_final_wsol_out > hops[-1].quoted_amount_out:
        raise ValueError("min_final_wsol_out exceeds the final hop's quoted output.")

    ixs = []
    for idx, hop in enumerate(hops):
        if hop.mint_in not in mint_to_ata or hop.mint_out not in mint_to_ata:
            raise ValueError(
                f"Token accounts are missing for hop {idx + 1} ({hop.dex})."
            )
        is_last_hop = idx == len(hops) - 1
        user_in = mint_to_ata[hop.mint_in]
        user_out = mint_to_ata[hop.mint_out]
        # Ensure each intermediate hop produces enough tokens for the exact input
        # amount consumed by the next hop. The final hop enforces the caller's
        # overall wSOL slippage floor.
        min_out = min_final_wsol_out if is_last_hop else hops[idx + 1].quoted_amount_in

        if hop.dex == "meteora":
            ixs.append(
                build_meteora_dlmm_swap_ix(owner, hop, user_in, user_out, min_out)
            )
        elif hop.dex == "orca":
            ixs.append(
                build_orca_whirlpool_swap_ix(owner, hop, user_in, user_out, min_out)
            )
        elif hop.dex in ("raydium", "raydium_clmm"):
            ixs.append(
                build_raydium_clmm_swap_ix(owner, hop, user_in, user_out, min_out)
            )
        elif hop.dex == "raydium_amm_v4":
            ixs.append(
                build_raydium_amm_v4_swap_ix(owner, hop, user_in, user_out, min_out)
            )
        elif hop.dex == "raydium_cpmm":
            ixs.append(
                build_raydium_cpmm_swap_ix(owner, hop, user_in, user_out, min_out)
            )
        else:
            raise ValueError(f"Unsupported DEX: {hop.dex}")

    return ixs
