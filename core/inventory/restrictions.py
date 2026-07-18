def restriction_status_from_values(column_g="", column_i=""):
    """Return the original restricted value from G or I, otherwise blank."""
    column_g = " ".join(str(column_g or "").split())
    column_i = " ".join(str(column_i or "").split())
    restricted_markers = (
        "don't add inventory", "dont add inventory", "do not add inventory",
        "don't list", "dont list", "do not list", "do not sell",
        "not listed", "violation", "restricted", "restriction",
        "removed", "error", "blocked", "prohibited", "suspended",
        "deactivated", "suppressed", "complaint",
        "cannot sell", "can't sell", "cant sell",
    )

    def is_restricted(value):
        normalized = value.casefold().replace("’", "'")
        for safe_phrase in (
            "no restriction", "no restrictions", "not restricted", "unrestricted",
            "no violation", "no violations", "no error", "no errors",
        ):
            normalized = normalized.replace(safe_phrase, "")
        return any(marker in normalized for marker in restricted_markers)

    if is_restricted(column_g):
        return column_g
    if is_restricted(column_i):
        return column_i
    return ""


def stock_status_requires_zero(column_i=""):
    """Return True only for sheet stock statuses that require zero FBM stock."""
    normalized = " ".join(
        str(column_i or "").replace("_", " ").replace("-", " ").casefold().split()
    )
    return normalized in {"out of stock", "low stock"}
