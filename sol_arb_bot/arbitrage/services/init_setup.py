import base64
import struct
from typing import Any

from solana.rpc.async_api import AsyncClient
from solana.rpc.commitment import Confirmed
from solders.address_lookup_table_account import (
    ADDRESS_LOOKUP_TABLE_ID,
    AddressLookupTableAccount,
    derive_lookup_table_address,
)
from solders.compute_budget import set_compute_unit_limit, set_compute_unit_price
from solders.instruction import AccountMeta, Instruction
from solders.keypair import Keypair
from solders.message import MessageV0
from solders.pubkey import Pubkey
from solders.system_program import ID as SYSTEM_PROGRAM_ID
from solders.transaction import VersionedTransaction
from spl.token.constants import WRAPPED_SOL_MINT
from spl.token.instructions import get_associated_token_address

from .dex_builders import SwapHop, compile_route_instructions

ALT_META_SIZE = 56
DEFAULT_COMPUTE_UNIT_LIMIT = 1_400_000


def parse_lookup_table(
    pubkey: Pubkey, raw_data: bytes
) -> AddressLookupTableAccount:
    if len(raw_data) < ALT_META_SIZE:
        raise ValueError("Address lookup table data is shorter than its metadata.")

    addresses_data = raw_data[ALT_META_SIZE:]
    if len(addresses_data) % 32:
        raise ValueError("Address lookup table data contains a partial address.")

    addresses = [
        Pubkey.from_bytes(addresses_data[offset : offset + 32])
        for offset in range(0, len(addresses_data), 32)
    ]
    return AddressLookupTableAccount(key=pubkey, addresses=addresses)


async def load_lookup_tables(
    client: AsyncClient, alt_pubkeys: list[Pubkey]
) -> list[AddressLookupTableAccount]:
    if not alt_pubkeys:
        return []

    response = await client.get_multiple_accounts(
        alt_pubkeys,
        commitment=Confirmed,
    )
    if len(response.value) != len(alt_pubkeys):
        raise RuntimeError("RPC returned an incomplete lookup table response.")

    tables = []
    for pubkey, account in zip(alt_pubkeys, response.value, strict=True):
        if account is None or not account.data:
            raise ValueError(f"Address lookup table account {pubkey} was not found.")
        tables.append(
            parse_lookup_table(pubkey, _decode_account_data(account.data))
        )
    return tables


async def load_wallet_and_atas(
    client: AsyncClient,
    owner: Pubkey,
    token_mints: list[Pubkey],
) -> tuple[Pubkey, dict[Pubkey, Pubkey], int]:
    wsol_ata = get_associated_token_address(owner, WRAPPED_SOL_MINT)
    mint_to_ata = {WRAPPED_SOL_MINT: wsol_ata}

    wsol_info = await client.get_account_info(wsol_ata, commitment=Confirmed)
    if not wsol_info.value or not wsol_info.value.data:
        raise ValueError(
            "The wSOL associated token account does not exist. Create and fund it "
            "before starting the bot."
        )

    wsol_data = _decode_account_data(wsol_info.value.data)
    initial_wsol_lamports = _decode_spl_token_amount(wsol_data)

    for mint in token_mints:
        if mint == WRAPPED_SOL_MINT:
            continue
        ata = get_associated_token_address(owner, mint)
        mint_to_ata[mint] = ata
        token_info = await client.get_account_info(ata, commitment=Confirmed)
        if not token_info.value:
            raise ValueError(
                f"Token account {ata} for mint {mint} does not exist. "
                "Create it before starting the bot."
            )

    return wsol_ata, mint_to_ata, initial_wsol_lamports


async def prepare_simulation_params(
    rpc_url: str,
    private_key_base58: str,
    alt_addresses: list[str],
    route_swap_instructions: list[Instruction] | None = None,
    *,
    swap_hops: list[SwapHop] | None = None,
    token_mints: list[Pubkey] | None = None,
    min_final_wsol_out: int = 1,
    compute_unit_limit: int = DEFAULT_COMPUTE_UNIT_LIMIT,
) -> dict[str, Any]:
    if route_swap_instructions is not None and swap_hops is not None:
        raise ValueError(
            "Provide route_swap_instructions or swap_hops, not both."
        )
    if route_swap_instructions is None and swap_hops is None:
        raise ValueError("Provide route swap instructions or swap_hops.")
    if compute_unit_limit <= 0:
        raise ValueError("compute_unit_limit must be positive.")

    client = AsyncClient(rpc_url)
    try:
        payer = Keypair.from_base58_string(private_key_base58)
        owner = payer.pubkey()
        alt_pubkeys = [Pubkey.from_string(address) for address in alt_addresses]
        lookup_tables = await load_lookup_tables(client, alt_pubkeys)

        if swap_hops is not None:
            if not swap_hops:
                raise ValueError("At least one swap hop is required.")
            token_mints = list(
                dict.fromkeys(
                    mint
                    for hop in swap_hops
                    for mint in (hop.mint_in, hop.mint_out)
                    if mint != WRAPPED_SOL_MINT
                )
            )
        else:
            token_mints = token_mints or []

        wsol_ata, mint_to_ata, initial_wsol_lamports = await load_wallet_and_atas(
            client=client,
            owner=owner,
            token_mints=token_mints,
        )

        if swap_hops is not None:
            swap_instructions = compile_route_instructions(
                owner=owner,
                hops=swap_hops,
                mint_to_ata=mint_to_ata,
                min_final_wsol_out=min_final_wsol_out,
            )
        else:
            swap_instructions = route_swap_instructions or []

        instructions = [
            set_compute_unit_limit(compute_unit_limit),
            set_compute_unit_price(0),
            *swap_instructions,
        ]
        return {
            "client": client,
            "payer": payer,
            "wsol_ata": wsol_ata,
            "instructions": instructions,
            "lookup_tables": lookup_tables,
            "initial_wsol_lamports": initial_wsol_lamports,
            "mint_to_ata": mint_to_ata,
        }
    except Exception:
        await client.close()
        raise


async def create_bot_alt(
    client: AsyncClient,
    payer: Keypair,
    addresses_to_store: list[Pubkey],
) -> str:
    if not addresses_to_store or len(addresses_to_store) > 256:
        raise ValueError("An address lookup table must store between 1 and 256 addresses.")

    slot = (await client.get_slot()).value
    authority = payer.pubkey()
    alt_pubkey, bump_seed = derive_lookup_table_address(authority, slot)
    create_ix = Instruction(
        ADDRESS_LOOKUP_TABLE_ID,
        struct.pack("<IQB", 0, slot, bump_seed),
        [
            AccountMeta(alt_pubkey, is_signer=False, is_writable=True),
            AccountMeta(authority, is_signer=False, is_writable=False),
            AccountMeta(authority, is_signer=True, is_writable=True),
            AccountMeta(SYSTEM_PROGRAM_ID, is_signer=False, is_writable=False),
        ],
    )
    extend_data = struct.pack("<IQ", 2, len(addresses_to_store)) + b"".join(
        bytes(address) for address in addresses_to_store
    )
    extend_ix = Instruction(
        ADDRESS_LOOKUP_TABLE_ID,
        extend_data,
        [
            AccountMeta(alt_pubkey, is_signer=False, is_writable=True),
            AccountMeta(authority, is_signer=True, is_writable=False),
            AccountMeta(authority, is_signer=True, is_writable=True),
            AccountMeta(SYSTEM_PROGRAM_ID, is_signer=False, is_writable=False),
        ],
    )
    blockhash = (await client.get_latest_blockhash()).value.blockhash
    message = MessageV0.try_compile(
        payer=payer.pubkey(),
        instructions=[create_ix, extend_ix],
        address_lookup_table_accounts=[],
        recent_blockhash=blockhash,
    )
    transaction = VersionedTransaction(message, [payer])
    await client.send_transaction(transaction)
    return str(alt_pubkey)


def _decode_account_data(data: Any) -> bytes:
    if isinstance(data, (list, tuple)):
        if not data or not isinstance(data[0], str):
            raise ValueError("RPC returned invalid base64 account data.")
        return base64.b64decode(data[0], validate=True)
    if isinstance(data, (bytes, bytearray, memoryview)):
        return bytes(data)
    raise TypeError(f"Unsupported RPC account data: {type(data)!r}")


def _decode_spl_token_amount(account_data: bytes) -> int:
    if len(account_data) < 72:
        raise ValueError("The token account data is shorter than the SPL layout.")
    return int.from_bytes(account_data[64:72], "little")
