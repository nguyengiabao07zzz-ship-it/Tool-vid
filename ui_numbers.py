"""Parse decimal fields shared by the desktop editors."""
import math


def parse_decimal(value):
    try:
        number = float(value.strip().replace(',', '.'))
    except ValueError:
        raise ValueError('Nhập số hợp lệ, ví dụ 1,5 hoặc 1.5.') from None
    if not math.isfinite(number):
        raise ValueError('Giá trị phải là số hữu hạn.')
    return number
