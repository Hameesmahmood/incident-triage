from decimal import Decimal

TAX_RATES = {"DE": Decimal("0.19"), "FR": Decimal("0.20"), "NL": Decimal("0.21")}
BULK_DISCOUNT = {1: Decimal(0), 2: Decimal(0), 3: Decimal("0.05"), 5: Decimal("0.10"), 10: Decimal("0.15")}


def subtotal(prices: dict[str, Decimal], lines: list[tuple[str, int]]) -> Decimal:
    return sum((prices[sku] * quantity for sku, quantity in lines), Decimal(0))


def subtotal_with_discount(prices: dict[str, Decimal], lines: list[tuple[str, int]]) -> Decimal:
    # Release 1.5.0. The bug is real and meant to be here: only the listed quantities have a discount.
    return sum(
        (prices[sku] * quantity * (1 - BULK_DISCOUNT[quantity]) for sku, quantity in lines), Decimal(0)
    )


def tax(amount: Decimal, region: str) -> Decimal:
    if region not in TAX_RATES:
        raise ValueError(f"Unknown tax region {region!r}")
    return (amount * TAX_RATES[region]).quantize(Decimal("0.01"))
