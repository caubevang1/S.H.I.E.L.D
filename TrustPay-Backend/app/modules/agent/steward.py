from __future__ import annotations

import unicodedata
from typing import Any


def _normalize_name(raw: str) -> str:
    return unicodedata.normalize("NFC", raw).strip().casefold()


def format_vnd(amount: int) -> str:
    return f"{amount:,}".replace(",", ".") + " đ"


def reconcile_and_compute_spending_plan(
    *,
    existing_plan: dict[str, Any] | None,
    update_slots: dict[str, Any] | None,
    spending_summary: dict[str, Any],
    now_iso: str,
) -> dict[str, Any]:
    """Deterministically merge, reconcile with PostgreSQL ledger, and compute integer VND plan."""
    base: dict[str, Any] = (
        dict(existing_plan)
        if isinstance(existing_plan, dict) and not (update_slots or {}).get("resetPlan")
        else {}
    )

    reserved_vnd = int(base.get("reservedVnd") or 0)
    reserved_label = str(base.get("reservedLabel") or "Tiền nhà")

    raw_items: list[dict[str, Any]] = []
    if isinstance(base.get("items"), list):
        for entry in base["items"]:
            if isinstance(entry, dict) and isinstance(entry.get("itemId"), str):
                raw_items.append(dict(entry))

    items_by_id: dict[str, dict[str, Any]] = {
        str(item["itemId"]): item for item in raw_items
    }

    current_bill = spending_summary.get("currentBill")
    current_bill_dict = current_bill if isinstance(current_bill, dict) else None

    if isinstance(update_slots, dict):
        if update_slots.get("reservedVnd") is not None:
            reserved_vnd = max(0, int(update_slots["reservedVnd"]))
        raw_res_label = update_slots.get("reservedLabel")
        if isinstance(raw_res_label, str) and raw_res_label.strip():
            reserved_label = raw_res_label.strip()

        if update_slots.get("includeElectricityBill") is True and current_bill_dict is not None:
            bill_period = str(current_bill_dict.get("periodKey") or "CURRENT")
            bill_amount = int(current_bill_dict.get("amountVnd") or 0)
            bill_item_id = "bill:electricity:CURRENT"
            items_by_id[bill_item_id] = {
                "itemId": bill_item_id,
                "kind": "PAY_BILL",
                "label": f"Hóa đơn điện ({bill_period})",
                "recipientName": str(current_bill_dict.get("merchantName") or "Điện lực Demo"),
                "amountVnd": bill_amount,
                "status": "PAID" if current_bill_dict.get("status") == "PAID" else "PLANNED",
                "transactionId": None,
            }

        planned_transfers = update_slots.get("plannedTransfers")
        if isinstance(planned_transfers, list):
            for tf in planned_transfers:
                if not isinstance(tf, dict):
                    continue
                rec_name = str(tf.get("recipientName") or "").strip()
                if not rec_name:
                    continue
                norm = _normalize_name(rec_name)
                item_id = f"transfer:{norm}"
                if tf.get("remove") is True:
                    items_by_id.pop(item_id, None)
                    continue
                amt_raw = tf.get("amountVnd")
                if type(amt_raw) is not int or amt_raw < 1:
                    continue
                display_rec = "Mẹ" if norm == "mẹ" else rec_name
                items_by_id[item_id] = {
                    "itemId": item_id,
                    "kind": "TRANSFER",
                    "label": f"Gửi {display_rec}",
                    "recipientName": display_rec,
                    "amountVnd": amt_raw,
                    "status": "PLANNED",
                    "transactionId": None,
                }

    # Reconcile every plan item deterministically against real PostgreSQL transactions/bills.
    recent_txs = spending_summary.get("recentTransactions")
    tx_list = (
        [tx for tx in recent_txs if isinstance(tx, dict)]
        if isinstance(recent_txs, list)
        else []
    )
    used_tx_ids: set[str] = set()

    reconciled_items: list[dict[str, Any]] = []
    for item in items_by_id.values():
        entry = dict(item)
        kind = entry.get("kind")
        if kind == "PAY_BILL" and current_bill_dict is not None:
            entry["amountVnd"] = int(
                current_bill_dict.get("amountVnd") or entry.get("amountVnd") or 0
            )
            entry["label"] = f"Hóa đơn điện ({current_bill_dict.get('periodKey', 'CURRENT')})"
            if current_bill_dict.get("status") == "PAID":
                entry["status"] = "PAID"
                matched_bill_tx = next(
                    (
                        tx
                        for tx in tx_list
                        if tx.get("operation") == "PAY_BILL"
                        and str(tx.get("transactionId")) not in used_tx_ids
                    ),
                    None,
                )
                if matched_bill_tx is not None:
                    tx_id = str(matched_bill_tx["transactionId"])
                    used_tx_ids.add(tx_id)
                    entry["transactionId"] = tx_id
            else:
                entry["status"] = "PLANNED"
                entry["transactionId"] = None
        elif kind == "TRANSFER":
            norm_target = _normalize_name(str(entry.get("recipientName") or ""))
            amt_target = int(entry.get("amountVnd") or 0)
            matched_tf_tx = next(
                (
                    tx
                    for tx in tx_list
                    if tx.get("operation") == "TRANSFER"
                    and str(tx.get("transactionId")) not in used_tx_ids
                    and _normalize_name(str(tx.get("recipientDisplayName") or "")) == norm_target
                    and int(tx.get("totalVnd") or 0) == amt_target
                ),
                None,
            )
            if matched_tf_tx is not None:
                tx_id = str(matched_tf_tx["transactionId"])
                used_tx_ids.add(tx_id)
                entry["status"] = "PAID"
                entry["transactionId"] = tx_id
            else:
                entry["status"] = "PLANNED"
                entry["transactionId"] = None

        reconciled_items.append(entry)

    # Order bills before transfers for clarity
    reconciled_items.sort(
        key=lambda x: (0 if x.get("kind") == "PAY_BILL" else 1, str(x.get("itemId")))
    )

    balance_vnd = int(spending_summary["balanceVnd"])
    opening_balance_vnd = int(spending_summary["openingBalanceVnd"])
    paid_session_vnd = int(spending_summary["paidSessionVnd"])

    reserve_exceeds_balance = reserved_vnd > balance_vnd
    available_now_vnd = max(0, balance_vnd - reserved_vnd)
    planned_unpaid_vnd = sum(
        int(item["amountVnd"]) for item in reconciled_items if item.get("status") != "PAID"
    )
    shortfall_vnd = max(0, planned_unpaid_vnd - available_now_vnd)
    projected_remaining_vnd = max(0, available_now_vnd - planned_unpaid_vnd)
    total_scale_vnd = max(
        balance_vnd + paid_session_vnd,
        reserved_vnd + paid_session_vnd + planned_unpaid_vnd,
        1,
    )

    suggestions: list[str] = []
    if reserve_exceeds_balance:
        excess = reserved_vnd - balance_vnd
        suggestions.append(
            f"Khoản chừa \"{reserved_label}\" ({format_vnd(reserved_vnd)}) đang vượt số dư thực "
            f"({format_vnd(balance_vnd)}) là {format_vnd(excess)}. "
            f"Hãy giảm khoản chừa xuống ≤ {format_vnd(balance_vnd)}."
        )
    elif shortfall_vnd > 0:
        for item in reconciled_items:
            if item.get("status") == "PLANNED" and item.get("kind") == "TRANSFER":
                amt = int(item["amountVnd"])
                if amt > shortfall_vnd:
                    target_amt = amt - shortfall_vnd
                    suggestions.append(
                        f"Giảm khoản {item['label']} xuống tối đa {format_vnd(target_amt)} "
                        f"(giảm {format_vnd(shortfall_vnd)}) để giữ nguyên "
                        f"{format_vnd(reserved_vnd)} {reserved_label}."
                    )
        bill_item = next(
            (
                i
                for i in reconciled_items
                if i.get("kind") == "PAY_BILL" and i.get("status") == "PLANNED"
            ),
            None,
        )
        if bill_item is not None and int(bill_item["amountVnd"]) <= available_now_vnd:
            suggestions.append(
                f"Ưu tiên trả {bill_item['label']} "
                f"({format_vnd(int(bill_item['amountVnd']))}) trước "
                f"(trong phần khả dụng {format_vnd(available_now_vnd)})."
            )
        if reserved_vnd >= shortfall_vnd:
            suggestions.append(
                f"Hoặc tạm giảm khoản chừa \"{reserved_label}\" xuống "
                f"{format_vnd(reserved_vnd - shortfall_vnd)}."
            )

    bill_comparison = spending_summary.get("billComparison")
    return {
        "schemaVersion": 1,
        "balanceVnd": balance_vnd,
        "openingBalanceVnd": opening_balance_vnd,
        "paidSessionVnd": paid_session_vnd,
        "reservedLabel": reserved_label,
        "reservedVnd": reserved_vnd,
        "reserveExceedsBalance": reserve_exceeds_balance,
        "availableNowVnd": available_now_vnd,
        "plannedUnpaidVnd": planned_unpaid_vnd,
        "shortfallVnd": shortfall_vnd,
        "projectedRemainingVnd": projected_remaining_vnd,
        "segments": {
            "reservedVnd": reserved_vnd,
            "paidSessionVnd": paid_session_vnd,
            "plannedUnpaidVnd": planned_unpaid_vnd,
            "projectedRemainingVnd": projected_remaining_vnd,
            "shortfallVnd": shortfall_vnd,
            "totalScaleVnd": total_scale_vnd,
        },
        "items": reconciled_items,
        "suggestions": suggestions,
        "billComparison": bill_comparison if isinstance(bill_comparison, dict) else None,
        "updatedAt": now_iso,
    }


def format_steward_answer(
    plan_view: dict[str, Any],
    *,
    draft_created_label: str | None = None,
) -> str:
    """Format concise Vietnamese steward summary strictly from backend integer VND numbers."""
    bal = int(plan_view["balanceVnd"])
    reserved = int(plan_view["reservedVnd"])
    reserved_label = str(plan_view["reservedLabel"])
    available = int(plan_view["availableNowVnd"])
    planned_unpaid = int(plan_view["plannedUnpaidVnd"])
    shortfall = int(plan_view["shortfallVnd"])
    projected = int(plan_view["projectedRemainingVnd"])
    items = plan_view.get("items") or []

    parts: list[str] = [
        f"Số dư ví hiện tại là {format_vnd(bal)}.",
    ]
    if reserved > 0:
        if plan_view.get("reserveExceedsBalance"):
            parts.append(
                f"Khoản dự kiến chừa \"{reserved_label}\" ({format_vnd(reserved)}) đang lớn hơn "
                f"số dư thực của ví ({format_vnd(bal)}), nên phần khả dụng hiện còn 0 đ."
            )
        else:
            parts.append(
                f"Sau khi chừa {format_vnd(reserved)} cho {reserved_label}, "
                f"bạn còn {format_vnd(available)} có thể chi."
            )

    bill_cmp = plan_view.get("billComparison")
    bill_in_plan = any(
        isinstance(i, dict) and i.get("kind") == "PAY_BILL" for i in items
    )
    if bill_in_plan and isinstance(bill_cmp, dict):
        cur_amt = int(bill_cmp.get("currentAmountVnd") or 0)
        prev_amt = int(bill_cmp.get("previousAmountVnd") or 0)
        delta_vnd = int(bill_cmp.get("deltaVnd") or 0)
        delta_pct = str(bill_cmp.get("deltaPercentDisplay") or "")
        if prev_amt > 0:
            trend = "tăng" if delta_vnd >= 0 else "giảm"
            parts.append(
                f"Hóa đơn điện kỳ này là {format_vnd(cur_amt)} "
                f"({trend} {format_vnd(abs(delta_vnd))} / "
                f"{delta_pct} so với kỳ trước {format_vnd(prev_amt)})."
            )

    if planned_unpaid > 0:
        if shortfall > 0:
            parts.append(
                f"Tổng các khoản dự kiến chưa trả là {format_vnd(planned_unpaid)} → "
                f"đang thiếu {format_vnd(shortfall)} so với phần có thể chi "
                f"({format_vnd(available)})."
            )
            suggestions = plan_view.get("suggestions") or []
            if suggestions:
                parts.append(f"Gợi ý: {suggestions[0]}")
        else:
            parts.append(
                f"Tổng các khoản dự kiến là {format_vnd(planned_unpaid)} (đủ trong phần khả dụng); "
                f"nếu thực hiện hết, bạn vẫn còn dư {format_vnd(projected)}."
            )

    if draft_created_label:
        parts.append(
            f"Mình đã chuẩn bị 1 bản nháp {draft_created_label}. "
            "Ví chưa bị trừ tiền — hãy kiểm tra Trusted Draft Card và xác nhận bằng Demo PIN."
        )
    else:
        parts.append("Ví chưa bị trừ tiền (0 đ thay đổi sổ cái).")

    return " ".join(parts)
