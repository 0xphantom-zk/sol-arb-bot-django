import base64
import struct
from typing import Any

from solana.rpc.async_api import AsyncClient
from solana.rpc.commitment import Processed
from solders.address_lookup_table_account import AddressLookupTableAccount
from solders.instruction import Instruction
from solders.keypair import Keypair
from solders.message import MessageV0
from solders.pubkey import Pubkey
from solders.transaction import VersionedTransaction
from spl.token.constants import WRAPPED_SOL_MINT


def _decode_token_account_amount(account_data: Any) -> int:
    if isinstance(account_data, (list, tuple)):
        if not account_data or not isinstance(account_data[0], str):
            raise ValueError("Simulation returned invalid base64 token account data.")
        raw_data = base64.b64decode(account_data[0], validate=True)
    elif isinstance(account_data, (bytes, bytearray, memoryview)):
        raw_data = bytes(account_data)
    else:
        raise TypeError(
            f"Unsupported simulated token account data: {type(account_data)!r}"
        )

    if len(raw_data) < 72:
        raise ValueError("Simulation returned an incomplete SPL token account.")
    return struct.unpack_from("<Q", raw_data, 64)[0]


async def simulate_arb_route(
    client: AsyncClient,
    payer: Keypair,
    wsol_ata: Pubkey,
    instructions: list[Instruction],
    lookup_tables: list[AddressLookupTableAccount],
    initial_wsol_lamports: int,
    mint_to_ata: dict[Pubkey, Pubkey] | None = None,
) -> dict[str, Any]:
    """Simulate a route and report its gross wSOL balance change; never submits it."""
    if not instructions:
        raise ValueError("At least one route instruction is required.")
    if initial_wsol_lamports < 0:
        raise ValueError("initial_wsol_lamports cannot be negative.")
    if mint_to_ata is not None and mint_to_ata.get(WRAPPED_SOL_MINT) != wsol_ata:
        raise ValueError("wsol_ata does not match the wSOL entry in mint_to_ata.")

    blockhash_response = await client.get_latest_blockhash(commitment=Processed)
    message = MessageV0.try_compile(
        payer.pubkey(),
        instructions,
        lookup_tables,
        blockhash_response.value.blockhash,
    )
    transaction = VersionedTransaction(message, [payer])

    response = await client.simulate_transaction(
        transaction,
        sig_verify=False,
        replace_recent_blockhash=True,
        commitment=Processed,
        accounts_addresses=[str(wsol_ata)],
        accounts_encoding="base64",
    )
    result = response.value
    units_consumed = result.units_consumed or 0
    logs = result.logs or []

    if result.err is not None:
        return {
            "profitable": False,
            "error": str(result.err),
            "units_consumed": units_consumed,
            "logs": logs,
        }
    if not result.accounts or result.accounts[0] is None:
        return {
            "profitable": False,
            "error": "Simulation did not return the wSOL token account.",
            "units_consumed": units_consumed,
            "logs": logs,
        }

    final_wsol_lamports = _decode_token_account_amount(result.accounts[0].data)
    gross_profit_lamports = final_wsol_lamports - initial_wsol_lamports
    return {
        "profitable": gross_profit_lamports > 0,
        "initial_wsol_lamports": initial_wsol_lamports,
        "final_wsol_lamports": final_wsol_lamports,
        "gross_profit_lamports": gross_profit_lamports,
        "units_consumed": units_consumed,
        "logs": logs,
    }
