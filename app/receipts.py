import json

from .db import money

def build_receipt(cur, transfer_id):
    cur.execute("SELECT * FROM transfers WHERE transfer_id=%s", (transfer_id,))
    transfer = cur.fetchone()
    if not transfer:
        return None
    cur.execute("SELECT account_id,direction,amount FROM ledger_entries "
                "WHERE transfer_id=%s ORDER BY direction",
                (transfer_id,))
    entries = [{"account_id": str(e["account_id"]), "direction": e["direction"],
                "amount": money(e["amount"])} for e in cur.fetchall()]
    receipt = {
        "run_id": transfer["run_id"], "transfer_id": str(transfer["transfer_id"]),
        "from_account": str(transfer["from_account"]), "to_account": str(transfer["to_account"]),
        "amount": money(transfer["amount"]), "ledger": entries,
    }
    return json.dumps(receipt, sort_keys=True, indent=2).encode()
