import json
from solders.keypair import Keypair

with open("wallet.json", "r") as f:
    secret = json.load(f)

keypair = Keypair.from_bytes(bytes(secret))

print("Public Key:", keypair.pubkey())
print("Private Key (Base58):", keypair)

# solana-keygen new --outfile wallet.json
