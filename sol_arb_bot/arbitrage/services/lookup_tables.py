import asyncio
import os
import struct
from pathlib import Path

from dotenv import set_key
from solana.rpc.async_api import AsyncClient
from solana.rpc.commitment import Confirmed
from solders.address_lookup_table_account import (
    ADDRESS_LOOKUP_TABLE_ID,
    LOOKUP_TABLE_MAX_ADDRESSES,
    AddressLookupTable,
    AddressLookupTableAccount,
    derive_lookup_table_address,
)
from solders.instruction import AccountMeta, Instruction
from solders.keypair import Keypair
from solders.message import Message
from solders.pubkey import Pubkey
from solders.system_program import ID as SYSTEM_PROGRAM_ID
from solders.transaction import Transaction

ENV_FILE = Path(__file__).resolve().parents[3] / ".env"
MAX_ADDRESSES_PER_EXTEND = 20
ACTIVATION_SLOT_WAIT_ATTEMPTS = 40


def collect_lookup_table_accounts(instructions: list[Instruction]) -> list[Pubkey]:
    """Return unique nonsigner instruction accounts suitable for an ALT."""
    signer_keys = {
        account.pubkey
        for instruction in instructions
        for account in instruction.accounts
        if account.is_signer
    }
    program_ids = {instruction.program_id for instruction in instructions}
    collected: dict[Pubkey, None] = {}

    for instruction in instructions:
        for account in instruction.accounts:
            address = account.pubkey
            if address in signer_keys or address in program_ids:
                continue
            collected.setdefault(address, None)

    return list(collected)


async def _load_lookup_table(
    client: AsyncClient, address: Pubkey
) -> AddressLookupTableAccount:
    response = await client.get_account_info(address, commitment=Confirmed)
    if response.value is None:
        raise RuntimeError(f"Address lookup table not found: {address}")
    if response.value.owner != ADDRESS_LOOKUP_TABLE_ID:
        raise RuntimeError(f"Account {address} is not an address lookup table.")

    table = AddressLookupTable.deserialize(bytes(response.value.data))
    return AddressLookupTableAccount(address, table.addresses)


async def load_lookup_tables(
    client: AsyncClient, addresses: list[Pubkey]
) -> list[AddressLookupTableAccount]:
    return [await _load_lookup_table(client, address) for address in addresses]


def _write_alt_addresses(addresses: list[str]) -> None:
    value = ",".join(addresses)
    success, _, _ = set_key(str(ENV_FILE), "BOT_ALT_ADDRESS", value)
    if not success:
        raise OSError(f"Could not update BOT_ALT_ADDRESS in {ENV_FILE}.")
    os.environ["BOT_ALT_ADDRESS"] = value


async def _send_alt_instruction(
    client: AsyncClient, payer: Keypair, instruction: Instruction
) -> int:
    blockhash = (await client.get_latest_blockhash()).value.blockhash
    message = Message.new_with_blockhash(
        [instruction],
        payer.pubkey(),
        blockhash,
    )
    transaction = Transaction([payer], message, blockhash)
    signature = (await client.send_transaction(transaction)).value
    confirmation = await client.confirm_transaction(
        signature,
        commitment=Confirmed,
    )
    statuses = confirmation.value
    if not statuses or statuses[0] is None:
        raise RuntimeError(f"ALT transaction {signature} has no confirmation status.")
    status = statuses[0]
    if status.err is not None:
        raise RuntimeError(f"ALT transaction {signature} failed: {status.err}")
    return status.slot


async def _wait_until_active(client: AsyncClient, transaction_slot: int) -> None:
    for _ in range(ACTIVATION_SLOT_WAIT_ATTEMPTS):
        current_slot = (await client.get_slot(commitment=Confirmed)).value
        if current_slot > transaction_slot:
            return
        await asyncio.sleep(0.5)
    raise RuntimeError(
        "Address lookup table extension did not become active in a later slot."
    )


async def _create_lookup_table(client: AsyncClient, payer: Keypair) -> Pubkey:
    for _ in range(ACTIVATION_SLOT_WAIT_ATTEMPTS):
        recent_slot = (await client.get_slot(commitment=Confirmed)).value
        address, bump = derive_lookup_table_address(payer.pubkey(), recent_slot)
        existing = await client.get_account_info(address, commitment=Confirmed)
        if existing.value is None:
            break
        await asyncio.sleep(0.5)
    else:
        raise RuntimeError("Could not derive an unused address lookup table address.")

    create_instruction = Instruction(
        ADDRESS_LOOKUP_TABLE_ID,
        struct.pack("<IQB", 0, recent_slot, bump),
        [
            AccountMeta(address, is_signer=False, is_writable=True),
            AccountMeta(payer.pubkey(), is_signer=True, is_writable=False),
            AccountMeta(payer.pubkey(), is_signer=True, is_writable=True),
            AccountMeta(SYSTEM_PROGRAM_ID, is_signer=False, is_writable=False),
        ],
    )
    await _send_alt_instruction(client, payer, create_instruction)
    return address


async def _extend_lookup_table(
    client: AsyncClient,
    payer: Keypair,
    table_address: Pubkey,
    addresses: list[Pubkey],
) -> None:
    last_extension_slot: int | None = None
    for start in range(0, len(addresses), MAX_ADDRESSES_PER_EXTEND):
        batch = addresses[start : start + MAX_ADDRESSES_PER_EXTEND]
        # ALT instructions use bincode, which encodes Vec lengths as u64.
        data = struct.pack("<IQ", 2, len(batch)) + b"".join(
            bytes(address) for address in batch
        )
        extend_instruction = Instruction(
            ADDRESS_LOOKUP_TABLE_ID,
            data,
            [
                AccountMeta(table_address, is_signer=False, is_writable=True),
                AccountMeta(payer.pubkey(), is_signer=True, is_writable=False),
                AccountMeta(payer.pubkey(), is_signer=True, is_writable=True),
                AccountMeta(SYSTEM_PROGRAM_ID, is_signer=False, is_writable=False),
            ],
        )
        last_extension_slot = await _send_alt_instruction(
            client,
            payer,
            extend_instruction,
        )

    if last_extension_slot is not None:
        await _wait_until_active(client, last_extension_slot)


async def ensure_lookup_tables(
    client: AsyncClient,
    payer: Keypair,
    alt_addresses: list[str],
    route_accounts: list[Pubkey],
) -> list[AddressLookupTableAccount]:
    addresses = list(
        dict.fromkeys(address.strip() for address in alt_addresses if address.strip())
    )
    table_pubkeys = [Pubkey.from_string(address) for address in addresses]
    tables = await load_lookup_tables(client, table_pubkeys)
    known_accounts = {address for table in tables for address in table.addresses}
    pending = [
        address
        for address in dict.fromkeys(route_accounts)
        if address not in known_accounts
    ]
    modified = False

    for index, table in enumerate(tables):
        available = LOOKUP_TABLE_MAX_ADDRESSES - len(table.addresses)
        additions = pending[:available]
        if not additions:
            continue
        await _extend_lookup_table(client, payer, table.key, additions)
        pending = pending[len(additions) :]
        tables[index] = await _load_lookup_table(client, table.key)
        modified = True

    while pending:
        table_address = await _create_lookup_table(client, payer)
        addresses.append(str(table_address))
        _write_alt_addresses(addresses)
        modified = True

        additions = pending[:LOOKUP_TABLE_MAX_ADDRESSES]
        await _extend_lookup_table(client, payer, table_address, additions)
        pending = pending[len(additions) :]
        tables.append(await _load_lookup_table(client, table_address))

    if modified:
        _write_alt_addresses(addresses)
    alt_addresses[:] = addresses
    return tables
