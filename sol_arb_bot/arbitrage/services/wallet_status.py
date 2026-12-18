import asyncio
import os
from typing import Any

from django.db.models import Sum
from dotenv import load_dotenv
from solana.rpc.async_api import AsyncClient
from solana.rpc.commitment import Confirmed
from solana.rpc.models import TokenAccountOpts
from solders.keypair import Keypair
from solders.pubkey import Pubkey
from spl.token.constants import TOKEN_PROGRAM_ID, WRAPPED_SOL_MINT
from spl.token.instructions import get_associated_token_address

from arbitrage.models import JitoBundleResult

TOKEN_2022_PROGRAM_ID = Pubkey.from_string(
    "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"
)
LAMPORTS_PER_SOL = 1_000_000_000
RPC_TIMEOUT_SECONDS = 20.0


def _resolve_bot_pubkey() -> Pubkey | None:
    load_dotenv()
    private_key = os.getenv("BOT_PRIVATE_KEY_BASE58", "").strip()
    if private_key:
        return Keypair.from_base58_string(private_key).pubkey()

    public_key = os.getenv("WALLET_PUBLIC_KEY", "").strip()
    if public_key:
        return Pubkey.from_string(public_key)
    return None


def _lamports_to_sol(lamports: int | None) -> float:
    if lamports is None:
        return 0.0
    return lamports / LAMPORTS_PER_SOL


async def _fetch_onchain_wallet_status(
    rpc_url: str,
    owner: Pubkey,
) -> dict[str, Any]:
    client = AsyncClient(rpc_url, commitment=Confirmed, timeout=RPC_TIMEOUT_SECONDS)
    try:
        balance_resp = await client.get_balance(owner)
        sol_lamports = int(balance_resp.value)

        wsol_ata = get_associated_token_address(
            owner=owner,
            mint=WRAPPED_SOL_MINT,
            token_program_id=TOKEN_PROGRAM_ID,
        )
        try:
            wsol_resp = await client.get_token_account_balance(wsol_ata)
            wsol_lamports = int(wsol_resp.value.amount)
        except Exception:
            wsol_lamports = 0

        rent_lamports = 0
        ata_count = 0
        wsol_mint = str(WRAPPED_SOL_MINT)
        for program_id in (TOKEN_PROGRAM_ID, TOKEN_2022_PROGRAM_ID):
            opts = TokenAccountOpts(program_id=program_id)
            resp = await client.get_token_accounts_by_owner_json_parsed(
                owner, opts, commitment=Confirmed
            )
            for item in resp.value:
                ata_count += 1
                account_lamports = int(item.account.lamports)
                info = item.account.data.parsed["info"]
                token_amount = int(info["tokenAmount"]["amount"])
                # WSOL ATAs hold token balance as native lamports; subtract it
                # so rent_fee is only the rent-exempt reserve across ATAs.
                if info.get("mint") == wsol_mint:
                    rent_lamports += max(0, account_lamports - token_amount)
                else:
                    rent_lamports += account_lamports

        return {
            "sol_lamports": sol_lamports,
            "wsol_lamports": wsol_lamports,
            "rent_lamports": rent_lamports,
            "ata_count": ata_count,
        }
    finally:
        await client.close()


def get_bot_wallet_status() -> dict[str, Any]:
    load_dotenv()
    rpc_url = os.getenv("SOLANA_RPC_URL", "").strip()
    owner = _resolve_bot_pubkey()

    fee_totals = JitoBundleResult.objects.aggregate(
        transaction_fees=Sum("transaction_fee"),
        jito_tips=Sum("jito_tip"),
    )
    consumed_tx_fee_lamports = int(fee_totals["transaction_fees"] or 0)
    consumed_jito_tip_lamports = int(fee_totals["jito_tips"] or 0)

    status: dict[str, Any] = {
        "public_key": str(owner) if owner else "",
        "sol_lamports": None,
        "wsol_lamports": None,
        "rent_lamports": None,
        "ata_count": 0,
        "consumed_tx_fee_lamports": consumed_tx_fee_lamports,
        "consumed_jito_tip_lamports": consumed_jito_tip_lamports,
        "sol_balance": None,
        "wsol_balance": None,
        "rent_fee": None,
        "consumed_transaction_fee": _lamports_to_sol(consumed_tx_fee_lamports),
        "error": "",
    }

    if owner is None:
        status["error"] = "Bot wallet key is not configured."
        return status
    if not rpc_url:
        status["error"] = "SOLANA_RPC_URL is not configured."
        return status

    try:
        onchain = asyncio.run(_fetch_onchain_wallet_status(rpc_url, owner))
    except Exception as exc:
        status["error"] = f"Failed to fetch wallet balances: {exc}"
        return status

    status.update(
        {
            "sol_lamports": onchain["sol_lamports"],
            "wsol_lamports": onchain["wsol_lamports"],
            "rent_lamports": onchain["rent_lamports"],
            "ata_count": onchain["ata_count"],
            "sol_balance": _lamports_to_sol(onchain["sol_lamports"]),
            "wsol_balance": _lamports_to_sol(onchain["wsol_lamports"]),
            "rent_fee": _lamports_to_sol(onchain["rent_lamports"]),
        }
    )
    return status
