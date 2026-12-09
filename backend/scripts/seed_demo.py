import json

from sqlalchemy import func, select

from src import reviews
from src.accounts import accounts, ensure_account, get_account
from src.business.boundary_demo import rows as boundary_rows
from src.business.demo import rows
from src.csv_input import canonicalize
from src.datasets import save_dataset
from src.security import ROLES, hash_password
from src.storage import engine, initialize

PASSWORD = "Yangfan-demo-2026"


def seed():
    demo = canonicalize(rows())
    boundary = canonicalize(boundary_rows())
    with engine.begin() as conn:
        for role in ROLES:
            email = f"{role}@demo.local"
            if get_account(conn, email) is None:
                ensure_account(conn, email, role, hash_password(PASSWORD))
        dataset, _ = save_dataset(conn, "demo.csv", demo, "seed")
        boundary_dataset, _ = save_dataset(
            conn, "yujing-junction-beiyuan-xiyuan.csv", boundary, "seed"
        )
        count = conn.execute(select(func.count()).select_from(accounts)).scalar_one()
    return {"accounts": count, "dataset_id": dataset["id"], "size": len(demo),
            "checksum": dataset["checksum"],
            "boundary_dataset_id": boundary_dataset["id"],
            "boundary_size": len(boundary),
            "boundary_checksum": boundary_dataset["checksum"]}


if __name__ == "__main__":
    initialize()
    print(json.dumps(seed()))
