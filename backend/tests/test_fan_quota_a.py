"""失败测甲：壬号四家端点，额度只够两家。

骨签：配额按整次扣，不够就停后段；不能只让第一家成功，却把四家额度扣满。
"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pytest

_TMP = tempfile.mkdtemp(prefix="fan-quota-a-")
os.environ["数据目录"] = _TMP
os.environ["夹具目录"] = str(Path(__file__).resolve().parents[2] / "fixtures")

from app import db, seed
from app.services import 扇出配额

db.数据目录 = Path(_TMP)
db.库路径 = Path(_TMP) / "fan_quota_a.db"
seed.初始化库()


@pytest.fixture(autouse=True)
def _锁定本卷数据库():
    old = db.库路径
    db.库路径 = Path(_TMP) / "fan_quota_a.db"
    seed.初始化库()
    yield
    db.库路径 = old


def test_壬号四家只扣前两家且后段额度不足停住():
    fix = 扇出配额.装载壬号夹具(剩余额度=2)

    rep = 扇出配额.扇出一次(
        事件号=fix["事件号"],
        端点键列表=fix["端点键"],
        额度键=fix["额度键"],
        扇出号="FAN-A-壬号",
    )
    detail = 扇出配额.扇出详情(rep["扇出号"])

    # 额度卡片：剩余 0，本次只实扣 2，而不是四家。
    assert rep["端点总数"] == 4
    assert rep["本次实扣"] == 2
    assert rep["已扣家数"] == 2
    assert rep["停止数"] == 2
    assert rep["剩余额度"] == 0
    assert detail["额度"]["剩余额度"] == 0
    assert detail["额度"]["本次实扣"] == 2

    # 扇出详情：前两家正式成功，后两家是“额度不足/停后段”，不得算成功。
    edges = detail["边"]
    assert [e["序号"] for e in edges] == [1, 2, 3, 4]
    assert [e["正式成功"] for e in edges] == [1, 1, 0, 0]
    assert [e["是否扣费"] for e in edges] == [1, 1, 0, 0]
    assert edges[0]["状态"] == "成功"
    assert edges[1]["状态"] == "成功"
    for edge in edges[2:]:
        blob = f'{edge["状态"]} {edge["原因"]}'
        assert "额度不足" in blob
        assert "停后段" in blob
        assert edge["正式成功"] in (0, False)

    # 跨表：额度行、正式扣费流水、派出边、投递流水必须账实一致。
    with db.连接() as conn:
        quota = conn.execute(
            "SELECT * FROM 配额账户 WHERE 额度键=?", (fix["额度键"],)
        ).fetchone()
        assert quota["剩余额度"] == 0
        assert quota["已扣额度"] == 2

        formal_edges = conn.execute(
            "SELECT COUNT(*) AS c FROM 扇出边 WHERE 扇出号=? AND 正式成功=1",
            (rep["扇出号"],),
        ).fetchone()["c"]
        stopped_edges = conn.execute(
            "SELECT COUNT(*) AS c FROM 扇出边 WHERE 扇出号=? AND 状态 LIKE '%停后段%'",
            (rep["扇出号"],),
        ).fetchone()["c"]
        assert formal_edges == 2
        assert stopped_edges == 2

        deducted = conn.execute(
            "SELECT COALESCE(SUM(扣费数), 0) AS n FROM 配额流水 "
            "WHERE 额度键=? AND 扇出号=? AND 是否正式=1",
            (fix["额度键"], rep["扇出号"]),
        ).fetchone()["n"]
        assert deducted == 2

        attempts = conn.execute(
            "SELECT COUNT(*) AS c FROM 投递尝试 WHERE 事件号=? AND 状态='成功'",
            (fix["事件号"],),
        ).fetchone()["c"]
        assert attempts == 2

    # 甲红条件的反向哨兵：绝不能只有第一家成功却按四家扣。
    assert not (rep["成功数"] == 1 and rep["本次实扣"] == 4)
    assert rep["整次成功"] is False
    assert "整次成功" not in rep or rep["整次成功"] is False
