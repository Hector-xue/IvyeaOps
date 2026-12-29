"""BI 金额以数据库已保存的数值为准，用十进制累加后才转换为 JSON 数值。"""
from decimal import Decimal
from fractions import Fraction


class _MoneySum:
    def __init__(self):
        self.value = None

    def step(self, number):
        if number is not None:
            x = Decimal(str(number))
            self.value = x if self.value is None else self.value + x

    def finalize(self):
        return float(self.value) if self.value is not None else None


class _BuyBoxOrder:
    """排序专用。相同的 95% 乘 3 再除 3 会产生浮点尾差，不能靠截断消除。"""

    def __init__(self):
        self.weighted = Fraction()
        self.weight = 0
        self.valid = True

    def step(self, rate, sessions):
        if sessions == 0:
            return
        if not (isinstance(sessions, (float, int)) and 0 < sessions <= 10**13 and int(sessions) == sessions
                and isinstance(rate, (float, int)) and 0 <= rate <= 1):
            self.valid = False
            return
        self.weighted += Fraction(str(rate)) * int(sessions)
        self.weight += int(sessions)

    def finalize(self):
        # SQLite 不接受 Fraction。以精确分数字符串传给 Python，在排序前还原。
        return str(self.weighted / self.weight) if self.valid and self.weight else None


def register(conn):
    conn.create_aggregate("money_sum", 1, _MoneySum)
    conn.create_aggregate("buy_box_order", 2, _BuyBoxOrder)
