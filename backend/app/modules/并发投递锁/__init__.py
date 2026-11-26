"""并发投递锁：用 BEGIN IMMEDIATE 和条件更新防止额度丢失更新。"""

NAME = "并发投递锁"

from app.services.扇出配额 import (  # noqa: E402,F401
    扣减额度,
    扇出一次,
)


def 原子扣减(*args, **kwargs):
    return 扣减额度(*args, **kwargs)


def 锁定并扇出(*args, **kwargs):
    return 扇出一次(*args, **kwargs)


__all__ = ["NAME", "扣减额度", "扇出一次", "原子扣减", "锁定并扇出"]
