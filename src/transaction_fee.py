from decimal import ROUND_HALF_EVEN, Decimal

from src.api_utils import CURRENCY_SYMBOL

CENT = Decimal("0.01")
ONE_CENT = Decimal("0.01")
SMALL_PRICE_THRESHOLD = Decimal("0.66")


def get_steam_transaction_fee() -> Decimal:
    # Reference: https://support.steampowered.com/kb_article.php?ref=6088-UDXM-7214#steamfee

    return Decimal("0.05")


def get_game_specific_transaction_fee() -> Decimal:
    # Reference: https://support.steampowered.com/kb_article.php?ref=6088-UDXM-7214#steamfee

    return Decimal("0.10")


def as_decimal(amount: Decimal | float | str) -> Decimal:
    # Normalize numeric inputs: JSON sentinels may be ints, API responses floats.
    if isinstance(amount, Decimal):
        return amount

    return Decimal(str(amount))


def to_cents(amount: Decimal | float) -> int:
    return int((as_decimal(amount) * 100).to_integral_value(rounding=ROUND_HALF_EVEN))


def round_to_cents(amount: Decimal | float) -> Decimal:
    return as_decimal(amount).quantize(CENT, rounding=ROUND_HALF_EVEN)


def get_ground_truth_sell_price_without_fee(
    sell_price_including_fee: Decimal | float,
) -> Decimal:
    # Reference: https://steamcommunity.com/discussions/forum/1/1679190184065722423/

    # Manual fit of the fee cost for small prices (less than or equal to 0.66€).
    # Comparisons are done in integer cents, to avoid float equality checks.
    price_in_cents = to_cents(sell_price_including_fee)

    if price_in_cents <= 21:
        total_fee_in_cents = 2
    elif price_in_cents <= 32:
        total_fee_in_cents = 3
    elif price_in_cents <= 43:
        total_fee_in_cents = 4
    elif price_in_cents == 44:
        total_fee_in_cents = 5
    elif price_in_cents <= 55:
        total_fee_in_cents = 6
    elif price_in_cents <= 66:
        total_fee_in_cents = 7
    else:
        error_message = (
            f"No ground-truth fee for prices above 0.66€: {sell_price_including_fee}"
        )
        raise ValueError(error_message)

    return Decimal(price_in_cents - total_fee_in_cents) / 100


def compute_sell_price_without_fee(
    sell_price_including_fee: Decimal | float,
) -> Decimal:
    # Caveat: this is not exact! The price without fee can be off by 1 cent!

    including_fee = as_decimal(sell_price_including_fee)
    price = including_fee

    ###

    steam_transaction_fee = get_steam_transaction_fee()

    steam_transaction_fee_price = max(
        ONE_CENT,
        price / (1 + steam_transaction_fee) * steam_transaction_fee,
    )
    price -= steam_transaction_fee_price

    ###

    game_specific_transaction_fee = get_game_specific_transaction_fee()

    game_specific_transaction_fee_price = max(
        ONE_CENT,
        price / (1 + game_specific_transaction_fee) * game_specific_transaction_fee,
    )
    price -= game_specific_transaction_fee_price

    ###

    total_fee_price = steam_transaction_fee_price + game_specific_transaction_fee_price

    sell_price_without_fee = including_fee - total_fee_price
    sell_price_without_fee = round_to_cents(sell_price_without_fee)

    # Manually adjust the fee cost for small prices (until I have access to the right formula)
    if including_fee <= SMALL_PRICE_THRESHOLD:
        sell_price_without_fee = get_ground_truth_sell_price_without_fee(
            including_fee,
        )

    return sell_price_without_fee


def main() -> bool:
    print("With fee\t\tWithout fee")
    for i in range(3, 25):
        sell_price_including_fee = Decimal(i) / 100
        sell_price_without_fee = compute_sell_price_without_fee(
            sell_price_including_fee,
        )
        print(
            f"{sell_price_including_fee:.2f}{CURRENCY_SYMBOL}\t--->\t{sell_price_without_fee:.2f}{CURRENCY_SYMBOL}",
        )

    return True


if __name__ == "__main__":
    main()
