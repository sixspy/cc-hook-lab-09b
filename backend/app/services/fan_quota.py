"""English compatibility alias for the fan-out quota service."""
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

fan_out_once = 扇出一次
load_ren_fixture = 装载壬号夹具
reconcile_quota = 额度对账
quota_read_set = 额度读口
archive_overspend_shadow = 归档超支影子

__all__ = [
    "建立配额",
    "装载壬号夹具",
    "扣减额度",
    "额度对账",
    "额度读口",
    "扇出一次",
    "扇出详情",
    "扇出列表",
    "归档超支影子",
    "fan_out_once",
    "load_ren_fixture",
    "reconcile_quota",
    "quota_read_set",
    "archive_overspend_shadow",
]
