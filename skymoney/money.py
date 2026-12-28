"""Rupees as India writes them: 12,34,567.89, never 1,234,567.89."""


def rupees(x: float, places: int = 0) -> str:
    whole, _, rest = f"{abs(x):.{places}f}".partition(".")
    head, tail = whole[:-3], whole[-3:]
    while head:
        head, tail = head[:-2], f"{head[-2:]},{tail}"
    return f"{'−' if x < 0 and (whole.strip('0') or rest.strip('0')) else ''}₹{tail}{'.' + rest if rest else ''}"
