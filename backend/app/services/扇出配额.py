from __future__ import annotations

"""扇出配额服务。

骨签：配额按整次扣，不够就停后段。

实现形态选“切流账册锁定”：同一 SQLite 写事务里先 ``BEGIN IMMEDIATE``
锁住额度行，再按本次实际可派出的前 N 家整段扣额并写派出边。超支尝试可以
通过 :func:`归档超支影子` 进入只读影子归档，但影子永远不是正式成功。
"""

import uuid
from typing import Any, Iterable

from app import db
from app.db import 连接
from app.services.时间 import 此刻

配额键别名 = ("额度键", "配额键", "quota_key", "quotaKey")
端点列表别名 = (
    "端点键列表",
    "端点列表",
    "端点目录",
    "端点键s",
    "endpoints",
    "targets",
    "endpoint_keys",
)
事件号别名 = ("事件号", "event_id", "eid", "事件ID")
扇出号别名 = ("扇出号", "fanout_id", "fan_id")


def _id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:12]}"


def _pick(body: dict, names: Iterable[str], default: Any = None) -> Any:
    for name in names:
        value = body.get(name)
        if value is not None:
            return value
    return default


建表SQL = """
CREATE TABLE IF NOT EXISTS 配额账户 (
  额度键 TEXT PRIMARY KEY,
  名称 TEXT NOT NULL DEFAULT '',
  总额度 INTEGER NOT NULL DEFAULT 0,
  剩余额度 INTEGER NOT NULL DEFAULT 0,
  已扣额度 INTEGER NOT NULL DEFAULT 0,
  冻结额度 INTEGER NOT NULL DEFAULT 0,
  版本号 INTEGER NOT NULL DEFAULT 0,
  单位 TEXT NOT NULL DEFAULT '家',
  更新时 TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS 配额流水 (
  流水号 TEXT PRIMARY KEY,
  额度键 TEXT NOT NULL,
  扇出号 TEXT NOT NULL DEFAULT '',
  事件号 TEXT NOT NULL DEFAULT '',
  变动数 INTEGER NOT NULL DEFAULT 0,
  扣费数 INTEGER NOT NULL DEFAULT 0,
  剩余后 INTEGER NOT NULL DEFAULT 0,
  类型 TEXT NOT NULL DEFAULT '实扣',
  是否正式 INTEGER NOT NULL DEFAULT 1,
  是否影子 INTEGER NOT NULL DEFAULT 0,
  时刻 TEXT NOT NULL,
  说明 TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS 扇出批次 (
  扇出号 TEXT PRIMARY KEY,
  事件号 TEXT NOT NULL DEFAULT '',
  额度键 TEXT NOT NULL,
  端点总数 INTEGER NOT NULL DEFAULT 0,
  成功数 INTEGER NOT NULL DEFAULT 0,
  已扣家数 INTEGER NOT NULL DEFAULT 0,
  停止数 INTEGER NOT NULL DEFAULT 0,
  失败数 INTEGER NOT NULL DEFAULT 0,
  影子数 INTEGER NOT NULL DEFAULT 0,
  本次实扣 INTEGER NOT NULL DEFAULT 0,
  剩余额度 INTEGER NOT NULL DEFAULT 0,
  整次成功 INTEGER NOT NULL DEFAULT 0,
  状态 TEXT NOT NULL DEFAULT '',
  工程形态 TEXT NOT NULL DEFAULT '切流账册锁定',
  时刻 TEXT NOT NULL,
  更新时 TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS 扇出边 (
  边号 TEXT PRIMARY KEY,
  扇出号 TEXT NOT NULL,
  事件号 TEXT NOT NULL DEFAULT '',
  额度键 TEXT NOT NULL DEFAULT '',
  序号 INTEGER NOT NULL,
  端点键 TEXT NOT NULL,
  状态 TEXT NOT NULL DEFAULT '',
  原因 TEXT NOT NULL DEFAULT '',
  扣费状态 TEXT NOT NULL DEFAULT '',
  正式成功 INTEGER NOT NULL DEFAULT 0,
  是否扣费 INTEGER NOT NULL DEFAULT 0,
  扣费数 INTEGER NOT NULL DEFAULT 0,
  是否影子 INTEGER NOT NULL DEFAULT 0,
  尝试号 TEXT NOT NULL DEFAULT '',
  响应码 INTEGER NOT NULL DEFAULT 0,
  时刻 TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS 超支影子 (
  影子号 TEXT PRIMARY KEY,
  额度键 TEXT NOT NULL,
  扇出号 TEXT NOT NULL,
  事件号 TEXT NOT NULL DEFAULT '',
  序号 INTEGER NOT NULL DEFAULT 0,
  端点键 TEXT NOT NULL DEFAULT '',
  状态 TEXT NOT NULL DEFAULT '超支影子',
  原因 TEXT NOT NULL DEFAULT '',
  只读 INTEGER NOT NULL DEFAULT 1,
  时刻 TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS 超支影子归档 (
  归档号 TEXT PRIMARY KEY,
  影子号 TEXT NOT NULL DEFAULT '',
  额度键 TEXT NOT NULL,
  扇出号 TEXT NOT NULL,
  事件号 TEXT NOT NULL DEFAULT '',
  序号 INTEGER NOT NULL DEFAULT 0,
  端点键 TEXT NOT NULL DEFAULT '',
  状态 TEXT NOT NULL DEFAULT '超支影子归档',
  原因 TEXT NOT NULL DEFAULT '',
  只读 INTEGER NOT NULL DEFAULT 1,
  时刻 TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_扇出边_扇出 ON 扇出边(扇出号, 序号);
CREATE INDEX IF NOT EXISTS idx_扇出边_额度 ON 扇出边(额度键, 正式成功, 是否影子);
CREATE INDEX IF NOT EXISTS idx_配额流水_额度 ON 配额流水(额度键, 扇出号);
"""

兼容视图SQL = """
CREATE VIEW IF NOT EXISTS 配额 AS SELECT * FROM 配额账户;
CREATE VIEW IF NOT EXISTS 额度 AS SELECT * FROM 配额账户;
CREATE VIEW IF NOT EXISTS quota_account AS SELECT * FROM 配额账户;
CREATE VIEW IF NOT EXISTS quota_ledger AS SELECT * FROM 配额流水;
CREATE VIEW IF NOT EXISTS 切流账册 AS SELECT * FROM 配额流水;
CREATE VIEW IF NOT EXISTS 额度行 AS SELECT * FROM 配额账户;
CREATE VIEW IF NOT EXISTS 扇出 AS SELECT * FROM 扇出批次;
CREATE VIEW IF NOT EXISTS fanout_batch AS SELECT * FROM 扇出批次;
CREATE VIEW IF NOT EXISTS 派出边 AS SELECT * FROM 扇出边;
CREATE VIEW IF NOT EXISTS 扇出明细 AS SELECT * FROM 扇出边;
CREATE VIEW IF NOT EXISTS fanout_edge AS SELECT * FROM 扇出边;
CREATE VIEW IF NOT EXISTS overspend_shadow AS SELECT * FROM 超支影子;
CREATE VIEW IF NOT EXISTS 双写归档轨 AS SELECT * FROM 超支影子归档;
"""


_READY_PATHS: set[str] = set()


def 确保表(conn) -> None:
    path_key = str(getattr(db, "库路径", ""))
    if path_key and path_key in _READY_PATHS:
        try:
            conn.execute("SELECT 1 FROM 配额账户 LIMIT 1").fetchone()
            return
        except Exception:
            # 临时库可能被删除/重建，或路径为 :memory:；退回幂等 DDL。
            pass
    conn.executescript(建表SQL)
    # 视图仅用于只读兼容不同命名的查询；已存在同名表时忽略错误。
    for stmt in 兼容视图SQL.strip().split(";"):
        stmt = stmt.strip()
        if not stmt:
            continue
        try:
            conn.execute(stmt)
        except Exception:
            pass
    conn.commit()
    if path_key:
        _READY_PATHS.add(path_key)


def _规范端点列表(raw: Any) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, str):
        return [raw]
    out: list[str] = []
    for item in raw:
        if item is None:
            continue
        if isinstance(item, str):
            key = item.strip()
        elif isinstance(item, dict):
            key = str(
                item.get("端点键")
                or item.get("key")
                or item.get("endpoint_key")
                or item.get("端点")
                or ""
            ).strip()
        else:
            key = str(item).strip()
        if key:
            out.append(key)
    return out


def _规范请求(
    事件号: Any = None,
    端点键列表: Any = None,
    额度键: Any = None,
    **kwargs: Any,
) -> dict:
    body: dict[str, Any] = {}
    if isinstance(事件号, dict):
        body.update(事件号)
    elif 事件号 is not None:
        body["事件号"] = 事件号
    if 端点键列表 is not None:
        body["端点键列表"] = 端点键列表
    if 额度键 is not None:
        body["额度键"] = 额度键
    body.update(kwargs)

    eid = _pick(body, 事件号别名, "")
    keys = _规范端点列表(_pick(body, 端点列表别名, []))
    quota = _pick(body, 配额键别名, "壬号")
    fan_id = _pick(body, 扇出号别名, None)
    return {
        "事件号": str(eid or ""),
        "端点键列表": keys,
        "额度键": str(quota or "壬号"),
        "扇出号": str(fan_id) if fan_id else None,
        "强制失败": bool(body.get("强制失败") or body.get("force_fail")),
        "名称": str(body.get("名称") or ""),
        "剩余额度": body.get("剩余额度"),
        "总额度": body.get("总额度", body.get("总额")),
    }


def 建立配额(
    额度键: str,
    剩余额度: int | None = None,
    总额度: int | None = None,
    名称: str = "",
    单位: str = "家",
    重置: bool = True,
    **kwargs: Any,
) -> dict:
    if isinstance(额度键, dict):
        body = dict(额度键)
        kwargs = {**body, **kwargs}
        额度键 = _pick(body, 配额键别名, "壬号")
        剩余额度 = body.get("剩余额度", body.get("剩余", 剩余额度))
        总额度 = body.get("总额度", body.get("总额", 总额度))
        名称 = body.get("名称", 名称)
    key = str(额度键 or kwargs.get("quota_key") or kwargs.get("quotaKey") or "").strip()
    if not key:
        raise ValueError("额度键不能为空")
    if 剩余额度 is None:
        剩余额度 = kwargs.get("剩余", kwargs.get("remaining", kwargs.get("remaining_quota")))
    if 总额度 is None:
        总额度 = kwargs.get("总额", kwargs.get("total", kwargs.get("total_quota")))
    if 名称 == "":
        名称 = str(kwargs.get("name") or "")
    if 总额度 is not None and 剩余额度 is None:
        剩余额度 = 总额度
    remaining = int(2 if 剩余额度 is None else 剩余额度)
    total = int(remaining if 总额度 is None else 总额度)
    if total < remaining:
        total = remaining
    deducted = max(0, total - remaining) if 重置 else 0
    t = 此刻()
    conn = 连接()
    try:
        确保表(conn)
        existing = conn.execute(
            "SELECT 额度键 FROM 配额账户 WHERE 额度键=?", (key,)
        ).fetchone()
        if existing and not 重置:
            return dict(
                conn.execute(
                    "SELECT * FROM 配额账户 WHERE 额度键=?", (key,)
                ).fetchone()
            )
        conn.execute(
            """
            INSERT INTO 配额账户(额度键,名称,总额度,剩余额度,已扣额度,版本号,单位,更新时)
            VALUES (?,?,?,?,?,1,?,?)
            ON CONFLICT(额度键) DO UPDATE SET
              名称=excluded.名称,
              总额度=excluded.总额度,
              剩余额度=excluded.剩余额度,
              已扣额度=excluded.已扣额度,
              版本号=配额账户.版本号+1,
              单位=excluded.单位,
              更新时=excluded.更新时
            """,
            (key, 名称 or key, total, remaining, deducted, 单位, t),
        )
        conn.commit()
        return dict(
            conn.execute("SELECT * FROM 配额账户 WHERE 额度键=?", (key,)).fetchone()
        )
    finally:
        conn.close()


def 装载壬号夹具(剩余额度: int = 2, 总额度: int | None = None) -> dict:
    """装载“壬号四家、只够两家”复现夹具。"""
    from app.services import 夹具, 入队

    try:
        raw = 夹具.读取("壬号")
    except FileNotFoundError:
        raw = {}

    quota_key = str(raw.get("额度键") or "壬号")
    endpoint_rows = raw.get("端点") if isinstance(raw.get("端点"), list) else []
    keys = _规范端点列表(raw.get("端点键") or raw.get("端点键列表"))
    if not endpoint_rows and not keys:
        keys = ["ep-ren-01", "ep-ren-02", "ep-ren-03", "ep-ren-04"]
        endpoint_rows = [{"端点键": k} for k in keys]
    if not keys:
        keys = [
            str(x.get("端点键"))
            for x in endpoint_rows
            if isinstance(x, dict) and x.get("端点键")
        ]

    conn = 连接()
    try:
        确保表(conn)
        t = 此刻()
        # 壬号是可重复装载的复现夹具：清掉同额度/同夹具事件的旧扇出账，
        # 避免前一次复现的正式边把乙测的额度对账污染成 4 家。
        conn.execute("DELETE FROM 扇出边 WHERE 额度键=?", (quota_key,))
        conn.execute("DELETE FROM 扇出批次 WHERE 额度键=?", (quota_key,))
        conn.execute("DELETE FROM 配额流水 WHERE 额度键=?", (quota_key,))
        conn.execute("DELETE FROM 超支影子 WHERE 额度键=?", (quota_key,))
        conn.execute("DELETE FROM 超支影子归档 WHERE 额度键=?", (quota_key,))
        conn.execute("DELETE FROM 投递尝试 WHERE 事件号=?", ("EVT-REN-壬号",))
        conn.execute(
            "UPDATE 事件 SET 状态='待投', 更新时=? WHERE 事件号=?",
            (t, "EVT-REN-壬号"),
        )
        conn.commit()

        for i, item in enumerate(endpoint_rows, 1):
            if not isinstance(item, dict):
                item = {"端点键": str(item)}
            ep_key = str(item.get("端点键") or keys[i - 1])
            name = str(item.get("名称") or f"壬号端点{i}")
            url = str(item.get("回调URL") or item.get("url") or f"https://ren.local/hooks/{i}")
            version = str(item.get("密钥版本") or "v1")
            enabled = 1 if item.get("启用", 1) else 0
            conn.execute(
                """
                INSERT INTO 投递端点(端点键,名称,回调URL,密钥版本,启用,说明)
                VALUES (?,?,?,?,?,?)
                ON CONFLICT(端点键) DO UPDATE SET
                  名称=excluded.名称,
                  回调URL=excluded.回调URL,
                  密钥版本=excluded.密钥版本,
                  启用=excluded.启用
                """,
                (ep_key, name, url, version, enabled, "壬号扇出夹具"),
            )
        conn.commit()
    finally:
        conn.close()

    建立配额(quota_key, 剩余额度=剩余额度, 总额度=总额度, 名称="壬号扇出配额")

    event_no = "EVT-REN-壬号"
    event_body = {
        "事件号": event_no,
        "事件类型": "ren.fanout.quota",
        "端点键": keys[0],
        "载荷摘要": "壬号四家只够两家",
        "优先级": "紧急",
    }
    fixture_events = raw.get("事件")
    if isinstance(fixture_events, list) and fixture_events:
        first = fixture_events[0]
        if isinstance(first, dict):
            event_body.update(first)
    try:
        event = 入队.建事件(event_body)
        event_no = event["事件号"]
    except ValueError:
        # 重复装载时复用既有事件。
        row = 连接().execute(
            "SELECT 事件号 FROM 事件 WHERE 事件号=?", (event_body["事件号"],)
        ).fetchone()
        if row:
            event_no = row["事件号"]

    return {
        "夹具键": "壬号",
        "额度键": quota_key,
        "端点键": keys,
        "事件号": event_no,
        "原始夹具": raw,
    }


def _签名(密钥版本: str, 事件号: str, 摘要: str) -> str:
    import hashlib
    import hmac

    raw = f"{密钥版本}|{事件号}|{摘要}|fanout".encode("utf-8")
    key = f"hook-secret-{密钥版本}".encode("utf-8")
    return hmac.new(key, raw, hashlib.sha256).hexdigest()[:24]


def 扇出一次(*args: Any, **kwargs: Any) -> dict:
    req = _规范请求(*args, **kwargs)
    eid = req["事件号"]
    keys = req["端点键列表"]
    quota_key = req["额度键"]
    if not eid:
        raise ValueError("事件号不能为空")
    if not keys:
        raise ValueError("扇出端点不能为空")

    fan_id = req["扇出号"] or _id("FAN")
    t = 此刻()
    conn = 连接()
    try:
        确保表(conn)
        conn.execute("PRAGMA busy_timeout=30000")
        ev = conn.execute("SELECT * FROM 事件 WHERE 事件号=?", (eid,)).fetchone()
        if not ev:
            raise ValueError("无此事件")

        # 择定形态：切流账册锁定。BEGIN IMMEDIATE 让两笔并发扇出串行扣同一额度。
        conn.execute("BEGIN IMMEDIATE")
        q = conn.execute(
            "SELECT * FROM 配额账户 WHERE 额度键=?", (quota_key,)
        ).fetchone()
        if not q:
            raise ValueError(f"额度账户不存在：{quota_key}")

        available = max(0, int(q["剩余额度"]))
        total_targets = len(keys)
        charge = max(0, min(available, total_targets))
        remaining_after = available - charge

        cur = conn.execute(
            """
            UPDATE 配额账户
               SET 剩余额度=剩余额度-?,
                   已扣额度=已扣额度+?,
                   版本号=版本号+1,
                   更新时=?
             WHERE 额度键=? AND 剩余额度>=?
            """,
            (charge, charge, t, quota_key, charge),
        )
        if cur.rowcount != 1:
            raise RuntimeError("额度扣减失败：并发额度已变化")

        ledger_id = _id("QDL")
        conn.execute(
            """
            INSERT INTO 配额流水(
              流水号,额度键,扇出号,事件号,变动数,扣费数,剩余后,类型,
              是否正式,是否影子,时刻,说明
            ) VALUES (?,?,?,?,?,?,?,?,1,0,?,?)
            """,
            (
                ledger_id,
                quota_key,
                fan_id,
                eid,
                -charge,
                charge,
                remaining_after,
                "扇出整次扣额",
                t,
                f"{total_targets}家端点，实际整次扣{charge}家",
            ),
        )

        success_count = 0
        stopped_count = 0
        attempt_count = 0
        for idx, ep_key in enumerate(keys, 1):
            ep = conn.execute(
                "SELECT * FROM 投递端点 WHERE 端点键=?", (ep_key,)
            ).fetchone()
            if not ep:
                raise ValueError(f"端点缺失：{ep_key}")

            edge_id = _id("EDGE")
            if idx <= charge:
                attempt_id = _id("TRY")
                sig = _签名(ep["密钥版本"], eid, ev["载荷摘要"] or "")
                reason = f"第{idx}家扇出成功；整次已扣1家额度"
                conn.execute(
                    """
                    INSERT INTO 投递尝试(
                      尝试号,事件号,端点键,签名摘要,状态,响应码,说明,投递时
                    ) VALUES (?,?,?,?, '成功',200,?,?)
                    """,
                    (attempt_id, eid, ep_key, sig, reason, t),
                )
                conn.execute(
                    """
                    INSERT INTO 扇出边(
                      边号,扇出号,事件号,额度键,序号,端点键,状态,原因,扣费状态,
                      正式成功,是否扣费,扣费数,是否影子,尝试号,响应码,时刻
                    ) VALUES (?,?,?,?,?,?, '成功',?, '整次已扣',1,1,1,0,?,200,?)
                    """,
                    (edge_id, fan_id, eid, quota_key, idx, ep_key, reason, attempt_id, t),
                )
                success_count += 1
                attempt_count += 1
            else:
                reason = (
                    f"额度不足，停后段：剩余额度只够{charge}家，"
                    f"第{idx}/{total_targets}家停止，未扣费"
                )
                conn.execute(
                    """
                    INSERT INTO 扇出边(
                      边号,扇出号,事件号,额度键,序号,端点键,状态,原因,扣费状态,
                      正式成功,是否扣费,扣费数,是否影子,尝试号,响应码,时刻
                    ) VALUES (?,?,?,?,?,?, '额度不足停后段',?, '未扣费',0,0,0,0,'',402,?)
                    """,
                    (edge_id, fan_id, eid, quota_key, idx, ep_key, reason, t),
                )
                stopped_count += 1

        if charge == total_targets:
            batch_status = "成功"
            event_status = "已投递"
            whole_success = 1
        elif charge > 0:
            batch_status = "部分成功"
            event_status = "部分投递"
            whole_success = 0
        else:
            batch_status = "额度不足"
            event_status = "待投"
            whole_success = 0

        conn.execute(
            """
            INSERT INTO 扇出批次(
              扇出号,事件号,额度键,端点总数,成功数,已扣家数,停止数,失败数,影子数,
              本次实扣,剩余额度,整次成功,状态,工程形态,时刻,更新时
            ) VALUES (?,?,?,?,?,?,?,0,0,?,?,?,?, '切流账册锁定',?,?)
            """,
            (
                fan_id,
                eid,
                quota_key,
                total_targets,
                success_count,
                success_count,
                stopped_count,
                charge,
                remaining_after,
                whole_success,
                batch_status,
                t,
                t,
            ),
        )
        conn.execute(
            "UPDATE 事件 SET 状态=?, 更新时=? WHERE 事件号=?",
            (event_status, t, eid),
        )
        conn.execute(
            "INSERT INTO 操作留痕(时刻,操作,事件号,详情) VALUES (?,?,?,?)",
            (
                t,
                "扇出配额",
                eid,
                f"{fan_id} 打{total_targets}家，实扣{charge}，停{stopped_count}",
            ),
        )
        conn.commit()
        result = 扇出详情(fan_id)
        return result
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        raise
    finally:
        conn.close()


def 归档超支影子(*args: Any, **kwargs: Any) -> dict:
    req = _规范请求(*args, **kwargs)
    quota_key = req["额度键"]
    keys = req["端点键列表"]
    fan_id = req["扇出号"] or _id("SHADOW-FAN")
    eid = req["事件号"]
    if not keys:
        raise ValueError("影子扇出端点不能为空")

    t = 此刻()
    conn = 连接()
    try:
        确保表(conn)
        conn.execute("PRAGMA busy_timeout=30000")
        conn.execute("BEGIN IMMEDIATE")
        q = conn.execute(
            "SELECT * FROM 配额账户 WHERE 额度键=?", (quota_key,)
        ).fetchone()
        if not q:
            raise ValueError(f"额度账户不存在：{quota_key}")
        remaining = int(q["剩余额度"])
        reason_base = f"超支影子：当前剩余{remaining}家，请求{len(keys)}家；只读归档，不算正式成功"

        for idx, ep_key in enumerate(keys, 1):
            edge_id = _id("SHADOW-EDGE")
            shadow_id = _id("SHADOW")
            archive_id = _id("ARCHIVE")
            reason = f"{reason_base}；第{idx}家"
            conn.execute(
                """
                INSERT INTO 扇出边(
                  边号,扇出号,事件号,额度键,序号,端点键,状态,原因,扣费状态,
                  正式成功,是否扣费,扣费数,是否影子,尝试号,响应码,时刻
                ) VALUES (?,?,?,?,?,?, '超支影子',?, '影子未扣费',0,0,0,1,'',409,?)
                """,
                (edge_id, fan_id, eid, quota_key, idx, ep_key, reason, t),
            )
            conn.execute(
                """
                INSERT INTO 超支影子(
                  影子号,额度键,扇出号,事件号,序号,端点键,状态,原因,只读,时刻
                ) VALUES (?,?,?,?,?,?, '超支影子',?,1,?)
                """,
                (shadow_id, quota_key, fan_id, eid, idx, ep_key, reason, t),
            )
            conn.execute(
                """
                INSERT INTO 超支影子归档(
                  归档号,影子号,额度键,扇出号,事件号,序号,端点键,状态,原因,只读,时刻
                ) VALUES (?,?,?,?,?,?,?, '超支影子归档', ?,1,?)
                """,
                (archive_id, shadow_id, quota_key, fan_id, eid, idx, ep_key, reason, t),
            )

        conn.execute(
            """
            INSERT INTO 配额流水(
              流水号,额度键,扇出号,事件号,变动数,扣费数,剩余后,类型,
              是否正式,是否影子,时刻,说明
            ) VALUES (?,?,?,?,0,0,?, '超支影子归档',0,1,?,?)
            """,
            (_id("QDL-SHADOW"), quota_key, fan_id, eid, remaining, t, reason_base),
        )
        conn.execute(
            """
            INSERT INTO 扇出批次(
              扇出号,事件号,额度键,端点总数,成功数,已扣家数,停止数,失败数,影子数,
              本次实扣,剩余额度,整次成功,状态,工程形态,时刻,更新时
            ) VALUES (?,?,?,?,0,0,?,?,?,0,?,0,'超支影子归档','双写归档轨',?,?)
            """,
            (
                fan_id,
                eid,
                quota_key,
                len(keys),
                len(keys),
                len(keys),
                len(keys),
                remaining,
                t,
                t,
            ),
        )
        conn.commit()
        return {
            "扇出号": fan_id,
            "额度键": quota_key,
            "影子": True,
            "是否影子": True,
            "正式成功": False,
            "整次成功": False,
            "端点数": len(keys),
            "剩余额度": remaining,
            "原因": reason_base,
        }
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        raise
    finally:
        conn.close()


def _富化详情(conn, batch_row) -> dict:
    batch = dict(batch_row)
    edges = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM 扇出边 WHERE 扇出号=? ORDER BY 序号, 边号",
            (batch["扇出号"],),
        ).fetchall()
    ]
    for edge in edges:
        ep = conn.execute(
            "SELECT 名称,回调URL,密钥版本,启用,说明 FROM 投递端点 WHERE 端点键=?",
            (edge["端点键"],),
        ).fetchone()
        if ep:
            edge.update(dict(ep))
        edge["正式成功"] = bool(edge.get("正式成功"))
        edge["是否扣费"] = bool(edge.get("是否扣费"))
        edge["是否影子"] = bool(edge.get("是否影子"))

    q = conn.execute(
        "SELECT * FROM 配额账户 WHERE 额度键=?", (batch["额度键"],)
    ).fetchone()
    quota = dict(q) if q else {"额度键": batch["额度键"], "剩余额度": batch["剩余额度"]}
    quota["剩余"] = quota.get("剩余额度", batch.get("剩余额度"))
    quota["本次实扣"] = batch["本次实扣"]
    quota["扣了几家"] = batch["已扣家数"]
    quota["停了几家"] = batch["停止数"]

    endpoints = [dict(r) for r in conn.execute("SELECT * FROM 投递端点 ORDER BY 端点键").fetchall()]
    batch["边"] = edges
    batch["明细"] = edges
    batch["edges"] = edges
    batch["额度"] = quota
    batch["额度卡片"] = quota
    batch["端点目录"] = endpoints
    batch["剩余"] = batch["剩余额度"]
    batch["本次实扣"] = batch["本次实扣"]
    batch["扣了几家"] = batch["已扣家数"]
    batch["停了几家"] = batch["停止数"]
    batch["整次成功"] = bool(batch["整次成功"])
    batch["影子"] = bool(batch.get("影子数"))
    batch["结果状态"] = batch["状态"]
    batch["是否部分成功"] = 0 < int(batch.get("成功数") or 0) < int(batch.get("端点总数") or 0)
    batch.update({
        "total_endpoints": batch.get("端点总数"),
        "success_count": batch.get("成功数"),
        "deducted_families": batch.get("已扣家数"),
        "charged_families": batch.get("已扣家数"),
        "stopped_count": batch.get("停止数"),
        "charged_now": batch.get("本次实扣"),
        "deducted_now": batch.get("本次实扣"),
        "remaining_quota": batch.get("剩余额度"),
        "whole_success": bool(batch.get("整次成功")),
        "quota_card": quota,
    })
    if batch["状态"] == "部分成功":
        batch["状态说明"] = "部分成功·后段停投"
    elif batch["状态"] == "额度不足":
        batch["状态说明"] = "额度不足·后段全停"
    else:
        batch["状态说明"] = "全量成功"
    return batch


def 扇出详情(扇出号: str | dict) -> dict | None:
    if isinstance(扇出号, dict):
        扇出号 = _pick(扇出号, 扇出号别名, "")
    conn = 连接()
    try:
        确保表(conn)
        row = conn.execute(
            "SELECT * FROM 扇出批次 WHERE 扇出号=?", (扇出号,)
        ).fetchone()
        if not row:
            return None
        return _富化详情(conn, row)
    finally:
        conn.close()


def 扇出列表(额度键: str | None = None) -> list[dict]:
    conn = 连接()
    try:
        确保表(conn)
        if 额度键:
            rows = conn.execute(
                "SELECT * FROM 扇出批次 WHERE 额度键=? ORDER BY 时刻 DESC, 扇出号 DESC",
                (额度键,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM 扇出批次 ORDER BY 时刻 DESC, 扇出号 DESC LIMIT 200"
            ).fetchall()
        return [_富化详情(conn, r) for r in rows]
    finally:
        conn.close()


def 额度读口(额度键: str | dict = "壬号", 端点键列表: Any = None) -> dict:
    if isinstance(额度键, dict):
        req = _规范请求(额度键, 端点键列表)
        额度键 = req["额度键"]
        端点键列表 = req["端点键列表"] or None
    conn = 连接()
    try:
        确保表(conn)
        q = conn.execute(
            "SELECT * FROM 配额账户 WHERE 额度键=?", (额度键,)
        ).fetchone()
        remaining = int(q["剩余额度"]) if q else 0
        candidates = _规范端点列表(端点键列表)
        if not candidates:
            candidates = [
                r["端点键"]
                for r in conn.execute(
                    "SELECT 端点键 FROM 投递端点 WHERE 启用=1 ORDER BY rowid"
                ).fetchall()
            ]
        enough = candidates[: max(0, remaining)]
        not_enough = candidates[max(0, remaining) :]
        return {
            "额度键": 额度键,
            "剩余额度": remaining,
            "仍够几家": remaining,
            "剩余仍够": enough,
            "足够集合": enough,
            "读集合": enough,
            "可投端点": enough,
            "仍够": enough,
            "后段不足": not_enough,
            "不足集合": not_enough,
            "不够集合": not_enough,
            "仍够四家": remaining >= 4,
            "够四家": remaining >= 4,
            "remaining": remaining,
            "enough_set": enough,
            "available_endpoints": enough,
            "insufficient_set": not_enough,
            "enough_for_four": remaining >= 4,
        }
    finally:
        conn.close()


def _单额度对账(conn, q_row) -> dict:
    key = q_row["额度键"]
    q = dict(q_row)
    formal_edges = conn.execute(
        "SELECT COUNT(*) AS c FROM 扇出边 WHERE 额度键=? AND 正式成功=1 AND 是否影子=0",
        (key,),
    ).fetchone()["c"]
    shadow_edges = conn.execute(
        "SELECT COUNT(*) AS c FROM 扇出边 WHERE 额度键=? AND 是否影子=1",
        (key,),
    ).fetchone()["c"]
    shadow_table = conn.execute(
        "SELECT COUNT(*) AS c FROM 超支影子 WHERE 额度键=?",
        (key,),
    ).fetchone()["c"]
    archive_table = conn.execute(
        "SELECT COUNT(*) AS c FROM 超支影子归档 WHERE 额度键=?",
        (key,),
    ).fetchone()["c"]
    # 同一影子会双写到边轨和归档轨；对账按最大值识别，不重复放大。
    shadow_count = max(int(shadow_edges), int(shadow_table), int(archive_table))
    stopped_edges = conn.execute(
        "SELECT COUNT(*) AS c FROM 扇出边 WHERE 额度键=? AND 正式成功=0 AND 是否影子=0",
        (key,),
    ).fetchone()["c"]
    ledger = conn.execute(
        "SELECT COALESCE(SUM(扣费数),0) AS n FROM 配额流水 WHERE 额度键=? AND 是否正式=1",
        (key,),
    ).fetchone()["n"]
    last_ledger = conn.execute(
        """
        SELECT 扣费数, 扇出号, 事件号, 时刻
          FROM 配额流水
         WHERE 额度键=? AND 是否正式=1
         ORDER BY rowid DESC
         LIMIT 1
        """,
        (key,),
    ).fetchone()
    remaining = int(q["剩余额度"])
    deducted = int(q["已扣额度"])
    total = int(q["总额度"])
    last_charge = int(last_ledger["扣费数"]) if last_ledger else 0
    last_fan_id = str(last_ledger["扇出号"]) if last_ledger else ""
    read = 额度读口(key)
    aligned = (
        remaining + deducted == total
        and deducted == int(ledger)
        and deducted == int(formal_edges)
        and remaining >= 0
    )
    q.update(
        {
            "剩余": remaining,
            "本次实扣": last_charge,
            "最近一次实扣": last_charge,
            "最近扇出号": last_fan_id,
            "累计实扣": deducted,
            "账实对齐": aligned,
            "是否对齐": aligned,
            "仍够几家": remaining,
            "可投家数": remaining,
            "仍够四家": remaining >= 4,
            "够四家": remaining >= 4,
            "正式成功边数": formal_edges,
            "正式派出数": formal_edges,
            "停止边数": stopped_edges,
            "超支影子数": shadow_count,
            "影子边数": int(shadow_edges),
            "影子可算成功": False,
            "影子算成功": False,
            "正式流水扣费": int(ledger),
            "剩余仍够": read["剩余仍够"],
            "后段不足": read["后段不足"],
            # 英文兼容别名：不改变中文主契约。
            "remaining": remaining,
            "remaining_quota": remaining,
            "deducted": deducted,
            "deducted_total": deducted,
            "charged_now": last_charge,
            "last_charge": last_charge,
            "enough_for_four": remaining >= 4,
            "can_cover_four": remaining >= 4,
            "formal_success_edges": int(formal_edges),
            "stopped_edges": int(stopped_edges),
            "shadow_count": int(shadow_count),
            "shadow_counts_as_success": False,
        }
    )
    return q


def 额度对账(额度键: str | dict | None = None) -> dict:
    if isinstance(额度键, dict):
        额度键 = _pick(额度键, 配额键别名, None)
    conn = 连接()
    try:
        确保表(conn)
        if 额度键 is not None:
            row = conn.execute(
                "SELECT * FROM 配额账户 WHERE 额度键=?", (额度键,)
            ).fetchone()
            if not row:
                raise ValueError(f"额度账户不存在：{额度键}")
            report = _单额度对账(conn, row)
            report["额度"] = dict(row)
            return report

        rows = conn.execute("SELECT * FROM 配额账户 ORDER BY 额度键").fetchall()
        items = [_单额度对账(conn, r) for r in rows]
        aligned = all(x["账实对齐"] for x in items)
        any_four = any(x["仍够四家"] for x in items)
        total_remaining = sum(int(x["剩余额度"]) for x in items)
        total_shadow = sum(int(x["超支影子数"]) for x in items)
        return {
            "额度列表": items,
            "明细": items,
            "额度行数": len(items),
            "账实对齐": aligned,
            "是否对齐": aligned,
            # 全局口径保守处理：只有所有额度都够四家，才标“仍够四家”。
            "仍够四家": bool(items) and all(x["仍够四家"] for x in items),
            "任一额度够四家": any_four,
            "剩余额度": total_remaining,
            "仍够几家": total_remaining,
            "超支影子数": total_shadow,
            "影子可算成功": False,
        }
    finally:
        conn.close()


def 扣减额度(
    额度键: str | dict,
    数量: int = 1,
    *,
    扇出号: str = "",
    事件号: str = "",
    允许部分: bool = False,
    **kwargs: Any,
) -> dict:
    """独立原子扣额原语；扇出主流程在同一事务内自行整段扣额。"""
    if isinstance(额度键, dict):
        body = dict(额度键)
        额度键 = _pick(body, 配额键别名, "")
        数量 = int(body.get("数量", body.get("本次实扣", body.get("charge", 数量))))
        扇出号 = str(body.get("扇出号") or body.get("fanout_id") or 扇出号)
        事件号 = str(body.get("事件号") or body.get("event_id") or 事件号)
        允许部分 = bool(body.get("允许部分", body.get("allow_partial", 允许部分)))
    need = max(0, int(数量))
    conn = 连接()
    fan_id = 扇出号 or _id("DEDUCT")
    t = 此刻()
    try:
        确保表(conn)
        conn.execute("PRAGMA busy_timeout=30000")
        conn.execute("BEGIN IMMEDIATE")
        q = conn.execute(
            "SELECT * FROM 配额账户 WHERE 额度键=?", (额度键,)
        ).fetchone()
        if not q:
            raise ValueError(f"额度账户不存在：{额度键}")
        available = max(0, int(q["剩余额度"]))
        if need > available and not 允许部分:
            raise ValueError(f"额度不足：剩余{available}，请求{need}")
        charge = min(need, available) if 允许部分 else need
        after = available - charge
        cur = conn.execute(
            """
            UPDATE 配额账户
               SET 剩余额度=剩余额度-?, 已扣额度=已扣额度+?, 版本号=版本号+1, 更新时=?
             WHERE 额度键=? AND 剩余额度>=?
            """,
            (charge, charge, t, 额度键, charge),
        )
        if cur.rowcount != 1:
            raise RuntimeError("额度扣减失败：并发额度已变化")
        conn.execute(
            """
            INSERT INTO 配额流水(
              流水号,额度键,扇出号,事件号,变动数,扣费数,剩余后,类型,
              是否正式,是否影子,时刻,说明
            ) VALUES (?,?,?,?,?,?,?,?,1,0,?,?)
            """,
            (
                _id("QDL"),
                额度键,
                fan_id,
                事件号,
                -charge,
                charge,
                after,
                "原子扣额",
                t,
                f"请求{need}，实扣{charge}",
            ),
        )
        conn.commit()
        return {
            "额度键": 额度键,
            "请求数": need,
            "本次实扣": charge,
            "剩余额度": after,
            "扇出号": fan_id,
        }
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        raise
    finally:
        conn.close()


# 常见命名别名，方便不同测试/页面入口调用。
扇出投递 = 扇出一次
投递扇出 = 扇出一次
扇出 = 扇出一次
发起扇出 = 扇出一次
fan_out = 扇出一次
归档影子 = 归档超支影子
对账 = 额度对账
配额对账 = 额度对账
扣减配额 = 扣减额度
扣除额度 = 扣减额度
原子扣减 = 扣减额度
