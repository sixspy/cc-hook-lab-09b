"""失败测乙：超支影子不得被额度对账误标成“仍够四家”。"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pytest

_TMP = tempfile.mkdtemp(prefix="fan-quota-b-")
os.environ["数据目录"] = _TMP
os.environ["夹具目录"] = str(Path(__file__).resolve().parents[2] / "fixtures")

from app import db, seed
from app.services import 扇出配额

db.数据目录 = Path(_TMP)
db.库路径 = Path(_TMP) / "fan_quota_b.db"
seed.初始化库()


@pytest.fixture(autouse=True)
def _锁定本卷数据库():
    old = db.库路径
    db.库路径 = Path(_TMP) / "fan_quota_b.db"
    seed.初始化库()
    yield
    db.库路径 = old


def test_额度对账不把超支影子算作仍够四家():
    fix = 扇出配额.装载壬号夹具(剩余额度=2)
    first = 扇出配额.扇出一次(
        事件号=fix["事件号"],
        端点键列表=fix["端点键"],
        额度键=fix["额度键"],
        扇出号="FAN-B-正式",
    )
    assert first["剩余额度"] == 0

    # 另一笔四家扇出已经超支；按双写归档轨留影子，但影子不是正式成功。
    shadow = 扇出配额.归档超支影子(
        额度键=fix["额度键"],
        扇出号="FAN-B-影子",
        端点键列表=fix["端点键"],
        事件号=fix["事件号"],
    )
    assert shadow["影子"] is True
    assert shadow["正式成功"] is False

    report = 扇出配额.额度对账(fix["额度键"])
    read_set = 扇出配额.额度读口(fix["额度键"])

    assert report["剩余额度"] == 0
    assert report["仍够几家"] == 0
    assert report["仍够四家"] is False
    assert report["影子可算成功"] is False
    assert report["正式成功边数"] == 2
    assert report["超支影子数"] >= 1
    assert len(read_set["剩余仍够"]) == 0
    assert read_set["仍够四家"] is False

    with db.连接() as conn:
        # 额度行不能被影子回写成四家可用。
        q = conn.execute(
            "SELECT 剩余额度,已扣额度 FROM 配额账户 WHERE 额度键=?",
            (fix["额度键"],),
        ).fetchone()
        assert q["剩余额度"] == 0
        assert q["已扣额度"] == 2

        # 影子边可以读，但必须挂影子/归档标记，不能是正式成功。
        rows = conn.execute(
            "SELECT 正式成功, 是否影子 FROM 扇出边 WHERE 扇出号=?",
            ("FAN-B-影子",),
        ).fetchall()
        assert len(rows) == 4
        assert all(r["正式成功"] == 0 for r in rows)
        assert all(r["是否影子"] == 1 for r in rows)

    # 互证全文也必须能带上同一份额度口径，避免页面假绿。
    from app.services import 互证

    mutual = 互证.跑一次()
    quota_part = mutual.get("额度对账") or mutual.get("额度") or {}
    assert quota_part.get("仍够四家") is False
    assert quota_part.get("影子可算成功") is False
