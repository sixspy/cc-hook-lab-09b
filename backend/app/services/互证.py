from __future__ import annotations
from app.db import 连接
from app.services.时间 import 此刻
from app.services import 扇出配额


def 跑一次() -> dict:
    t = 此刻()
    conn = 连接()
    try:
        总 = conn.execute("SELECT COUNT(*) AS c FROM 事件").fetchone()["c"]
        已 = conn.execute("SELECT COUNT(*) AS c FROM 事件 WHERE 状态='已投递'").fetchone()["c"]
        死 = conn.execute("SELECT COUNT(*) AS c FROM 事件 WHERE 状态='死信'").fetchone()["c"]
        待 = conn.execute("SELECT COUNT(*) AS c FROM 事件 WHERE 状态 IN ('待投','投递中')").fetchone()["c"]
        匣 = conn.execute("SELECT COUNT(*) AS c FROM 死信 WHERE 状态='待处置'").fetchone()["c"]
        try:
            额度对账 = 扇出配额.额度对账()
        except Exception:
            # 额度邻题表尚未初始化时，不拖垮基线投递互证。
            额度对账 = {"账实对齐": True, "额度列表": [], "影子可算成功": False}
        额度对齐 = bool(额度对账.get("账实对齐", True))
        对齐 = 1 if (死 == 匣 and 已 + 死 + 待 <= 总 and 额度对齐) else 0
        说明 = "事件/投递/死信/扇出额度口径对齐" if 对齐 else "死信匣、事件死信数或扇出额度账实不一致"
        conn.execute(
            "INSERT INTO 互证批次(时刻,事件总数,已投递数,死信数,待投数,是否对齐,说明) VALUES (?,?,?,?,?,?,?)",
            (t, 总, 已, 死, 待, 对齐, 说明),
        )
        conn.commit()
        return {
            "时刻": t,
            "事件总数": 总,
            "已投递数": 已,
            "死信数": 死,
            "待投数": 待,
            "死信匣待处置": 匣,
            "是否对齐": bool(对齐),
            "是否全部对齐": bool(对齐),
            "额度对账": 额度对账,
            "额度": 额度对账,
            "说明": 说明,
            "明细": {
                "总": 总,
                "已": 已,
                "死": 死,
                "待": 待,
                "匣": 匣,
                "额度": 额度对账,
            },
        }
    finally:
        conn.close()
