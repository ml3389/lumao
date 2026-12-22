#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
aiwalletlumao.fun 新项目监控 → Telegram 推送
只用 Python 标准库，无需 pip。

用法：
  export TG_BOT_TOKEN=123456:ABC...     # @BotFather 建 bot 拿到
  export TG_CHAT_ID=123456789          # 你的 chat id（给 bot 发条消息后访问 https://api.telegram.org/bot<TOKEN>/getUpdates 查）
  python3 lumao_watch.py               # 常驻运行
  python3 lumao_watch.py --test        # 发一条测试消息并打印当前项目列表后退出

可选环境变量：
  INTERVAL=5        轮询秒数（默认 5）
  STATE=state.json  已见项目记录文件
  PROXY=http://127.0.0.1:7890   访问 Telegram 需要代理时填

推送内容：
  🆕 新项目上线（新出现的 id）
  🔄 状态变化（如 upcoming→live、live→ended）
  ⏸/▶️ 暂停 / 恢复
首次运行只记录现有项目，不刷屏。
"""
import json, os, sys, time, urllib.request, urllib.error, html, traceback

SITE = "https://aiwalletlumao.fun"
API = SITE + "/api/projects"
UA = "curl/8.0"  # 浏览器 UA 会被 Cloudflare 拦，curl UA 可直通

# ======== 双击运行就改这里（引号里填）========
BOT_TOKEN = ""      # BotFather 给的 Token，如 "123456789:AAH..."
CHAT_ID = ""        # @userinfobot 给的 Id，如 "12345678"
PROXY_ADDR = "127.0.0.1:7890"   # 梯子本地端口；不用梯子改成 ""
TEST_ON_START = True            # 启动时先发一条测试消息
# ==========================================

TOKEN = (os.environ.get("TG_BOT_TOKEN") or BOT_TOKEN).strip()
CHAT = (os.environ.get("TG_CHAT_ID") or CHAT_ID).strip()
INTERVAL = float(os.environ.get("INTERVAL", "5"))
STATE = os.environ.get("STATE", os.path.join(os.path.dirname(os.path.abspath(__file__)), "state.json"))
PROXY = os.environ.get("PROXY", PROXY_ADDR).strip()

_tg_opener = urllib.request.build_opener(
    urllib.request.ProxyHandler({"http": PROXY, "https": PROXY}) if PROXY else urllib.request.ProxyHandler({}))
_etag = None


def log(*a):
    print(time.strftime("%m-%d %H:%M:%S"), *a, flush=True)


def fetch_projects():
    """返回项目列表；未变化(304)返回 None。"""
    global _etag
    h = {"User-Agent": UA, "Cache-Control": "no-cache"}
    if _etag:
        h["If-None-Match"] = _etag
    req = urllib.request.Request(API, headers=h)
    try:
        with _tg_opener.open(req, timeout=15) as r:
            _etag = r.headers.get("ETag") or _etag
            d = json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        if e.code == 304:
            return None
        raise
    if not d.get("ok", True):
        raise RuntimeError("api not ok: %s" % str(d)[:200])
    return d.get("projects") or []


def tg_send(text):
    if not TOKEN or not CHAT:
        log("[未配置 TG：TG_BOT_TOKEN 或 TG_CHAT_ID 为空，环境变量要在同一个终端窗口里设]\n" + text)
        return False
    body = json.dumps({"chat_id": CHAT, "text": text, "parse_mode": "HTML",
                       "disable_web_page_preview": True}).encode()
    req = urllib.request.Request("https://api.telegram.org/bot%s/sendMessage" % TOKEN, data=body,
                                 headers={"Content-Type": "application/json"})
    for i in range(3):
        try:
            with _tg_opener.open(req, timeout=15) as r:
                r.read()
            log("TG 发送成功")
            return True
        except urllib.error.HTTPError as e:
            body = e.read().decode(errors="ignore")
            log("TG 发送失败 HTTP", e.code, body)
            if e.code == 401:
                log("→ Token 不对：重新从 @BotFather 复制，整串包括冒号前的数字")
            elif e.code == 400 and "chat not found" in body:
                log("→ Chat ID 不对，或你还没在机器人对话里点 Start")
            elif e.code == 403:
                log("→ 你屏蔽了机器人或没点 Start，去机器人对话里点 Start/重新开始")
            return False
        except Exception as e:
            log("TG 连不上，重试", i + 1, repr(e))
            log("→ 多半是网络：国内需开梯子并设 PROXY=127.0.0.1:端口；不用梯子就别设 PROXY")
            time.sleep(2)
    return False


def fmt(p, head):
    e = html.escape
    lv = p.get("live") or {}
    lines = [f"<b>{head}</b>",
             f"<b>{e(str(p.get('name')))}</b>  <code>{e(str(p.get('id')))}</code>  状态: {e(str(p.get('status')))}"]
    if p.get("desc"):
        lines.append(e(p["desc"]))
    kv = []
    for k, label in [("unit_usdt", "单份返现U"), ("net_gain_usdt", "预估净赚U"), ("mint_cost10_bnb", "10份成本BNB"),
                     ("est_sell10_bnb", "10份可卖BNB"), ("pool_bnb", "池子BNB"), ("supply_progress", "进度"),
                     ("paused", "暂停")]:
        if k in lv and lv[k] is not None:
            v = lv[k]
            if k == "supply_progress":
                v = f"{v*100:.2f}%"
            kv.append(f"{label}: {v}")
    if kv:
        lines.append(" | ".join(kv))
    if p.get("started"):
        lines.append(f"开始: {e(str(p['started']))}")
    if p.get("site"):
        lines.append(f"官网: {e(p['site'])}")
    lines.append(f"返现页: {SITE}/#{e(str(p.get('id')))}")
    return "\n".join(lines)


def snap(p):
    lv = p.get("live") or {}
    return {"name": p.get("name"), "status": p.get("status"), "paused": lv.get("paused"),
            "has_page": p.get("has_page")}


def load_state():
    try:
        return json.load(open(STATE))
    except Exception:
        return None


def save_state(s):
    tmp = STATE + ".tmp"
    json.dump(s, open(tmp, "w"), ensure_ascii=False)
    os.replace(tmp, STATE)


def diff(old, projects):
    msgs = []
    for p in projects:
        pid = str(p.get("id"))
        cur = snap(p)
        prev = old.get(pid)
        if prev is None:
            msgs.append(fmt(p, "🆕 aiwalletlumao 新项目上线"))
            continue
        if prev.get("status") != cur["status"]:
            msgs.append(fmt(p, f"🔄 状态变化 {prev.get('status')} → {cur['status']}"))
        elif prev.get("paused") != cur["paused"] and cur["paused"] is not None:
            msgs.append(fmt(p, "⏸ 已暂停" if cur["paused"] else "▶️ 已恢复"))
    return msgs


def main():
    if "--once" in sys.argv:   # 云端定时跑一次：比对→推送→保存→退出
        ps = fetch_projects() or []
        state = load_state()
        if state is None:
            state = {}
            tg_send(f"👀 云端监控已启动，现有 {len(ps)} 个项目，每 5 分钟检查一次")
        else:
            for m in diff(state, ps):
                log(m.replace("\n", " | ")); tg_send(m)
        for p in ps:
            state[str(p.get("id"))] = snap(p)
        save_state(state)
        log("完成，项目数", len(ps))
        return
    if "--test" in sys.argv:
        print("TG_BOT_TOKEN:", (TOKEN[:6] + "..." + TOKEN[-4:]) if TOKEN else "【未设置】")
        print("TG_CHAT_ID:", CHAT or "【未设置】", "  PROXY:", PROXY or "无")
        ps = fetch_projects() or []
        for p in ps:
            print(p.get("id"), p.get("name"), p.get("status"))
        tg_send("✅ aiwalletlumao 监控测试消息，当前 %d 个项目，live: %s" % (
            len(ps), ", ".join(html.escape(str(p.get("name"))) for p in ps if p.get("status") == "live")))
        return

    print("TG_BOT_TOKEN:", (TOKEN[:6] + "..." + TOKEN[-4:]) if TOKEN else "【未填】", " TG_CHAT_ID:", CHAT or "【未填】", " PROXY:", PROXY or "无", flush=True)
    if not TOKEN or not CHAT:
        print("请用记事本打开本文件，在顶部 BOT_TOKEN / CHAT_ID 的引号里填好再双击运行。")
        return
    log("正在连接 TG 发测试消息…")
    if TEST_ON_START and not tg_send("✅ aiwalletlumao 监控已启动"):
        log("测试消息没发出去，按上面提示改好再运行。")
        return
    log("正在拉取 aiwalletlumao 项目列表…")
    state = load_state()
    if state is None:
        ps = fetch_projects() or []
        state = {str(p.get("id")): snap(p) for p in ps}
        save_state(state)
        log(f"首次运行，已记录 {len(state)} 个现有项目")
        tg_send(f"👀 开始监控 aiwalletlumao.fun，现有 {len(state)} 个项目，每 {INTERVAL:g} 秒检查一次")

    fails = 0
    while True:
        try:
            ps = fetch_projects()
            fails = 0
            if ps is not None:
                for m in diff(state, ps):
                    log(m.replace("\n", " | "))
                    tg_send(m)
                for p in ps:
                    state[str(p.get("id"))] = snap(p)
                save_state(state)
        except Exception as e:
            fails += 1
            log("拉取失败", fails, repr(e))
            if fails == 20:
                tg_send("⚠️ aiwalletlumao 监控连续 20 次拉取失败：%s" % html.escape(repr(e))[:300])
        time.sleep(INTERVAL)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
    except Exception:
        traceback.print_exc()
    try:
        if "--once" not in sys.argv: input("\n按回车关闭窗口")
    except Exception:
        pass
