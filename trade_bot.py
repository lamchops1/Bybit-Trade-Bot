from bybit_helpers import *
from algo_helpers import *
from telegram import *
from excel import *

from enum import Enum, auto
from collections import deque

import threading
import queue
import time


class State(Enum):
    MONITORING = auto()
    REVERSING = auto()
    OPENING = auto()
    CLOSING = auto()
    LOGGING = auto()
    EVALUATING = auto()


class TradeBot:
    MAX_POSITIONS = 8
    INTERVAL = 15  # Only working with 15 minute charts
    TIMESTAMP_BUFFER = 15 * 60 * 1000
    ROUNDTRIP_THRESHOLD = 0.7
    NOSEDIVE_THRESHOLD = 0.7
    BREAK_EVEN_THRESHOLD = 0.04

    def __init__(self, session):
        self.session = session
        self.balance = get_balance(self.session)
        self.current_positions = get_positions(self.session)

        initialise_excel(round(float(self.balance["equity"]), 3))

        self.open_position = False
        self.update_position = False
        self.reverse_position = False

        self.finalised_order_ids = []
        self.live_prices = {}

        self.fail_safe_last_check = {}

        self.live_order_queue = queue.Queue(maxsize=1)
        self.incoming_trade_queue = queue.Queue(maxsize=1)
        self.bot_shutdown = threading.Event()
        self.tracker_ready = threading.Event()

    def check_fail_safes(self, position):

        symbol = position["symbol"]

        if time.time() - self.fail_safe_last_check.get(symbol, 0) < 15:
            return False

        end_time = get_current_time(self.session)

        timestamps = {
            "roundtrip": position["roundtrip_timestamp"],
            "nosedive": position["nosedive_timestamp"]
        }

        data = {}

        for check_type, start_time in timestamps.items():
            data[check_type] = get_past_low_high_prices(
                self.session, symbol, TradeBot.INTERVAL, start_time, end_time)
            time.sleep(0.5)

        self.fail_safe_last_check[symbol] = time.time()

        roundtrip_data = data["roundtrip"]
        nosedive_data = data["nosedive"]

        if roundtrip_data is not None:
            if self.check_roundtrip(position, roundtrip_data["lowest_price"],
                                    roundtrip_data["highest_price"],
                                    roundtrip_data["lowest_timestamp"],
                                    roundtrip_data["highest_timestamp"]):
                position["fail_type"] = "ROUNDTRIP CLOSE"
                print(f"Roundtrip has been detected on {symbol}!")
                return True

        if nosedive_data is not None:
            if self.check_nosedive(position, nosedive_data["lowest_price"],
                                   nosedive_data["highest_price"],
                                   nosedive_data["lowest_timestamp"],
                                   nosedive_data["highest_timestamp"]):
                position["fail_type"] = "NOSEDIVE CLOSE"
                print(f"Nosedive has been detected on {symbol}!")
                return True

    def check_roundtrip(self, position, lowest_price, highest_price,
                        lowest_timestamp, highest_timestamp):

        symbol = position["symbol"]
        if symbol not in self.live_prices:
            return False

        live_price = self.live_prices[symbol][-1]["mark_price"]
        side = position["side"]
        stop_loss = position["stop_loss"]
        break_even_price = position["break_even_price"]
        entry_price = position["entry_price"]
        roundtripped_midway = position["roundtripped_midway"]

        be_threshold = roundtrip_threshold_interpolation(
            break_even_price, stop_loss, TradeBot.BREAK_EVEN_THRESHOLD)

        tp_threshold = roundtrip_threshold_interpolation(
            entry_price, stop_loss, TradeBot.ROUNDTRIP_THRESHOLD)

        is_buy = side == "Buy"

        if roundtripped_midway:

            if is_buy:
                percentage = min((distance_percentage(tp_threshold, live_price,
                                                      be_threshold)
                                  if live_price < tp_threshold else 0), 100)

                failed = lowest_price <= be_threshold
            else:
                percentage = min((distance_percentage(tp_threshold, live_price,
                                                      be_threshold)
                                  if live_price > tp_threshold else 0), 100)

                failed = highest_price >= be_threshold

            store_live_failsafes(symbol, "Roundtrip", percentage)

            #print(f"Roundtrip for {symbol} is {round(percentage)}%")

            return failed

        else:

            if is_buy:
                roundtrip_midway_flagged = highest_price >= tp_threshold
                if roundtrip_midway_flagged:
                    position[
                        "roundtrip_timestamp"] = highest_timestamp + TradeBot.TIMESTAMP_BUFFER
                    position["roundtripped_midway"] = True
                    print(f"Roundtrip for {symbol} has reached halfway!")

            else:
                roundtrip_midway_flagged = lowest_price <= tp_threshold
                if roundtrip_midway_flagged:
                    position[
                        "roundtrip_timestamp"] = lowest_timestamp + TradeBot.TIMESTAMP_BUFFER
                    position["roundtripped_midway"] = True
                    print(f"Roundtrip for {symbol} has reached halfway!")

            store_live_failsafes(symbol, "Roundtrip", 0)

            #print(f"Roundtrip for {symbol} is 0%")

            return False

    def check_nosedive(self, position, lowest_price, highest_price,
                       lowest_timestamp, highest_timestamp):

        symbol = position["symbol"]
        if symbol not in self.live_prices:
            return False

        live_price = self.live_prices[symbol][-1]["mark_price"]
        side = position["side"]

        stop_loss = position["stop_loss"]
        entry_price = position["entry_price"]

        nosedived_midway = position["nosedived_midway"]

        is_buy = side == "Buy"

        be_threshold = nosedive_threshold_interpolation(
            entry_price, stop_loss, -TradeBot.BREAK_EVEN_THRESHOLD)

        nd_threshold = nosedive_threshold_interpolation(
            entry_price, stop_loss, TradeBot.NOSEDIVE_THRESHOLD)

        if nosedived_midway:
            if is_buy:
                percentage = min((distance_percentage(nd_threshold, live_price,
                                                      be_threshold)
                                  if live_price > nd_threshold else 0), 100)

                failed = highest_price >= be_threshold
            else:
                percentage = min((distance_percentage(nd_threshold, live_price,
                                                      be_threshold)
                                  if live_price < nd_threshold else 0), 100)

                failed = lowest_price <= be_threshold

            store_live_failsafes(symbol, "Nosedive", percentage)

            #print(f"Nosedive for {symbol} is {round(percentage)}%")

            return failed

        else:
            if is_buy:
                nosedive_midway_flagged = lowest_price <= nd_threshold

                if nosedive_midway_flagged:
                    position[
                        "nosedive_timestamp"] = lowest_timestamp + TradeBot.TIMESTAMP_BUFFER
                    position["nosedived_midway"] = True
                    print(f"Nosedive for {symbol} has reached halfway!")

            else:
                nosedive_midway_flagged = highest_price >= nd_threshold

                if nosedive_midway_flagged:
                    position[
                        "nosedive_timestamp"] = highest_timestamp + TradeBot.TIMESTAMP_BUFFER
                    position["nosedived_midway"] = True
                    print(f"Nosedive for {symbol} has reached halfway!")

            store_live_failsafes(symbol, "Nosedive", 0)

            #print(f"Nosedive for {symbol} is 0%")

            return False

    def price_surge_check(self, price_data, surge_tracker, symbol):
        roc = rate_of_change(price_data[-1]["last_price"],
                             price_data[-2]["last_price"])

        v = velocity(price_data[-1]["last_price"],
                     price_data[-2]["last_price"], price_data[-1]["time"],
                     price_data[-2]["time"])

        a = acceleration(price_data[-1]["last_price"],
                         price_data[-2]["last_price"],
                         price_data[-3]["last_price"], price_data[-1]["time"],
                         price_data[-2]["time"], price_data[-3]["time"])

        prices = [p["last_price"] for p in price_data]
        ema = exponential_moving_average(prices[-1], prices[-5:], prices[-20:])

        surge = 0.3 * v + 0.25 * roc + 0.2 * a + 0.25 * ema

        surge_tracker[symbol].append(surge)
        surge_prices = surge_tracker[symbol]
        moving_average_surge = round(sum(surge_prices) / len(surge_prices), 3)

        if moving_average_surge > 0.7 and time.time(
        ) - price_data["last_surge"] > 3600:
            send(
                f"{symbol} is experiencing a price surge of {moving_average_surge} in the past 10 seconds!"
            )
            price_data["last_surge"] = time.time()

        # print(
        #     f"Price surge for {symbol} is {round(surge,3)} and moving average surge is {round(moving_average_surge,3)}"
        # )

    def analyse_position(self):

        if self.current_positions is None:
            return

        for position in self.current_positions:
            position["failed"] = self.check_fail_safes(position)

    def check_account_eligibility(self, reverse=False):
        balance = float(get_balance(self.session)["wallet_balance"])

        if self.current_positions is None and balance > 5.0:
            print("Account is eligible to open a new position")
            return True, balance

        if (len(self.current_positions) < TradeBot.MAX_POSITIONS
                and balance > 5.0) or (reverse and balance > 5.0):
            print("Account is eligible to open a new position")
            return True, balance
        else:
            self.incoming_trade_queue.get()
            self.incoming_trade_queue.task_done()
            print("Account is not eligible to open a new position!")
            return False, None

    def calculate_optimum_position(self, funds):
        max_leverage, mmr, mm_deduction, theoretical_quantity = get_position_constraints(
            self.session,
            self.live_prices[self.trade["symbol"]][-1]["last_price"],
            self.trade["symbol"], self.trade["side"], funds)
        osl = optimum_stop_loss(
            self.live_prices[self.trade["symbol"]][-1]["last_price"],
            self.trade["side"], self.trade["trendline"], self.trade["support"],
            self.trade["resistance"])
        ol = optimum_leverage(
            self.live_prices[self.trade["symbol"]][-1]["last_price"], osl,
            self.trade["side"], max_leverage, mmr, mm_deduction,
            theoretical_quantity)
        oca = optimum_coin_amount(
            self.live_prices[self.trade["symbol"]][-1]["last_price"], ol,
            funds, self.trade["side"])

        return osl, ol, oca

    def reset(self, order_id, order_status):
        self.finalised_order_ids.remove((order_id, order_status))
        self.update_position = False
        self.open_position = False
        self.reverse_position = False
        self.trade = None
        self.live_order_queue.task_done()
        if not self.incoming_trade_queue.empty():
            self.incoming_trade_queue.get()
            self.incoming_trade_queue.task_done()

    def initialise_tracker(self):
        self.price_tracker_thread = threading.Thread(target=self.price_tracker,
                                                     daemon=True)
        self.price_tracker_thread.start()

        print("Waiting for price tracker to accumulate 20 most recent data...")
        while not self.tracker_ready.wait(timeout=3):
            if self.bot_shutdown.is_set():
                print("Failed to obtain price data, shutting down TradeBot.")
            symbol = next(iter(self.live_prices))
            length = len(self.live_prices[symbol])
            print(f"Price tracker has obtained {length}/20 prices!")

    def price_tracker(self):

        ready = False
        surge_tracker = {}

        symbols = [
            "HYPEUSDT", "ETHUSDT", "DOGEUSDT", "XRPUSDT", "SOLUSDT", "ADAUSDT",
            "LINKUSDT", "SUIUSDT"
        ]

        while not self.bot_shutdown.is_set():

            for symbol in symbols:

                if self.bot_shutdown.is_set():
                    break

                live_prices = get_price(self.session, symbol)
                time.sleep(0.1)

                if not live_prices:
                    continue

                if symbol not in self.live_prices:
                    self.live_prices[symbol] = deque(maxlen=20)
                    surge_tracker[symbol] = deque(maxlen=10)

                self.live_prices[symbol].append({
                    "last_price":
                    live_prices["last_price"],
                    "mark_price":
                    live_prices["mark_price"],
                    "index_price":
                    live_prices["index_price"],
                    "time":
                    time.time(),
                    "last_surge":
                    0
                })

                if len(self.live_prices[symbol]) == 20:
                    if not ready:
                        self.tracker_ready.set()
                        ready = True
                    self.price_surge_check(self.live_prices[symbol],
                                           surge_tracker, symbol)

            report_online("Price Tracker")

    def receiver(self, trade):
        if self.bot_shutdown.is_set():
            return

        self.incoming_trade_queue.join()
        self.trade = trade
        position_exists = False

        if not self.current_positions:
            self.incoming_trade_queue.put(self.trade)
            self.open_position = True
            print("Coin not in positions, preparing to open position!")
            return

        for position in self.current_positions:
            if position["symbol"] == trade["symbol"]:
                print("Coin is found in positions!")

                position_exists = True

                if position["side"] != trade["side"]:
                    print(
                        "Coin is found in opposite direction, preparing to reverse position!"
                    )
                    self.incoming_trade_queue.put(self.trade)
                    self.reverse_position = True
                    break

        if not position_exists:
            self.incoming_trade_queue.put(self.trade)
            self.open_position = True
        else:
            print(f"Position already exists for {trade['symbol']}!")

    def initialise_manager(self):
        self.position_manager_thread = threading.Thread(
            target=self.position_manager, daemon=True)
        self.position_manager_thread.start()

    def position_manager(self):

        while not self.bot_shutdown.is_set():

            if self.bot_shutdown.is_set():
                break

            self.live_order_queue.join()

            if not self.finalised_order_ids and self.current_positions:
                autoclosed_order_ids = check_autoclosed_order_id(
                    self.session, self.current_positions,
                    TradeBot.MAX_POSITIONS)
                if autoclosed_order_ids:
                    print("An autoclosed position has been detected!")
                    self.finalised_order_ids = autoclosed_order_ids

            if self.finalised_order_ids:
                order_id, order_status = self.finalised_order_ids[0]
                if order_status in [
                        "CLOSE", "ROUNDTRIP CLOSE", "NOSEDIVE CLOSE"
                ]:
                    closed_orders_ids = confirm_closed_order_id(
                        self.session, order_id)

                    if closed_orders_ids:
                        self.live_order_queue.put(
                            (closed_orders_ids, order_status))
                        self.update_position = True

                else:
                    if order_id == "no-trade-dummy-order-id":
                        self.incoming_trade_queue.get()
                        self.incoming_trade_queue.task_done()
                        self.finalised_order_ids.remove(
                            (order_id, order_status))
                        continue
                    opened_orders_ids = confirm_opened_order_id(
                        self.session, order_id)
                    if opened_orders_ids:
                        self.live_order_queue.put(
                            (opened_orders_ids, order_status))
                        self.update_position = True

            report_online("Position Manager")
            time.sleep(0.1)

    def validate_stop_loss(self):

        stop_loss_modified = False

        for position in self.current_positions:
            symbol = position["symbol"]

            ok_stop_loss_long = position["side"] == "Buy" and position[
                "stop_loss"] > position["liquidation_price"]
            ok_stop_loss_short = position["side"] == "Sell" and position[
                "stop_loss"] < position["liquidation_price"]

            if ok_stop_loss_long or ok_stop_loss_short:
                continue
            else:
                modify_stop_loss(self.session, position["symbol"],
                                 position["liquidation_price"],
                                 position["entry_price"])
                stop_loss_modified = True
                print(
                    f"Coin {symbol} did not have a safe stop loss and was modified!"
                )
                time.sleep(1)

        return stop_loss_modified

    def run(self):
        self.run_bot_thread = threading.Thread(target=self.run_bot,
                                               daemon=True)
        self.run_bot_thread.start()

    def run_bot(self):

        print("TradeBot now running!\n")

        self.bot = State.MONITORING

        while not self.bot_shutdown.is_set():

            if self.bot_shutdown.is_set():
                return

            report_online("Bot")

            match self.bot:

                case State.MONITORING:

                    if self.open_position:
                        self.bot = State.OPENING
                        continue
                    if self.reverse_position:
                        self.bot = State.REVERSING
                        continue
                    if self.update_position:
                        self.bot = State.EVALUATING
                        continue
                    if not self.current_positions:
                        continue
                    for position in self.current_positions:
                        if position["failed"] and not position["closed"]:
                            self.bot = State.CLOSING
                            continue
                        else:
                            position["failed"] = self.check_fail_safes(
                                position)
                            continue

                case State.REVERSING:
                    for position in self.current_positions:
                        if self.trade["symbol"] == position["symbol"]:
                            self.finalised_order_ids.append(
                                (close_position(self.session,
                                                position["symbol"],
                                                position["side"],
                                                position["size"],
                                                position_idx=0), "CLOSE"))
                            ready = wait_for_reversal(self.session,
                                                      position["symbol"])
                            eligible, balance = self.check_account_eligibility(
                                reverse=True)
                            if eligible and ready:
                                stop_loss, leverage, coins = self.calculate_optimum_position(
                                    balance / 20)
                                self.finalised_order_ids.append(
                                    (open_position(self.session,
                                                   self.trade["symbol"],
                                                   self.trade["side"],
                                                   coins,
                                                   stop_loss,
                                                   leverage,
                                                   position_idx=0),
                                     "REVERSAL"))
                                print(f"\nProcessing a reverse position!\n"
                                      f"Symbol: {self.trade['symbol']}\n"
                                      f"Side: {self.trade['side']}\n"
                                      f"Leverage: {leverage}\n"
                                      f"Coins: {coins}\n"
                                      f"Stop Loss: {stop_loss}\n")
                                self.reverse_position = False
                                self.bot = State.MONITORING
                                continue

                case State.OPENING:
                    eligible, balance = self.check_account_eligibility()
                    if eligible:
                        stop_loss, leverage, coins = self.calculate_optimum_position(
                            balance / 10)
                        self.finalised_order_ids.append(
                            (open_position(self.session,
                                           self.trade["symbol"],
                                           self.trade["side"],
                                           coins,
                                           stop_loss,
                                           leverage,
                                           position_idx=0), "OPEN"))
                        print(f"\nProcessing an open position!\n"
                              f"Symbol: {self.trade['symbol']}\n"
                              f"Side: {self.trade['side']}\n"
                              f"Leverage: {leverage}\n"
                              f"Coins: {coins}\n"
                              f"Stop Loss: {stop_loss}\n")
                    self.open_position = False
                    self.bot = State.MONITORING
                    continue

                case State.CLOSING:
                    for position in self.current_positions:
                        if position["failed"]:
                            self.finalised_order_ids.append(
                                (close_position(self.session,
                                                position["symbol"],
                                                position["side"],
                                                position["size"],
                                                position_idx=0),
                                 position["fail_type"]))
                            remove_live_failsafes(position["symbol"])
                            position["failed"] = False
                            position["closed"] = True
                            print(f"\nProcessing a close position!\n"
                                  f"Symbol: {position['symbol']}\n"
                                  f"Side: {position['side']}\n"
                                  f"Coins: {position['size']}\n")
                    self.bot = State.MONITORING
                    continue

                case State.EVALUATING:
                    self.balance = get_balance(self.session)
                    self.current_positions = get_positions(self.session)
                    if self.validate_stop_loss():
                        self.current_positions = get_positions(self.session)
                    self.analyse_position()
                    self.bot = State.LOGGING
                    continue

                case State.LOGGING:
                    order_id, order_status = self.live_order_queue.get()
                    message = get_execution_overview(self.session, order_id,
                                                     order_status,
                                                     self.balance,
                                                     self.current_positions,
                                                     TradeBot.MAX_POSITIONS)
                    send(message)
                    print("Position confirmation sent to telegram!")
                    write(message, round(float(self.balance["equity"]), 3))
                    print("Position confirmation written to excel!")
                    self.reset(order_id, order_status)
                    self.bot = State.MONITORING
                    continue

    def shutdown(self):

        self.bot_shutdown.set()
        threads = [
            self.price_tracker_thread, self.position_manager_thread,
            self.run_bot_thread
        ]

        for thread in threads:
            if thread and thread.is_alive():
                thread.join(timeout=10)
        print("TradeBot successfully shutdown.")
        print("Hoping the TradeBot made you cash.\n")


# STRAGETY:
# If coin is bought, close at sell signal if sell signal comes first before anything else
# If coin is rising after buy and exceeds 75% of 1.0 rtr then starts coming down, close trade if break even price is hit
# If coin is falling after buy and continues to fall, accept stop loss
# If coin is falling after buy and exceeds 40% of 1.0 rtr then starts rising, close trade if break even price is hit

# QUEUE:
# self.live_order_queue.put(order) adds a task and increments unfailed_tasks.
# self.live_order_queue.join() blocks if unfailed_tasks > 0.
# self.live_order_queue.get() retrieves the task but does not unblock join().
# self.live_order_queue.task_done() decrements unfailed_tasks
# When unfailed_tasks == 0, join() unblocks.

# receiver()
# Step 1: Alert A arrives:            signal_queue = [A]        incoming_trade_queue = []
# Step 2: Alert A put in trade queue: signal_queue = []         incoming_trade_queue = [A]
# Step 3: Alert B and C arrive:       signal_queue = [B, C]     incoming_trade_queue = [A]
# Step 4: Alert A finishes task       signal_queue = [C]        incoming_trade_queue = [B]
# Step 5: Alert B finishes task       signal_queue = []         incoming_trade_queue = [C]

#position_manager()
# For reversed positions:
# Closed order ids is returned, self.live_order_queue.put(("CLOSED", closed_orders_ids)) is executed and fills the queue
# Opened order ids is returned, self.live_order_queue.put(("OPENED", opened_orders_ids)) is blocked and cannot execute as queue is full
# Queue unblocks when self.live_order_queue.get() is executed, and self.live_order_queue.put(("OPENED", opened_orders_ids)) will execute

#check_fail_safes()
# Roundtrip - The coin has already rose to near its TP (>75%) but didn't actually hit the TP and has gone back down to entry price.
# Nosedive - The coin has immediately dropped after opening the position
# Solution: Check current price. If below entry price and currently falling, sell now. If below entry price and rising, wait and sell at first fall.
# If above entry price, if falling, sell. If rising, wait until TP or sell at next fall.

# For closed/opened only positions:
# Closed/Opened order ids is returned, self.live_order_queue.put(("CLOSED", closed_orders_ids)) is executed and fills the queue
# self.live_order_queue.join() blocks any further future execution until task in queue is done with task_done()

# .join() is blocked when the queue has an unfailed task
# .join() is unblocked when the queue task is failed from when .task_done() is executed
#
# Maker fee (non-vip) 0.02% of total position
# Taker fee (non-vip) 0.0055% of total position
# Funding fee 0.0037%
