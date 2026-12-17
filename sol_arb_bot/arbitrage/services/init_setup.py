import asyncio
from typing import Any

from solana.rpc.async_api import AsyncClient
from solana.rpc.commitment import Confirmed
from solana.rpc.core import RPCException
from solana.rpc.models import TokenAccountOpts
from solders.compute_budget import set_compute_unit_limit, set_compute_unit_price
from solders.instruction import Instruction
from solders.keypair import Keypair
from solders.message import Message
from solders.pubkey import Pubkey
from solders.transaction import Transaction
from spl.token.constants import TOKEN_PROGRAM_ID, WRAPPED_SOL_MINT
from spl.token.instructions import (
    close_account,
    create_associated_token_account,
    get_associated_token_address,
)
from spl.token.models import CloseAccountParams

from .dex_builders import SwapHop, compile_route_instructions
from .lookup_tables import collect_lookup_table_accounts, ensure_lookup_tables

# WSOL native mint address
NATIVE_MINT = Pubkey.from_string("So11111111111111111111111111111111111111112")

TOKEN_2022_PROGRAM_ID = Pubkey.from_string(
    "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"
)

MAX_TX_BYTES = 1232
DEFAULT_COMPUTE_UNIT_LIMIT = 1_400_000
RPC_TIMEOUT_SECONDS = 30.0


class InsufficientWsolBalanceError(RuntimeError):
    """Raised when a route requires more wSOL than the wallet currently holds."""


class AtaCleanupScanError(RuntimeError):
    """Raised when the wallet's token accounts cannot be scanned for cleanup."""


async def _fetch_token_accounts_by_owner(
    client: AsyncClient,
    owner: Pubkey,
    opts: TokenAccountOpts,
):
    for attempt in range(3):
        try:
            return await client.get_token_accounts_by_owner_json_parsed(
                owner, opts, commitment=Confirmed
            )
        except RPCException as exc:
            if attempt == 2:
                raise AtaCleanupScanError(
                    "Token-account scan failed after 3 RPC attempts."
                ) from exc
            await asyncio.sleep(0.5 * (2**attempt))
    raise AtaCleanupScanError("Token-account scan exhausted its retry attempts.")


def extract_mints_from_routes(routes: list[dict[str, Any]]) -> set[Pubkey]:
    """Collect every unique mint referenced across all 2-hop and 3-hop routes."""
    mints: set[Pubkey] = set()
    for route in routes:
        for key in ("start_mint", "end_mint", "middle_mint", "middle_2_mint"):
            val = route.get(key)
            if val is None:
                continue
            mints.add(val if isinstance(val, Pubkey) else Pubkey.from_string(str(val)))
    return mints


async def _resolve_mint_program(client: AsyncClient, mint: Pubkey) -> Pubkey:
    """Return the token program that owns the mint account (SPL Token or Token-2022)."""
    resp = await client.get_account_info(mint, commitment=Confirmed)
    if resp.value is None:
        raise RuntimeError(f"Mint account not found: {mint}")
    owner = resp.value.owner
    if owner not in (TOKEN_PROGRAM_ID, TOKEN_2022_PROGRAM_ID):
        raise RuntimeError(f"Mint {mint} is owned by unexpected program {owner}")
    return owner


async def _send_chunked_instructions(
    client: AsyncClient,
    payer: Keypair,
    instructions: list[Instruction],
) -> None:
    """Send instructions in batches so each serialized transaction is <= 1232 bytes."""
    if not instructions:
        return

    index = 0
    while index < len(instructions):
        latest_blockhash = (await client.get_latest_blockhash()).value.blockhash
        chunk: list[Instruction] = []

        for ix in instructions[index:]:
            candidate = chunk + [ix]
            msg = Message.new_with_blockhash(
                candidate,
                payer.pubkey(),
                latest_blockhash,
            )
            tx = Transaction([payer], msg, latest_blockhash)
            if len(bytes(tx)) <= MAX_TX_BYTES:
                chunk = candidate
            else:
                break

        if not chunk:
            raise RuntimeError(
                f"Single instruction exceeds {MAX_TX_BYTES} bytes and cannot be sent."
            )

        msg = Message.new_with_blockhash(chunk, payer.pubkey(), latest_blockhash)
        tx = Transaction([payer], msg, latest_blockhash)
        tx_resp = await client.send_transaction(tx)
        await client.confirm_transaction(tx_resp.value, commitment=Confirmed)

        index += len(chunk)


async def ensure_mint_atas(
    client: AsyncClient,
    payer: Keypair,
    mints: list[Pubkey],
) -> dict[Pubkey, Pubkey]:
    """
    Verify that the payer has an ATA for every mint, create missing ones idempotently,
    and return {mint: ata_pubkey}.
    """
    owner = payer.pubkey()
    mint_to_ata: dict[Pubkey, Pubkey] = {}
    mint_programs: dict[Pubkey, Pubkey] = {}

    for mint in mints:
        program_id = await _resolve_mint_program(client, mint)
        mint_programs[mint] = program_id
        mint_to_ata[mint] = get_associated_token_address(owner, mint, program_id)

    ata_list = list(mint_to_ata.values())
    resp = await client.get_multiple_accounts(ata_list, commitment=Confirmed)

    missing_ixs: list[Instruction] = []
    for mint, acc in zip(mint_to_ata.keys(), resp.value):
        if acc is None:
            missing_ixs.append(
                create_associated_token_account(
                    payer=owner,
                    owner=owner,
                    mint=mint,
                    token_program_id=mint_programs[mint],
                )
            )

    if missing_ixs:
        await _send_chunked_instructions(client, payer, missing_ixs)

    return mint_to_ata


async def load_wallet_and_atas(
    rpc_url: str,
    private_key_base58: str,
    routes: list[dict[str, Any]],
) -> tuple[Keypair, dict[Pubkey, Pubkey]]:
    owner = Keypair.from_base58_string(private_key_base58)
    client = AsyncClient(
        rpc_url,
        commitment=Confirmed,
        timeout=RPC_TIMEOUT_SECONDS,
    )

    try:
        mints = extract_mints_from_routes(routes)
        mint_to_ata = await ensure_mint_atas(client, owner, list(mints))
        return owner, mint_to_ata
    finally:
        await client.close()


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
        raise ValueError("Provide route_swap_instructions or swap_hops, not both.")
    if route_swap_instructions is None and swap_hops is None:
        raise ValueError("Provide route swap instructions or swap_hops.")
    if compute_unit_limit <= 0:
        raise ValueError("compute_unit_limit must be positive.")

    client = AsyncClient(rpc_url, timeout=RPC_TIMEOUT_SECONDS)
    try:
        payer = Keypair.from_base58_string(private_key_base58)
        owner = payer.pubkey()

        mints_to_check: set[Pubkey] = {WRAPPED_SOL_MINT}
        if token_mints:
            mints_to_check.update(token_mints)
        if swap_hops:
            for hop in swap_hops:
                mints_to_check.add(hop.mint_in)
                mints_to_check.add(hop.mint_out)

        mint_to_ata = await ensure_mint_atas(client, payer, list(mints_to_check))
        wsol_ata = mint_to_ata[WRAPPED_SOL_MINT]
        wsol_balance = await client.get_token_account_balance(
            wsol_ata,
            commitment=Confirmed,
        )
        initial_wsol_lamports = int(wsol_balance.value.amount)
        if swap_hops and swap_hops[0].quoted_amount_in > initial_wsol_lamports:
            raise InsufficientWsolBalanceError(
                f"route requires {swap_hops[0].quoted_amount_in} lamports of wSOL, "
                f"but the wallet has {initial_wsol_lamports}."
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

        lookup_accounts = collect_lookup_table_accounts(swap_instructions)
        lookup_tables = await ensure_lookup_tables(
            client,
            payer,
            alt_addresses,
            lookup_accounts,
        )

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


async def close_empty_atas(
    rpc_url: str,
    private_key_base58: str,
    *,
    keep_mints: set[Pubkey] | None = None,
) -> dict[str, int]:
    """
    Check all ATAs owned by the wallet, close empty ones (amount == 0) to reclaim rent,
    except wSOL ATA and any mint in keep_mints.

    Returns summary:
        {"scanned": n, "closed": m, "skipped_non_empty": k, "rent_reclaimed_lamports": x}
    """
    payer = Keypair.from_base58_string(private_key_base58)
    owner = payer.pubkey()
    client = AsyncClient(
        rpc_url,
        commitment=Confirmed,
        timeout=RPC_TIMEOUT_SECONDS,
    )

    keep_mints = set(keep_mints or set())
    keep_mints.add(WRAPPED_SOL_MINT)  # always keep wSOL ATA

    try:
        # 1. Fetch all token accounts for both SPL Token and Token-2022
        ata_entries: list[dict[str, Any]] = []
        for program_id in (TOKEN_PROGRAM_ID, TOKEN_2022_PROGRAM_ID):
            opts = TokenAccountOpts(program_id=program_id)
            resp = await _fetch_token_accounts_by_owner(client, owner, opts)
            for item in resp.value:
                ata_entries.append(
                    {
                        "pubkey": item.pubkey,
                        "program_id": program_id,
                        "info": item.account.data.parsed["info"],
                        "lamports": item.account.lamports,
                    }
                )

        # 2. Filter closable accounts
        closable: list[dict[str, Any]] = []
        skipped_non_empty = 0

        for entry in ata_entries:
            info = entry["info"]
            mint = Pubkey.from_string(info["mint"])
            amount = int(info["tokenAmount"]["amount"])
            ata_pubkey = entry["pubkey"]

            # Skip wSOL and any explicitly kept mint
            if mint in keep_mints:
                continue

            # Verify this is the wallet's ATA for this mint
            expected_ata = get_associated_token_address(
                owner, mint, entry["program_id"]
            )
            if ata_pubkey != expected_ata:
                continue

            # Only close empty accounts
            if amount != 0:
                skipped_non_empty += 1
                continue

            closable.append(entry)

        if not closable:
            return {
                "scanned": len(ata_entries),
                "closed": 0,
                "skipped_non_empty": skipped_non_empty,
                "rent_reclaimed_lamports": 0,
            }

        # 3. Build close_account instructions
        close_ixs: list[Instruction] = []
        rent_reclaimed = 0
        for entry in closable:
            info = entry["info"]
            mint = Pubkey.from_string(info["mint"])
            ata_pubkey = entry["pubkey"]
            program_id = entry["program_id"]

            close_ixs.append(
                close_account(
                    CloseAccountParams(
                        program_id=program_id,
                        account=ata_pubkey,
                        dest=owner,
                        owner=owner,
                    )
                )
            )
            rent_reclaimed += entry["lamports"]

        # 4. Send in chunks (<= 1232 bytes)
        await _send_chunked_instructions(client, payer, close_ixs)

        return {
            "scanned": len(ata_entries),
            "closed": len(closable),
            "skipped_non_empty": skipped_non_empty,
            "rent_reclaimed_lamports": rent_reclaimed,
        }

    finally:
        await client.close()


async def get_wsol_balance(rpc_url: str, private_key: str | bytes) -> int:
    """Return the wallet's WSOL balance in raw lamports."""
    # 1. Load keypair from private key
    if isinstance(private_key, str):
        keypair = Keypair.from_base58_string(private_key)
    else:
        keypair = Keypair.from_bytes(private_key)

    owner = keypair.pubkey()

    # 2. Calculate WSOL associated token account address
    wsol_ata = get_associated_token_address(
        owner=owner,
        mint=NATIVE_MINT,
        token_program_id=TOKEN_PROGRAM_ID,
    )

    # 3. Query token account balance
    async with AsyncClient(rpc_url) as client:
        try:
            resp = await client.get_token_account_balance(wsol_ata)
            return int(resp.value.amount)
        except Exception as e:
            # If the token account does not exist, the wallet has no WSOL
            print(f"Failed to query WSOL balance (account may not exist): {e}")
            return 0
