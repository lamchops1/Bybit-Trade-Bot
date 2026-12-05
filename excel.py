import re

from pathlib import Path
from datetime import datetime
from threading import Lock
from zoneinfo import ZoneInfo

from openpyxl import Workbook, load_workbook
from openpyxl.styles import PatternFill, Font, Alignment
from openpyxl.utils import get_column_letter

FILE_PATH = Path(__file__).resolve().parent / "bybit_bot_trade_log.xlsx"
SHEET_NAME = "ByBit Bot Trades"

EXCEL_LOCK = Lock()

HEADER_COLOUR = "D9D9D9"
OPEN_COLOUR = "E8E8E8"
PROFIT_COLOUR = "83E28E"
LOSS_COLOUR = "F1A983"
WHITE_COLOUR = "FFFFFF"

USD_FORMAT = '"$"#,##0.00" USD"'
LEVERAGE_FORMAT = '0.00"x"'
PERCENT_FORMAT = "0.00%"
DATE_FORMAT = "dd/mm/yyyy hh:mm:ss"

HEADERS = [
    "Date", "Type", "Coin", "Order ID", "Side", "Leverage", "Quantity",
    "Entry Price", "Stop Loss Price", "Liquidation Price", "Exit Price",
    "Money Spent", "Profit", "Risk-To-Reward", "Total Account Balance"
]


def initialise_excel(starting_balance=None):
    if FILE_PATH.exists():
        return

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = SHEET_NAME

    sheet.append(HEADERS)

    sheet["Q1"] = "Win Rate"
    sheet["R1"] = "Total Profit"

    sheet["T1"] = "Starting Balance"
    sheet["T2"] = starting_balance
    sheet["T2"].number_format = USD_FORMAT

    sheet.column_dimensions["T"].hidden = True

    header_fill = PatternFill(fill_type="solid", fgColor=HEADER_COLOUR)

    for column in list(range(1, 16)) + [17, 18]:
        cell = sheet.cell(row=1, column=column)
        cell.fill = header_fill
        cell.font = Font(bold=True)
        cell.alignment = Alignment(horizontal="left")

    # Set column widths
    widths = [24, 10, 13, 38, 10, 12, 14, 19, 19, 20, 19, 17, 17, 19, 26]

    for column, width in enumerate(widths, start=1):
        sheet.column_dimensions[get_column_letter(column)].width = width

    sheet.column_dimensions["P"].width = 4
    sheet.column_dimensions["Q"].width = 13
    sheet.column_dimensions["R"].width = 19

    sheet.freeze_panes = "A2"

    sheet["Q2"] = 0
    sheet["Q2"].number_format = PERCENT_FORMAT

    sheet["R2"] = 0
    sheet["R2"].number_format = USD_FORMAT

    workbook.save(FILE_PATH)
    workbook.close()


def get_last_trade_row(sheet):
    for row in range(sheet.max_row, 1, -1):

        if sheet.cell(row=row, column=1).value is not None:
            return row
    return 1


def get_next_trade_row(sheet, trade_date):
    last_row = get_last_trade_row(sheet)

    if last_row == 1:
        return 2

    last_date = sheet.cell(row=last_row, column=1).value

    if last_date.date() != trade_date.date():
        return last_row + 2
    return last_row + 1


def highlight_trade_row(sheet, row, trade_type, profit):
    if profit is not None:
        profit = float(re.search(r'-?\d+(?:\.\d+)?', profit).group())
    if trade_type == "Open":
        colour = OPEN_COLOUR
    elif profit is not None and profit > 0:
        colour = PROFIT_COLOUR
    elif profit is not None and profit < 0:
        colour = LOSS_COLOUR
    else:
        colour = WHITE_COLOUR

    fill = PatternFill(fill_type="solid", fgColor=colour)

    for column in range(1, 16):
        sheet.cell(row=row, column=column).fill = fill


def format_trade_row(sheet, row):
    sheet.cell(row=row, column=1).number_format = DATE_FORMAT
    sheet.cell(row=row, column=6).number_format = LEVERAGE_FORMAT
    sheet.cell(row=row, column=7).number_format = "0.########"

    for column in [8, 9, 10, 11, 12, 13, 15]:
        sheet.cell(row=row, column=column).number_format = USD_FORMAT

    sheet.cell(row=row, column=14).number_format = '0.00"x"'


def update_statistics(sheet):
    total_closed_positions = 0
    winning_positions = 0

    last_row = get_last_trade_row(sheet)

    for row in range(2, last_row + 1):

        trade_type = sheet.cell(row=row, column=2).value

        profit = sheet.cell(row=row, column=13).value

        if trade_type in ["CLOSE"]:

            total_closed_positions += 1

            profit = float(re.search(r'-?\d+(?:\.\d+)?', profit).group())

            if profit is not None and profit > 0:
                winning_positions += 1

    if total_closed_positions > 0:
        win_rate = winning_positions / total_closed_positions

    else:
        win_rate = 0

    sheet["Q2"] = win_rate
    sheet["Q2"].number_format = PERCENT_FORMAT

    starting_balance = sheet["T2"].value

    current_balance = sheet.cell(row=last_row, column=15).value
    current_balance = float(
        re.search(r'-?\d+(?:\.\d+)?', current_balance).group())

    if starting_balance is not None and current_balance is not None:
        total_profit = current_balance - starting_balance

    else:
        total_profit = 0

    sheet["R2"] = total_profit
    sheet["R2"].number_format = USD_FORMAT


def write(data, starting_balance=None):
    trade_type = re.search(r"Position:\s*(.+)", data).group(1).strip()
    order_id = re.search(r"Order ID:\s*(.+)", data).group(1).strip()
    coin = re.search(r"Coin:\s*(.+)", data).group(1).strip()
    leverage = re.search(r"Leverage:\s*(.+)", data).group(1).strip()
    money_spent = re.search(r"Money Spent:\s*(.+)", data).group(1).strip()
    entry_price = re.search(r"Entry Price:\s*(.+)", data).group(1).strip()
    quantity = re.search(r"Quantity:\s*(.+)", data).group(1).strip()
    account_balance = re.search(r"Total Balance:\s*(.+)",
                                data).group(1).strip()

    risk_to_reward = None

    if trade_type in ["CLOSE", "ROUNDTRIP CLOSE", "NOSEDIVE CLOSE"]:
        profit = re.search(r": \$([+-]?\d+(?:\.\d+)?) USD", data)
        profit = profit.group(1)
        exit_price = re.search(r"Exit Price:\s*(.+)", data).group(1).strip()
        stop_loss_price = None
        liquidation_price = None
        side = None

    else:
        side = re.search(r"Side:\s*(.+)", data).group(1).strip()
        stop_loss_price = re.search(r"Stop Loss Price:\s*(.+)",
                                    data).group(1).strip()
        liquidation_price = re.search(r"Liquidation Price:\s*(.+)",
                                      data).group(1).strip()
        profit = None
        exit_price = None

    trade_date = datetime.now(ZoneInfo("Australia/Melbourne"))
    trade_date = trade_date.astimezone(ZoneInfo("Australia/Melbourne"))
    trade_date = trade_date.replace(tzinfo=None)

    with EXCEL_LOCK:

        workbook = None

        # Temporary file protects the original workbook
        temp_path = FILE_PATH.with_name("bybit_bot_trades_temp.tmp.xlsx")

        try:
            initialise_excel(starting_balance)

            workbook = load_workbook(FILE_PATH)
            sheet = workbook[SHEET_NAME]

            if sheet["T2"].value is None:

                sheet["T2"] = (float(starting_balance) if starting_balance
                               is not None else float(account_balance))

            row = get_next_trade_row(sheet, trade_date)

            trade_data = [
                trade_date, trade_type, coin,
                str(order_id), side if side is not None else None, leverage,
                quantity, entry_price,
                stop_loss_price if stop_loss_price is not None else None,
                liquidation_price if liquidation_price is not None else None,
                exit_price if exit_price is not None else None, money_spent,
                profit if profit is not None else None,
                risk_to_reward if risk_to_reward is not None else None,
                account_balance
            ]

            for column, value in enumerate(trade_data, start=1):
                sheet.cell(row=row, column=column, value=value)

            highlight_trade_row(sheet, row, trade_type,
                                profit if profit is not None else None)

            format_trade_row(sheet, row)

            update_statistics(sheet)

            # Save to temporary file first
            workbook.save(temp_path)

            # Replace original file after successful save
            temp_path.replace(FILE_PATH)

            return True

        except PermissionError:

            return False

        finally:

            if workbook is not None:
                workbook.close()

            if temp_path.exists():
                temp_path.unlink()
