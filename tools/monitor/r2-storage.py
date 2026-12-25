#!/usr/bin/env python3
from settings import load_env, required, r2_client, storage_totals

load_env()
count, size = storage_totals(r2_client(), required("R2_BUCKET"))
print(f"objects={count}")
print(f"bytes={size}")
print(f"gb={size / 1e9:.2f}")
print(f"gib={size / 1024 ** 3:.2f}")
