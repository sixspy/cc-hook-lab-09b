"""投递配额服务兼容入口。"""
from app.services.扇出配额 import *  # noqa: F401,F403
from app.services.扇出配额 import (  # noqa: F401
    建立配额,
    装载壬号夹具,
    扣减额度,
    额度对账,
    额度读口,
    扇出一次,
    扇出详情,
    扇出列表,
    归档超支影子,
)
