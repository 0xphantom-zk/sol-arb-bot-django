import base64
import math
import random
from datetime import datetime
from typing import Any

import httpx
import requests
from solana.rpc.async_api import AsyncClient
from solana.rpc.commitment import Processed
from solders.address_lookup_table_account import AddressLookupTableAccount
from solders.compute_budget import set_compute_unit_limit, set_compute_unit_price
from solders.instruction import Instruction
from solders.keypair import Keypair
from solders.message import MessageV0
from solders.pubkey import Pubkey
from solders.system_program import TransferParams, transfer
from solders.transaction import VersionedTransaction
from spl.token.instructions import close_account
from spl.token.models import CloseAccountParams

from .dex_builders import SwapHop, compile_route_instructions

JITO_BLOCK_ENGINE_URL = "https://mainnet.block-engine.jito.wtf/api/v1/bundles"

JITO_STATUS_URL = "https://mainnet.block-engine.jito.wtf/api/v1/getBundleStatuses"

JITO_TEST_URL = "http://localhost:8899"

# Jito documents these as its eight tip accounts. They can also be fetched
# dynamically with the getTipAccounts JSON-RPC method.
JITO_TIP_ACCOUNTS = [
    Pubkey.from_string("96gYZGLnJYVFmbjzopPSU6QiEV5fGqZNyN9nmNhvrZU5"),
    Pubkey.from_string("HFqU5x63VTqvQss8hp11i4wVV8bD44PvwucfZ2bU7gRe"),
    Pubkey.from_string("Cw8CFyM9FkoMi7K7Crf6HNQqf4uEMzpKw6QNghXLvLkY"),
    Pubkey.from_string("ADaUMid9yfUytqMBgopwjb2DTLSokTSzL1zt6iGPaS49"),
    Pubkey.from_string("DfXygSm4jCyNCybVYYK6DwvWqjKee8pbDmJGcLWNDXjh"),
    Pubkey.from_string("ADuUkR4vqLUMWXxW9gh6D6L8pMSawimctcNZ5pGwDcEt"),
    Pubkey.from_string("DttWaMuVvTiduZRnguLF7jNxTgiMBZ1hyAumKUiL2KRL"),
    Pubkey.from_string("3AVi9Tg9Uo68tJfuvoKvqKNWKkC5wPdSSdeBnizKZ6jT"),
]

LAMPORTS_PER_SOL = 1_000_000_000
MIN_JITO_TIP_LAMPORTS = 1_000
MAX_COMPUTE_UNITS = 1_400_000


def decode_spl_token_amount(account_data: Any) -> int:
    """Decode the u64 amount field from a base64-encoded SPL token account."""
    if isinstance(account_data, (list, tuple)):
        if len(account_data) < 1:
            raise ValueError("Token account data tuple is empty.")
        encoded = account_data[0]
        if not isinstance(encoded, str):
            raise TypeError("Expected base64 token account data.")
        raw = base64.b64decode(encoded, validate=True)
    elif isinstance(account_data, (bytes, bytearray, memoryview)):
        raw = bytes(account_data)
    else:
        raise TypeError(f"Unsupported token account data type: {type(account_data)!r}")

    # SPL token account layout: amount is an unsigned u64 at byte offset 64.
    if len(raw) < 72:
        raise ValueError("The simulated token account data is incomplete.")
    return int.from_bytes(raw[64:72], "little", signed=False)


def close_empty_token_account_instructions(
    owner: Pubkey,
    token_accounts: list[tuple[Pubkey, Pubkey]],
    simulated_accounts: list[Any],
) -> list[Instruction]:
    if len(token_accounts) != len(simulated_accounts):
        raise ValueError("Simulation did not return every token account.")

    instructions = []
    for (account, token_program_id), simulated_account in zip(
        token_accounts,
        simulated_accounts,
        strict=True,
    ):
        if simulated_account is None:
            raise ValueError(f"Simulation did not return token account {account}.")
        if decode_spl_token_amount(simulated_account.data) == 0:
            instructions.append(
                close_account(
                    CloseAccountParams(
                        program_id=token_program_id,
                        account=account,
                        dest=owner,
                        owner=owner,
                        signers=[],
                    )
                )
            )
    return instructions


def _result(status: str, reason: str, **values) -> dict:
    """Build a consistent result. SUBMITTED does not mean landed/executed."""
    return {
        "status": status,
        "executed": status == "LANDED",
        "reason": reason,
        **values,
    }


def _validate_inputs(
    hops: list[SwapHop],
    pre_trade_wsol_lamports: int,
    min_net_profit_lamports: int,
    tip_share_bps: int,
    max_tip_lamports: int,
) -> None:
    if not hops:
        raise ValueError("At least one swap hop is required.")
    if pre_trade_wsol_lamports < 0:
        raise ValueError("pre_trade_wsol_lamports cannot be negative.")
    if min_net_profit_lamports < 0:
        raise ValueError("min_net_profit_lamports cannot be negative.")
    if not 0 <= tip_share_bps <= 10_000:
        raise ValueError("tip_share_bps must be between 0 and 10000.")
    if max_tip_lamports < MIN_JITO_TIP_LAMPORTS:
        raise ValueError(f"max_tip_lamports must be at least {MIN_JITO_TIP_LAMPORTS}.")
    if hops[0].quoted_amount_in <= 0:
        raise ValueError("The first hop input amount must be positive.")
    for index, hop in enumerate(hops):
        if hop.quoted_amount_in <= 0:
            raise ValueError(f"Hop {index + 1} input amount must be positive.")
        if hop.quoted_amount_out <= 0:
            raise ValueError(f"Hop {index + 1} quoted output must be positive.")
        if index and hops[index - 1].mint_out != hop.mint_in:
            raise ValueError(
                f"Route is disconnected between hops {index} and {index + 1}."
            )


async def evaluate_and_execute_route(
    rpc_client: AsyncClient,
    http_client: httpx.AsyncClient,
    payer: Keypair,
    hops: list[SwapHop],
    wsol_ata: Pubkey,
    mint_to_ata: dict[Pubkey, Pubkey],
    pre_trade_wsol_lamports: int,
    lookup_tables: list[AddressLookupTableAccount],
    recent_blockhash=None,  # Retained for call-site compatibility; a fresh hash is fetched below.
    min_net_profit_lamports: int = 10_000,
    tip_share_bps: int = 4_000,
    max_tip_lamports: int = 5_000_000,
    live_execution_enabled: bool = False,
    closeable_token_accounts: list[tuple[Pubkey, Pubkey]] | None = None,
) -> dict:
    """
    Simulate a WSOL -> token(s) -> WSOL route and optionally submit it to Jito.

    pre_trade_wsol_lamports is the WSOL ATA's token amount before the trade.
    It is NOT the amount sent into the first swap; that amount is hops[0].quoted_amount_in.
    All profit and fee values are denominated in lamports.
    """
    _validate_inputs(
        hops,
        pre_trade_wsol_lamports,
        min_net_profit_lamports,
        tip_share_bps,
        max_tip_lamports,
    )

    owner = payer.pubkey()
    closeable_token_accounts = closeable_token_accounts or []

    if hops[0].mint_in not in mint_to_ata or hops[-1].mint_out not in mint_to_ata:
        return _result("FAILED", "The WSOL token account is missing from mint_to_ata.")
    if mint_to_ata[hops[0].mint_in] != wsol_ata:
        return _result(
            "FAILED",
            "wsol_ata does not match the WSOL ATA in mint_to_ata.",
        )

    # Fetch a fresh blockhash for fee estimation and both transaction messages.
    latest = await rpc_client.get_latest_blockhash(commitment=Processed)
    blockhash = latest.value.blockhash

    # Use the maximum CU limit for the first simulation so a valid complex route
    # is not rejected merely because the old hard-coded 800k limit was too low.
    sim_swap_ixs = compile_route_instructions(
        owner=owner,
        hops=hops,
        mint_to_ata=mint_to_ata,
        min_final_wsol_out=1,
    )
    sim_ixs = [
        set_compute_unit_limit(MAX_COMPUTE_UNITS),
        set_compute_unit_price(0),
        *sim_swap_ixs,
    ]
    sim_msg = MessageV0.try_compile(owner, sim_ixs, lookup_tables, blockhash)
    sim_tx = VersionedTransaction(sim_msg, [payer])

    sim_resp = await rpc_client.simulate_transaction(
        sim_tx,
        sig_verify=False,
        replace_recent_blockhash=True,
        commitment=Processed,
        accounts_addresses=[
            wsol_ata,
            *(account for account, _ in closeable_token_accounts),
        ],
        accounts_encoding="base64",
    )
    sim_val = sim_resp.value

    if sim_val.err is not None:
        return _result(
            "FAILED",
            f"Swap simulation failed: {sim_val.err}",
            logs=sim_val.logs or [],
            units_consumed=sim_val.units_consumed or 0,
        )

    if not sim_val.accounts or sim_val.accounts[0] is None:
        return _result("FAILED", "Simulation did not return the WSOL token account.")

    post_trade_wsol_lamports = decode_spl_token_amount(sim_val.accounts[0].data)
    gross_profit = post_trade_wsol_lamports - pre_trade_wsol_lamports

    fee_resp = await rpc_client.get_fee_for_message(sim_msg, commitment=Processed)
    transaction_fee = fee_resp.value
    if transaction_fee is None:
        return _result(
            "FAILED",
            "RPC did not return a transaction fee estimate for the fresh blockhash.",
            gross_profit=gross_profit,
            units_consumed=sim_val.units_consumed or 0,
        )

    if gross_profit <= 0:
        return _result(
            "SIM_ONLY",
            "The simulated route did not increase the WSOL ATA balance.",
            gross_profit=gross_profit,
            transaction_fee=transaction_fee,
            net_profit=gross_profit - transaction_fee,
            units_consumed=sim_val.units_consumed or 0,
        )

    dynamic_tip = min(
        max_tip_lamports,
        max(
            MIN_JITO_TIP_LAMPORTS,
            gross_profit * tip_share_bps // 10_000,
        ),
    )
    net_profit = gross_profit - transaction_fee - dynamic_tip
    result_values = {
        "gross_profit": gross_profit,
        "transaction_fee": transaction_fee,
        "jito_tip": dynamic_tip,
        "net_profit": net_profit,
        "units_consumed": sim_val.units_consumed or 0,
    }

    if net_profit < min_net_profit_lamports:
        return _result(
            "SIM_ONLY",
            "Net profit is below the configured minimum after transaction fee and Jito tip.",
            **result_values,
        )

    if not live_execution_enabled:
        return _result(
            "SIM_ONLY",
            "Profitable simulation; live bundle submission is disabled.",
            **result_values,
        )

    try:
        close_instructions = close_empty_token_account_instructions(
            owner,
            closeable_token_accounts,
            list(sim_val.accounts[1:]),
        )
    except ValueError as exc:
        return _result("FAILED", str(exc), **result_values)

    # The final swap's min_amount_out is the output of that swap, NOT the
    # resulting WSOL ATA balance. Therefore use the route's WSOL input amount,
    # not the entire pre-trade WSOL account balance.
    route_input_wsol_lamports = hops[0].quoted_amount_in
    required_final_swap_out = (
        route_input_wsol_lamports
        + transaction_fee
        + dynamic_tip
        + min_net_profit_lamports
    )

    close_sim_ixs = [
        set_compute_unit_limit(MAX_COMPUTE_UNITS),
        set_compute_unit_price(0),
        *sim_swap_ixs,
        *close_instructions,
    ]
    close_sim_msg = MessageV0.try_compile(
        owner,
        close_sim_ixs,
        lookup_tables,
        blockhash,
    )
    close_sim_tx = VersionedTransaction(close_sim_msg, [payer])
    close_simulation = await rpc_client.simulate_transaction(
        close_sim_tx,
        sig_verify=False,
        replace_recent_blockhash=True,
        commitment=Processed,
    )
    if close_simulation.value.err is not None:
        return _result(
            "FAILED",
            f"ATA cleanup simulation failed: {close_simulation.value.err}",
            logs=close_simulation.value.logs or [],
            **result_values,
        )

    units_used = close_simulation.value.units_consumed or 400_000
    result_values["units_consumed"] = units_used
    tight_cu_limit = min(
        MAX_COMPUTE_UNITS,
        max(200_000, math.ceil(units_used * 1.15)),
    )

    final_swap_ixs = compile_route_instructions(
        owner=owner,
        hops=hops,
        mint_to_ata=mint_to_ata,
        min_final_wsol_out=required_final_swap_out,
    )

    tip_account = random.choice(JITO_TIP_ACCOUNTS)
    final_ixs = [
        set_compute_unit_limit(tight_cu_limit),
        set_compute_unit_price(0),
        *final_swap_ixs,
        *close_instructions,
        transfer(
            TransferParams(
                from_pubkey=owner,
                to_pubkey=tip_account,
                lamports=dynamic_tip,
            )
        ),
    ]

    # Use a new blockhash for the actual transaction.
    final_blockhash_resp = await rpc_client.get_latest_blockhash(commitment=Processed)
    final_blockhash = final_blockhash_resp.value.blockhash
    final_msg = MessageV0.try_compile(owner, final_ixs, lookup_tables, final_blockhash)
    final_tx = VersionedTransaction(final_msg, [payer])

    final_simulation = await rpc_client.simulate_transaction(
        final_tx,
        sig_verify=False,
        replace_recent_blockhash=True,
        commitment=Processed,
    )
    if final_simulation.value.err is not None:
        return _result(
            "FAILED",
            f"Final transaction simulation failed: {final_simulation.value.err}",
            logs=final_simulation.value.logs or [],
            **result_values,
        )

    payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "sendBundle",
        "params": [
            [base64.b64encode(bytes(final_tx)).decode("ascii")],
            {"encoding": "base64"},
        ],
    }

    try:
        response = await http_client.post(JITO_TEST_URL, json=payload)
    except (httpx.ConnectTimeout, httpx.ConnectError) as exc:
        return _result(
            "FAILED",
            f"Could not connect to Jito ({type(exc).__name__}); "
            "bundle was not submitted and will not be retried automatically.",
            **result_values,
        )
    response.raise_for_status()

    try:
        jito_json = response.json()
    except ValueError as exc:
        return _result(
            "FAILED",
            f"Jito returned invalid JSON: {exc}",
            **result_values,
        )

    if jito_json.get("error"):
        return _result(
            "FAILED",
            f"Jito rejected the bundle: {jito_json['error']}",
            **result_values,
        )

    bundle_id = jito_json.get("result")
    if not isinstance(bundle_id, str) or not bundle_id:
        return _result(
            "FAILED",
            "Jito response did not contain a bundle ID.",
            **result_values,
        )

    return _result(
        "SUBMITTED",
        "Jito accepted the bundle; landing and execution are not yet confirmed.",
        bundle_id=bundle_id,
        submitted_at=datetime.now().astimezone().isoformat(timespec="seconds"),
        **result_values,
    )


def check_bundle_status(bundle_id: str):
    # url = JITO_STATUS_URL
    url = JITO_TEST_URL
    payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "getBundleStatuses",
        "params": [[bundle_id]],
    }
    resp = requests.post(url, json=payload, timeout=10)
    resp.raise_for_status()
    data = resp.json()

    # If bundle not found or not landed, result.value is null
    value = data.get("result", {}).get("value")
    if not value:
        return None  # Not found / not landed

    bundle = value[0]
    return {
        "bundle_id": bundle.get("bundle_id"),
        "slot": bundle.get("slot"),
        "confirmation_status": bundle.get(
            "confirmation_status"
        ),  # processed / confirmed / finalized
        "err": bundle.get("err"),
        "transactions": bundle.get("transactions"),
    }
