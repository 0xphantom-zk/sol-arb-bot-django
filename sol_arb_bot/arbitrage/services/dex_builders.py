import base64
import binascii
import struct
from dataclasses import dataclass

from solders.instruction import AccountMeta, Instruction
from solders.pubkey import Pubkey
from spl.token.constants import TOKEN_PROGRAM_ID, WRAPPED_SOL_MINT

METEORA_DLMM_PROGRAM_ID = Pubkey.from_string(
    "LBUZKhRxPF3XUpBCjp4YzTKgLccjZhTSDM9YuVaPwxo"
)
METEORA_MEMO_PROGRAM_ID = Pubkey.from_string(
    "MemoSq4gqABAXKb96qnH8TysNcWxMyWCqXgDLGmfcHr"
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
    min_amount_out: int | None = None


def _pubkey(value, field: str) -> Pubkey:
    if isinstance(value, Pubkey):
        return value
    if not isinstance(value, str):
        raise ValueError(f"{field} must be a Solana public key string.")
    try:
        return Pubkey.from_string(value)
    except ValueError as exc:
        raise ValueError(f"{field} is not a valid Solana public key.") from exc


def _pool_account(pool_accounts: dict, key: str) -> Pubkey:
    return _pubkey(pool_accounts[key], f"pool_accounts.{key}")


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
    # swap2 supports Token-2022 and serializes an empty remaining-accounts list.
    discriminator = bytes.fromhex("414b3f4ceb5b5b88")
    data = discriminator + struct.pack(
        "<QQI",
        hop.quoted_amount_in,
        min_amount_out,
        0,
    )

    p = hop.pool_accounts
    metas = [
        AccountMeta(hop.pool_address, is_signer=False, is_writable=True),
        AccountMeta(
            _pool_account(p, "bin_array_bitmap_ext"),
            is_signer=False,
            is_writable=p.get("bin_array_bitmap_ext_writable", True),
        ),
        AccountMeta(_pool_account(p, "reserve_x"), is_signer=False, is_writable=True),
        AccountMeta(_pool_account(p, "reserve_y"), is_signer=False, is_writable=True),
        AccountMeta(user_token_in, is_signer=False, is_writable=True),
        AccountMeta(user_token_out, is_signer=False, is_writable=True),
        AccountMeta(
            _pool_account(p, "token_x_mint"), is_signer=False, is_writable=False
        ),
        AccountMeta(
            _pool_account(p, "token_y_mint"), is_signer=False, is_writable=False
        ),
        AccountMeta(_pool_account(p, "oracle"), is_signer=False, is_writable=True),
        # Anchor optional accounts must retain their positional slot. The program
        # ID is the standard sentinel when no host-fee account is supplied.
        AccountMeta(
            _pubkey(
                p.get("host_fee_in") or METEORA_DLMM_PROGRAM_ID,
                "pool_accounts.host_fee_in",
            ),
            is_signer=False,
            is_writable=True,
        ),
        AccountMeta(owner, is_signer=True, is_writable=False),
        AccountMeta(
            _pubkey(
                p.get("token_x_program", TOKEN_PROGRAM_ID),
                "pool_accounts.token_x_program",
            ),
            is_signer=False,
            is_writable=False,
        ),
        AccountMeta(
            _pubkey(
                p.get("token_y_program", TOKEN_PROGRAM_ID),
                "pool_accounts.token_y_program",
            ),
            is_signer=False,
            is_writable=False,
        ),
        AccountMeta(METEORA_MEMO_PROGRAM_ID, is_signer=False, is_writable=False),
        AccountMeta(
            _pool_account(p, "event_authority"), is_signer=False, is_writable=False
        ),
        AccountMeta(METEORA_DLMM_PROGRAM_ID, is_signer=False, is_writable=False),
        *[
            AccountMeta(
                _pubkey(ba, f"pool_accounts.bin_arrays[{idx}]"),
                is_signer=False,
                is_writable=True,
            )
            for idx, ba in enumerate(p["bin_arrays"])
        ],
    ]
    return Instruction(METEORA_DLMM_PROGRAM_ID, data, metas)


def build_orca_whirlpool_swap_ix(
    owner: Pubkey,
    hop: SwapHop,
    user_token_in: Pubkey,
    user_token_out: Pubkey,
    min_amount_out: int,
) -> Instruction:
    """Builds the Orca swapV2 instruction returned by the quote SDK."""
    p = hop.pool_accounts
    try:
        data = bytearray(base64.b64decode(p["swap_v2_data"], validate=True))
    except (KeyError, binascii.Error, ValueError) as exc:
        raise ValueError("Missing or invalid Orca swapV2 instruction data.") from exc

    discriminator = bytes.fromhex("2b04ed0b1ac91e62")
    if len(data) < 42 or data[:8] != discriminator:
        raise ValueError("Orca quote must contain a valid swapV2 instruction.")
    if int.from_bytes(data[8:16], "little") != hop.quoted_amount_in:
        raise ValueError("Orca swapV2 data amount does not match quoted_amount_in.")

    a_to_b = p["a_to_b"]
    if data[40] != 1 or data[41] != int(a_to_b):
        raise ValueError("Orca swapV2 data direction does not match pool_accounts.")
    data[16:24] = min_amount_out.to_bytes(8, "little")

    owner_ata_a = user_token_in if a_to_b else user_token_out
    owner_ata_b = user_token_out if a_to_b else user_token_in

    metas = [
        AccountMeta(
            _pool_account(p, "token_program_a"), is_signer=False, is_writable=False
        ),
        AccountMeta(
            _pool_account(p, "token_program_b"), is_signer=False, is_writable=False
        ),
        AccountMeta(
            _pool_account(p, "memo_program"), is_signer=False, is_writable=False
        ),
        AccountMeta(owner, is_signer=True, is_writable=False),
        AccountMeta(hop.pool_address, is_signer=False, is_writable=True),
        AccountMeta(
            _pool_account(p, "token_mint_a"), is_signer=False, is_writable=False
        ),
        AccountMeta(
            _pool_account(p, "token_mint_b"), is_signer=False, is_writable=False
        ),
        AccountMeta(owner_ata_a, is_signer=False, is_writable=True),
        AccountMeta(
            _pool_account(p, "token_vault_a"), is_signer=False, is_writable=True
        ),
        AccountMeta(owner_ata_b, is_signer=False, is_writable=True),
        AccountMeta(
            _pool_account(p, "token_vault_b"), is_signer=False, is_writable=True
        ),
        AccountMeta(
            _pool_account(p, "tick_array_0"), is_signer=False, is_writable=True
        ),
        AccountMeta(
            _pool_account(p, "tick_array_1"), is_signer=False, is_writable=True
        ),
        AccountMeta(
            _pool_account(p, "tick_array_2"), is_signer=False, is_writable=True
        ),
        AccountMeta(_pool_account(p, "oracle"), is_signer=False, is_writable=True),
        *[
            AccountMeta(
                _pubkey(tick_array, f"pool_accounts.remaining_tick_arrays[{idx}]"),
                is_signer=False,
                is_writable=True,
            )
            for idx, tick_array in enumerate(p["remaining_tick_arrays"])
        ],
    ]
    return Instruction(ORCA_WHIRLPOOL_PROGRAM_ID, bytes(data), metas)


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
        AccountMeta(_pool_account(p, "amm_config"), is_signer=False, is_writable=False),
        AccountMeta(hop.pool_address, is_signer=False, is_writable=True),
        AccountMeta(user_token_in, is_signer=False, is_writable=True),
        AccountMeta(user_token_out, is_signer=False, is_writable=True),
        AccountMeta(_pool_account(p, "input_vault"), is_signer=False, is_writable=True),
        AccountMeta(
            _pool_account(p, "output_vault"), is_signer=False, is_writable=True
        ),
        AccountMeta(
            _pool_account(p, "observation_state"), is_signer=False, is_writable=True
        ),
        AccountMeta(TOKEN_PROGRAM_ID, is_signer=False, is_writable=False),
        AccountMeta(
            _pool_account(p, "token_2022_program"), is_signer=False, is_writable=False
        ),
        AccountMeta(
            _pool_account(p, "memo_program"), is_signer=False, is_writable=False
        ),
        AccountMeta(hop.mint_in, is_signer=False, is_writable=False),
        AccountMeta(hop.mint_out, is_signer=False, is_writable=False),
        *(
            [
                AccountMeta(
                    _pool_account(p, "tick_array_bitmap_extension"),
                    is_signer=False,
                    is_writable=True,
                )
            ]
            if p.get("tick_array_bitmap_extension") is not None
            else []
        ),
        *[
            AccountMeta(
                _pubkey(ta, f"pool_accounts.tick_arrays[{idx}]"),
                is_signer=False,
                is_writable=True,
            )
            for idx, ta in enumerate(p["tick_arrays"])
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
        AccountMeta(_pool_account(p, "open_orders"), is_signer=False, is_writable=True),
        AccountMeta(
            _pool_account(p, "target_orders"), is_signer=False, is_writable=True
        ),
        AccountMeta(
            _pool_account(p, "pool_coin_token_account"),
            is_signer=False,
            is_writable=True,
        ),
        AccountMeta(
            _pool_account(p, "pool_pc_token_account"), is_signer=False, is_writable=True
        ),
        AccountMeta(
            _pool_account(p, "serum_program"), is_signer=False, is_writable=False
        ),
        AccountMeta(
            _pool_account(p, "serum_market"), is_signer=False, is_writable=True
        ),
        AccountMeta(_pool_account(p, "serum_bids"), is_signer=False, is_writable=True),
        AccountMeta(_pool_account(p, "serum_asks"), is_signer=False, is_writable=True),
        AccountMeta(
            _pool_account(p, "serum_event_queue"), is_signer=False, is_writable=True
        ),
        AccountMeta(
            _pool_account(p, "serum_coin_vault"), is_signer=False, is_writable=True
        ),
        AccountMeta(
            _pool_account(p, "serum_pc_vault"), is_signer=False, is_writable=True
        ),
        AccountMeta(
            _pool_account(p, "serum_vault_signer"), is_signer=False, is_writable=False
        ),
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
        AccountMeta(_pool_account(p, "amm_config"), is_signer=False, is_writable=False),
        AccountMeta(hop.pool_address, is_signer=False, is_writable=True),
        AccountMeta(user_token_in, is_signer=False, is_writable=True),
        AccountMeta(user_token_out, is_signer=False, is_writable=True),
        AccountMeta(_pool_account(p, "input_vault"), is_signer=False, is_writable=True),
        AccountMeta(
            _pool_account(p, "output_vault"), is_signer=False, is_writable=True
        ),
        AccountMeta(
            _pubkey(
                p.get("input_token_program", TOKEN_PROGRAM_ID),
                "pool_accounts.input_token_program",
            ),
            is_signer=False,
            is_writable=False,
        ),
        AccountMeta(
            _pubkey(
                p.get("output_token_program", TOKEN_PROGRAM_ID),
                "pool_accounts.output_token_program",
            ),
            is_signer=False,
            is_writable=False,
        ),
        AccountMeta(hop.mint_in, is_signer=False, is_writable=False),
        AccountMeta(hop.mint_out, is_signer=False, is_writable=False),
        AccountMeta(
            _pool_account(p, "observation_state"), is_signer=False, is_writable=True
        ),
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
        if hop.min_amount_out is not None and not (
            0 <= hop.min_amount_out <= hop.quoted_amount_out
        ):
            raise ValueError(f"Hop {idx + 1} min_amount_out is invalid.")
        if idx > 0 and hops[idx - 1].mint_out != hop.mint_in:
            raise ValueError(
                f"Route is disconnected between hops {idx} and {idx + 1}: "
                "the previous output mint must equal the next input mint."
            )
        if idx < len(hops) - 1:
            next_hop = hops[idx + 1]
            available_output = (
                hop.min_amount_out
                if hop.min_amount_out is not None
                else hop.quoted_amount_out
            )
            if available_output < next_hop.quoted_amount_in:
                raise ValueError(
                    f"Hop {idx + 1} minimum output is below the next hop input."
                )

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
