# -*- coding: utf-8 -*-
"""gpt_promax.py —— ChatGPT Pro Max（Pro 500）临期折算下单

原理（按 Google Play Billing 官方行为）：
  · SubscriptionReplacementMode 由客户端传，不是商店后台写死
  · CHARGE_PRORATED_PRICE（mode 2）只补「剩余时间 × 差价」，不重置到期日
  · 源订阅临期时（剩几小时），补差金额极小

实测数据（2026-11-30，yys9253462 / ChatGPT Go 剩 9 天）：
  收银台显示 今天扣 NT$5,291，前 9 天
  5291 / 16500 = 32.1%   vs   9 / 30 = 30.0%   比例吻合

时间表（到期 2026-12-09 19:59:13）：
  剩 3 小时 → ¥350  ≈ US$10.94
  剩 2 小时 → ¥233  ≈ US$7.29
  剩 1 小时 → ¥117  ≈ US$3.65

用法:
    py gpt_promax.py --check              # 只读：打开订阅页，读当前折算价，不点订阅
    py gpt_promax.py --check --tier 500   # 指定档位（100/200/500）
    py gpt_promax.py --buy                # 真下单（会弹收银台，价格低于阈值才点）
    py gpt_promax.py --buy --max 500      # 价格超过 500 就不点
    py gpt_promax.py --expiry             # 算到期时间和各时点折算
"""
import argparse
import datetime
import re
import subprocess
import sys
import time

SER = "127.0.0.1:<PORT>"
PKG = "com.openai.chatgpt"

# 套餐档位 → (显示名, productId, 月费 NT$)
TIERS = {
    "100": ("Pro Lite", "oai.chatgpt.prolite", 16800),
    "200": ("Pro", "oai.chatgpt.pro", 30000),
    "500": ("Pro Max", "oai.chatgpt.promax", 84000),
}


def log(*a):
    print(*a, flush=True)


def raw(cmd, t=30):
    return subprocess.run(["adb", "-s", SER, "shell", cmd],
                          capture_output=True, text=True, timeout=t).stdout


def tap(x, y):
    raw(f"input touchscreen tap {x} {y}")


def ui_nodes():
    """返回 [(text, x, y, clickable)]"""
    out = raw("uiautomator dump /sdcard/g.xml >/dev/null 2>&1; cat /sdcard/g.xml")
    nodes = []
    for m in re.finditer(r'text="([^"]*)"[^>]*clickable="(\w+)"[^>]*bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', out):
        t, ck = m.group(1).strip(), m.group(2)
        x = (int(m.group(3)) + int(m.group(5))) // 2
        y = (int(m.group(4)) + int(m.group(6))) // 2
        if t:
            nodes.append((t, x, y, ck == "true"))
    return nodes


def find_text(*needles, exact=False):
    for t, x, y, ck in ui_nodes():
        hit = (t in needles) if exact else any(n in t for n in needles)
        if hit:
            return (t, x, y)
    return None


def read_cashier():
    """从收银台文字里抠出今天应付金额和天数"""
    txt = " | ".join(t for t, _, _, _ in ui_nodes())
    out = {"raw": txt[:400], "today": None, "days": None, "monthly": None}
    m = re.search(r"今天\s*\|?\s*(NT\$|US\$|JP¥|\$|¥)\s?([\d,]+(?:\.\d+)?)", txt)
    if m:
        out["today"] = f"{m.group(1)}{m.group(2)}"
        out["today_num"] = float(m.group(2).replace(",", ""))
    m2 = re.search(r"前\s*(\d+)\s*天", txt)
    if m2:
        out["days"] = int(m2.group(1))
    m3 = re.search(r"(NT\$|US\$|JP¥|\$|¥)\s?([\d,]+(?:\.\d+)?)/month", txt)
    if m3:
        out["monthly"] = f"{m3.group(1)}{m3.group(2)}"
    return out


def open_subscription_page(tier="500"):
    """ChatGPT → 菜单 → 升级入口 → 选档位 → 升级至 Pro

    入口有两种形态（实测）：
      · 侧边栏：升级Go套餐
      · 设置页：升级至 ChatGPT Plus
    脚本两种都试。
    """
    raw(f"am force-stop {PKG}")
    time.sleep(2)
    raw(f"am start -n {PKG}/.MainActivity")
    time.sleep(12)

    entry = None
    for attempt in range(3):
        # 打开菜单
        log(f"  打开菜单（第 {attempt+1} 次）…")
        tap(108, 175)
        time.sleep(5)

        # 找升级入口（多种写法）
        entry = find_text("升级Go套餐", "升级至 ChatGPT Plus", "升级至ChatGPT Plus",
                          "升级套餐", "升级至 Plus", "Upgrade")
        if entry:
            break

        # 菜单可能没开，试试另一个按钮位置
        log("  没找到，换位置再试…")
        tap(60, 175)
        time.sleep(5)
        entry = find_text("升级Go套餐", "升级至 ChatGPT Plus", "升级至ChatGPT Plus",
                          "升级套餐", "升级至 Plus", "Upgrade")
        if entry:
            break

    if not entry:
        log("  ❌ 没找到升级入口，当前界面：")
        for t, x, y, ck in ui_nodes()[:20]:
            log(f"     ({x},{y}) {t[:36]}")
        return False

    log(f"  点「{entry[0]}」({entry[1]},{entry[2]})")
    tap(entry[1], entry[2])
    time.sleep(12)

    # 选档位（100 / 200 / 500）
    for t, x, y, ck in ui_nodes():
        if t.strip() == tier:
            log(f"  选档位 {tier} ({x},{y})")
            tap(x, y)
            time.sleep(3)
            break

    # 点升级至 Pro
    b2 = find_text("升级至 Pro", "升级至Pro", "Upgrade to Pro", "升级至 Pro Max")
    if not b2:
        log("  ❌ 没找到「升级至 Pro」，当前界面：")
        for t, x, y, ck in ui_nodes()[:20]:
            log(f"     ({x},{y}) {t[:36]}")
        return False
    log(f"  点「{b2[0]}」({b2[1]},{b2[2]})")
    tap(b2[1], b2[2])
    time.sleep(14)
    return True


def do_check(tier="500"):
    log(f"=== 只读检查：{TIERS[tier][0]} ({TIERS[tier][1]}) ===")
    if not open_subscription_page(tier):
        return 1
    cash = read_cashier()
    log("")
    log("── 收银台 ──")
    log("  " + (cash["raw"] or "(空)"))
    log("")
    if cash.get("today"):
        log(f"  今天应付 : {cash['today']}")
        log(f"  覆盖天数 : 前 {cash.get('days','?')} 天")
        log(f"  月费     : {cash.get('monthly','?')}")
        if cash.get("days"):
            per_day = cash["today_num"] / cash["days"]
            log(f"  单价     : {per_day:.0f}/天  ≈ {per_day/24:.1f}/小时")
    else:
        log("  ⚠️ 没读到今天应付金额")
    log("")
    log("脚本不会点「订阅」。")
    return 0


def do_buy(tier="500", max_price=None):
    log(f"=== 真下单：{TIERS[tier][0]} ===")
    if not open_subscription_page(tier):
        return 1
    cash = read_cashier()
    log("")
    log("── 收银台 ──")
    log("  " + (cash["raw"] or "(空)"))
    log("")
    if not cash.get("today_num"):
        log("  ❌ 没读到金额，不下单")
        return 2
    amt = cash["today_num"]
    log(f"  今天应付 : {cash['today']}")
    log(f"  覆盖天数 : 前 {cash.get('days','?')} 天")
    if max_price is not None and amt > max_price:
        log(f"  ⚠️ 金额 {amt:.0f} 超过阈值 {max_price}，不点")
        return 3
    b = find_text("订阅", "Subscribe", exact=False)
    if not b:
        log("  ❌ 没找到「订阅」按钮")
        return 4
    log(f"  点「订阅」({b[1]},{b[2]})")
    tap(b[1], b[2])
    time.sleep(10)
    t = " | ".join(x[0] for x in ui_nodes())
    log("")
    log("── 结果 ──")
    log("  " + t[:300])
    return 0


def do_expiry():
    pt = 1794225553968 / 1000
    d = datetime.datetime.fromtimestamp(pt)
    exp = d + datetime.timedelta(days=30)
    now = datetime.datetime.now()
    left = exp - now
    log(f"购买时间 : {d.strftime('%Y-%m-%d %H:%M:%S')}")
    log(f"到期时间 : {exp.strftime('%Y-%m-%d %H:%M:%S')}")
    log(f"当前     : {now.strftime('%Y-%m-%d %H:%M:%S')}")
    log(f"剩余     : {left.days} 天 {left.seconds//3600} 小时 {(left.seconds%3600)//60} 分")
    log("")
    log("=== 折算估算（Pro Max ¥84,000/月）===")
    for h in (24, 12, 6, 3, 2, 1):
        amt = 84000 * (h / 720)
        log(f"  剩 {h:2d} 小时 → ¥{amt:,.0f}  ≈ US${amt/32:.2f}")
    log("")
    log("=== 下手时间 ===")
    for h in (3, 2, 1):
        log(f"  剩 {h} 小时 → {(exp - datetime.timedelta(hours=h)).strftime('%Y-%m-%d %H:%M')}")
    return 0


# ─────────────── 注入模式：脚本自己传 mode ───────────────
INJECT_JS = r"""
var dexLoader=null, ctxRef=null, clientRef=null;
var TARGET="__SKU__", OLD_TOKEN="__TOKEN__", MODE=__MODE__, OBF_ID="__OBF__";
function L(v){ Java.classFactory.loader=v; }
function S(o){ send(o); }
function boot(){
 Java.perform(function(){
  try{
   L(null);
   ctxRef=Java.use("android.app.ActivityThread").currentApplication().getApplicationContext();
   var DCL=Java.use("dalvik.system.DexClassLoader");
   // Billing 5.x 依赖 GMS 里的 com.google.android.gms.internal.play_billing.*
   // 做法：用 GMS 的 ClassLoader 当父加载器，让 module_521 能向上解析 GMS 类
   var parent = ctxRef.getClassLoader();
   try{
     var gmsCtx = ctxRef.createPackageContext("com.google.android.gms", 0);
     var gl = gmsCtx.getClassLoader();
     if (gl) { parent = gl; S({ev:"parent", p:"gms"}); }
   }catch(e){ S({ev:"parent", p:"app(" + String(e).slice(0,40) + ")"}); }
   dexLoader=DCL.$new("/data/local/tmp/module_521.apk",
      ctxRef.getCodeCacheDir().getAbsolutePath(), null, parent);
   L(dexLoader);
   var BC=Java.use("com.android.billingclient.api.BillingClient");
   var PUL=Java.use("com.android.billingclient.api.PurchasesUpdatedListener");
   var Lst=Java.registerClass({name:"rcU"+Date.now(), implements:[PUL], methods:{
     onPurchasesUpdated:function(r,p){
       var info={ev:"cb", code:r.getResponseCode(), msg:String(r.getDebugMessage()||"")};
       try{
         if(p && p.size()>0){
           var PU=Java.use("com.android.billingclient.api.Purchase");
           var pu=Java.cast(p.get(0), PU);
           info.products=String(pu.getProducts());
           info.token=String(pu.getPurchaseToken());
           info.ack=pu.isAcknowledged();
         }
       }catch(e){ info.err=String(e).slice(0,120); }
       S(info);
       // 订阅必须 acknowledge，否则 Play 3 天内自动退款撤销
       if(r.getResponseCode()===0 && info.token && !info.ack){
         try{ ack(info.token); }catch(e){ S({ev:"ack_err", m:String(e).slice(0,150)}); }
       }
     }}});
   var b=BC.newBuilder(ctxRef); b.setListener(Lst.$new());
   try{ b.enablePendingPurchases(); }catch(e){}
   clientRef=b.build();
   var SLL=Java.use("com.android.billingclient.api.BillingClientStateListener");
   var SL=Java.registerClass({name:"rcV"+Date.now(), implements:[SLL], methods:{
     onBillingSetupFinished:function(r){
       S({ev:"setup", code:r.getResponseCode()});
       if(r.getResponseCode()===0) query();
     },
     onBillingServiceDisconnected:function(){ S({ev:"disc"}); }}});
   clientRef.startConnection(SL.$new());
  }catch(e){ S({ev:"boot_err", m:String(e).slice(0,200)}); }
 });
}
function ack(token){
 try{
  L(dexLoader);
  var AP=Java.use("com.android.billingclient.api.AcknowledgePurchaseParams");
  var ARL=Java.use("com.android.billingclient.api.AcknowledgePurchaseResponseListener");
  var AL=Java.registerClass({name:"rcA"+Date.now(), implements:[ARL], methods:{
    onAcknowledgePurchaseResponse:function(r){
      S({ev:"ack_done", code:r.getResponseCode(), msg:String(r.getDebugMessage()||"")});
    }}});
  var params=AP.newBuilder().setPurchaseToken(token).build();
  clientRef.acknowledgePurchase(params, AL.$new());
  S({ev:"ack_sent", len:token.length});
 }catch(e){ S({ev:"ack_err", m:String(e).slice(0,180)}); }
}

function query(){
 try{
  L(dexLoader);
  var Prod=Java.use("com.android.billingclient.api.QueryProductDetailsParams$Product");
  var Params=Java.use("com.android.billingclient.api.QueryProductDetailsParams");
  var PDL=Java.use("com.android.billingclient.api.ProductDetailsResponseListener");
  var PL=Java.registerClass({name:"rcW"+Date.now(), implements:[PDL], methods:{
    onProductDetailsResponse:function(res,list){
      if(res.getResponseCode()!==0 || !list || list.size()===0){ S({ev:"no_prod", n:(list?list.size():-1)}); return; }
      L(dexLoader);
      var PD=Java.use("com.android.billingclient.api.ProductDetails");
      var pd=Java.cast(list.get(0), PD);
      S({ev:"pd_ok", sku:String(pd.getProductId())});
      var offs=pd.getSubscriptionOfferDetails();
      if(!offs || offs.size()===0){ S({ev:"no_offer"}); return; }
      var SOD=Java.use("com.android.billingclient.api.ProductDetails$SubscriptionOfferDetails");
      var PP=Java.use("com.android.billingclient.api.ProductDetails$PricingPhase");
      var target=null;
      for(var i=0;i<offs.size();i++){
        var o=Java.cast(offs.get(i), SOD);
        var ph=o.getPricingPhases().getPricingPhaseList();
        var ps=[];
        for(var k=0;k<ph.size();k++){
          var p2=Java.cast(ph.get(k), PP);
          ps.push(String(p2.getFormattedPrice())+"/"+String(p2.getBillingPeriod()));
        }
        S({ev:"offer", id:String(o.getOfferId()), phases:ps.join(" -> ")});
        if(!target) target=o;
      }
      launch(pd, target);
    }}});
  var arr=Java.use("java.util.ArrayList").$new();
  arr.add(Prod.newBuilder().setProductId(TARGET).setProductType("subs").build());
  L(dexLoader);
  clientRef.queryProductDetailsAsync(Params.newBuilder().setProductList(arr).build(), PL.$new());
  S({ev:"query_sent", sku:TARGET});
 }catch(e){ S({ev:"query_err", m:String(e).slice(0,200)}); }
}
function launch(pd, offer){
 try{
  L(dexLoader);
  var SUP=Java.use("com.android.billingclient.api.BillingFlowParams$SubscriptionUpdateParams");
  var sup=null;
  try{
    sup=SUP.newBuilder().setOldSkuPurchaseToken(OLD_TOKEN)
        .setReplaceSkusProrationMode(MODE).build();
    S({ev:"sup", api:"setOldSkuPurchaseToken", mode:MODE});
  }catch(e1){
    try{
      sup=SUP.newBuilder().setOldPurchaseToken(OLD_TOKEN)
          .setSubscriptionReplacementMode(MODE).build();
      S({ev:"sup", api:"setOldPurchaseToken", mode:MODE});
    }catch(e2){ S({ev:"sup_err", m:String(e2).slice(0,180)}); return; }
  }
  var PDP=Java.use("com.android.billingclient.api.BillingFlowParams$ProductDetailsParams");
  var BFP=Java.use("com.android.billingclient.api.BillingFlowParams");
  var pdp=PDP.newBuilder().setProductDetails(pd)
      .setOfferToken(String(offer.getOfferToken())).build();
  var l=Java.use("java.util.ArrayList").$new(); l.add(pdp);
  var bb=BFP.newBuilder().setProductDetailsParamsList(l)
      .setSubscriptionUpdateParams(sup);
  // 带上源订阅的 obfuscatedAccountId，否则 RevenueCat/OpenAI 后端可能关联不到原账号
  if (OBF_ID) {
    try{
      bb = bb.setObfuscatedAccountId(OBF_ID);
      S({ev:"obf", v:"set(" + OBF_ID.slice(0,12) + "…)"});
    }catch(e){ S({ev:"obf_err", m:String(e).slice(0,100)}); }
  }
  var params=bb.build();
  var act=null;
  try{
    var AT=Java.use("android.app.ActivityThread");
    var ACR=Java.use("android.app.ActivityThread$ActivityClientRecord");
    var map=AT.currentActivityThread().mActivities.value;
    for(var i=0;i<map.size();i++){
      var rec=Java.cast(map.valueAt(i), ACR);
      var a=rec.activity.value;
      if(a){ try{ if(!a.isFinishing()){ act=a; break; } }catch(e){ act=a; break; } }
    }
  }catch(e){}
  if(!act){ S({ev:"no_activity"}); return; }
  L(null);
  var Handler=Java.use("android.os.Handler"); var Looper=Java.use("android.os.Looper");
  var R=Java.registerClass({name:"rcX"+Date.now(), implements:[Java.use("java.lang.Runnable")], methods:{
    run:function(){
      try{
        L(dexLoader);
        var Activity=Java.use("android.app.Activity");
        var r2=clientRef.launchBillingFlow(Java.cast(act, Activity), params);
        S({ev:"launched", code:r2.getResponseCode(), msg:String(r2.getDebugMessage()||"")});
      }catch(e){ S({ev:"launch_err", m:String(e).slice(0,200)}); }
    }}});
  Handler.$new(Looper.getMainLooper()).post(R.$new());
 }catch(e){ S({ev:"build_err", m:String(e).slice(0,200)}); }
}
setTimeout(boot, 800);
"""


def get_old_token(account_hint="yys"):
    """从 library.db 读 ChatGPT 订阅的 purchaseToken"""
    out = raw(f"su -c 'sqlite3 /data/data/com.android.vending/databases/library.db "
              f"\"select account, inapp_purchase_data from ownership "
              f"where doc_id like \\\"subs:com.openai%\\\"\" 2>/dev/null'", t=40)
    for line in out.splitlines():
        if "|" not in line:
            continue
        acc, _, data = line.partition("|")
        if account_hint and account_hint not in acc:
            continue
        m = re.search(r'"purchaseToken":"([^"]+)"', data)
        p = re.search(r'"productId":"([^"]+)"', data)
        o = re.search(r'"obfuscatedAccountId":"([^"]+)"', data)
        if m:
            return {"account": acc, "token": m.group(1),
                    "productId": p.group(1) if p else "?",
                    "obf": o.group(1) if o else "",
                    "raw": data[:200]}
    return None


def do_inject(tier="500", mode=2, dry=False):
    """注入模式：脚本自己传 SubscriptionReplacementMode"""
    import frida

    info = get_old_token()
    if not info:
        log("  ❌ 读不到 ChatGPT 的源订阅 token")
        return 1
    log(f"  源订阅 : {info['productId']}  ({info['account']})")
    log(f"  token  : {info['token'][:40]}… ({len(info['token'])}B)")
    log(f"  obfId  : {(info.get('obf') or '(无)')[:44]}")
    log(f"  目标   : {TIERS[tier][0]} = {TIERS[tier][1]}")
    log(f"  mode   : {mode} " + {1: "TIME_PRORATION", 2: "CHARGE_PRORATED_PRICE",
                                  3: "WITHOUT_PRORATION", 4: "DEFERRED",
                                  5: "CHARGE_FULL_PRICE", 6: "未文档化(预约)",
                                  8: "未文档化(立即+退款)"}.get(mode, "?"))
    if dry:
        log("  DRY：不注入")
        return 0

    # 起 app 并注入
    raw(f"am force-stop {PKG}")
    time.sleep(2)
    raw(f"am start -n {PKG}/.MainActivity")
    time.sleep(9)
    pid = raw(f"pidof {PKG}").strip()
    if not pid.isdigit():
        log("  ❌ app 起不来")
        return 2

    js = (INJECT_JS
          .replace("__SKU__", TIERS[tier][1])
          .replace("__TOKEN__", info["token"])
          .replace("__OBF__", info.get("obf") or "")
          .replace("__MODE__", str(mode)))
    dev = frida.get_usb_device(timeout=10)
    sess = dev.attach(int(pid.split()[0]))
    got = {"launched": None, "offers": [], "errors": []}

    def on_msg(m, _):
        p = m.get("payload") or {}
        ev = p.get("ev")
        if ev == "offer":
            got["offers"].append(p)
            log(f"    offer {p.get('id')} → {p.get('phases')}")
        elif ev == "launched":
            got["launched"] = p
            log(f"    收银台 code={p.get('code')} {p.get('msg','')}")
        elif ev == "pd_ok":
            log(f"    查到 {p.get('sku')}")
        elif ev == "sup":
            log(f"    升级参数 {p.get('api')} mode={p.get('mode')}")
        elif ev == "obf":
            log(f"    obfuscatedAccountId {p.get('v')}")
        elif ev == "cb":
            log(f"    购买回调 code={p.get('code')} products={p.get('products')} ack={p.get('ack')}")
        elif ev == "ack_sent":
            log(f"    已发送 acknowledge（{p.get('len')}B）")
        elif ev == "ack_done":
            log(f"    ✅ acknowledge 完成 code={p.get('code')}")
        elif ev and ("err" in ev or ev.startswith("no_")):
            got["errors"].append(p)
            log(f"    ⚠️ {ev}: {p.get('m') or p}")

    sc = sess.create_script(js)
    sc.on("message", on_msg)
    sc.load()
    time.sleep(20)
    try:
        sess.detach()
    except Exception:
        pass

    cash = read_cashier()
    log("")
    log("── 收银台 ──")
    log("  " + (cash["raw"] or "(空)"))
    if cash.get("today"):
        log(f"  今天应付 : {cash['today']}")
        log(f"  覆盖天数 : 前 {cash.get('days','?')} 天")
    log("")
    log(f"  收银台拉起 : {(got['launched'] or {}).get('code')}")
    log(f"  错误       : {[e.get('ev') for e in got['errors']]}")
    return 0


def do_read():
    """只读当前屏幕：不做任何导航，直接读收银台/订阅页上的价格"""
    log("=== 只读当前屏幕 ===")
    txt = " | ".join(t for t, _, _, _ in ui_nodes())
    if not txt:
        log("  ⚠️ 屏幕是空的，确认 ChatGPT 在前台")
        return 1
    log("  页面: " + txt[:260])
    log("")
    m = re.search(r"(NT\$|US\$|JP¥|\$|¥)\s?([\d,]+(?:\.\d+)?)\s*/?\s*月?", txt)
    m2 = re.search(r"今天\s*\|?\s*(NT\$|US\$|JP¥|\$|¥)\s?([\d,]+(?:\.\d+)?)", txt)
    m3 = re.search(r"前\s*(\d+)\s*天", txt)
    m4 = re.search(r"([\d,]+(?:\.\d+)?)/month", txt)
    if m2:
        log(f"  今天应付 : {m2.group(1)}{m2.group(2)}")
    if m3:
        log(f"  覆盖天数 : 前 {m3.group(1)} 天")
    if m4:
        log(f"  月费     : {m4.group(1)}")
    if m2 and m3:
        try:
            amt = float(m2.group(2).replace(",", ""))
            d = int(m3.group(1))
            log(f"  单价     : {amt/d:.0f}/天  ≈ {amt/d/24:.1f}/小时")
        except Exception:
            pass
    if not (m2 or m4):
        log("  （没读到金额，可能不在收银台）")
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--read", action="store_true", help="只读当前屏幕，不导航")
    ap.add_argument("--check", action="store_true", help="自动导航到收银台并读价")
    ap.add_argument("--buy", action="store_true", help="真下单")
    ap.add_argument("--inject", action="store_true", help="注入模式：脚本自己传 mode")
    ap.add_argument("--mode", type=int, default=2,
                    help="注入模式的 ReplacementMode（1/2/3/4/5/6/8）")
    ap.add_argument("--expiry", action="store_true", help="算到期时间和折算表")
    ap.add_argument("--tier", default="500", choices=list(TIERS))
    ap.add_argument("--max", type=float, default=None, help="价格阈值，超过不点")
    ap.add_argument("--serial", default=SER)
    a = ap.parse_args()

    globals()["SER"] = a.serial

    if a.expiry:
        return do_expiry()
    if a.read:
        return do_read()
    if a.check:
        return do_check(a.tier)
    if a.inject:
        return do_inject(a.tier, a.mode)
    if a.buy:
        return do_buy(a.tier, a.max)
    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
