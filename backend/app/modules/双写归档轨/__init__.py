"""双写归档轨：超支派出只进影子/归档只读轨，不是正式成功。"""

NAME = "双写归档轨"

from app.services.扇出配额 import (  # noqa: E402,F401
    归档超支影子,
    额度对账,
    额度读口,
)


def 双写归档(*args, **kwargs):
    return 归档超支影子(*args, **kwargs)


def 双写两轨(*args, **kwargs):
    return 归档超支影子(*args, **kwargs)


__all__ = [
    "NAME",
    "归档超支影子",
    "额度对账",
    "额度读口",
    "双写归档",
    "双写两轨",
]
