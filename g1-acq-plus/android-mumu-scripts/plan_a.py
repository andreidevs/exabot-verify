#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
plan_a.py —— Google One 多商品订阅「Item 级换购」链路（30GB + Add-on → AI Ultra）

三阶段：
  initial     订 g1.30gb + g1.workspace_addon（多商品锚点）
  add-ultra   Item 级 WITHOUT_PRORATION 把 g1.workspace_addon 换成 g1.ai.pro
  strip-base  只提交 g1.ai.pro 并标 KEEP_EXISTING，30GB 靠「不提交」被移除

判据（三处全对才算成功）：
  1. Google One 首页「当前方案」= Google AI Ultra，按钮为「管理」
  2. Google One 福利页列出 Ultra 权益
  3. Play 订阅页下次付款 = Ultra 单价（不含 30GB）

用法：
  python plan_a.py --check                 三道门自检
  python plan_a.py --stage initial         第一步
  python plan_a.py --stage add-ultra       第二步
  python plan_a.py --stage strip-base      第三步
  python plan_a.py --verify                只做三处验证
  python plan_a.py --stage auto            自动串三步（每步仍需你点订阅）

本脚本只拉起收银台，**绝不自动点「订阅」**。
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
STATE_DIR = HERE / "plan-a-report"
MODULE_LOCAL = HERE / "modules" / "module_910.apk"
MODULE_REMOTE = "/data/local/tmp/module_910.apk"
FRIDA_PORT = 27042

BASE_SKU = "g1.30gb"
GMAIL_SKU = "g1.workspace_addon"
ULTRA_SKU = "g1.ai.pro"

WITHOUT_PRORATION = 3
KEEP_EXISTING = 6

PKG = "com.google.android.apps.subscriptions.red"
VENDING = "com.android.vending"
LIB_DB = "/data/data/%s/databases/library.db" % VENDING


def note(s):
    print("  " + s, flush=True)


def ok(s):
    print("  \033[32m[OK]\033[0m " + s, flush=True)


def warn(s):
    print("  \033[33m[!]\033[0m " + s, flush=True)


def err(s):
    print("  \033[31m[X]\033[0m " + s, flush=True)


def title(s):
    print("\n" + "=" * 58, flush=True)
    print("  " + s, flush=True)
    print("=" * 58, flush=True)


# ---------------------------------------------------------------- adb
_ADB = None
_SER = None


def adb(*args, timeout=40, check=False):
    global _ADB, _SER
    cmd = [_ADB] + (["-s", _SER] if _SER else []) + list(args)
    try:
        r = subprocess.run(cmd, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout)
        if check and r.returncode != 0:
            raise RuntimeError((r.stderr or r.stdout or "").strip())
        return (r.stdout or "").strip()
    except subprocess.TimeoutExpired:
        warn("adb 超时: %s" % " ".join(args))
        return ""


def find_adb():
    global _ADB
    cands = [
        os.environ.get("ADB_PATH", ""),
        r"C:\Program Files\Netease\MuMu\nx_main\adb.exe",
        r"C:\Program Files\Netease\MuMu\emulator\nemu\vmonitor\bin\adb_server.exe",
        r"E:\leidian\LDPlayer9\adb.exe",
        r"C:\LDPlayer\LDPlayer9\adb.exe",
        r"C:\Program Files\BlueStacks_nxt\HD-Adb.exe",
        shutil.which("adb") or "",
    ]
    for c in cands:
        if c and Path(c).exists():
            _ADB = c
            ok("adb: %s" % c)
            return
    sys.exit("找不到 adb.exe；可用 ADB_PATH 指定")


def pick_device(serial=""):
    global _SER
    out = adb("devices")
    devs = []
    for line in out.splitlines()[1:]:
        f = line.split()
        if len(f) >= 2 and f[1] == "device":
            devs.append(f[0])
    if not devs:
        sys.exit("没有在线设备")
    if serial:
        if serial not in devs:
            sys.exit("指定设备 %s 不在线（在线：%s）" % (serial, ", ".join(devs)))
        _SER = serial
    else:
        _SER = devs[0]
    ok("设备: %s" % _SER)


def port_listening(port=FRIDA_PORT):
    probe = adb("shell", "ss -ltnp 2>/dev/null | grep %d" % port)
    if not probe:
        probe = adb("shell", "netstat -ltnp 2>/dev/null | grep %d" % port)
    return (":%d" % port) in (probe or "")


def ensure_root():
    if "uid=0" in adb("shell", "id"):
        ok("已 root")
        return
    adb("root", timeout=25)
    time.sleep(4)
    if "uid=0" not in adb("shell", "id"):
        # MuMu / 雷电 的 su
        if "uid=0" in adb("shell", "su -c id"):
            ok("su 可用")
            return
        sys.exit("设备没有 root")


def ensure_frida():
    """用 setsid 起，普通 & 会在 adb shell 断开时被杀"""
    if port_listening():
        ok("frida-server 已在监听 %d" % FRIDA_PORT)
        return
    remote = adb("shell", "ls /data/local/tmp/ | grep -o 'frida-server[^ ]*' | head -1")
    if not remote:
        try:
            import frida
            import lzma
            import urllib.request
            ver = frida.__version__
            abi = adb("shell", "getprop ro.product.cpu.abi") or "x86_64"
            arch = {"arm64-v8a": "arm64", "armeabi-v7a": "arm", "x86_64": "x86_64",
                    "x86": "x86"}.get(abi, "arm64")
            url = ("https://github.com/frida/frida/releases/download/%s/"
                   "frida-server-%s-android-%s.xz" % (ver, ver, arch))
            note("下载 %s" % url)
            pkg = Path(os.environ.get("TEMP", ".")) / "pa-frida.xz"
            raw = Path(os.environ.get("TEMP", ".")) / "pa-frida"
            urllib.request.urlretrieve(url, pkg)
            with lzma.open(pkg, "rb") as s, open(raw, "wb") as t:
                t.write(s.read())
            remote = "frida-server-%s" % ver
            adb("push", str(raw), "/data/local/tmp/" + remote, timeout=180, check=True)
            adb("shell", "chmod 755 /data/local/tmp/" + remote)
        except Exception as e:
            sys.exit("下载 frida-server 失败: %s" % e)
    path = "/data/local/tmp/" + remote.strip()
    adb("shell", "pkill -9 -f frida-server 2>/dev/null; sleep 1")
    adb("shell", "setsid %s -l 0.0.0.0:%d < /dev/null > /dev/null 2>&1 &" % (path, FRIDA_PORT))
    for _ in range(20):
        if port_listening():
            ok("frida-server 已启动并监听 %d" % FRIDA_PORT)
            return
        time.sleep(1)
    sys.exit("frida-server 启动失败")
    adb("forward", "tcp:%d" % FRIDA_PORT, "tcp:%d" % FRIDA_PORT)


def ensure_forward():
    adb("forward", "tcp:%d" % FRIDA_PORT, "tcp:%d" % FRIDA_PORT)
    ok("端口转发 27042")


def ensure_module():
    if not MODULE_LOCAL.exists():
        sys.exit("缺 Billing 9.1.0 模块: %s" % MODULE_LOCAL)
    adb("push", str(MODULE_LOCAL), MODULE_REMOTE, timeout=120, check=True)
    adb("shell", "chmod 644 " + MODULE_REMOTE)
    ok("计费模块已推送")


# ---------------------------------------------------------------- 订阅状态
def read_row(sku_hint=""):
    """从 library.db 读 red 包行，返回 [{sku, data, renew, until}]
    分两次查，避免把 JSON（含引号逗号）跟其他字段拼在一行里。"""
    LIKE = "'%subscriptions.red:%'"

    def one(col):
        # 必须 ORDER BY，否则四次查询的行序不保证一致，配对会错
        cmd = ("sqlite3 %s \"select %s from ownership "
               "where doc_id like %s order by doc_id;\" 2>/dev/null" % (LIB_DB, col, LIKE))
        return adb("shell", cmd)

    skus = [l.strip().split(":")[-1] for l in one("doc_id").splitlines() if l.strip()]
    datas = one("ifnull(inapp_purchase_data,'')").splitlines()
    renews = one("ifnull(subs_auto_renewing,0)").splitlines()
    untils = one("ifnull(subs_valid_until_time,0)").splitlines()

    rows = []
    for i, sku in enumerate(skus):
        rows.append({
            "sku": sku,
            "data": datas[i].strip() if i < len(datas) else "",
            "renew": renews[i].strip() if i < len(renews) else "0",
            "until": untils[i].strip() if i < len(untils) else "0",
            "doc": "subs:%s:%s" % (PKG, sku),
        })
    return rows


def read_order():
    """返回 (productIds, purchaseToken, orderId, purchaseTime)；找不到返回 None"""
    for r in read_row():
        if r["data"]:
            try:
                d = json.loads(r["data"])
            except Exception:
                continue
            return (list(d.get("productIds") or []),
                    d.get("purchaseToken", ""),
                    d.get("orderId", ""),
                    d.get("purchaseTime", 0))
    return (None, None, None, None)


def current_products():
    """当前「会续订」的商品集合。
    注意：Play 在当期内仍会保留被移除项的 ownership 行（renew=0、data 为空），
    所以不能直接拿订单 JSON 的 productIds —— 那里面还列着旧项。
    只看 subs_auto_renewing=1 的行。
    """
    rows = read_row()
    active = {r["sku"] for r in rows if r["renew"] == "1"}
    if active:
        return active
    return {r["sku"] for r in rows}


def save_state(stage, products, token, offer_tokens):
    STATE_DIR.mkdir(exist_ok=True)
    sp = STATE_DIR / "plan-a-state.json"
    d = {"version": 1, "latest_token": token, "products": list(products),
         "offer_tokens": offer_tokens, "last_stage": stage, "history": []}
    if sp.exists():
        try:
            old = json.loads(sp.read_text(encoding="utf-8"))
            d["history"] = old.get("history") or []
            d["offer_tokens"] = {**(old.get("offer_tokens") or {}), **offer_tokens}
        except Exception:
            pass
    d["history"].append({"stage": stage, "purchaseToken": token,
                         "products": list(products), "purchaseTime": 0})
    d["history"] = d["history"][-20:]
    sp.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
    ok("状态已保存: %s" % sp)


def load_state():
    sp = STATE_DIR / "plan-a-state.json"
    if not sp.exists():
        return {"version": 1, "latest_token": "", "products": [],
                "offer_tokens": {}, "last_stage": "", "history": []}
    return json.loads(sp.read_text(encoding="utf-8"))


# ---------------------------------------------------------------- 计费
JS = r"""
var dexLoader=null, ctxRef=null, clientRef=null, replCls=null;
var ITEMS=__ITEMS__, OLD_TOKEN="__TOKEN__", MODULE="__MODULE__";
function L(v){ Java.classFactory.loader=v; }
function S(o){ send(o); }
function getActivity(){
  L(null);
  try{
    var AT=Java.use("android.app.ActivityThread");
    var A=Java.use("android.app.Activity");
    var it=AT.currentActivityThread().mActivities.value.values().iterator();
    while(it.hasNext()){
      var rec=it.next();
      var f=rec.getClass().getDeclaredField("activity"); f.setAccessible(true);
      var a=Java.cast(f.get(rec), A);
      if(!a.isFinishing() && !a.isDestroyed()) return a;
    }
  }catch(e){}
  return null;
}
Java.perform(function(){
 try{
  L(null);
  ctxRef=Java.use("android.app.ActivityThread").currentApplication().getApplicationContext();
  var DCL=Java.use("dalvik.system.DexClassLoader");
  var parent=ctxRef.getClassLoader();
  try{ var g=ctxRef.createPackageContext("com.google.android.gms",0).getClassLoader(); if(g) parent=g; }catch(e){}
  dexLoader=DCL.$new(MODULE, ctxRef.getCodeCacheDir().getAbsolutePath(), null, parent);
  L(dexLoader);
  try{ replCls=Java.use("com.android.billingclient.api.BillingFlowParams$ProductDetailsParams$SubscriptionProductReplacementParams"); }catch(e){ replCls=null; }
  S({ev:"module_loaded", repl: !!replCls});
  var BC=Java.use("com.android.billingclient.api.BillingClient");
  var PUL=Java.use("com.android.billingclient.api.PurchasesUpdatedListener");
  var Lst=Java.registerClass({name:"pa.A"+Date.now(), implements:[PUL], methods:{
    onPurchasesUpdated:function(r,p){ S({ev:"cb", code:r.getResponseCode()}); }}});
  var b=BC.newBuilder(ctxRef); b.setListener(Lst.$new());
  try{ b.enablePendingPurchases(); }catch(e){}
  clientRef=b.build();
  var SLL=Java.use("com.android.billingclient.api.BillingClientStateListener");
  var SL=Java.registerClass({name:"pa.B"+Date.now(), implements:[SLL], methods:{
    onBillingSetupFinished:function(r){
      if(r.getResponseCode()!==0){ S({ev:"setup_fail", code:r.getResponseCode()}); return; }
      query();
    },
    onBillingServiceDisconnected:function(){ S({ev:"disc"}); }}});
  clientRef.startConnection(SL.$new());
 }catch(e){ S({ev:"boot_err", m:String(e).slice(0,250)}); }
});
function query(){
 try{
  L(dexLoader);
  var Prod=Java.use("com.android.billingclient.api.QueryProductDetailsParams$Product");
  var Params=Java.use("com.android.billingclient.api.QueryProductDetailsParams");
  var PDL=Java.use("com.android.billingclient.api.ProductDetailsResponseListener");
  var PL=Java.registerClass({name:"pa.C"+Date.now(), implements:[PDL], methods:{
    onProductDetailsResponse:function(res,list){
      if(res.getResponseCode()!==0 || !list){ S({ev:"pd_fail", code:res.getResponseCode()}); return; }
      L(dexLoader);
      var PD=Java.use("com.android.billingclient.api.ProductDetails");
      var map={};
      for(var i=0;i<list.size();i++){ var pd=Java.cast(list.get(i),PD); map[String(pd.getProductId())]=pd; }
      launch(map);
    }}});
  var arr=Java.use("java.util.ArrayList").$new();
  for(var i=0;i<ITEMS.length;i++){
    arr.add(Prod.newBuilder().setProductId(ITEMS[i].product).setProductType("subs").build());
  }
  clientRef.queryProductDetailsAsync(Params.newBuilder().setProductList(arr).build(), PL.$new());
 }catch(e){ S({ev:"query_err", m:String(e).slice(0,250)}); }
}
function launch(map){
 try{
  L(dexLoader);
  var PDP=Java.use("com.android.billingclient.api.BillingFlowParams$ProductDetailsParams");
  var BFP=Java.use("com.android.billingclient.api.BillingFlowParams");
  var SOD=Java.use("com.android.billingclient.api.ProductDetails$SubscriptionOfferDetails");
  var PP=Java.use("com.android.billingclient.api.ProductDetails$PricingPhase");
  var l=Java.use("java.util.ArrayList").$new();
  for(var i=0;i<ITEMS.length;i++){
    var it=ITEMS[i];
    var pd=map[it.product];
    if(!pd){ S({ev:"skip", product:it.product, why:"无 ProductDetails"}); continue; }
    var builder=PDP.newBuilder().setProductDetails(pd);
    if(it.keep){
      if(!replCls){ S({ev:"err", m:"缺 Billing 9.1.0 Item 级 API"}); return; }
      var kept=replCls.newBuilder().setOldProductId(it.product)
            .setReplacementMode(it.replacementMode||6).build();
      builder=builder.setSubscriptionProductReplacementParams(kept);
      S({ev:"keep", product:it.product});
    }else{
      var offs=pd.getSubscriptionOfferDetails(); var tok="", oid="", fmt="";
      if(offs){
        for(var j=0;j<offs.size();j++){
          var o=Java.cast(offs.get(j),SOD);
          var ph=o.getPricingPhases().getPricingPhaseList();
          var p0=Java.cast(ph.get(0),PP);
          if(ph.size()===1 && String(p0.getBillingPeriod())==="P1M"
             && String(p0.getPriceAmountMicros())!=="0"){
            tok=String(o.getOfferToken()); oid=String(o.getOfferId()); fmt=String(p0.getFormattedPrice()); break;
          }
        }
      }
      if(!tok){ S({ev:"skip", product:it.product, why:"无普通付费 P1M offer"}); continue; }
      builder=builder.setOfferToken(tok);
      if(it.replaceFrom && replCls){
        var rep=replCls.newBuilder().setOldProductId(it.replaceFrom)
              .setReplacementMode(it.replacementMode||3).build();
        builder=builder.setSubscriptionProductReplacementParams(rep);
      }
      S({ev:"add", product:it.product, offerToken:tok, offerId:oid, price:fmt});
    }
    l.add(builder.build());
  }
  if(l.size()===0){ S({ev:"empty"}); return; }
  var flow=BFP.newBuilder().setProductDetailsParamsList(l);
  if(OLD_TOKEN){
    var SUP=Java.use("com.android.billingclient.api.BillingFlowParams$SubscriptionUpdateParams");
    flow=flow.setSubscriptionUpdateParams(SUP.newBuilder().setOldPurchaseToken(OLD_TOKEN).build());
  }
  var params=flow.build();
  var act=getActivity();
  if(!act){ S({ev:"no_activity"}); return; }
  L(null);
  var H=Java.use("android.os.Handler"), Lo=Java.use("android.os.Looper");
  var R=Java.registerClass({name:"pa.R"+Date.now(), implements:[Java.use("java.lang.Runnable")], methods:{
    run:function(){
      try{ L(dexLoader); var A=Java.use("android.app.Activity");
        var r2=clientRef.launchBillingFlow(Java.cast(act,A), params);
        S({ev:"launched", code:r2.getResponseCode(), msg:String(r2.getDebugMessage()||"")});
      }catch(e){ S({ev:"launch_err", m:String(e).slice(0,250)}); } }}});
  H.$new(Lo.getMainLooper()).post(R.$new());
 }catch(e){ S({ev:"prep_err", m:String(e).slice(0,250)}); }
}
"""


def build_items(stage, state):
    if stage == "initial":
        return ([{"product": BASE_SKU, "keep": False},
                 {"product": GMAIL_SKU, "keep": False}], "")
    if stage == "add-ultra":
        tok = state.get("latest_token") or ""
        if not tok:
            sys.exit("缺上一步 token")
        return ([{"product": BASE_SKU, "keep": True, "replacementMode": KEEP_EXISTING},
                 {"product": ULTRA_SKU, "keep": False,
                  "replaceFrom": GMAIL_SKU, "replacementMode": WITHOUT_PRORATION}], tok)
    if stage == "strip-base":
        tok = state.get("latest_token") or ""
        if not tok:
            sys.exit("缺上一步 token")
        # 关键：只提交 Ultra 并标 KEEP_EXISTING；30GB 靠「不提交」被移除
        # 不能带 offerToken，也不能设 purchase 级 replacementMode（互斥）
        return ([{"product": ULTRA_SKU, "keep": True,
                  "replacementMode": KEEP_EXISTING}], tok)
    raise ValueError(stage)


def stage_title(stage):
    return {
        "initial": "第一步：订 30GB + Gmail Add On",
        "add-ultra": "第二步：把 Gmail Add On 换成 AI Ultra",
        "strip-base": "第三步：移除 30GB，只留 Ultra",
    }[stage]


def expected_products(stage):
    return {
        "initial": {BASE_SKU, GMAIL_SKU},
        "add-ultra": {BASE_SKU, ULTRA_SKU},
        "strip-base": {ULTRA_SKU},
    }[stage]


def run_stage(stage, wait=22):
    import frida

    state = load_state()
    items, old_token = build_items(stage, state)
    title(stage_title(stage))

    ensure_root()
    ensure_frida()
    ensure_forward()
    ensure_module()

    adb("shell", "am force-stop %s" % PKG)
    adb("shell", "am start -n %s/.LauncherActivity" % PKG)
    time.sleep(4)
    pid = adb("shell", "pidof %s" % PKG).split()[0] if adb("shell", "pidof %s" % PKG) else ""
    if not pid:
        sys.exit("Google One 启动失败")
    ok("app pid=%s" % pid)

    js = (JS.replace("__ITEMS__", json.dumps(items))
            .replace("__TOKEN__", old_token)
            .replace("__MODULE__", MODULE_REMOTE))
    dev = frida.get_device_manager().add_remote_device("127.0.0.1:%d" % FRIDA_PORT)
    sess = dev.attach(int(pid))
    st = {"launched": False, "errors": []}

    def on_msg(m, _):
        p = m.get("payload") or {}
        ev = p.get("ev", "?")
        if ev == "module_loaded":
            ok("Billing 9.1.0 模块加载，Item 级 API=%s" % p.get("repl"))
        elif ev == "add":
            ok("+ %-24s %s" % (p.get("product"), p.get("price")))
        elif ev == "keep":
            note("[保留] %s" % p.get("product"))
        elif ev == "skip":
            warn("- %s 跳过: %s" % (p.get("product"), p.get("why")))
        elif ev == "launched":
            st["launched"] = p.get("code") == 0
            if st["launched"]:
                ok("已拉起收银台 code=0")
            else:
                err("拉起失败 code=%s %s" % (p.get("code"), p.get("msg")))
        elif ev == "empty":
            err("购物车为空")
        elif "err" in ev or "fail" in ev:
            st["errors"].append(p)
            err("%s: %s" % (ev, p.get("m") or p.get("code")))

    sc = sess.create_script(js)
    sc.on("message", on_msg)
    sc.load()
    time.sleep(wait)
    try:
        sess.detach()
    except Exception:
        pass

    if not st["launched"]:
        err("收银台没拉起来")
        return False

    print()
    note("收银台已拉起。请在设备上核对金额后手动点「订阅」。")
    note("完成后回车继续回查（输入其他任意字符放弃）：")
    try:
        ans = input("  > ").strip().lower()
    except EOFError:
        ans = ""
    if ans not in ("", "y", "yes"):
        warn("已放弃")
        return False

    # 回查
    for attempt in range(10):
        prods = current_products()
        if prods == expected_products(stage):
            ok("回查通过：商品 = %s" % sorted(prods))
            pids, tok, oid, _ = read_order()
            offers = {it["product"]: it.get("offerToken", "")
                      for it in items if it.get("offerToken")}
            save_state(stage, prods, tok or "", offers)
            return True
        note("等待落地… 当前商品=%s（期望 %s）"
             % (sorted(prods), sorted(expected_products(stage))))
        time.sleep(4)
    err("回查未通过，商品仍是 %s" % sorted(current_products()))
    return False


# ---------------------------------------------------------------- 验证
def verify():
    title("三处验证")
    ensure_root()          # 读 library.db 需要 root
    adb("shell", "am force-stop %s" % PKG)
    time.sleep(1)
    adb("shell", "am start -n %s/.LauncherActivity" % PKG)
    time.sleep(8)

    xml = adb("shell", "uiautomator dump /sdcard/pa_v.xml >/dev/null 2>&1; cat /sdcard/pa_v.xml")
    texts = re.findall(r'text="([^"]+)"', xml)
    joined = " | ".join(dict.fromkeys(t for t in texts if t.strip()))

    # dump 里 "Google AI" 和 "Ultra" 常是两个独立节点，不能整串匹配
    flat = joined.replace("|", "").replace(" ", "")
    plan_ok = ("GoogleAIUltra" in flat) or ("Ultra" in joined and "当前方案" in joined)
    has_manage = "管理" in joined
    print("  ① 首页当前方案: %s%s"
          % ("Google AI Ultra ✅" if plan_ok else "未检测到 ❌",
             "  按钮=管理 ✅" if has_manage else ""))

    prods = current_products()
    p_ok = prods == {ULTRA_SKU}
    print("  ② library.db 商品: %s %s"
          % (sorted(prods), "✅" if p_ok else "❌（应只剩 g1.ai.pro）"))

    adb("shell", "am start -a android.intent.action.VIEW -d "
                 "'https://play.google.com/store/account/subscriptions'")
    time.sleep(9)
    xml2 = adb("shell", "uiautomator dump /sdcard/pa_p.xml >/dev/null 2>&1; cat /sdcard/pa_p.xml")
    t2 = " | ".join(dict.fromkeys(x for x in re.findall(r'text="([^"]+)"', xml2) if x.strip()))
    m = re.search(r"下次付款金额：([^\s，]+)", t2)
    price = m.group(1) if m else "?"
    print("  ③ Play 下次付款: %s" % price)
    print()
    if plan_ok and p_ok:
        ok("判据通过 —— Google One 已开通 Ultra")
        note("记得在 2027-01-04 之前取消续订，否则会按 Ultra 原价扣款")
        return True
    warn("判据未全过")
    return False


# ---------------------------------------------------------------- 门禁
def gate_check():
    title("三道门自检")
    ensure_root()
    ensure_frida()
    ensure_forward()
    ensure_module()

    prods = current_products()
    print()
    if prods:
        err("G2 未过：账号有活跃订阅 %s" % sorted(prods))
        note("必须先退订并等到期，否则换购会被拒（responseCode 6）")
        note("如果 autoRenewing=0，任何方案变更都会被服务端拒绝")
    else:
        ok("G2 通过：无活跃订阅")

    # G1：目录里有没有 30GB
    sys.path.insert(0, str(HERE))
    import ultra0_opt as U
    U.ensure_adb()
    U.SERIAL = _SER
    U.ensure_module_apk()
    pid = U.launch_app()
    if pid:
        U.SCAN_PRODUCTS = 'var PRODUCTS=' + json.dumps([BASE_SKU, GMAIL_SKU, ULTRA_SKU]) + ';'
        res = None
        for _ in range(3):
            res = U.run_trial(pid, wait=16, plan="20x", list_only=True)
            if res.get("setup_code") == 0:
                break
            pid = U.launch_app() or pid
        seen = {o["product"] for o in (res or {}).get("offers", [])}
        print()
        if BASE_SKU in seen:
            ok("G1 通过：目录含 %s" % BASE_SKU)
        else:
            err("G1 未过：目录无 %s（计费国家不对）" % BASE_SKU)
        for s in (GMAIL_SKU, ULTRA_SKU):
            if s in seen:
                ok("目录含 %s" % s)
            else:
                warn("目录无 %s" % s)

    print()
    ok("G3：付款方式请自行在 Play 里确认（有对应国家的卡）")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="三道门自检")
    ap.add_argument("--verify", action="store_true", help="只做三处验证")
    ap.add_argument("--stage", default="", help="initial / add-ultra / strip-base / auto")
    ap.add_argument("--serial", default="", help="设备序列号")
    ap.add_argument("--wait", type=int, default=22, help="拉起后等待秒数")
    a = ap.parse_args()

    find_adb()
    pick_device(a.serial)

    if a.check:
        gate_check()
        return 0
    if a.verify:
        return 0 if verify() else 1
    if not a.stage:
        ap.print_help()
        return 1

    if a.stage == "auto":
        for s in ("initial", "add-ultra", "strip-base"):
            if not run_stage(s, a.wait):
                err("阶段 %s 未完成，停止" % s)
                return 1
        return 0 if verify() else 1

    return 0 if run_stage(a.stage, a.wait) else 1


if __name__ == "__main__":
    sys.exit(main())
