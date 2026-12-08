"""Service 42 (v1 schema)."""


def handle(row):
    return {"user_id": row["user_id"], "amount_dollars": row["amount_dollars"]}
