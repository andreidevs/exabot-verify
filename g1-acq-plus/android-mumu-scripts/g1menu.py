#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Google One 工具 —— 交互式菜单（全手动版）

所有动作都由你在菜单里逐条触发，脚本不会自己往下走：
  · 查 offer 不碰收银台
  · 拉起收银台只读金额，不点
  · 下单必须先看到屏幕、再由你输入 y 确认，脚本才点那一下「订阅」

依赖同目录的 ultra0_opt.py（复用它的 adb / frida / 计费模块）。
"""
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import time
import unicodedata
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

try:
    import ultra0_opt as core
except Exception as e:
    print(f"❌ 同目录下找不到 ultra0_opt.py：{e}")
    sys.exit(1)

# 菜单顺序：常用的排前面，其余自动从 ultra0_opt.PLAN_SPEC 补在后面。
# 以前这里是写死的 12 条，PLAN_SPEC 加了新 SKU 菜单不会跟着变 —— 现在改成自动派生。
_PLAN_ORDER = [
    # 最长免费期放最前面
    "pro18eft", "pro15eft", "pro12eft2",
    "pro12", "pro6", "pro6b", "pro6c", "pro5tb",
    "tb5", "tb10", "tb20",
    "ultra30", "ultra20", "ultra20v2", "ultra20ip", "aipro",
]

_RAW_PLANS = [(k, core.PLAN_SPEC[k][3]) for k in _PLAN_ORDER if k in core.PLAN_SPEC]
_RAW_PLANS += [(k, v[3]) for k, v in core.PLAN_SPEC.items() if k not in _PLAN_ORDER]

_VERIFIED = getattr(core, "VERIFIED_LIVE", set())


def _strip_group(label: str) -> str:
    if label.startswith("「") and "」" in label:
        return label[label.index("」") + 1:]
    return label


def _sku_of(key: str) -> str:
    spec = core.PLAN_SPEC.get(key)
    return spec[0] if spec else ""


# 实测上架的排最上面并标 ✅，其余保持原分组
PLANS = [(k, "「✅实测上架」" + _strip_group(l))
         for k, l in _RAW_PLANS if _sku_of(k) in _VERIFIED]
PLANS += [(k, l) for k, l in _RAW_PLANS if _sku_of(k) not in _VERIFIED]

READY = {"adb": False, "device": None, "root": False, "frida_srv": False,
         "module": False, "accounts": [], "go_ver": None}
LAST = "（还没操作过）"


# ---------- 颜色 ----------
def _enable_ansi() -> bool:
    if os.name != "nt":
        return True
    try:
        import ctypes
        k = ctypes.windll.kernel32
        h = k.GetStdHandle(-11)
        m = ctypes.c_uint32()
        if not k.GetConsoleMode(h, ctypes.byref(m)):
            return False
        k.SetConsoleMode(h, m.value | 0x0004)
        return True
    except Exception:
        return False


_COLOR = sys.stdout.isatty() and not os.environ.get("NO_COLOR")
if _COLOR:
    _COLOR = _enable_ansi()

_ANSI = re.compile(r"\033\[[0-9;]*m")


def _c(code, s):
    return f"\033[{code}m{s}\033[0m" if _COLOR else s


DIM = lambda s: _c("90", s)
CYAN = lambda s: _c("36", s)
GREEN = lambda s: _c("92", s)
YELLOW = lambda s: _c("93", s)
RED = lambda s: _c("91", s)
BOLD = lambda s: _c("1", s)


def dw(s: str) -> int:
    """显示宽度：中文算 2，ANSI 转义不算"""
    s = _ANSI.sub("", s)
    return sum(2 if unicodedata.east_asian_width(ch) in "WF" else 1 for ch in s)


def pad(s: str, width: int) -> str:
    return s + " " * max(0, width - dw(s))


# ---------- 小工具 ----------
_EOF = False


def ask(prompt, default=""):
    """返回输入；stdin 关闭时置 _EOF 并返回默认值"""
    global _EOF
    try:
        v = input(f"{prompt}" + (f"[{default}] " if default else "")).strip()
    except EOFError:
        print()
        _EOF = True
        return default
    except KeyboardInterrupt:
        print()
        return default
    return v or default


def confirm(prompt):
    v = ask(f"{prompt} (y/N) ").lower()
    return v in ("y", "yes", "是", "1")


def pause():
    ask("\n回车继续…")


def ok(m):
    print(f"   {GREEN('✅')} {m}")


def warn(m):
    print(f"   {YELLOW('⚠️')}  {m}")


def err(m):
    print(f"   {RED('❌')} {m}")


def note(m):
    print(f"   {m}")


def title(s):
    print()
    print(BOLD(CYAN("═" * 62)))
    print("  " + BOLD(s))
    print(BOLD(CYAN("═" * 62)))


# ---------- 设备状态 ----------
def device_accounts():
    """从 AccountManager 库里读已登录的 Google 账号（需要 root）"""
    out = []
    try:
        tmp = Path(tempfile.gettempdir()) / "g1_acc_probe.db"
        core.sh("root", timeout=20)
        time.sleep(1)
        r = subprocess.run([core.ADB, "-s", core.SERIAL, "pull",
                            "/data/system_de/0/accounts_de.db", str(tmp)],
                           capture_output=True, timeout=30)
        if r.returncode != 0 or not tmp.exists():
            return out
        c = sqlite3.connect(str(tmp))
        for name, typ in c.execute("select name,type from accounts"):
            if typ == "com.google":
                out.append(name)
        c.close()
        tmp.unlink(missing_ok=True)
    except Exception:
        pass
    return out


def refresh_status(quiet=False):
    def p(msg):
        if not quiet:
            print(DIM("   " + msg), flush=True)

    p("正在查找 adb…")
    core.ADB = core.ADB or core.find_adb()
    READY["adb"] = True
    p("正在连接设备…")
    devs = core.list_devices()
    if not devs:
        devs = core.reconnect()
    READY["device"] = (devs[0][0] if isinstance(devs[0], (tuple, list))
                        else devs[0]) if devs else None
    if not READY["device"]:
        return
    core.SERIAL = READY["device"]
    try:
        READY["root"] = "uid=0" in core.sh("shell", "id", timeout=15)
    except Exception:
        READY["root"] = False
    try:
        READY["frida_srv"] = "frida-server" in core.sh(
            "shell", "ps -A | grep frida-server || true")
    except Exception:
        READY["frida_srv"] = False
    try:
        READY["module"] = bool(core.sh("shell", f"ls {core.MODULE_REMOTE} 2>/dev/null"))
    except Exception:
        READY["module"] = False
    try:
        ver = core.sh("shell", "dumpsys package "
                              "com.google.android.apps.subscriptions.red | grep versionName")
        READY["go_ver"] = ver.split("=")[-1].strip() if ver else None
    except Exception:
        READY["go_ver"] = None
    if READY["root"]:
        p("正在读取已登录账号…")
    READY["accounts"] = device_accounts() if READY["root"] else []


def show_status():
    title("设备状态")
    note(f"adb        : {core.ADB}")
    note(f"设备       : {READY['device'] or '未连接'}")
    note(f"root       : {GREEN('✅') if READY['root'] else RED('❌')}")
    note(f"frida-srv  : {GREEN('✅ 运行中') if READY['frida_srv'] else RED('❌ 未运行')}")
    note(f"计费模块   : {GREEN('✅ 已推送') if READY['module'] else RED('❌ 未推送')}")
    accts = READY["accounts"]
    note(f"Google 账号: {', '.join(accts) if accts else YELLOW('（读不到，或未登录）')}")
    note(f"Google One : {READY['go_ver'] or '未安装'}")
    try:
        import frida
        note(f"frida(电脑): {frida.__version__}")
    except Exception:
        note(f"frida(电脑): {RED('❌ 未安装')} → 先跑菜单 19，否则 3/4/5 用不了")
    note(f"上次操作   : {LAST}")


def need_frida():
    try:
        import frida  # noqa: F401
        return True
    except Exception:
        err("电脑没装 frida，跑菜单 19 装一下（锁 16.5.9）")
        if confirm("现在就装？"):
            act_install()
            try:
                import frida  # noqa: F401
                return True
            except Exception:
                return False
        return False


def save_report(kind, payload):
    try:
        core.REPORT_DIR.mkdir(exist_ok=True)
        acct = ((READY["accounts"] or ["unknown"])[0].split("@")[0] or "unknown")
        f = core.REPORT_DIR / f"{acct}.json"
        rec = {"kind": kind,
               "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
               "account": acct}
        rec.update(payload)
        f.write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
        note(f"报告：ultra0-report/{f.name}")
    except Exception as e:
        warn(f"报告写入失败：{e}")


def need_device():
    if not READY["device"]:
        err("没有设备，先跑菜单 1（环境自检）")
        return False
    return True


# ---------- 屏幕 ----------
def dump_screen(with_index=False):
    xml = core.ui_xml()
    ns = [n for n in core.nodes(xml) if n["text"].strip()]
    if not ns:
        warn("屏幕读不到内容（可能在动画中）")
        return []
    print()
    if with_index:
        for i, n in enumerate(ns):
            tag = GREEN("▸") if n["clickable"] else " "
            pos = f"({n['x']},{n['y']})"
            idx = f"{i:2d}"
            print(f"  {DIM(idx)} {tag} {pad(n['text'][:52], 52)} {DIM(pos)}")
    else:
        print("  " + " | ".join(n["text"] for n in ns)[:900])
    return ns


def hint_amount(text):
    m = (re.search(r"(?:[A-Z]{2,3}\s?)?[¥$€£]\s?([\d.,]+)", text)
         or re.search(r"([\d.,]+)\s*(?:/|per)\s*(?:month|月)", text))
    free = bool(re.search(r"免费试用\s*\d+\s*(个月|年)", text)) or "free trial" in text.lower()
    payable = bool(re.search(r"(今天|立即|现在)(需要)?(支付|付款)", text))
    parts = [f"金额={m.group(0) if m else '未读到'}",
             f"免费试用={'是' if free else '否'}"]
    if payable:
        parts.append("⚠️ 出现「今天需要支付」字样")
    start = re.search(r"开始日期[：:]\s*([^\s|]+)", text)
    if start and "今天" not in start.group(1):
        parts.append(f"⚠️ 开始日期={start.group(1)}，不是今天（像在开新订阅，不是续当前方案）")
    return " | ".join(parts), m, free, payable


# ---------- 动作 ----------
def guide(what, why, danger=None):
    """给小白看的操作说明：这是什么 / 为什么做 / 有什么风险"""
    print()
    print("  " + DIM("┌─ 这一步在做什么 ─────────────────────────────"))
    for line in what.split("\n"):
        print("  " + DIM("│ ") + line)
    print("  " + DIM("├─ 为什么要做 ─────────────────────────────────"))
    for line in why.split("\n"):
        print("  " + DIM("│ ") + line)
    if danger:
        print("  " + DIM("├─ 要注意什么 ─────────────────────────────────"))
        for line in danger.split("\n"):
            print("  " + DIM("│ ") + YELLOW(line))
    print("  " + DIM("└──────────────────────────────────────────────"))
    print()


def need_ready():
    """统一的前置检查：设备 / root / frida / 模块"""
    okall = True
    if not READY.get("device"):
        err("没有连接设备")
        note("先跑 [1] 环境自检")
        okall = False
    if not READY.get("root"):
        warn("设备没有 root —— 部分功能会用不了")
        note("模拟器设置里打开 ROOT（雷电：设置→其他设置→ROOT权限），然后重跑 [1]")
        okall = False
    if not READY.get("frida_srv"):
        err("frida-server 没在跑")
        note("跑 [1] 环境自检，或 [19] 装 frida")
        okall = False
    if not READY.get("module"):
        err("计费模块没就位")
        note("跑 [1] 环境自检，会自动推送")
        okall = False
    return okall


def act_check():
    title("一键准备环境")
    guide(
        "自动检查并安装运行所需的全部东西：\n"
        "Python 的 frida 包、adb、模拟器（雷电 / MuMu）、设备连接、root、\n"
        "frida-server、计费模块。缺什么装什么。",
        "小白不需要手动配环境，按一次就能跑。\n"
        "第一次运行会自动下载 frida（约 30 MB）。",
        "需要电脑能上网（pip 下载用）。\n"
        "模拟器要先启动并进到桌面。\n"
        "推荐雷电 9：Android 9 的 WebView 能过 Google 登录验证，"
        "MuMu 的 Android 15 会卡在 reCAPTCHA 白屏。")
    try:
        core.ensure_all_env()
    except getattr(core, "EnvError", RuntimeError) as e:
        err(str(e))
        note("修好后重跑 [1]")
    except Exception as e:
        err(f"准备环境出错：{e}")
    clear_cache("重新准备了环境")
    refresh_status(quiet=True)


def _clip(s: str, width: int) -> str:
    """按显示宽度截断（中文算 2），超长补 …"""
    if dw(s) <= width:
        return s
    out = ""
    for ch in s:
        if dw(out + ch) > width - 1:
            return out + "…"
        out += ch
    return out


def _group_of(label: str) -> str:
    """标签里的「组名」前缀就是分组；精选条目没有前缀，归到「精选」"""
    if label.startswith("「") and "」" in label:
        return label[1:label.index("」")]
    return "精选"


def _print_plans(items, offset=1):
    W = 46
    last = None
    for i, (key, label) in enumerate(items, offset):
        g = _group_of(label)
        if g != last:
            print()
            print("  " + DIM(f"── {g} ──"))
            last = g
        mark = GREEN("●") if key == "pro12" else " "
        # 右侧显示 SKU（+ 指定的 offerId），比内部 key 有用，
        # 也方便直接对照 queryProductDetails 的返回结果
        spec = core.PLAN_SPEC.get(key) or ("", "", True, "")
        right = spec[0] or key
        if spec[1]:
            right += f" · {spec[1]}"
        print(f"  {mark} {DIM(f'[{i}]')} {pad(_clip(label, W), W)} {DIM(right)}")


def pick_plan():
    """选套餐。直接输数字；输文字则按关键字过滤（222 项靠翻太慢）"""
    view = PLANS
    while True:
        print()
        print("  " + DIM("── 怎么读这些名字 ──"))
        print("  " + DIM("左边 = 这是什么套餐什么优惠    右边 = 实际商品 ID · 指定 offerId"))
        print("  " + DIM("免费试用 N 个月 = 首 N 个月 0 元   首 N 个月 XX% off = 前 N 期打折"))
        print("  " + DIM("· .acq = 收购专用档（升级/叠加只认这类）  · subs_variant = 订阅变体"))
        _print_plans(view)
        print(f"\n  {DIM(f'共 {len(view)} 项')}  {DIM('· 输文字可过滤，如 ultra / ip_90 / eft / 学生')}")
        sel = ask("\n选套餐", "1").strip()

        if sel.isdigit():
            idx = int(sel) - 1
            if 0 <= idx < len(view):
                return view[idx][0], view[idx][1]
            warn("编号超出范围")
            continue

        if sel in ("", "q"):
            return PLANS[0]

        kw = sel.lower()
        # 过滤要能匹配 SKU 本身，否则像 ip_90 / 12months 这种查不到
        view = [p for p in PLANS
                if kw in p[0].lower() or kw in p[1].lower()
                or kw in _sku_of(p[0]).lower()]
        if not view:
            warn(f"没有匹配「{sel}」的套餐")
            view = PLANS


def start_app():
    note("重启 Google One…")
    pid = core.launch_app()
    if not pid:
        err("应用没起来，重试一次")
        time.sleep(2)
        pid = core.launch_app()
    if pid:
        ok(f"pid={pid}")
    else:
        err("Google One 启动失败")
    return pid


def act_offers():
    global LAST
    if not need_device() or not need_frida():
        return
    plan, label = pick_plan()
    title(f"查询 offer：{label}")
    pid = start_app()
    if not pid:
        return
    res = core.run_trial(pid, wait=45, plan=plan, list_only=True)
    print()
    if res["setup_code"] not in (0, None):
        err(f"BillingClient setup code={res['setup_code']}"
            f"（3=设备没有 Google 账号，先登录）")
        return
    if not res["offers"]:
        warn("没有返回任何 offer")
        return
    free = [o for o in res["offers"] if str(o.get("micros")) == "0"]
    ok(f"共 {len(res['offers'])} 个 offer，其中 {len(free)} 个 0 元")
    for o in free:
        note(f"  {GREEN(o.get('id')):24s} {o.get('period'):4s} "
             f"{DIM('token=' + str(o.get('token'))[:24] + '…')}")
    save_report("list", {"plan": plan, "setup_code": res["setup_code"],
                         "pd_code": res["pd_code"], "offers": res["offers"],
                         "events": res["events"]})
    LAST = f"查询 offer（{plan}）→ {len(free)} 个免费档"


def act_sheet():
    global LAST
    if not need_device() or not need_frida():
        return
    plan, label = pick_plan()
    title(f"拉起收银台（不点）：{label}")
    pid = start_app()
    if not pid:
        return
    res = core.run_trial(pid, wait=45, plan=plan, list_only=False)
    if res["setup_code"] not in (0, None):
        err(f"setup code={res['setup_code']}（3=没有 Google 账号）")
        return
    if not (res["launched"] and res["launched"].get("code") == 0):
        err(f"收银台没拉起来：{res['launched'] or res['errors']}")
        return
    ok("收银台已拉起")
    time.sleep(3)
    ns = dump_screen()
    text = " ".join(n["text"] for n in ns)
    h, m, free, payable = hint_amount(text)
    print()
    note(f"判断：{h}")
    note("脚本不会点任何东西。要下单请走菜单 8。")
    save_report("sheet", {"plan": plan, "setup_code": res["setup_code"],
                          "pd_code": res["pd_code"], "offers": res["offers"],
                          "sheet_text": text, "events": res["events"]})
    LAST = f"拉起收银台（{plan}）→ 未点击"


def act_buy():
    global LAST
    if not need_device() or not need_frida():
        return
    plan, label = pick_plan()
    title(f"下单（需你确认）：{label}")
    warn("这一步会真的创建订阅。看清楚金额再按 y。")
    if not confirm("继续？"):
        note("已取消")
        return

    pid = start_app()
    if not pid:
        return
    res = core.run_trial(pid, wait=45, plan=plan, list_only=False)
    if res["setup_code"] not in (0, None):
        err(f"setup code={res['setup_code']}（3=没有 Google 账号）")
        return
    if not (res["launched"] and res["launched"].get("code") == 0):
        err(f"收银台没拉起来：{res['launched'] or res['errors']}")
        return
    time.sleep(4)
    ns = dump_screen()
    text = " ".join(n["text"] for n in ns)
    h, m, free, payable = hint_amount(text)
    print()
    note(f"判断：{h}")
    print()
    if payable:
        warn("页面出现「今天需要支付」，正常情况下这里应该是 0")
    print("  " + DIM("收银台原文："))
    print("  " + text[:700])

    if not confirm("\n确认点击「订阅」？"):
        note("已取消，收银台留着，你可以自己在模拟器里操作")
        LAST = f"下单（{plan}）→ 你在确认前取消"
        return
    if not core.tap_button_exact("订阅", "Subscribe"):
        err("没找到「订阅」按钮")
        return
    ok("已点击，等结果…")
    for t in (2, 4, 8, 12):
        time.sleep(t if t == 2 else t - 2)
        txt = core.screen_text()
        note(f"[+{t}s] {txt[:160]}")
        if any(k in txt for k in ("已订阅", "错误", "验证", "正在处理")):
            break
    sheet_text = text
    if confirm("\n打开订阅页核对？"):
        act_subscription()
    save_report("buy", {"plan": plan, "setup_code": res["setup_code"],
                        "pd_code": res["pd_code"], "offers": res["offers"],
                        "sheet_text": sheet_text, "clicked": True,
                        "events": res["events"]})
    LAST = f"下单（{plan}）→ 已点订阅"


_DUE_CACHE = {"t": 0, "due": None, "plan": None, "acc": None}


def clear_cache(reason=""):
    """清掉所有跟账号绑定的缓存（换号后必须调）"""
    _DUE_CACHE.update({"t": 0, "due": None, "plan": None, "acc": None})
    if reason:
        note(f"已清缓存（{reason}）")



def get_due(navigate=True, ttl=20):
    """读「下次付款日期」。navigate=False 时只用当前页面，不跳转。

    默认带 20 秒缓存，避免叠加循环里反复打开订阅页打断流程。
    """
    now = time.time()
    cur = (core.current_account() or "").strip().lower()
    # 账号变了，缓存作废（换号场景）
    if _DUE_CACHE.get("acc") and _DUE_CACHE["acc"] != cur:
        _DUE_CACHE.update({"t": 0, "due": None, "plan": None, "acc": None})
    if not navigate and _DUE_CACHE["due"] and now - _DUE_CACHE["t"] < ttl:
        return _DUE_CACHE["due"]
    try:
        if navigate:
            core.sh("shell", "am start -a android.intent.action.VIEW "
                             "-d 'https://play.google.com/store/account/subscriptions'")
            time.sleep(9)
        t = " | ".join(n["text"] for n in core.nodes(core.ui_xml()) if n["text"].strip())
        due = None
        m = re.search(r"下次付款日期：(\d{4}年\d{1,2}月\d{1,2}日)", t)
        if m:
            due = m.group(1)
        else:
            m = re.search(r"(\d{4}年\d{1,2}月\d{1,2}日)结束", t)
            if m:
                due = m.group(1)
        if due:
            _DUE_CACHE["due"] = due
            _DUE_CACHE["t"] = now
            _DUE_CACHE["acc"] = cur
            pm = re.search(r"(Google AI (?:Pro|Ultra) \([^)]+\))", t)
            _DUE_CACHE["plan"] = pm.group(1) if pm else (
                "（已取消，有效期内）" if "已取消" in t else _DUE_CACHE["plan"])
        return due
    except Exception:
        return None


def get_plan(navigate=False):
    """读方案名。默认不跳页，用 get_due 留下的缓存或当前页面。"""
    if _DUE_CACHE["plan"]:
        return _DUE_CACHE["plan"]
    if navigate:
        get_due(navigate=True)
        return _DUE_CACHE["plan"]
    try:
        t = " | ".join(n["text"] for n in core.nodes(core.ui_xml()) if n["text"].strip())
        m = re.search(r"(Google AI (?:Pro|Ultra) \([^)]+\))", t)
        if m:
            return m.group(1)
        if "已取消" in t:
            return "（已取消，有效期内）"
    except Exception:
        pass
    return None


def parse_sheet():
    """解析当前收银台：首期价格、折算天数、后续日期"""
    ns = [n['text'] for n in core.nodes(core.ui_xml()) if n['text'].strip()]
    txt = ' | '.join(ns)
    out = {}
    # 免费试用优先判断：页面上写「免费试用 12 个月」时，今天实际扣 0 元，
    # 后面那个 US$19.99 是试用结束后的续费价，不能当成首期价
    mf = re.search(r'免费试用\s*(\d+)\s*(个月|年)', txt)
    if mf:
        n = int(mf.group(1))
        out['first_price'] = '免费'
        out['trial_months'] = n * 12 if mf.group(2) == '年' else n
        dates = re.findall(r'开始日期：(\d{4}年\d{1,2}月\d{1,2}日)', txt)
        if dates:
            out['dates'] = dates
        prices = re.findall(r'((?:US\$|JP¥|NT\$|HK\$|TRY|₹)\s?[\d,]+\.?\d*/month)', txt)
        if prices:
            out['prices'] = prices
        m = re.search(r'(\d+)\s*天（包含[^）]*?折算出的\s*(\d+)\s*天', txt)
        if m:
            out['total_days'] = int(m.group(1))
            out['prorated_days'] = int(m.group(2))
        out['raw'] = txt
        return out
    # 首期价优先取「今天」附近；没有就取 /month 前的最小金额
    CUR = r'(US\$|JP¥|NT\$|HK\$|TRY|₹)'
    m = re.search(r'今天[^|]{0,40}?' + CUR + r'\s?([\d,]+\.?\d*)', txt)
    if not m:
        m = re.search(CUR + r'\s?([\d,]+\.?\d*)\s*\|?\s*\d+\s*天', txt)
    if not m:
        cands = re.findall(CUR + r'\s?([\d,]+\.?\d*)', txt)
        if cands:
            def _num(x):
                try:
                    return float(x.replace(',', ''))
                except Exception:
                    return 1e18
            cur, val = min(cands, key=lambda c: _num(c[1]))
            out['first_price'] = f'{cur}{val}'
            m = None
    if m:
        out['first_price'] = m.group(0).strip().rstrip('|').strip()
    m = re.search(r'(\d+)\s*天（包含[^）]*?折算出的\s*(\d+)\s*天', txt)
    if m:
        out['total_days'] = int(m.group(1))
        out['prorated_days'] = int(m.group(2))
    dates = re.findall(r'开始日期：(\d{4}年\d{1,2}月\d{1,2}日)', txt)
    if dates:
        out['dates'] = dates
    prices = re.findall(r'((?:US\$|JP¥|NT\$|HK\$|TRY)\s?[\d,]+\.?\d*/month)', txt)
    if prices:
        out['prices'] = prices
    out['raw'] = txt
    return out


def show_sheet_summary():
    """打印收银台的解读结果"""
    q = parse_sheet()
    print()
    if not q.get('first_price'):
        warn("没从收银台读到价格，页面可能还没加载完")
        return q
    note(f"首期扣款 : {q['first_price']}")
    if q.get('total_days'):
        total = q['total_days']
        pro = q.get('prorated_days', 0)
        # 新订阅本身的周期 = 总天数 - 折算天数
        base = total - pro
        note(f"有效期   : {total} 天")
        note(f"折算     : 其中 {pro} 天来自当前订阅")
        note(f"新周期   : {base} 天（该档本身的时长）")
        note(f"净增     : {pro} 天（旧订阅折算白送的部分）")
    if q.get('dates'):
        for i, d in enumerate(q['dates'], 1):
            p = q['prices'][i - 1] if q.get('prices') and i - 1 < len(q['prices']) else ''
            note(f"第{i}个节点 : {d}  {p}")
    if '初次体验价' in q.get('raw', ''):
        ok("确认是 introprice（初次体验价），不是原价")
    return q


def _sheet_days():
    """只取收银台的天数与折算，用于叠加后快速确认"""
    q = parse_sheet()
    if q.get('total_days'):
        return q['total_days'], q.get('prorated_days', 0)
    return None, None


# 开局档：账号还没有任何订阅时，用它开第一个（不是 STACK_CHAIN[0]，
# 那条是 helium，属于 AI Plus 不是 Pro）
STARTER = ("g1.2tb.ai.subs_variant", "12months-eft", "AI Pro 5TB · 免费 12 个月")


def act_stack_pro():
    """叠加 Pro 时长；没有订阅时会先用 STARTER 开一个"""
    global LAST
    title("叠加 Pro 时长（手动选择）")
    if not need_ready():
        return
    guide(
        "把多个「免费 N 个月」的优惠依次叠到同一个订阅上。\n"
        "每选一档，脚本会拉起一次 Play 收银台，确认后订阅时长往后延。\n"
        "账号还没有订阅时会先让你开第一档（免费 12 个月），开完才能往上叠。",
        "Pro 5TB 那 4 档叠满是 12+6+6+6 = 30 个月，成本 0 元。\n"
        "叠满后可以走 [7] 折算成 Ultra，约 213 天。",
        "每档只能用一次，用过的会返回原价、脚本自动跳过。\n"
        "⚠ 已有 Pro 时别再去订别的 Pro SKU（比如 2.5 折那档）——\n"
        "   那是同一套餐的另一条定价线，会替换掉现有订阅、时长清零。")

    while True:
        info = core.read_token_any()

        # 没有活跃订阅时不要直接报错退出 —— 第一档本来就是「新订阅」，
        # 叠加入口应该能从头开一个，而不是要求用户先去别处订好再来。
        if not info:
            print()
            warn("这个号现在没有活跃订阅")
            note("第一档要作为「新订阅」开（不是叠加），开完后面几档才能往上叠")
            print()
            print("  " + DIM("── 第一档 ──"))
            sku0, off0, desc0 = STARTER
            note(f"商品 : {sku0}")
            note(f"offer: {off0}（{desc0}）")
            note(f"成本 : 0 元，试用结束后转原价")
            print()
            if not confirm("现在开第一档？"):
                note("已退出")
                return

            pid = start_app()
            if not pid:
                warn("应用起不来，再试一次")
                continue
            res = core.run_trial(pid, wait=28, plan="pro12", list_only=False)
            lc = res.get("launched") or {}
            if lc.get("code") != 0:
                err(f"收银台没拉起来：{lc or res.get('errors')}")
                note("可能这个号的免费资格已用掉，换号再试")
                return

            time.sleep(5)
            pw = ask("  账号密码（Play 要求验证时用，直接回车跳过）", "").strip()
            z = core.confirm_zero(wait=60, password=pw)
            print()
            if z.get("confirmed"):
                ok("第一档已确认，等 Play 落账…")
                time.sleep(10)
                if core.read_token_any():
                    ok("订阅已建立，继续叠加后面的档位")
                    continue
                warn("还没读到订阅，可能 Play 还在处理，再等一下")
                time.sleep(10)
                continue
            warn(f"第一档没成：confirmed={z.get('confirmed')} price={z.get('price')}")
            note("没点确认的话可以重跑本菜单再试")
            return

        cur_due = get_due(navigate=(_DUE_CACHE['t'] == 0))
        plan = get_plan()

        print()
        print("  " + DIM("── 当前状态 ──"))
        note(f"订阅     : {info.get('productId')}")
        note(f"订单号   : {info.get('orderId')}")
        if plan:
            note(f"方案     : {plan}")
        note(f"当前到期 : {cur_due or '未读到'}")

        print()
        print("  " + DIM("── (1) 可互相叠加（同一商品的 4 个 offer，共 30 个月）──"))
        for i, (sku, off, desc) in enumerate(STACK_CHAIN, 1):
            if i == 5:
                print()
                print("  " + DIM("── (2) 独立档（一档到位，不能和上面的叠，只能二选一）──"))
            print(f"    {DIM('[' + str(i) + ']')} {pad(desc, 34)} {DIM(sku)}")
        print(f"    {DIM('[0]')} 返回主菜单")
        print()
        print("  " + DIM("提示 ── 每档只能用一次；失效的会自动跳过 ──"))
        print("  " + DIM("     想拿最长时长：连续选 [1][2][3][4]"))

        sel = ask("\n选哪个叠加", "0").strip()
        if sel in ("0", "", "q"):
            note("已退出叠加")
            break
        try:
            idx = int(sel) - 1
            if not (0 <= idx < len(STACK_CHAIN)):
                warn("编号超出范围")
                continue
        except Exception:
            warn("输入无效")
            continue

        sku, off, desc = STACK_CHAIN[idx]
        print()
        print("  " + CYAN(f"── {desc} ──"))
        note(f"目标 SKU : {sku}")
        note(f"offer    : {off}")
        note(f"当前到期 : {cur_due or '未读到'}")
        before_order = info.get("orderId")

        if not confirm("执行这一档？"):
            note("已取消这一档")
            continue

        pid = start_app()
        if not pid:
            warn("应用起不来")
            continue
        res = core.run_upgrade(pid, sku, info["token"], mode=5, offer_id=off)
        if not (res.get("launched") and res["launched"].get("code") == 0):
            warn(f"收银台没拉起来：{res.get('launched') or res.get('errors')}")
            note("这一档可能对当前订阅状态不适用，换一档试")
            continue

        time.sleep(6)
        after = core.read_token_any()
        if after and after.get("orderId") != before_order:
            ok(f"生效 → {after.get('productId')}")
            d = get_due(navigate=True)
            if d:
                note(f"新到期 : {d}")
            LAST = f"叠加 {desc} → 到期 {d or '?'}"
        else:
            note("订单号未变，这一档没生效（可能已用过）")
            LAST = f"叠加 {desc} → 未生效"
        print()


def _pick_ultra(table, name):
    """从档位表里选一个"""
    print()
    for i, (sku, off, desc) in enumerate(table, 1):
        print(f"  {DIM('[' + str(i) + ']')} {pad(desc, 30)} {DIM(sku)}")
    sel = ask(f"\n选{name}档位", "1")
    try:
        idx = int(sel) - 1
        if 0 <= idx < len(table):
            return table[idx]
    except Exception:
        pass
    return table[0]


def _do_upgrade(sku, off, desc):
    """执行一次折算升级，显示前后状态并解析收银台"""
    global LAST
    info = core.read_token_any()
    if not info:
        err("没读到 token —— 需要先有活跃订阅（Pro 或 Ultra）")
        print()
        print("  " + DIM("两条读法都试过了："))
        print("  " + DIM("  ① library.db —— 需要 root + 设备上有 sqlite3"))
        print("  " + DIM("  ② Frida queryPurchasesAsync —— 不需要 root，但 Play 得能连上"))
        print()
        print("  常见原因：")
        print("    · 这个号确实没有任何活跃订阅（去 [19] 打开订阅页确认）")
        print("    · Play 服务没登录 / 登录的不是这个号")
        print("    · 订阅已被退款回收（免费试用常见）")
        print("    · 设备上没装 module_521.apk（跑一次 [21] 重装 frida）")
        return

    print()
    print("  " + DIM("── 当前状态 ──"))
    note(f"订阅     : {info.get('productId')}")
    note(f"订单号   : {info.get('orderId')}")
    before_due = get_due(navigate=True)
    note(f"当前到期 : {before_due or '未读到'}")
    print()
    print("  " + DIM("── 升级目标 ──"))
    note(f"商品     : {sku}")
    note(f"档位     : {desc}")
    note(f"offer    : {off}")
    note(f"模式     : mode 5 CHARGE_FULL_PRICE（旧订阅时间折算顺延）")
    print()
    print("  " + DIM("── 预期 ──"))
    note("今天扣一个月的钱，旧订阅剩余价值折算成新订阅天数")
    note("折算天数 ≈ Pro 剩余月数 × Pro 月标价 ÷ Ultra 月价 × 30")
    note("收银台会写明「N 天（包含…折算出的 M 天）」，以那个为准")
    print()
    warn("这一步会真的改订阅，首期会扣款")
    if not confirm("继续？"):
        note("已取消")
        return

    pid = start_app()
    if not pid:
        return
    res = core.run_upgrade(pid, sku, info["token"], mode=5, offer_id=off)
    print()
    if not (res.get("launched") and res["launched"].get("code") == 0):
        err(f"收银台没拉起来：{res.get('launched') or res.get('errors')}")
        if res.get("errors"):
            note("可能的 offer 已失效，换一档再试")
        LAST = "折算升级 → 失败"
        return

    for _ in range(4):
        time.sleep(2)
        q = parse_sheet()
        if q.get("first_price"):
            break
    print("  " + DIM("── 收银台解读 ──"))
    q = show_sheet_summary()
    print()
    print("  " + DIM("── 收银台原文 ──"))
    print("  " + (q.get("raw") or "")[:600])
    print()
    note("脚本不会点「订阅」。金额与折算都确认无误后你自己点。")
    LAST = (f"折算升级 {desc} → 首期 {q.get('first_price', '?')}"
            f" / 折算 {q.get('prorated_days', '?')} 天")


def act_upgrade_5x():
    """Ultra 5X（20TB）折算升级"""
    title("Ultra 5X · 20TB 折算升级")
    if not need_ready():
        return
    guide(
        "把当前的 Pro 订阅升级成 Ultra 20TB（原价 US$99.99/月）。\n"
        "用 mode 5 折算：今天扣一个月钱，旧订阅剩余时间全部折成新订阅天数。",
        "折算公式：Pro 剩余月数 × Pro 月标价 ÷ Ultra 月价 × 30。\n"
        "实测：Pro 剩 26.5 个月 → 191 天（含折算 160 天），到期 2027-06-06。\n"
        "等效月费 US$15.70，相当于原价 84% off。",
        "今天会真扣 US$99.99。\n"
        "换来 191 天 Ultra，但原来的 Pro 剩余时长会清零。\n"
        "mode 1/2/3/4 都会被 Play 拒绝，只有 mode 5 能过。")
    sku, off, desc = _pick_ultra(ULTRA_5X, "20TB")
    _do_upgrade(sku, off, desc)


def act_upgrade_20x():
    """Ultra 20X（30TB）折算升级"""
    title("Ultra 20X · 30TB 折算升级")
    if not need_ready():
        return
    guide(
        "把当前订阅升级成 Ultra 30TB（最高档，20 倍 AI 额度）。\n"
        "30TB 存储 + Gemini 最强模型，原价 US$199.99/月。",
        "折算公式同 20TB：Pro 剩余月数 × Pro 月标价 ÷ 30TB 月价 × 30。\n"
        "30TB 月价是 20TB 的两倍，所以折算天数少一半。\n"
        "实测：Pro 剩 26.5 个月 → 108 天（含折算 80 天），到期 2027-03-14。",
        "今天会真扣 US$199.99，比 20TB 那档多花 100 美元，却少拿 83 天。\n"
        "只有确实需要 30TB 存储或 20 倍 AI 额度时才选这档。")
    sku, off, desc = _pick_ultra(ULTRA_20X, "30TB")
    _do_upgrade(sku, off, desc)


def _scan_play_old(cur):
    """扫描 Play 里属于其他账号的残留，返回 (prefs_keys, db_records)"""
    prefs = set()
    r = core.sh("shell",
                "grep -rhoE 'name=\"[^\"]*[a-z0-9._%+-]+@gmail\\.com[^\"]*\"' "
                "/data/data/com.android.vending/shared_prefs/ 2>/dev/null")
    for line in (r or "").splitlines():
        m = re.search(r'name="([^"]+)"', line)
        if not m:
            continue
        k = m.group(1)
        am = re.search(r'([a-z0-9._%+-]+@gmail\.com)', k)
        if am and am.group(1).lower() != cur.lower():
            prefs.add((k, am.group(1)))

    db_records = []
    tmp = Path(tempfile.gettempdir()) / "play_lib.db"
    try:
        core.sh("pull", "/data/data/com.android.vending/databases/library.db",
                str(tmp), timeout=60)
        if tmp.exists():
            import sqlite3
            import json as _json
            con = sqlite3.connect(str(tmp))
            for acc, lib, dt, data in con.execute(
                    "select account, library_id, doc_type, inapp_purchase_data from ownership"):
                if not acc or acc.strip().lower() == cur.lower():
                    continue
                pid = ""
                try:
                    pid = (_json.loads(data or "{}") or {}).get("productId", "")
                except Exception:
                    pass
                db_records.append((acc, lib, dt, pid))
            con.close()
    except Exception as e:
        warn(f"读 library.db 失败：{e}")
    finally:
        try:
            tmp.unlink()
        except Exception:
            pass
    return prefs, db_records


def act_clean_play_data():
    """清理 Play 商店里非当前账号的残留（prefs 键 + library.db 订阅记录）"""
    global LAST
    title("清理 Play 旧账号数据")
    if not need_device():
        return
    guide(
        "删掉 Play 商店里属于「其他账号」的残留配置和订阅记录。\n"
        "当前账号的数据一律不动。",
        "换号太频繁时，Play 的本地库会混着多个账号的记录，\n"
        "导致读 token 时串号、升级失败。清干净就不会了。",
        "删前自动备份到 /data/local/tmp/play_backup_<时间>/\n"
        "万一 Play 行为异常，可以从备份恢复。")

    cur = core.current_account()
    if not cur:
        err("读不到当前账号，先跑菜单 1")
        return
    note(f"当前账号 : {cur}")
    note("只删其他账号的残留，当前账号的数据一律不动")
    print()

    prefs, recs = _scan_play_old(cur)

    print("  " + DIM("── shared_prefs 里的旧账号键 ──"))
    if prefs:
        for k, acc in sorted(prefs, key=lambda x: (x[1], x[0])):
            print(f"    {acc:34s} {DIM(k[:58])}")
    else:
        print("    (无)")

    print()
    print("  " + DIM("── library.db 里的旧账号订阅 ──"))
    if recs:
        seen = set()
        for acc, lib, dt, pid in recs:
            key = (acc, pid)
            if key in seen:
                continue
            seen.add(key)
            print(f"    {acc:34s} lib={lib} doc={dt} {DIM(pid or '(无 productId)')}")
        note(f"    共 {len(recs)} 条记录")
    else:
        print("    (无)")
    print()

    if not prefs and not recs:
        ok("没有需要清理的残留")
        LAST = "清理 Play → 无残留"
        return

    warn(f"将删除 {len(prefs)} 个 prefs 键 + {len(recs)} 条订阅记录")
    note("删除前会自动备份到 /data/local/tmp/play_backup_<时间>/")
    note("Play 会被强制停止，重启后生效")
    print()
    if not confirm("继续？"):
        note("已取消")
        return

    stamp = time.strftime("%Y%m%d_%H%M%S")
    bdir = f"/data/local/tmp/play_backup_{stamp}"
    core.sh("shell", f"mkdir -p {bdir}")

    # 备份 prefs 目录
    core.sh("shell", f"cp -r /data/data/com.android.vending/shared_prefs {bdir}/ 2>/dev/null")
    # 备份 library.db
    core.sh("shell", f"cp /data/data/com.android.vending/databases/library.db {bdir}/ 2>/dev/null")
    ok(f"已备份到 {bdir}")

    # 停 Play
    core.sh("shell", "am force-stop com.android.vending")
    time.sleep(2)

    # 删 prefs 键
    # 用 python 逐行处理，避免 sed 特殊字符误伤
    removed = 0
    prefs_dir = "/data/data/com.android.vending/shared_prefs"
    files = (core.sh("shell", f"ls {prefs_dir}") or "").split()
    for fn in files:
        if not fn.endswith(".xml"):
            continue
        path = f"{prefs_dir}/{fn}"
        body = core.sh("shell", f"cat '{path}' 2>/dev/null")
        if not body:
            continue
        orig = body
        for k, _acc in prefs:
            # 精确匹配 name="键名" 的整行
            body = re.sub(r'\s*<[^>]*name="' + re.escape(k) + r'"[^>]*/>', '', body)
            body = re.sub(r'\s*<[^>]*name="' + re.escape(k) + r'"[^>]*>.*?</[^>]+>', '', body, flags=re.S)
        if body != orig:
            tmp = Path(tempfile.gettempdir()) / "prefs_fix.xml"
            tmp.write_text(body, encoding="utf-8")
            core.sh("push", str(tmp), path, timeout=60)
            core.sh("shell", f"chown u0_a58:u0_a58 '{path}' 2>/dev/null")
            try:
                tmp.unlink()
            except Exception:
                pass
            removed += 1
    ok(f"prefs 已清理（{removed} 个文件）")

    # 删 library.db 记录
    if recs:
        tmp = Path(tempfile.gettempdir()) / "play_lib_fix.db"
        try:
            core.sh("pull", "/data/data/com.android.vending/databases/library.db",
                    str(tmp), timeout=60)
            if tmp.exists():
                import sqlite3
                con = sqlite3.connect(str(tmp))
                n = 0
                for acc, lib, dt, pid in recs:
                    cur2 = con.execute(
                        "delete from ownership where account=? and library_id=? and doc_type=?",
                        (acc, lib, dt))
                    n += cur2.rowcount
                con.commit()
                con.close()
                core.sh("push", str(tmp),
                        "/data/data/com.android.vending/databases/library.db", timeout=60)
                core.sh("shell", "chown u0_a58:u0_a58 "
                                 "/data/data/com.android.vending/databases/library.db 2>/dev/null")
                core.sh("shell", "chmod 600 "
                                 "/data/data/com.android.vending/databases/library.db 2>/dev/null")
                ok(f"library.db 已清理（{n} 条）")
                core.sh("shell", "rm -f /data/data/com.android.vending/databases/library.db-wal "
                                 "/data/data/com.android.vending/databases/library.db-shm 2>/dev/null")
        except Exception as e:
            warn(f"library.db 清理失败：{e}")
        finally:
            try:
                tmp.unlink()
            except Exception:
                pass

    print()
    note("重启 Play 生效")
    core.sh("shell", "monkey -p com.android.vending -c android.intent.category.LAUNCHER 1")
    time.sleep(6)

    # 复查
    prefs2, recs2 = _scan_play_old(cur)
    print()
    clear_cache("清理了 Play 数据")
    if not prefs2 and not recs2:
        ok("复查：残留已清空")
        LAST = f"清理 Play → 已清理（备份 {bdir}）"
    else:
        warn(f"复查：仍有 {len(prefs2)} 个键 / {len(recs2)} 条记录")
        note("部分键可能被 Play 重新写入，属正常")
        LAST = "清理 Play → 部分完成"


def act_read_token():
    """读取当前订阅的 purchaseToken（从 Play 的 library.db）"""
    global LAST
    title("读取 purchaseToken")
    if not need_device():
        return
    guide(
        "从 Play 商店的本地数据库里，读出当前订阅的凭证（purchaseToken）。\n"
        "这是一串 165 字节的加密文本，升级订阅时必须带上它。",
        "Play 的订阅升级接口要求「旧订阅的 token」才能证明\n"
        "你要换的是自己的订阅，而不是新买一个。",
        "已取消但仍在有效期内的订阅也能读到。\n"
        "读不到通常说明这个号在本机没完成过一次订阅查询。")
    note("数据源：Play 商店 library.db 的 ownership 表")
    clear_cache("读取 token 前")
    info = core.read_token_any()
    if not info:
        err("没读到 token —— 这个号可能没有订阅，或订阅已被彻底清除")
        LAST = "读 token → 未读到"
        return
    print()
    note(f"账号    : {info.get('account')}")
    note(f"商品    : {info.get('productId')}")
    note(f"订单    : {info.get('orderId')}")
    note(f"状态    : {info.get('state')}（0=有效）")
    tok = info.get('token') or ''
    note(f"token   : {tok[:48]}…")
    note(f"长度    : {len(tok)} 字节")
    ok("已读到 token")
    LAST = f"读 token → {info.get('productId')}"


def act_upgrade():
    """用现有订阅升级到 Ultra 20TB 的 introprice 档（旧订阅时间折算顺延）"""
    global LAST
    title("升级 Ultra 20TB · introprice（旧订阅折算）")
    if not need_device() or not need_frida():
        return

    info = core.read_token_any()
    if not info:
        err("没读到 purchaseToken —— 这个号没有活跃订阅，无法走升级模式")
        note("如果订阅已取消，先在 Play 订阅页点「重新订阅」恢复活跃")
        return

    print()
    note(f"当前订阅 : {info.get('productId')}")
    note(f"订单号   : {info.get('orderId')}")
    note(f"token    : {(info.get('token') or '')[:40]}…（{len(info.get('token') or '')} 字节）")
    print()
    note(f"目标商品 : g1.20tb.3months_ip_75p.acq")
    note(f"价格     : 首期按 introprice（原价 25%），3 个月后转原价")
    note(f"升级模式 : mode 5 CHARGE_FULL_PRICE")
    note(f"折算     : 当前订阅剩余时间会折进新订阅的有效期")
    print()

    warn("这一步会真的改订阅，首期会扣款")
    if not confirm("继续？"):
        note("已取消")
        return

    pid = start_app()
    if not pid:
        return
    res = core.run_upgrade(pid, "g1.20tb.3months_ip_75p.acq",
                           info["token"], mode=5, offer_id="introprice")
    print()
    if not (res.get("launched") and res["launched"].get("code") == 0):
        err(f"升级收银台没拉起来：{res.get('launched') or res.get('errors')}")
        LAST = "升级 Ultra → 失败"
        return

    # 等收银台渲染完再解析
    for _ in range(4):
        time.sleep(2)
        q = parse_sheet()
        if q.get('first_price'):
            break
    print()
    print("  " + DIM("── 收银台解读 ──"))
    q = show_sheet_summary()
    print()
    print("  " + DIM("── 收银台原文 ──"))
    print("  " + (q.get('raw') or '')[:600])
    print()
    note("脚本不会点「订阅」。金额和折算都确认无误后，你自己点。")
    LAST = f"升级 Ultra → 首期 {q.get('first_price', '?')} / 折算 {q.get('prorated_days', '?')} 天"


def act_subscription():
    if not need_device():
        return
    title("订阅页")
    core.sh("shell", "am start -a android.intent.action.VIEW "
                     "-d 'https://play.google.com/store/account/subscriptions'")
    time.sleep(9)
    dump_screen()


def act_tap_text():
    if not need_device():
        return
    title("按文字点按钮")
    dump_screen(with_index=True)
    s = ask("\n要点的文字（完全相等，留空返回）")
    if not s:
        return
    if core.tap_button_exact(s):
        ok(f"已点击「{s}」")
        time.sleep(2)
        dump_screen()
    else:
        err(f"没找到 text 完全等于「{s}」的节点")


def act_tap_xy():
    if not need_device():
        return
    title("按坐标点击")
    dump_screen(with_index=True)
    xy = ask("\n输入 x y（留空返回）")
    if not xy:
        return
    try:
        x, y = [int(v) for v in xy.replace(",", " ").split()[:2]]
    except Exception:
        err("格式不对，要两个整数")
        return
    core.tap(x, y)
    ok(f"已点击 ({x},{y})")
    time.sleep(2)
    dump_screen()


def act_type():
    if not need_device():
        return
    title("输入文本到当前输入框")
    pos = core.find_edit()
    if not pos:
        err("当前屏幕没有输入框")
        return
    core.tap(*pos)
    time.sleep(1)
    s = ask("要输入的内容（留空返回）")
    if not s:
        return
    core.type_text(s)
    ok("已输入")
    time.sleep(1)
    dump_screen()


def act_key():
    if not need_device():
        return
    title("按键")
    print(f"  {DIM('[1]')} 返回   {DIM('[2]')} 主页   {DIM('[3]')} 回车   {DIM('[4]')} 清空输入框")
    k = ask("选", "1")
    mapping = {"1": "4", "2": "3", "3": "66"}
    if k in mapping:
        core.sh("shell", f"input keyevent {mapping[k]}")
        ok("已发送")
    elif k == "4":
        for _ in range(60):
            core.sh("shell", "input keyevent 67")
        ok("已清空")
    time.sleep(1)
    dump_screen()


def act_close_app():
    if not need_device():
        return
    core.sh("shell", f"am force-stop {core.PKG}")
    ok("Google One 已关闭")


def act_install():
    title("安装 / 更新 frida")
    note("锁定 16.5.9，和已验证过的版本一致")
    if not confirm("开始安装？"):
        return
    r = subprocess.run([sys.executable, "-m", "pip", "install", "frida==16.5.9"])
    ok("完成" if r.returncode == 0 else "失败，看上面的输出")


def act_clean():
    if not need_device():
        return
    title("清理设备端组件")
    note("会删除：/data/local/tmp/frida-server、/data/local/tmp/module_521.apk")
    note("不会动：Google One 应用、登录的账号")
    if not confirm("确认清理？"):
        return
    core.sh("shell", f"rm -f {core.FRIDA_REMOTE} {core.MODULE_REMOTE}")
    ok("已清理")
    refresh_status(quiet=True)


# ---------- 菜单 ----------
# ---------- 叠加与升级用的 SKU 表 ----------
# Pro 叠加链：(SKU, offerId, 说明)  —— 按「免费时长从长到短」排序
STACK_CHAIN = [
    # ── Google AI Pro 5TB · 主推路线（12+6+6+6 = 30 个月）──
    # 同一个商品上的 4 个 offer，能依次叠；全部免费，成本 $0
    ("g1.2tb.ai.subs_variant", "12months-eft", "Pro 5TB · 免费 12 个月【开局档】"),
    ("g1.2tb.ai.subs_variant", "6months-eft", "Pro 5TB · 免费 6 个月"),
    ("g1.2tb.ai.subs_variant", "6months-eft-2", "Pro 5TB · 免费 6 个月(备1)"),
    ("g1.2tb.ai.subs_variant", "6months-eft-ss-2026", "Pro 5TB · 免费 6 个月(备2)"),
    # ── Pro 5TB 独立 SKU（各自一档到位，不能和上面叠）──
    ("g1.2tb.ai.18months_eft", "eft-18months", "Pro 5TB · 免费 18 个月（独立）"),
    ("g1.2tb.ai.15months_eft", "eft-15months", "Pro 5TB · 免费 15 个月（独立）"),
    ("g1.2tb.ai.12months_eft.2", "eft-12months", "Pro 5TB · 免费 12 个月（.2 变体）"),
    ("g1.2tb.ai.12months_eft.3", "eft-12months", "Pro 5TB · 免费 12 个月（.3 变体）"),
    ("g1.2tb.ai.12months_eft", "eft-12months", "Pro 5TB · 免费 12 个月（独立）"),
    ("g1.2tb.ai.6months_eft.2", "eft-6months", "Pro 5TB · 免费 6 个月（.2 变体）"),
    ("g1.2tb.ai.6months_eft.3", "eft-6months", "Pro 5TB · 免费 6 个月（.3 变体）"),
    ("g1.2tb.ai.6months_eft", "eft-6months", "Pro 5TB · 免费 6 个月（独立）"),
    ("g1.2tb.ai.4months_eft", "eft-4months", "Pro 5TB · 免费 4 个月（独立）"),
    ("g1.2tb.ai.3months_eft", "eft-3months", "Pro 5TB · 免费 3 个月（独立）"),
    ("g1.2tb.ai.2months_eft", "eft-2months", "Pro 5TB · 免费 2 个月（独立）"),
    ("g1.play.2tb.ai", "eft-3mo", "Pro 5TB · 免费 3 个月（play 线）"),
    # ── 降级档：AI Plus 400GB ──
    ("g1.play.helium", "eft-12mo", "AI Plus 400GB · 免费 12 个月"),
    ("g1.play.helium", "eft-6mo", "AI Plus 400GB · 免费 6 个月"),
    ("g1.play.helium", "eft-3mo", "AI Plus 400GB · 免费 3 个月"),
    ("g1.play.helium", "eft-1mo", "AI Plus 400GB · 免费 1 个月"),
    # ── 降级档：AI Plus 2TB ──
    ("g1.2tb.subs_variant", "6months-eft", "AI Plus 2TB · 免费 6 个月"),
    ("g1.2tb.subs_variant", "3months-eft", "AI Plus 2TB · 免费 3 个月"),
    ("g1.2tb.6months_eft", "freetrial", "AI Plus 2TB(独立) · 免费 6 个月"),
    ("g1.2tb.3months_eft", "freetrial", "AI Plus 2TB(独立) · 免费 3 个月"),
    # ── 存储档 ──
    ("g1.200gb.3months_eft", "freetrial", "200 GB · 免费 3 个月"),
    ("g1.100gb.3months_eft", "freetrial", "100 GB · 免费 3 个月"),
    ("g1.30gb.1month_eft", "eft-1month", "30 GB · 免费 1 个月"),
    # YouTube Premium 附加包
    ("g1.youtube_premium_individual_add_on", "eft-1mo", "YouTube Premium · 免费 1 个月"),
]

# Ultra 5X（20TB）各折扣档
# Ultra 5X（20TB）—— 2026-11-26 实测可用的折算目标
# 源订阅 Pro 剩 26.5 个月（标价残值 US$529.74）时：529.74 ÷ 99.99 × 30 = 159 天
# 收银台实际显示：191 天（含折算 160 天），到期 2027-06-06
ULTRA_5X = [
    ("g1.20tb.v2",   "", "20TB · US$99.99/月 → 实测 191 天（折算 160 天）"),
    ("g1.play.20tb", "", "20TB · 另一条定价线 · 同样 US$99.99/191 天"),
    # 以下折扣档 2026-11-23 起陆续下架，现在全部 n=0，留作历史记录：
    # ("g1.20tb.3months_ip_90p",     "introprice", "20TB · 1 折 US$9.99"),
    # ("g1.20tb.3months_ip_80p",     "introprice", "20TB · 2 折 US$19.99"),
    # ("g1.20tb.3months_ip_75p.acq", "introprice", "20TB · 2.5 折 US$24.99"),
    # ("g1.20tb.12months_eft",       "eft-12mo",   "20TB · 免费 12 个月"),
    # ("g1.20tb.1month_eft",         "eft-1mo",    "20TB · 免费 1 个月"),
]

# Ultra 20X（30TB）—— 2026-11-26 实测
# 同样的 Pro 残值：529.74 ÷ 199.99 × 30 = 79 天
# 收银台实际显示：108 天（含折算 80 天），到期 2027-03-14
ULTRA_20X = [
    ("g1.ai.pro",      "", "30TB · US$199.99/月 → 实测 108 天（折算 80 天）"),
    ("g1.play.ai.pro", "", "30TB · 另一条定价线 · 同样 US$199.99/108 天"),
    # 已下架：
    # ("g1.ai.ultra.3months_ip_90p.acq", "introprice", "30TB · 1 折 US$19.99"),
    # ("g1.ai.ultra.3months_ip_75p.acq", "introprice", "30TB · 2.5 折 US$49.99"),
    # ("g1.30tb.12months_eft",           "eft-12mo",   "30TB · 免费 12 个月"),
    # ("g1.30tb.1month_eft",             "eft-1mo",    "30TB · 免费 1 个月"),
]


# ---------- 外挂脚本：扫全量 / 兑换链接 / Jio ==========
def _run_script(name, args=None):
    """在脚本目录里跑同目录下的另一个 py，实时输出"""
    import subprocess
    import sys
    here = Path(__file__).resolve().parent
    p = here / name
    if not p.exists():
        err(f"找不到 {name}，它应该和 g1menu.py 在同一个目录")
        return
    cmd = [sys.executable, str(p)] + list(args or [])
    print()
    note("执行：" + " ".join(cmd[1:]))
    print("  " + DIM("─" * 56))
    try:
        subprocess.run(cmd, cwd=str(here))
    except KeyboardInterrupt:
        print("\n  已中断")
    print("  " + DIM("─" * 56))


def act_token_diag():
    """诊断：为什么读不到订阅 token"""
    title("诊断：读订阅 token")
    guide(
        "脚本读 token 有三条路，这个工具把每条都跑一遍并报告结果：\n"
        "  ① 设备上 sqlite3 查 library.db —— 需要 root + 有 sqlite3\n"
        "  ② adb pull 主库再用 Python 解析 —— 读不到 WAL\n"
        "  ③ Frida 调 queryPurchasesAsync —— 不需要 root\n\n"
        "① 和 ② 会读到已取消订阅的历史记录；只有 ③ 反映真实活跃状态。",
        "别人跑不起来、或者你自己不确定到底有没有订阅时，先跑这个。",
        None)
    if not need_device():
        return
    acct = core.current_account()
    print()
    print("  " + DIM("── 环境 ──"))
    note(f"设备     : {core.SERIAL}")
    note(f"账号     : {acct or '未读到（Play 没登录？）'}")
    sdk = ""
    try:
        sdk = core.sh("shell", "getprop ro.build.version.sdk").strip()
    except Exception:
        pass
    note(f"SDK      : {sdk or '?'}")
    has_sqlite = ""
    try:
        has_sqlite = core.sh("shell", "command -v sqlite3 || which sqlite3").strip()
    except Exception:
        pass
    note(f"sqlite3  : {has_sqlite or '设备上没有（① 这条路会失败）'}")
    print()

    print("  " + DIM("── ① library.db ──"))
    r1 = None
    try:
        r1 = core.read_purchase_token()
    except Exception as e:
        warn(f"异常：{e}")
    if r1:
        ok(f"读到 {r1.get('productId')}")
        note(f"  订单 {r1.get('orderId')}  token {len(r1.get('token') or '')}B")
        note("  注意：这里可能是已取消的历史记录")
    else:
        warn("没读到")
    print()

    print("  " + DIM("── ③ Frida queryPurchasesAsync ──"))
    r3 = None
    try:
        r3 = core.read_purchase_token_frida()
    except Exception as e:
        warn(f"异常：{e}")
    if r3:
        ok(f"读到 {r3.get('productId')}（活跃）")
        note(f"  订单 {r3.get('orderId')}  token {len(r3.get('token') or '')}B")
    else:
        warn("Play 那边没有任何活跃订阅")
    print()

    print("  " + DIM("── 结论 ──"))
    if r3:
        ok("有活跃订阅，可以升级")
    elif r1:
        warn("只有历史记录，订阅已经失效")
        note("  免费试用被退款、或订阅已到期取消，都会这样")
        note("  升级/叠加都用不了，需要重新下一单")
    else:
        warn("完全读不到")
        note("  检查：Play 是否登录、是不是这个号、[21] 重装 frida")
    pause()


def act_race():
    """抢单：免费试用 → 秒切 Ultra（赶在 Google 退款前）"""
    title("抢单：免费试用 → 秒切 Ultra")
    guide(
        "免费试用档现在下单后 1~2 分钟就会被 Google 事后风控退款回收。\n"
        "这一步点完第一个「订阅」后，每 300ms 查一次 library.db，\n"
        "token 一出现立刻发升级单，全程不用等任何回调。",
        "想用免费试用的时长去换 Ultra，正常流程抢不过退款，必须这样压时间。",
        "会真的下单。升级模式的金额先在收银台看清楚再点第二次。")
    print()
    print("  升级模式：")
    print("    2  补差价（买断剩余时长，金额较大，服务端只校验 token）")
    print("    6  预约变更（今天 0 元，旧订阅到期后才切 Ultra）")
    print("    5  全价 + 折算（买 30 天 + 折算旧订阅）")
    print("    8  立即生效 + 退款旧订阅")
    mode = ask("选哪个 mode", "2")
    print()
    print("  试用档（留空 = g1.2tb.ai.3months_eft / eft-3months）：")
    print("    g1.2tb.ai.15months_eft / eft-15months   15 个月")
    print("    g1.2tb.ai.12months_eft / eft-12months   12 个月")
    print("    g1.2tb.ai.6months_eft  / eft-6months     6 个月")
    print("    g1.2tb.ai.3months_eft  / eft-3months     3 个月")
    trial = ask("试用 SKU", "g1.2tb.ai.3months_eft").strip()
    offer = ask("offerId", "eft-3months").strip()
    ultra = ask("目标 Ultra SKU", "g1.20tb.v2").strip()
    if not confirm(f"\n真跑：{trial} → {ultra} mode={mode}？"):
        return
    _run_script("g1_race.py", ["--trial", trial, "--offer", offer,
                               "--ultra", ultra, "--mode", str(mode)])


def act_race_dry():
    """抢单流程的空跑：只拉到第一个收银台，不点订阅"""
    title("抢单空跑（只拉收银台）")
    guide(
        "走一遍抢单流程的前半段：拉起免费试用收银台、找到「订阅」按钮，\n"
        "然后停下，不点。用来确认这个号还能不能拿到免费档。",
        "正式抢单前先空跑一次，避免白烧一个档位。",
        None)
    trial = ask("试用 SKU", "g1.2tb.ai.3months_eft").strip()
    offer = ask("offerId", "eft-3months").strip()
    _run_script("g1_race.py", ["--trial", trial, "--offer", offer, "--dry"])


def act_race_scan():
    """扫这个号还剩哪些免费档"""
    title("扫剩余免费档")
    guide(
        "把 eft 家族全查一遍，列出这个号还能拿到的 0 元档。\n"
        "每跑一次抢单会消耗一个档位，用这个确认还剩什么。",
        "抢单前先看还剩几档，别把长档浪费在测试上。",
        "纯只读，不消耗资格。")
    if not confirm("开始扫？"):
        return
    _run_script("g1_18m_ultra.py", ["--trial", "auto", "--dry"])


# ChatGPT Play 计费档位（2026-11-30 实测，日区）
GPT_TIERS = {
    "100": ("Pro Lite", "oai.chatgpt.prolite", 16800),
    "200": ("Pro",      "oai.chatgpt.pro",      30000),
    "500": ("Pro Max",  "oai.chatgpt.promax",   84000),
}


def act_gpt_read():
    """ChatGPT：读当前收银台的折算价"""
    title("ChatGPT · 读当前收银台")
    guide(
        "只读当前屏幕，不做任何导航。\n"
        "你手动在 ChatGPT 里打开订阅页 / 收银台，脚本把今天应付金额和单价算出来。",
        "临期下单前先确认折算价降到多少了。",
        None)
    _run_script("gpt_promax.py", ["--read"])


def act_gpt_expiry():
    """ChatGPT：算到期时间和折算表"""
    title("ChatGPT · 到期与折算表")
    guide(
        "按 purchaseTime 算出 30 天到期时刻，并列出剩 24/12/6/3/2/1 小时\n"
        "分别要补多少钱。",
        "确认临期窗口，规划什么时候下手。",
        "纯计算，不碰设备。")
    _run_script("gpt_promax.py", ["--expiry"])


def act_gpt_inject():
    """ChatGPT：注入模式（自己传 ReplacementMode）"""
    title("ChatGPT · 注入模式")
    guide(
        "不走应用 UI，直接用注入的 BillingClient 调 launchBillingFlow，\n"
        "由脚本自己指定 SubscriptionReplacementMode。\n\n"
        "实测结果（源订阅 ChatGPT Go）：\n"
        "  mode 2  补差价     今天付剩余天数的钱，不重置周期\n"
        "  mode 5  全价       付满一个月，重置周期\n"
        "  mode 1/3           Play 拒绝\n\n"
        "脚本只拉起收银台并读价，不点「订阅」。",
        "对比不同 mode 的报价，或者临期时压到最低价。",
        "会拉起 Play 收银台。不点订阅就不会扣款。")
    print()
    print("  档位：")
    for k, (name, pid, price) in GPT_TIERS.items():
        print(f"    {k}  {name:10s} {pid:24s} ¥{price:,}/月")
    tier = ask("选档位", "500").strip() or "500"
    print()
    print("  模式：")
    print("    2  CHARGE_PRORATED_PRICE 补差价（默认）")
    print("    5  CHARGE_FULL_PRICE     全价")
    mode = ask("选 mode", "2").strip() or "2"
    if not confirm(f"\n真跑：{tier} 档 mode={mode}？"):
        return
    _run_script("gpt_promax.py", ["--inject", "--mode", mode, "--tier", tier])


def act_gpt_buy():
    """ChatGPT：真下单（带价格阈值）"""
    title("ChatGPT · 真下单")
    guide(
        "走应用 UI：打开订阅页 → 选档位 → 升级至 Pro → 读收银台 → 点订阅。\n"
        "会先校验价格，超过阈值就不点。",
        "临期确认价格已经压到几块钱之后再下手。",
        "会真的创建订阅并扣款。")
    print()
    for k, (name, pid, price) in GPT_TIERS.items():
        print(f"    {k}  {name:10s} {price and f'¥{price:,}/月'}")
    tier = ask("选档位", "500").strip() or "500"
    mx = ask("价格上限（超过就不点）", "500").strip() or "500"
    try:
        mxv = float(mx)
    except Exception:
        mxv = 500.0
    if not confirm(f"\n真下单：{tier} 档，价格上限 {mxv:g}？"):
        return
    _run_script("gpt_promax.py", ["--buy", "--tier", tier, "--max", str(mxv)])


def act_sweep():
    """全量扫 SKU（只读，不下单）"""
    title("全量扫 SKU")
    guide(
        "把约 200 个候选 SKU 一次性丢给 Play，列出当前账号所有上架档和价格。\n"
        "只查询，不拉起收银台，跑多少次都不消耗资格。",
        "换号 / 换区之后跑一次，就能看到这个号实际能买什么、什么价。",
        "纯只读。但候选多，大概要跑 5~10 分钟。")
    if not confirm("开始扫？"):
        return
    _run_script("g1sweep.py")


def act_redeem():
    """用 Google One 促销兑换链接开长试用"""
    title("用兑换链接开试用")
    guide(
        "Google 合作方（Jio / Pixel / Chromebook / 三星…）发的促销链接，\n"
        "形态是 https://one.google.com/offer/XXXX 或 /redeem/XXXX。\n"
        "在已登录的账号上打开，Google 会给账号挂上促销，收银台才显示长试用。",
        "18 个月免费这种档不在 Play 目录里，注入不到，只能靠兑换链接。",
        "链接必须是真的。脚本只负责打开和读结果，不点订阅。")
    url = ask("\n  兑换链接（留空则只检查当前账号）", "").strip()
    if not url:
        _run_script("g1redeem.py", ["--check"])
        return
    _run_script("g1redeem.py", ["--url", url, "--to-cashier"])


def act_jio():
    """从印度 Jio 号码取 18 个月激活链接"""
    title("从 Jio 号码取 18 个月链接")
    guide(
        "18 个月免费是 Jio 的运营商促销（offer code Z0241）。\n"
        "链路：Jio 号码 → 过 OTP → Jio 后端签发激活链接 → 在 Google 账号上打开。",
        "Play 目录里没有这个商品，所以「注入 SKU」这条路物理上不存在，\n"
        "只能把激活链接取出来再打开。",
        "需要一个真实的印度 Jio 号码，且没领过这个促销（一号一次）。\n"
        "脚本不会自己付款，链接到手后由你决定要不要打开。")
    num = ask("\n  Jio 号码（10 位，可带 91）", "").strip()
    if not num:
        note("已取消")
        return
    otp = ask("  收到的 OTP（还没收到就留空，先发 OTP）", "").strip()
    if otp:
        _run_script("g1jio.py", ["--number", num, "--otp", otp, "--redeem"])
    else:
        _run_script("g1jio.py", ["--number", num, "--send"])


# ---------- Pro / Ultra 折扣总表 ----------
def _offer_kind(label):
    """0=免费档  1=折扣档  2=原价档"""
    if "免费" in label:
        return 0
    if "off" in label or "折" in label:
        return 1
    return 2


_KIND_NAME = {0: "免费", 1: "折扣", 2: "原价"}


# ======================================================================
# 促销资格检查
#
# 2026-11-27 踩坑总结：Play 的免费试用和初次体验价都要求「新客」——
# 账号只要有过任何 Google One 订阅记录，就永久失去促销资格。
# 表现是：收银台能拉起、显示「免费试用 N 个月」，点订阅后 Play 回
# 「您不符合免费试用条件」或「无法购买您要买的商品」，然后转原价。
#
# 这个检查不消耗任何 offer，只读订单历史，先看清楚再决定要不要试。
# ======================================================================
def act_eligibility():
    """查这个号还有没有促销资格（免费试用 / 初次体验价）

    2026-11-27 踩坑：Play 的免费试用和初次体验价都只给「从没订阅过」的新号。
    账号只要有过任何 Google One 订阅记录，就永久失去资格。表现是收银台能拉起、
    显示「免费试用 N 个月」，点订阅后 Play 回「您不符合免费试用条件」或
    「无法购买您要买的商品」，然后转原价。

    注意：雷电是 Android 9，它的 WebView 内容 uiautomator 读不到，
    所以订单历史页面的文字抓不到。这里以本地 library.db 为主信号，
    订单页能读就读，读不到就说读不到，不瞎猜。
    """
    global LAST
    title("查促销资格（这个号能不能用免费/折扣档）")
    if not need_device():
        return
    import sqlite3, tempfile, os as _os

    print()
    acc = core.current_account()
    note(f"账号     : {acc}")

    # ① 活跃订阅
    info = core.read_token_any()
    note(f"活跃订阅 : {info.get('productId') if info else '无'}")

    # ② library.db 里的订阅记录（主信号）
    db_hit = []
    tmp = _os.path.join(tempfile.gettempdir(), "g1_elig.db")
    try:
        core.sh("pull", "/data/data/com.android.vending/databases/library.db", tmp, timeout=60)
        con = sqlite3.connect(tmp)
        for a, doc in con.execute(
                "select account, doc_id from ownership where doc_id like 'subs:%'"):
            db_hit.append((a, doc))
        con.close()
    except Exception:
        pass
    finally:
        try:
            _os.unlink(tmp)
        except Exception:
            pass

    print()
    if db_hit:
        warn(f"本地库里有 {len(db_hit)} 条订阅记录")
        for a, doc in db_hit[:5]:
            note(f"    {a} → {doc.split(':')[-1]}")
    else:
        ok("本地库里没有订阅记录")

    # ③ 订单历史页（Android 9 的 WebView 读不到，能读就读）
    core.sh("shell", "am start -a android.intent.action.VIEW "
                     "-d 'https://play.google.com/store/account/orderhistory'")
    txt = ""
    for _ in range(6):
        time.sleep(4)
        txt = core.screen_text() or ""
        if "预算与开支" in txt or "Google AI" in txt:
            break
    hist = ("Google AI" in txt or "Google One" in txt or
            "已取消" in txt or "已退款" in txt)
    readable = bool(txt.strip())
    print()
    if hist:
        warn("订单页读到订阅记录")
        note("片段：" + txt[:180].replace(" | ", " / "))
    elif readable:
        ok("订单页读到了，没看到订阅记录")
    else:
        note("订单页读不到（Android 9 的 WebView 内容 uiautomator 抓不到，属正常）")

    # ④ 结论
    print()
    print("  " + DIM("── 结论 ──"))
    if hist or db_hit:
        warn("这个号已经有订阅历史，促销资格多半没了")
        note("Play 的免费试用 / 初次体验价只给从没订阅过的号。")
        note("现在点订阅大概率提示「您不符合免费试用条件」然后转原价。")
        note("要拿免费档或折扣档，只能换一个订单记录完全空白的新号。")
        LAST = "查资格 → 有订阅历史，促销资格大概率已用掉"
    elif readable:
        ok("没查到订阅历史，可能有促销资格")
        note("按 [6] 试一次免费档，点订阅看 Play 怎么说。")
        LAST = "查资格 → 没查到历史，可能有资格"
    else:
        warn("本地库和订单页都没读到，无法判断")
        note("最可靠的判断是直接按 [6] 试一次：")
        note("  · 收银台点订阅后确认成功 → 有资格")
        note("  · 弹「您不符合免费试用条件」 → 没资格")
        LAST = "查资格 → 读不到，建议直接试"
    print()


def _offer_rank(label):
    """免费档按月数从长到短，折扣档按折扣从深到浅"""
    kind = _offer_kind(label)
    m = re.search(r"(\d+)\s*个月", label)
    months = int(m.group(1)) if m else 0
    if kind == 0:
        return (0, -months, label)
    if kind == 1:
        d = re.search(r"(\d+)\s*%?\s*off", label)
        pct = int(d.group(1)) if d else 0
        z = re.search(r"(\d+(?:\.\d+)?)\s*折", label)   # 「1 折」= 90% off
        if z:
            pct = max(pct, int(round((10 - float(z.group(1))) * 10)))
        return (1, -pct, label)
    return (2, 0, label)


# ======================================================================
# 2026-11-26 实测可用清单 —— 只留 Play 上真实返回 offer 的 SKU
#
# 判断方法：queryProductDetailsAsync 一次查完，有返回的留下，n=0 的剔掉。
# 换号 / 换区之后重新跑 [4] 查当前账号优惠，再更新这两个集合。
# ======================================================================
USABLE_PRO = {
    # 免费档（同一商品上的 4 个 offer，可依次叠）
    "g1.2tb.ai.subs_variant",     # 12months-eft / 6months-eft / -2 / -ss-2026
    # 单档免费（各自独立商品，一档到位）
    "g1.2tb.ai.18months_eft",     # 免费 18 个月
    "g1.2tb.ai.15months_eft",     # 免费 15 个月
    "g1.2tb.ai.12months_eft",     # 免费 12 个月
    "g1.2tb.ai.6months_eft",      # 免费 6 个月
    "g1.2tb.ai.4months_eft",      # 免费 4 个月
    "g1.2tb.ai.3months_eft",      # 免费 3 个月
    "g1.2tb.ai.2months_eft",      # 免费 2 个月
    # .N 变体（2026-11-27 实测，各自独立商品）
    "g1.2tb.ai.12months_eft.2", "g1.2tb.ai.12months_eft.3",
    "g1.2tb.ai.6months_eft.2", "g1.2tb.ai.6months_eft.3",
    # 付费折扣（1 折 / 95% off 已全部下架，只剩这一档）
    "g1.2tb.ai.12months_ip_75p",  # 2.5 折，US$4.99/月 × 12
    "g1.2tb.ai.3months_ip_50p",   # 5 折 3 个月（2026-11-27 实测）
    "g1.2tb.ai.2months_ip_50p",   # 5 折 2 个月（2026-11-27 实测）
    "g1.2tb.ai.3months_eft",      # 免费 3 个月（2026-11-28 实测）
    "g1.2tb.ai.annual.1y_ip_50p_ghostbusters",   # 年付 5 折
    "g1.2tb.ai.annual.1year_ip_40p_alien",       # 年付 6 折
    "g1.play.sapphire",           # 捆绑包 JP¥1,280/月
    # 原价
    "g1.2tb.ai",                  # US$19.99/月
    "g1.2tb.ai.annual",           # US$199.99/年
}

USABLE_ULTRA = {
    # 2026-11-26 实测：Ultra 只剩这 4 个原价档，折扣档和试用档全部 n=0
    "g1.20tb.v2",                 # 20TB US$99.99/月
    "g1.play.20tb",               # 20TB 另一条定价线
    "g1.ai.pro",                  # 30TB US$199.99/月
    "g1.play.ai.pro",             # 30TB 另一条定价线
}

# 已下架，菜单里不再显示（留档备查）
DEAD_SKUS = {
    "g1.20tb", "g1.30tb",                     # 2026-11-22 / 26 下架
    "g1.2tb.ai.1months_eft",                  # 不存在
}


def _plan_items(plan_word):
    """按套餐筛出**可用** SKU：只留 USABLE_* 里的，实测上架排前面"""
    out, seen = [], set()
    allow = USABLE_PRO if plan_word == "PRO" else USABLE_ULTRA
    for k, l in _RAW_PLANS:
        if plan_word == "PRO":
            if "AI Pro" not in l:
                continue
        elif plan_word == "ULTRA":
            if "Ultra" not in l:
                continue
        spec = core.PLAN_SPEC.get(k) or ("", "", True, "")
        if spec[0] not in allow:      # 不在可用清单里 → 不显示
            continue
        if spec[0] in DEAD_SKUS:
            continue
        sig = (spec[0], spec[1])
        if sig in seen:               # 同一 SKU+offer 只留一条
            continue
        seen.add(sig)
        out.append((k, l))
    out.sort(key=lambda kv: (0 if _sku_of(kv[0]) in _VERIFIED else 1,
                             _offer_rank(kv[1])))
    return out


def _plan_key(sku, off):
    """给 (sku, offer) 找一个 PLAN_SPEC 的 key；找不到就临时造一个"""
    for k, v in core.PLAN_SPEC.items():
        if v[0] == sku and (v[1] or "") == (off or ""):
            return k
    k = "_adhoc"
    core.PLAN_SPEC[k] = (sku, off or "", True, sku)
    return k


def _apply_new_sub(sku, off, label):
    """账号还没有订阅时，用这一档开一个新订阅（不是升级）"""
    global LAST
    print()
    warn("这个号现在没有活跃订阅")
    note("这一档会作为「新订阅」开，不是叠加到已有订阅上")
    print()
    print("  " + DIM("── 目标档位 ──"))
    note(f"档位     : {label}")
    note(f"商品     : {sku}")
    note(f"offer    : {off or '(不指定)'}")
    print()
    if not confirm("开这一档？"):
        note("已取消")
        return

    pid = start_app()
    if not pid:
        return
    res = core.run_trial(pid, wait=28, plan=_plan_key(sku, off), list_only=False)
    print()
    lc = res.get("launched") or {}
    if lc.get("code") != 0:
        warn(f"收银台没拉起来：{lc or res.get('errors')}")
        note("可能这个号的免费资格已用掉，换一档或换号再试")
        LAST = f"{label} → 收银台失败"
        return

    time.sleep(5)
    for _ in range(4):
        time.sleep(2)
        if parse_sheet().get("first_price"):
            break
    q = show_sheet_summary()
    print()
    print("  " + DIM("── 收银台原文 ──"))
    print("  " + (q.get("raw") or "")[:500])
    print()
    note("脚本不会点「订阅」。金额确认是 0 元后你自己点。")
    LAST = f"新订阅 {label} → {q.get('first_price', '?')}"


def _apply_one(sku, off, label):
    """对指定 SKU+offer 拉一次收银台（mode 5），读完金额就走，不点订阅"""
    global LAST
    info = core.read_token_any()
    if not info:
        # 没有订阅时不该报错退出 —— 这一档直接当「新订阅」开
        return _apply_new_sub(sku, off, label)
    before = info.get("orderId")
    due = get_due(navigate=True)

    print()
    print("  " + DIM("── 当前状态 ──"))
    note(f"订阅     : {info.get('productId')}")
    note(f"订单号   : {info.get('orderId')}")
    note(f"当前到期 : {due or '未读到'}")
    print()
    print("  " + DIM("── 目标档位 ──"))
    note(f"档位     : {label}")
    note(f"商品     : {sku}")
    note(f"offer    : {off or '(不指定)'}")
    note(f"模式     : mode 5 CHARGE_FULL_PRICE")
    print()
    if not confirm("执行这一档？"):
        note("已取消")
        return

    pid = start_app()
    if not pid:
        return
    res = core.run_upgrade(pid, sku, info["token"], mode=5, offer_id=off)
    print()
    if not (res.get("launched") and res["launched"].get("code") == 0):
        warn(f"收银台没拉起来：{res.get('launched') or res.get('errors')}")
        note("这一档对当前账号/订阅状态不适用，换一档试")
        LAST = f"{label} → 收银台失败"
        return

    for _ in range(4):
        time.sleep(2)
        if parse_sheet().get("first_price"):
            break
    q = show_sheet_summary()
    print()
    print("  " + DIM("── 收银台原文 ──"))
    print("  " + (q.get("raw") or "")[:600])
    print()

    after = core.read_token_any()
    if after and after.get("orderId") != before:
        ok(f"已生效 → {after.get('productId')}")
        d = get_due(navigate=True)
        if d:
            note(f"新到期 : {d}")
        LAST = f"{label} → 到期 {d or '?'}"
    else:
        note("订单号未变 —— 收银台已拉起，等你确认")
        LAST = f"{label} → 首期 {q.get('first_price', '?')}"


def _offer_menu(name, plan_word, extras=()):
    """Pro / Ultra 折扣总菜单：编号选、文字过滤、a 切换全部/只看折扣"""
    if not need_ready():
        return
    items = _plan_items(plan_word)
    n_free = sum(1 for _, l in items if _offer_kind(l) == 0)
    n_disc = sum(1 for _, l in items if _offer_kind(l) == 1)
    show_all = False
    kw = ""

    while True:
        pool = items if show_all else [kv for kv in items if _offer_kind(kv[1]) < 2]
        if kw:
            pool = [kv for kv in pool
                    if kw in kv[0].lower() or kw in kv[1].lower()
                    or kw in _sku_of(kv[0]).lower()]
        print()
        print("  " + DIM(f"── {name} 可用折扣 ──  免费 {n_free} 档 · 折扣 {n_disc} 档"
                         f" · 共 {len(items)} 个 SKU"))
        if extras:
            for i, (lb, _fn) in enumerate(extras, 1):
                print(f"  {DIM('[' + str(i) + ']')} {BOLD(lb)}")
            print("  " + DIM("  ↑ 组合流程，不针对单个 SKU"))
            print()

        base = len(extras)
        for i, (k, l) in enumerate(pool, base + 1):
            spec = core.PLAN_SPEC.get(k) or ("", "", True, "")
            right = spec[0] or k
            if spec[1]:
                right += f" · {spec[1]}"
            mark = GREEN("●") if spec[0] in _VERIFIED else " "
            tag = _KIND_NAME.get(_offer_kind(l), "")
            # 标出能不能叠：只有 subs_variant 那四个 offer 是同一商品、能互相叠，
            # 其余免费档都是独立商品，跨商品叠 Play 会报「出了点问题」
            if _offer_kind(l) == 0:
                stackable = "可叠" if spec[0] == "g1.2tb.ai.subs_variant" else "独立"
                tag = f"{tag}·{stackable}"
            print(f"  {mark} {DIM(f'[{i}]')} {pad(_clip(_strip_group(l), 46), 46)} "
                  f"{DIM(tag)}  {DIM(right)}")

        print()
        hint = "全部" if show_all else "只看免费/折扣档"
        print("  " + DIM(f"当前：{hint} · 共 {len(pool)} 项 · a 切换 · 输文字过滤（如 ip_90 / eft / 学生）"))
        sel = ask(f"\n选{name}档位", "0").strip()

        if sel in ("", "0", "q"):
            return
        if sel.lower() == "a":
            show_all = not show_all
            kw = ""
            continue
        if not sel.isdigit():
            kw = sel.lower()
            continue

        idx = int(sel)
        if 1 <= idx <= len(extras):
            extras[idx - 1][1]()
            return
        j = idx - base - 1
        if not (0 <= j < len(pool)):
            warn("编号超出范围")
            continue
        k = pool[j][0]
        spec = core.PLAN_SPEC.get(k) or ("", "", True, "")
        label = dict(_RAW_PLANS).get(k, k)
        _apply_one(spec[0], spec[1], _strip_group(label))
        return


def act_pro_menu():
    title("Pro 折扣（全部档位）")
    guide(
        "把当前账号能用的 Pro 折扣一次性列全：免费 N 个月、首 N 个月 XX% off、原价档。\n"
        "● 标记的是实测已上架的 SKU，排在最前面。",
        "不用再记住哪个 offer 叫什么，直接按编号选，脚本拉起收银台给你看金额。\n"
        "第一项是原来的「叠加多档」流程，可以连续叠。",
        "每一档都会真拉起 Play 收银台。\n"
        "脚本不点订阅，金额确认无误后你自己点。")
    _offer_menu("Pro", "PRO",
                extras=[("叠加多档免费时长（原 ③ 攒时长，可连叠）", act_stack_pro)])


def act_ultra_menu():
    title("Ultra 折扣（全部档位）")
    guide(
        "把 Ultra 20TB / 30TB 的所有档位列全：免费试用、首 3 个月折扣、原价折算。\n"
        "● 标记的是实测已上架的 SKU。",
        "前两项是折算升级（mode 5）：今天扣一个月，旧订阅剩余时间折成 Ultra 天数。\n"
        "后面的单项 SKU 用于指定档位拉起收银台。",
        "折算升级会真扣钱（20TB US$99.99 / 30TB US$199.99）。\n"
        "单项 SKU 只拉收银台，脚本不点订阅。")
    _offer_menu("Ultra", "ULTRA",
                extras=[("折算升级 20TB（mode 5 · 实测约 191 天）", act_upgrade_5x),
                        ("折算升级 30TB（mode 5 · 实测约 108 天）", act_upgrade_20x)])


def _run_megacart(safe=False, skus=None):
    """跑 megacart 的打包逻辑（复用 megacart.py）"""
    import megacart as mc
    explicit = skus or []
    picked = mc.pick_skus(safe, explicit)
    if not picked:
        err("没有可用的 SKU")
        return
    title(f"打包 {len(picked)} 个免费档")
    for s in picked:
        note(f"  {s:28s} {mc.CATALOG[s][1]}")
    if not need_ready():
        return
    pid = start_app()
    if not pid:
        return
    ok(f"app pid = {pid}")

    import frida as _fr
    _o = _fr.get_usb_device

    def _p(timeout=10, **kw):
        try:
            return _fr.get_device(core.SERIAL, timeout=timeout)
        except Exception:
            return _o(timeout=timeout, **kw)

    _fr.get_usb_device = _p
    want = {s: mc.CATALOG[s][0] for s in picked}
    js = mc.JS.replace("__PRODUCTS__", json.dumps(picked)).replace("__WANT__", json.dumps(want))
    dev = _fr.get_device(core.SERIAL, timeout=10)
    sess = dev.attach(pid)
    added = [0]

    def on_msg(m, _d):
        p = m.get("payload") or {}
        ev = p.get("ev", "?")
        if ev == "add":
            added[0] += 1
            ok(f"  + {p.get('product'):26s} offer={p.get('offer')}")
        elif ev == "skip":
            warn(f"  - {p.get('product'):26s} 跳过：{p.get('why')}")
        elif ev == "cart":
            note(f"购物车 {p.get('n')} 条")
        elif ev == "launched":
            ok(f"已拉起收银台 code={p.get('code')}")
        elif ev == "empty":
            warn("购物车为空")
        elif "err" in ev:
            err(f"{ev}: {p.get('m')}")

    sc = sess.create_script(js)
    sc.on("message", on_msg)
    sc.load()
    time.sleep(22)
    try:
        sess.detach()
    except Exception:
        pass
    time.sleep(2)
    dump_screen()
    note(f"共加入 {added[0]} 条。脚本没点订阅，金额自己确认。")


def act_cart_all():
    guide(
        "把当前账号所有可用的免费档一次性塞进同一个 Play 购物车。\n"
        "每个 SKU 各用自己的免费 offer token，Play 会合成一个订单。",
        "比 [5] 逐个叠加快：一次拉起就能看到全部免费档的总时长。\n"
        "适合先看「这个号到底能白拿多少」。",
        "同一条产品线里的多个 SKU 会显示成重复名字，支付环节可能冲突。\n"
        "想不冲突请用下面的「安全模式」。")
    _run_megacart(safe=False)


def act_cart_safe():
    guide(
        "每条产品线只取最长的那一个免费档，打包成一个不冲突的购物车。\n"
        "helium 12 个月 + AI Plus 2TB 3 个月 + AI Pro 5TB 12 个月 + 存储 2TB 1 年 + 30GB 1 个月。",
        "5 个 SKU 分属不同产品线，可以同时订阅、不会互相顶掉。",
        "只拉收银台，不点订阅。")
    _run_megacart(safe=True)


def act_cart_pro_pair():
    guide(
        "只打包 AI Pro 5TB 的两个免费档：12 个月 + 4 个月。\n"
        "用来验证「同一产品的多个免费档会不会串起来」。",
        "如果收银台显示「12 个月后再接 4 个月」→ Google One 支持排队叠加。\n"
        "如果显示两条并行、或者直接报错 → 不支持，只能串行用。",
        "只拉收银台，不点订阅。")
    _run_megacart(safe=False, skus=["g1.2tb.ai.subs_variant", "g1.2tb.ai.4months_eft"])


# ─────────── Plan A：30GB + Add-on → Ultra ───────────
def _pa():
    import importlib
    import plan_a
    importlib.reload(plan_a)
    plan_a.find_adb()
    plan_a.pick_device(core.SERIAL or "")
    return plan_a


def act_pa_check():
    title("Ultra 链路 · 三道门自检")
    guide(
        "跑链路之前先过三道门，任何一条不过都不要下单：\n"
        "  G1  商品目录里必须有 g1.30gb（计费国家对不对）\n"
        "  G2  账号必须无活跃订阅（有订阅换购会被拒）\n"
        "  G3  付款方式国家必须匹配",
        "之前踩过的坑：账号有网页订阅但 Play 侧是另一套 → 第二步必被拒。\n"
        "autoRenewing=0 的订阅也做不了任何方案变更。",
        "只读操作，不下单不改状态。")
    _pa().gate_check()


def act_pa_initial():
    title("Ultra 链路 · 第一步")
    guide(
        "订 g1.30gb + g1.workspace_addon，建立双商品订阅作为锚点。\n"
        "Item 级替换只对多商品订阅有效，单商品用会直接 DEVELOPER_ERROR。",
        "成本约 ¥420（30GB ¥130 + Gmail 插件 ¥290）。\n"
        "这一步是后续换 Ultra 的前提。",
        "脚本只拉收银台，订阅要你自己点。\n"
        "点完回车回查，商品集合必须是 [g1.30gb, g1.workspace_addon]。")
    _pa().run_stage("initial")


def act_pa_add_ultra():
    title("Ultra 链路 · 第二步")
    guide(
        "保留 30GB，用 Item 级 WITHOUT_PRORATION 把 Gmail 插件换成 g1.ai.pro。\n"
        "Play 会显示「30 GB + Google AI Ultra (30 TB)」、开始日期推到下个周期。",
        "WITHOUT_PRORATION = 新方案立即生效、当天不扣款、账单挂到下期。\n"
        "如果显示「开始日期：今天」说明替换没成，别点。",
        "脚本只拉收银台。\n"
        "收银台里必须看到「您即将从您的订阅中移除 Gmail Professional Add On」。")
    _pa().run_stage("add-ultra")


def act_pa_strip():
    title("Ultra 链路 · 第三步")
    guide(
        "只提交 g1.ai.pro 并标 KEEP_EXISTING；30GB 因为不再出现在下单列表里而被移除。\n"
        "关键：不能带 offerToken，也不能设 purchase 级 replacementMode（两者互斥）。",
        "基础项不移除，权益不生效 —— Google One 会员等级按基础项判定。\n"
        "做完首页才会从 Lite 变成 Google AI Ultra。",
        "Play 可能把移除延后到周期末，要重试。\n"
        "回查只认「renew=1 的商品只剩 g1.ai.pro」。")
    _pa().run_stage("strip-base")


def act_pa_verify():
    title("Ultra 链路 · 三处验证")
    guide(
        "按顺序看三处，全对才算真正开通：\n"
        "  ① Google One 首页「当前方案」= Google AI Ultra，按钮为「管理」\n"
        "  ② library.db 里 renew=1 的商品只剩 g1.ai.pro\n"
        "  ③ Play 订阅页下次付款 = Ultra 单价（不含 30GB）",
        "Play 订阅页显示有 Ultra 不代表权益已开通，判据 ① 才算数。",
        "只读。")
    _pa().verify()


# ─────────── 主菜单（只留高频，低频折叠进子菜单）───────────
GROUPS = [
    ("常用", [("1", "一键准备环境", act_check),
             ("2", "查当前账号优惠", act_offers),
             ("3", "拉起收银台（不点）", act_sheet),
             ("4", "真下单（点两次）", act_buy)]),

    ("Google One", [("5", "叠免费时长（30 个月）", act_stack_pro),
                    ("6", "Pro 档位", act_pro_menu),
                    ("7", "Ultra 档位", act_ultra_menu),
                    ("8", "抢单：秒切 Ultra", act_race)]),

    ("免费打包", [("16", "全部免费档打包", act_cart_all),
                  ("17", "安全打包（不冲突）", act_cart_safe),
                  ("18", "Pro 两档试叠加", act_cart_pro_pair)]),

    ("Ultra 链路", [("19", "三道门自检", act_pa_check),
                    ("20", "① 订 30GB + Gmail", act_pa_initial),
                    ("21", "② 换成 Ultra", act_pa_add_ultra),
                    ("22", "③ 移除 30GB", act_pa_strip),
                    ("23", "三处验证", act_pa_verify)]),

    ("ChatGPT", [("9", "到期与折算表", act_gpt_expiry),
                 ("10", "读当前收银台", act_gpt_read),
                 ("11", "注入模式", act_gpt_inject),
                 ("12", "真下单（带阈值）", act_gpt_buy)]),

    ("更多", [("13", "诊断工具 ▸", None),
             ("14", "手动操作 ▸", None),
             ("15", "其他工具 ▸", None)]),
]

# ─────────── 子菜单（编号在子菜单内重新从 1 开始，0 返回）───────────
SUBGROUPS = {
    "13": ("诊断工具", [
        ("1", "设备状态", show_status),
        ("2", "查促销资格", act_eligibility),
        ("3", "读订阅凭证", act_read_token),
        ("4", "诊断 token", act_token_diag),
        ("5", "扫剩余免费档", act_race_scan),
        ("6", "全量扫 SKU", act_sweep),
        ("7", "抢单空跑", act_race_dry),
    ]),
    "14": ("手动操作", [
        ("1", "按文字点", act_tap_text),
        ("2", "按坐标点", act_tap_xy),
        ("3", "输入文字", act_type),
        ("4", "看当前屏幕", lambda: (need_device() and dump_screen(with_index=True))),
        ("5", "返回 / 主页", act_key),
        ("6", "打开订阅页", act_subscription),
    ]),
    "15": ("其他工具", [
        ("1", "兑换链接开试用", act_redeem),
        ("2", "Jio 取 18 个月", act_jio),
        ("3", "关掉应用", act_close_app),
        ("4", "重装 frida", act_install),
        ("5", "清理设备文件", act_clean),
        ("6", "清掉别号残留", act_clean_play_data),
    ]),
}

# 当前所在的子菜单（None = 主菜单）
CUR_SUB = None

HOTKEYS = {
    "c": "1", "o": "2", "s": "3", "b": "4",
    "k": "5", "p": "6", "u": "7", "f": "8",
    "g": "9", "j": "10", "n": "11", "m": "12",
    "d": "13", "t": "14", "w": "15",
    "a": "16", "z": "17", "x": "18",
    "v": "19", "r": "20", "e": "21", "y": "22", "b": "23",
    "q": "0",
}

PER_ROW = {"常用": 2, "Google One": 2, "免费打包": 2, "Ultra 链路": 2, "ChatGPT": 2, "更多": 2}


def _cell(key, label):
    return f"{DIM('[' + key.rjust(2) + ']')} {label}"


def status_box():
    def mark(v):
        # 用 ASCII：✓ 在 cmd 里按 2 列渲染，会把右边框顶歪
        return GREEN("ok") if v else RED("no")

    acct = READY["accounts"][0] if READY["accounts"] else YELLOW("未登录")
    line1 = (f"设备 {BOLD(READY['device'] or '未连接')}   "
             f"root {mark(READY['root'])}   "
             f"frida {mark(READY['frida_srv'])}   "
             f"模块 {mark(READY['module'])}")
    line2 = f"账号 {acct}   One {READY['go_ver'] or '—'}"
    w = 66
    print()
    print(DIM("╭" + "─" * (w - 2) + "╮"))
    print(DIM("│ ") + pad(line1, w - 4) + DIM(" │"))
    print(DIM("│ ") + pad(line2, w - 4) + DIM(" │"))
    print(DIM("╰" + "─" * (w - 2) + "╯"))


def draw_menu():
    status_box()
    print()

    GW = 13          # 组名列宽
    COLW = 30        # 每列宽度（统一，跨组对齐）

    if CUR_SUB is None:
        groups = GROUPS
        per_map = PER_ROW
    else:
        name, items = SUBGROUPS[CUR_SUB]
        groups = [(name, items)]
        per_map = {name: 2}

    for gname, items in groups:
        per = per_map.get(gname, 2)
        rows = [items[i:i + per] for i in range(0, len(items), per)]
        for r, row in enumerate(rows):
            head = CYAN(pad(gname, GW)) if r == 0 else " " * GW
            cells = "".join(pad(_cell(k, lb), COLW) for k, lb, _ in row)
            print("  " + head + cells.rstrip())
        print()

    print("  " + DIM("─" * 62))
    if CUR_SUB is None:
        print("  " + DIM("快捷键  c 准备  o 优惠  s 收银台  b 下单  k 叠免费  p Pro  u Ultra"))
        print("  " + DIM("        f 秒切  g 到期表  j 读收银台  n 注入  m 下单  d/t/w 子菜单"))
        print("  " + DIM("        a 打包全部  z 安全打包  x Pro两档叠加"))
        print("  " + DIM("        v 门禁  r/e/y 三步  b 验证  q 退出"))
    else:
        print("  " + DIM("        0 返回主菜单    q 退出"))
    print("  " + DIM(f"上次：{LAST}"))


def dispatch(key):
    """按编号找菜单项。主菜单里 13/14/15 是子菜单入口，子菜单里 0 返回。"""
    global CUR_SUB

    if CUR_SUB is None:
        # 主菜单：先看是不是子菜单入口
        if key in SUBGROUPS:
            CUR_SUB = key
            return None
        pool = [(k, fn) for _, items in GROUPS for k, _, fn in items]
    else:
        if key == "0":
            CUR_SUB = None
            return None
        pool = [(k, fn) for k, _, fn in SUBGROUPS[CUR_SUB][1]]

    for k, fn in pool:
        if k == key and fn is not None:
            def wrapped(f=fn):
                try:
                    return f()
                except getattr(core, "EnvError", RuntimeError) as e:
                    print()
                    err(str(e))
                    note("修好后重跑 [1] 一键准备环境")
                    pause()
                    return None
            return wrapped
    return None


def main():
    print()
    print(BOLD(CYAN("  Google One 工具 · 交互式菜单")))
    print(DIM("  所有动作都由你逐条触发，脚本不会自己往下走。"))
    try:
        refresh_status()
    except SystemExit:
        warn("没找到 adb，菜单 1 会再试一次")

    while True:
        draw_menu()
        c = ask("\n  > ")
        if _EOF:
            print(DIM("  输入结束，退出"))
            return
        if not c:
            continue
        c = c.lower()
        # 子菜单里 0 是返回；主菜单里 0/q 是退出
        if c in ("q", "exit", "quit"):
            print("  bye")
            return
        if c == "0" and CUR_SUB is None:
            print("  bye")
            return

        key = HOTKEYS.get(c, c)
        prev_sub = CUR_SUB
        fn = dispatch(key)
        if fn is None:
            # 进了/出了子菜单，或者 0 返回 —— 都不是错误
            if CUR_SUB != prev_sub:
                continue
            err("没有这个选项")
            continue
        try:
            fn()
        except KeyboardInterrupt:
            print("\n  已中断")
        except Exception as e:
            err(f"{type(e).__name__}: {e}")
        if key in ("1", "5"):
            try:
                refresh_status(quiet=True)
            except Exception:
                pass


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nbye")
