"""Customers router — CRM-lite CRUD + CSV import."""
from __future__ import annotations

import csv
import logging
import io
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile, File
from pydantic import ValidationError

from app.dependencies.auth import CurrentUser, get_current_user
from app.schemas.customer import (
    CustomerCreate, CustomerUpdate, CustomerOut, CustomerListResponse,
)
from app.services.firestore_service import customers_repo

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/customers", tags=["Customers"])


def _assert_owner(customer: dict, user: CurrentUser) -> None:
    if customer.get("userId") != user.sub:
        raise HTTPException(status_code=403, detail="Access denied.")


async def _get_customer_for_user(customer_id: str, user: CurrentUser) -> dict:
    customer = await customers_repo.get(customer_id)
    if not customer:
        raise HTTPException(status_code=404, detail="Customer not found.")
    _assert_owner(customer, user)
    return customer


# ── List ──────────────────────────────────────────────────────────────────────
@router.get("", response_model=CustomerListResponse)
async def list_customers(
    search: Optional[str] = Query(None),
    limit:  int           = Query(20, ge=1, le=100),
    offset: int           = Query(0, ge=0),
    user:   CurrentUser   = Depends(get_current_user),
):
    customers = await customers_repo.list(
        filters=[("userId", "==", user.sub)],
        order_by="createdAt", order_direction="DESCENDING",
        limit=limit, offset=offset,
    )
    if search:
        s = search.lower()
        customers = [
            c for c in customers
            if s in c.get("name", "").lower()
            or s in c.get("email", "").lower()
            or s in (c.get("company") or "").lower()
        ]
    total = await customers_repo.count(filters=[("userId", "==", user.sub)])
    return CustomerListResponse(items=customers, total=total)


# ── Create ────────────────────────────────────────────────────────────────────
@router.post("", response_model=CustomerOut, status_code=201)
async def create_customer(
    body: CustomerCreate,
    user: CurrentUser = Depends(get_current_user),
):
    data = body.model_dump()
    data["userId"] = user.sub
    return await customers_repo.create(data)


# ── Get one ───────────────────────────────────────────────────────────────────
@router.get("/{customer_id}", response_model=CustomerOut)
async def get_customer(
    customer_id: str,
    user: CurrentUser = Depends(get_current_user),
):
    return await _get_customer_for_user(customer_id, user)


# ── Update ────────────────────────────────────────────────────────────────────
@router.put("/{customer_id}", response_model=CustomerOut)
async def update_customer(
    customer_id: str,
    body: CustomerUpdate,
    user: CurrentUser = Depends(get_current_user),
):
    await _get_customer_for_user(customer_id, user)
    return await customers_repo.update(customer_id, body.model_dump(exclude_none=True))


# ── Delete ────────────────────────────────────────────────────────────────────
@router.delete("/{customer_id}", status_code=204)
async def delete_customer(
    customer_id: str,
    user: CurrentUser = Depends(get_current_user),
):
    await _get_customer_for_user(customer_id, user)
    await customers_repo.delete(customer_id)


# ── CSV import ────────────────────────────────────────────────────────────────
REQUIRED_CSV_COLUMNS = {"name", "email"}
MAX_CSV_BYTES = 2 * 1024 * 1024   # ~20k customers; the file is read into memory
MAX_CSV_ROWS = 2_000              # one Firestore write per row
MAX_REPORTED_ERRORS = 50


@router.post("/import", status_code=200)
async def import_customers_csv(
    file: UploadFile = File(...),
    user: CurrentUser = Depends(get_current_user),
):
    """
    Import customers from a CSV file.
    Expected columns: name, email, company (optional), phone (optional), notes (optional)

    - 400: not a .csv file, not UTF-8, or unparseable.
    - 422: the header lacks a required column (nothing is imported).
    - 200: {"imported": n, "errors": [...]} — invalid rows are skipped and reported.
    """
    if not (file.filename or "").lower().endswith(".csv"):
        raise HTTPException(status_code=400, detail="Only CSV files are supported.")

    contents = await file.read(MAX_CSV_BYTES + 1)
    if len(contents) > MAX_CSV_BYTES:
        raise HTTPException(status_code=413, detail="The CSV file is larger than 2 MB.")
    try:
        text = contents.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HTTPException(status_code=400, detail="The CSV file must be UTF-8 encoded.")

    reader = csv.DictReader(io.StringIO(text))
    try:
        header = {(h or "").strip().lower() for h in (reader.fieldnames or [])}
    except csv.Error:
        raise HTTPException(status_code=400, detail="Could not parse CSV file.")

    missing_columns = REQUIRED_CSV_COLUMNS - header
    if missing_columns:
        raise HTTPException(
            status_code=422,
            detail=(
                f"Missing required column(s): {', '.join(sorted(missing_columns))}. "
                "Expected columns: name, email, company, phone, notes."
            ),
        )

    imported = 0
    errors = []
    try:
        for line_no, raw in enumerate(reader, start=2):
            # DictReader stores extra values under the key None and fills short
            # rows with None values — both crashed the old `.strip()` with a 500.
            row = {
                key.strip().lower(): (value or "").strip()
                for key, value in raw.items()
                if isinstance(key, str)
            }
            if not any(row.values()):
                continue  # blank line
            if line_no - 1 > MAX_CSV_ROWS:
                errors.append(f"Only the first {MAX_CSV_ROWS} rows are imported; the rest were skipped.")
                break
            try:
                # Same validation as POST /customers (non-empty name, valid email).
                customer = CustomerCreate(
                    name=row.get("name", ""),
                    email=row.get("email", ""),
                    company=row.get("company") or None,
                    phone=row.get("phone") or None,
                    notes=row.get("notes") or None,
                )
            except ValidationError as exc:
                fields = sorted({str(err["loc"][0]) for err in exc.errors() if err.get("loc")})
                errors.append(f"Row {line_no}: invalid or empty {', '.join(fields)}, skipped.")
                continue
            try:
                await customers_repo.create({**customer.model_dump(), "userId": user.sub})
                imported += 1
            except Exception:  # noqa: BLE001
                logger.exception("customers import: row %d could not be saved", line_no)
                errors.append(f"Row {line_no}: could not be saved, skipped.")
    except csv.Error as exc:
        errors.append(f"CSV parse error near line {reader.line_num}: {exc}")

    if len(errors) > MAX_REPORTED_ERRORS:
        errors = errors[:MAX_REPORTED_ERRORS] + [f"…and {len(errors) - MAX_REPORTED_ERRORS} more."]
    return {"imported": imported, "errors": errors}
