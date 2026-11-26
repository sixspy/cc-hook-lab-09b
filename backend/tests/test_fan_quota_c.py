"""争用失败测丙：两笔扇出用两个会话同时扣同一笔额度，剩余数不得互相覆盖。"""
from __future__ import annotations

import os
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

_TMP = tempfile.mkdtemp(prefix="fan-quota-c-")
os.environ["数据目录"] = _TMP
os.environ["夹具目录"] = str(Path(__file__).resolve().parents[2] / "fixtures")

from app import db, seed
from app.services import 入队, 扇出配额

db.数据目录 = Path(_TMP)
db.库路径 = Path(_TMP) / "fan_quota_c.db"
seed.初始化库()


@pytest.fixture(autouse=True)
def _锁定本卷数据库():
    old = db.库路径
    db.库路径 = Path(_TMP) / "fan_quota_c.db"
    seed.初始化库()
    yield
    db.库路径 = old


def _建事件(序号: int) -> str:
    ev = 入队.建事件(
        {
            "事件号": f"EVT-C-{序号}",
            "事件类型": "fanout.quota.race",
            "端点键": "ep-ren-01",
            "载荷摘要": f"race-{序号}",
        }
    )
    return ev["事件号"]


def test_两笔并发扇出不覆盖额度剩余且账实一致():
    endpoint_keys = [f"ep-ren-{i:02d}" for i in range(1, 5)]
    # 壬号夹具负责确保四个端点存在；这里给足两笔 × 四家 = 8。
    扇出配额.装载壬号夹具(剩余额度=8, 总额度=8)

    def 一轮(round_no: int):
        key = f"QUOTA-C-{round_no}"
        扇出配额.建立配额(key, 剩余额度=8, 总额度=8)
        e1 = _建事件(round_no * 2 + 1)
        e2 = _建事件(round_no * 2 + 2)

        def 第一笔():
            return 扇出配额.扇出一次(
                事件号=e1,
                端点键列表=endpoint_keys,
                额度键=key,
                扇出号=f"FAN-C-{round_no}-1",
            )

        def 第二笔():
            return 扇出配额.扇出一次(
                事件号=e2,
                端点键列表=endpoint_keys,
                额度键=key,
                扇出号=f"FAN-C-{round_no}-2",
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            r1_future = pool.submit(第一笔)
            r2_future = pool.submit(第二笔)
            r1 = r1_future.result(timeout=10)
            r2 = r2_future.result(timeout=10)

        with db.连接() as conn:
            q = conn.execute(
                "SELECT 剩余额度,已扣额度,版本号 FROM 配额账户 WHERE 额度键=?",
                (key,),
            ).fetchone()
            formal_edges = conn.execute(
                "SELECT COUNT(*) AS c FROM 扇出边 e "
                "JOIN 扇出批次 b ON b.扇出号=e.扇出号 "
                "WHERE b.额度键=? AND e.正式成功=1",
                (key,),
            ).fetchone()["c"]
            ledger = conn.execute(
                "SELECT COALESCE(SUM(扣费数),0) AS n FROM 配额流水 "
                "WHERE 额度键=? AND 是否正式=1",
                (key,),
            ).fetchone()["n"]

        # 两笔各四家、初始 8：串行扣额后都应完整成功。
        assert r1["成功数"] == 4, r1
        assert r2["成功数"] == 4, r2
        assert r1["本次实扣"] == 4
        assert r2["本次实扣"] == 4

        # 核心账实等式：额度行 = 流水 = 正式派出边，不能一个连接把另一个覆盖掉。
        assert formal_edges == 8
        assert ledger == 8
        assert q["已扣额度"] == 8
        assert q["剩余额度"] == 0
        assert q["剩余额度"] == 8 - formal_edges
        assert q["版本号"] >= 2

    for i in range(12):
        一轮(i)
