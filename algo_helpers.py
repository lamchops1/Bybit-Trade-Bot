import time


def roundtrip_threshold_interpolation(entry_price, stop_loss, threshold):
    return entry_price + (entry_price - stop_loss) * threshold


def nosedive_threshold_interpolation(entry_price, stop_loss, threshold):
    return entry_price - (entry_price - stop_loss) * threshold


def price_percentage(current_price, target_price):
    return (current_price / target_price) * 100


def distance_percentage(reference_price, live_price, target_price):
    return (abs(reference_price - live_price) /
            abs(reference_price - target_price)) * 100


def optimum_stop_loss(buy_price, side, trendline, support, resistance):
    if side == "Buy":
        return buy_price - ((buy_price - min(trendline, support)))
    else:
        return buy_price + ((max(trendline, resistance) - buy_price))


def optimum_leverage(buy_price, stop_loss, side, max_leverage,
                     maintenance_margin, maintenance_margin_deduction,
                     theoretical_quantity):
    if side == "Buy":
        return min((0.93 * buy_price) /
                   (buy_price - stop_loss * (1 - maintenance_margin) -
                    maintenance_margin_deduction / theoretical_quantity),
                   max_leverage)
    else:
        return min((0.93 * buy_price) /
                   (stop_loss * (1 + maintenance_margin) - buy_price -
                    maintenance_margin_deduction / theoretical_quantity),
                   max_leverage)


def optimum_coin_amount(buy_price, leverage, funds, side):
    if side == "Buy":
        return (0.9174312 * leverage * funds) / buy_price
    else:
        return (1.0 * leverage * funds) / buy_price


def rate_of_change(current_price, previous_price):
    roc = abs((current_price - previous_price) / previous_price)
    return roc / (1 + roc)


def velocity(current_price, previous_price, current_time, previous_time):
    v = abs((current_price - previous_price) /
            (previous_price * (current_time - previous_time)))
    return v / (1 + v)


def acceleration(current_price, previous_price, third_price, current_time,
                 previous_time, third_time):
    current_velocity = (current_price - previous_price) / (current_time -
                                                           previous_time)
    previous_velocity = (previous_price - third_price) / (previous_time -
                                                          third_time)
    avg_time = ((current_time - previous_time) +
                (previous_time - third_time)) / 2
    a = abs((current_velocity - previous_velocity) / avg_time)
    return a / (1 + a)


def exponential_moving_average(current_price, last_five_prices,
                               last_twenty_prices):

    EMA_fast_prev = sum(last_five_prices) / 5
    EMA_slow_prev = sum(last_twenty_prices) / 20

    EMA_fast = (current_price * 0.333333) + (EMA_fast_prev * (1 - 0.333333))
    EMA_slow = (current_price * 0.09523) + (EMA_slow_prev * (1 - 0.09523))
    EMA = abs((EMA_fast - EMA_slow) / EMA_slow)

    return EMA / (1 + EMA)
