import os
import os
import os
import os
import os
import os
import os
from typing import Any, Dict, List


def is_own_seller(seller: str) -> bool:
    return os.getenv("OWN_SELLER_NAME", "Mega Mercato").strip().lower() in str(seller or "").lower()


def group_quantity_observations(
    observations: List[Dict[str, Any]],
    scan_complete: bool = False,
    max_quantity: int = 30,
) -> List[Dict[str, Any]]:
    """Group consecutive observations with the same buy-box price and seller."""
    max_quantity = max(1, min(30, int(max_quantity)))
    cleaned = []
    seen_qty = set()
    for item in sorted(observations or [], key=lambda value: int(value.get("qty", 0))):
        try:
            qty = int(item["qty"])
            price = float(item["price"])
        except (KeyError, TypeError, ValueError):
            continue
        if qty < 1 or qty > max_quantity or price <= 0 or qty in seen_qty:
            continue
        seen_qty.add(qty)
        cleaned.append({
            "qty": qty,
            "price": price,
            "seller": str(item.get("seller") or "Amazon").strip() or "Amazon",
        })

    groups = []
    for item in cleaned:
        if groups:
            previous = groups[-1]
            same_offer = (
                abs(previous["price"] - item["price"]) < 0.001
                and previous["seller"].casefold() == item["seller"].casefold()
            )
        else:
            same_offer = False
        if same_offer:
            previous["end_qty"] = item["qty"]
            previous["observations"].append(item)
        else:
            groups.append({
                "start_qty": item["qty"],
                "end_qty": item["qty"],
                "price": item["price"],
                "seller": item["seller"],
                "observations": [item],
            })

    # The sheet and Seller Central support five tracked price runs total.
    # Mega Mercato runs remain in this count and are never filtered out.
    groups = groups[:5]
    for index, group in enumerate(groups):
        terminal_constant = (
            scan_complete
            and index == len(groups) - 1
            and group["end_qty"] >= max_quantity
        )
        if terminal_constant:
            qty_text = f"{group['start_qty']}++"
        elif group["start_qty"] == group["end_qty"]:
            qty_text = str(group["start_qty"])
        else:
            qty_text = f"{group['start_qty']}-{group['end_qty']}"
        group["desc"] = (
            f"QTY {qty_text} | ${group['price']:.2f} | {group['seller']}"
        )
    return groups


def choose_roi_candidate(evaluated: List[Dict[str, Any]], minimum_roi: float):
    """Choose the earliest profitable quantity meeting minimum_roi; never return an unprofitable tier."""
    for item in evaluated:
        if (
            isinstance(item.get("roi_pct"), (int, float))
            and item["roi_pct"] >= minimum_roi
        ):
            return item
    return None


def choose_profitable_candidate(
    evaluated: List[Dict[str, Any]], minimum_roi: float
):
    """Return only the earliest candidate meeting ROI; never return a loss tier."""
    for item in evaluated:
        if (
            isinstance(item.get("roi_pct"), (int, float))
            and item["roi_pct"] >= minimum_roi
        ):
            return item
    return None







