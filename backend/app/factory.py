from __future__ import annotations
import os
from pathlib import Path
from flask import Flask, jsonify, redirect, request, send_from_directory

from app import seed
from app.services import 会话, 入队, 投递, 死信, 重试, 互证, 端点, 夹具, 说明, 签名目录, 扇出配额

_STATIC = Path(__file__).resolve().parent / "static"


def create_app() -> Flask:
    app = Flask(__name__, static_folder=str(_STATIC), static_url_path="")
    app.secret_key = os.environ.get("密钥", "hook-lab-dev")

    @app.before_request
    def _gate():
        if request.path.startswith("/api/") and request.path not in ("/api/登录",):
            if not 会话.已登录():
                return jsonify({"错误": "未登录"}), 401
        return None

    @app.route("/login")
    def 登录页():
        return send_from_directory(_STATIC, "login.html")

    @app.get("/quota")
    @app.get("/额度卡片")
    def 额度卡片页():
        return send_from_directory(_STATIC, "额度卡片.html")

    @app.get("/fanout")
    @app.get("/fan-quota")
    @app.get("/扇出配额")
    def 扇出配额页():
        return send_from_directory(_STATIC, "扇出配额.html")

    @app.route("/")
    def 首页():
        return send_from_directory(_STATIC, "index.html")

    @app.route("/<path:name>")
    def 静态页(name):
        p = _STATIC / name
        if p.is_file():
            return send_from_directory(_STATIC, name)
        return redirect("/")

    @app.post("/api/登录")
    def api_登录():
        body = request.get_json(force=True, silent=True) or {}
        账号 = str(body.get("账号") or body.get("user") or "")
        密码 = str(body.get("密码") or body.get("password") or "")
        if 会话.校验登录(账号, 密码):
            会话.写入会话(账号)
            return jsonify({"ok": True, "用户": 账号})
        return jsonify({"ok": False, "错误": "账号或密码不对"}), 401

    @app.post("/api/登出")
    def api_登出():
        会话.登出()
        return jsonify({"ok": True})

    @app.get("/api/概览")
    def api_概览():
        return jsonify(签名目录.概览())

    @app.get("/api/仓情")
    def api_仓情():
        return jsonify(说明.仓情())

    @app.get("/api/签名规")
    def api_签名规_get():
        return jsonify(签名目录.签名规())

    @app.post("/api/签名规")
    def api_签名规_post():
        body = request.get_json(force=True, silent=True) or {}
        try:
            return jsonify(签名目录.改签名规(body))
        except ValueError as e:
            return jsonify({"错误": str(e)}), 400

    @app.get("/api/事件")
    def api_事件():
        return jsonify(签名目录.事件列表())

    @app.get("/api/事件/<eid>")
    def api_事件一条(eid):
        row = 签名目录.事件一条(eid)
        if not row:
            return jsonify({"错误": "无此事件"}), 404
        return jsonify(row)

    @app.post("/api/事件/入队")
    def api_入队():
        body = request.get_json(force=True, silent=True) or {}
        try:
            return jsonify(入队.建事件(body))
        except ValueError as e:
            return jsonify({"错误": str(e)}), 400

    @app.get("/api/投递")
    def api_投递列表():
        return jsonify(签名目录.投递列表())

    @app.post("/api/投递")
    def api_投递():
        body = request.get_json(force=True, silent=True) or {}
        try:
            fan_keys = (
                "端点键列表",
                "端点列表",
                "端点目录",
                "endpoints",
                "targets",
            )
            if body.get("扇出") or body.get("额度键") or any(k in body for k in fan_keys):
                return jsonify(扇出配额.扇出一次(body))
            return jsonify(投递.投递一次(body["事件号"], bool(body.get("强制失败"))))
        except (KeyError, ValueError) as e:
            return jsonify({"错误": str(e)}), 400
        except RuntimeError as e:
            return jsonify({"错误": str(e)}), 409

    @app.post("/api/投递/批量重试")
    def api_批量重试():
        return jsonify(重试.批量重试待投())

    @app.get("/api/配额")
    @app.get("/api/投递配额")
    @app.get("/api/quota")
    def api_配额列表():
        quota_key = (
            request.args.get("额度键")
            or request.args.get("配额键")
            or request.args.get("quota_key")
            or request.args.get("quotaKey")
            or request.args.get("key")
        )
        if quota_key:
            try:
                return jsonify(扇出配额.额度对账(quota_key))
            except ValueError as e:
                return jsonify({"错误": str(e)}), 404
        return jsonify(扇出配额.额度对账())

    @app.post("/api/配额")
    @app.post("/api/投递配额")
    def api_配额建立():
        body = request.get_json(force=True, silent=True) or {}
        try:
            return jsonify(扇出配额.建立配额(body))
        except (ValueError, TypeError) as e:
            return jsonify({"错误": str(e)}), 400

    @app.get("/api/配额/对账")
    @app.get("/api/quota/reconcile")
    def api_配额全局对账():
        return jsonify(扇出配额.额度对账())

    @app.get("/api/配额/对账/<quota_key>")
    @app.get("/api/quota/reconcile/<quota_key>")
    def api_配额对账(quota_key):
        try:
            return jsonify(扇出配额.额度对账(quota_key))
        except ValueError as e:
            return jsonify({"错误": str(e)}), 404

    @app.get("/api/配额/读口/<quota_key>")
    @app.get("/api/quota/read-set/<quota_key>")
    def api_配额读口(quota_key):
        keys = request.args.getlist("端点键") or request.args.getlist("endpoints") or None
        return jsonify(扇出配额.额度读口(quota_key, keys))

    @app.get("/api/配额/<quota_key>")
    @app.get("/api/quota/<quota_key>")
    def api_配额卡片(quota_key):
        try:
            return jsonify(扇出配额.额度对账(quota_key))
        except ValueError as e:
            return jsonify({"错误": str(e)}), 404

    @app.get("/api/扇出")
    @app.get("/api/fanout")
    def api_扇出列表():
        quota_key = request.args.get("额度键") or request.args.get("quota_key") or None
        return jsonify(扇出配额.扇出列表(quota_key))

    @app.post("/api/扇出")
    @app.post("/api/fanout")
    @app.post("/api/fan-quota")
    def api_扇出一次():
        body = request.get_json(force=True, silent=True) or {}
        try:
            return jsonify(扇出配额.扇出一次(body))
        except ValueError as e:
            return jsonify({"错误": str(e)}), 400
        except RuntimeError as e:
            return jsonify({"错误": str(e)}), 409

    @app.post("/api/投递/扇出")
    def api_投递扇出别名():
        return api_扇出一次()

    @app.post("/api/配额/扣减")
    @app.post("/api/quota/deduct")
    def api_配额扣减():
        body = request.get_json(force=True, silent=True) or {}
        try:
            key = body.get("额度键") or body.get("配额键") or body.get("quota_key")
            amount = body.get("数量", body.get("本次实扣", body.get("amount", 1)))
            return jsonify(扇出配额.扣减额度(key, int(amount), **{
                "扇出号": body.get("扇出号", ""),
                "事件号": body.get("事件号", ""),
                "允许部分": bool(body.get("允许部分", body.get("allow_partial", False))),
            }))
        except (KeyError, TypeError, ValueError) as e:
            return jsonify({"错误": str(e)}), 400
        except RuntimeError as e:
            return jsonify({"错误": str(e)}), 409

    @app.post("/api/扇出/影子")
    @app.post("/api/fanout/shadow")
    def api_扇出影子():
        body = request.get_json(force=True, silent=True) or {}
        try:
            return jsonify(扇出配额.归档超支影子(body))
        except ValueError as e:
            return jsonify({"错误": str(e)}), 400

    @app.get("/api/扇出/<fan_id>")
    @app.get("/api/fanout/<fan_id>")
    @app.get("/api/fan-quota/<fan_id>")
    def api_扇出详情(fan_id):
        row = 扇出配额.扇出详情(fan_id)
        if not row:
            return jsonify({"错误": "无此扇出"}), 404
        return jsonify(row)

    @app.post("/api/夹具/壬号")
    def api_装载壬号():
        body = request.get_json(force=True, silent=True) or {}
        try:
            return jsonify(
                扇出配额.装载壬号夹具(
                    剩余额度=int(body.get("剩余额度", 2)),
                    总额度=body.get("总额度"),
                )
            )
        except (ValueError, TypeError) as e:
            return jsonify({"错误": str(e)}), 400

    @app.get("/api/死信")
    def api_死信():
        return jsonify(签名目录.死信列表())

    @app.post("/api/死信/重投")
    def api_死信重投():
        body = request.get_json(force=True, silent=True) or {}
        try:
            return jsonify(死信.重投(body["事件号"]))
        except (KeyError, ValueError) as e:
            return jsonify({"错误": str(e)}), 400

    @app.post("/api/死信/作废")
    def api_死信作废():
        body = request.get_json(force=True, silent=True) or {}
        try:
            return jsonify(死信.作废(body["事件号"], body.get("原因", "人工作废")))
        except (KeyError, ValueError) as e:
            return jsonify({"错误": str(e)}), 400

    @app.get("/api/端点")
    def api_端点():
        return jsonify(签名目录.端点列表())

    @app.post("/api/端点")
    def api_端点登记():
        body = request.get_json(force=True, silent=True) or {}
        try:
            return jsonify(端点.登记(body))
        except ValueError as e:
            return jsonify({"错误": str(e)}), 400

    @app.post("/api/端点/启用")
    def api_端点启用():
        body = request.get_json(force=True, silent=True) or {}
        try:
            return jsonify(端点.改启用(body["端点键"], bool(body.get("启用"))))
        except (KeyError, ValueError) as e:
            return jsonify({"错误": str(e)}), 400

    @app.get("/api/互证")
    def api_互证列表():
        return jsonify(签名目录.互证列表())

    @app.post("/api/互证/跑")
    def api_互证跑():
        return jsonify(互证.跑一次())

    @app.get("/api/夹具")
    def api_夹具():
        return jsonify(夹具.列表())

    @app.post("/api/夹具入队/<name>")
    def api_夹具入队(name):
        try:
            体 = 夹具.读取(name)
            out = [入队.建事件(item) for item in 体.get("事件", [])]
            return jsonify({"入队": out})
        except FileNotFoundError:
            return jsonify({"错误": name}), 404
        except ValueError as e:
            return jsonify({"错误": str(e)}), 400

    @app.get("/api/空桩")
    def api_空桩():
        root = Path(__file__).resolve().parent / "modules"
        out = []
        if root.is_dir():
            for p in sorted(root.iterdir()):
                if p.is_dir() and (p / "__init__.py").is_file():
                    out.append(p.name)
        return jsonify({"空桩": out, "条数": len(out)})

    with app.app_context():
        seed.初始化库()
    return app
