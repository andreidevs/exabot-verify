// token 跨 SKU 测试：用 Pro 的 12months-eft 免费 token 配 Ultra 的 ProductDetails
// 目的：验证 Play 服务端在 launchBillingFlow 时校验的是 token 还是 productId
var dexLoader = null, ctxRef = null, clientRef = null;
var PRO_TOKEN = null, ULTRA_PD = null, PRO_PD = null, ULTRA_TOKEN = null;
var PRODUCTS = ["g1.2tb.ai.subs_variant", "g1.play.20tb"];

function L(v) { Java.classFactory.loader = v; }
function S(o) { send(o); }

function boot() {
    Java.perform(function () {
        try {
            L(null);
            ctxRef = Java.use("android.app.ActivityThread").currentApplication().getApplicationContext();
            var DexClassLoader = Java.use("dalvik.system.DexClassLoader");
            dexLoader = DexClassLoader.$new("/data/local/tmp/module_521.apk",
                ctxRef.getCodeCacheDir().getAbsolutePath(), null, ctxRef.getClassLoader());
            L(dexLoader);
            var BillingClient = Java.use("com.android.billingclient.api.BillingClient");
            var PUL = Java.use("com.android.billingclient.api.PurchasesUpdatedListener");
            var Lst = Java.registerClass({
                name: "rc.M" + Date.now(), implements: [PUL], methods: {
                    onPurchasesUpdated: function (r, p) {
                        var info = { ev: "purchase_cb", code: r.getResponseCode(), msg: String(r.getDebugMessage() || "") };
                        try {
                            if (p && p.size() > 0) {
                                var PU = Java.use("com.android.billingclient.api.Purchase");
                                var pu = Java.cast(p.get(0), PU);
                                info.products = String(pu.getProducts());
                                info.token = String(pu.getPurchaseToken());
                            }
                        } catch (e) { info.err = String(e).slice(0, 120); }
                        S(info);
                    }
                }
            });
            var b = BillingClient.newBuilder(ctxRef);
            b.setListener(Lst.$new());
            try { b.enablePendingPurchases(); } catch (e) { }
            clientRef = b.build();
            var SLL = Java.use("com.android.billingclient.api.BillingClientStateListener");
            var SL = Java.registerClass({
                name: "rc.N" + Date.now(), implements: [SLL], methods: {
                    onBillingSetupFinished: function (r) {
                        S({ ev: "setup", code: r.getResponseCode() });
                        if (r.getResponseCode() === 0) query();
                    },
                    onBillingServiceDisconnected: function () { S({ ev: "disc" }); }
                }
            });
            clientRef.startConnection(SL.$new());
            S({ ev: "connecting", products: PRODUCTS });
        } catch (e) { S({ ev: "boot_err", m: String(e).slice(0, 200) }); }
    });
}

function query() {
    try {
        L(dexLoader);
        var Prod = Java.use("com.android.billingclient.api.QueryProductDetailsParams$Product");
        var Params = Java.use("com.android.billingclient.api.QueryProductDetailsParams");
        var PDL = Java.use("com.android.billingclient.api.ProductDetailsResponseListener");
        var PL = Java.registerClass({
            name: "rc.Q" + Date.now(), implements: [PDL], methods: {
                onProductDetailsResponse: function (res, list) {
                    S({ ev: "pd", code: res.getResponseCode(), n: (list ? list.size() : 0) });
                    if (res.getResponseCode() !== 0 || !list) return;
                    L(dexLoader);
                    var PD = Java.use("com.android.billingclient.api.ProductDetails");
                    var SOD = Java.use("com.android.billingclient.api.ProductDetails$SubscriptionOfferDetails");
                    var PP = Java.use("com.android.billingclient.api.ProductDetails$PricingPhase");
                    for (var i = 0; i < list.size(); i++) {
                        var pd = Java.cast(list.get(i), PD);
                        var pid = String(pd.getProductId());
                        var offs = pd.getSubscriptionOfferDetails();
                        if (!offs) continue;
                        for (var j = 0; j < offs.size(); j++) {
                            var o = Java.cast(offs.get(j), SOD);
                            var oid = String(o.getOfferId());
                            var tok = String(o.getOfferToken());
                            var ph = o.getPricingPhases().getPricingPhaseList();
                            var first = Java.cast(ph.get(0), PP);
                            var micros = String(first.getPriceAmountMicros());
                            S({ ev: "offer", product: pid, id: oid, micros: micros,
                                cur: String(first.getPriceCurrencyCode()) });
                            if (pid === "g1.2tb.ai.subs_variant" && oid === "12months-eft") {
                                PRO_TOKEN = tok; PRO_PD = pd;
                            }
                            if (pid === "g1.play.20tb") {
                                ULTRA_PD = pd; ULTRA_TOKEN = tok;
                            }
                        }
                    }
                    if (PRO_TOKEN && ULTRA_PD) mismatchLaunch();
                    else S({ ev: "missing", pro: !!PRO_TOKEN, ultra: !!ULTRA_PD });
                }
            }
        });
        var arr = Java.use("java.util.ArrayList").$new();
        for (var k = 0; k < PRODUCTS.length; k++) {
            arr.add(Prod.newBuilder().setProductId(PRODUCTS[k]).setProductType("subs").build());
        }
        L(dexLoader);
        clientRef.queryProductDetailsAsync(Params.newBuilder().setProductList(arr).build(), PL.$new());
    } catch (e) { S({ ev: "query_err", m: String(e).slice(0, 200) }); }
}

function getActivity() {
    L(null);
    var found = null;
    try {
        var AT = Java.use("android.app.ActivityThread");
        var ACR = Java.use("android.app.ActivityThread$ActivityClientRecord");
        var at = AT.currentActivityThread();
        var map = at.mActivities.value;
        var n = map.size();
        for (var i = 0; i < n; i++) {
            var rec = Java.cast(map.valueAt(i), ACR);
            if (!rec) continue;
            var a = null;
            try { a = rec.activity.value; } catch (e) { }
            if (a) { try { if (!a.isFinishing()) { found = a; break; } } catch (e) { found = a; break; } }
        }
        S({ ev: "act_scan", n: n, got: !!found });
    } catch (e) { S({ ev: "act_err", m: String(e).slice(0, 120) }); }
    return found;
}

// 核心：Ultra 的 ProductDetails + Pro 的免费 offerToken
function mismatchLaunch() {
    try {
        S({ ev: "mismatch_try", product: "g1.play.20tb",
            token_from: "12months-eft", token_len: PRO_TOKEN.length });
        L(dexLoader);
        var PDP = Java.use("com.android.billingclient.api.BillingFlowParams$ProductDetailsParams");
        var BFP = Java.use("com.android.billingclient.api.BillingFlowParams");
        var pdp = PDP.newBuilder().setProductDetails(ULTRA_PD).setOfferToken(PRO_TOKEN).build();
        var l = Java.use("java.util.ArrayList").$new(); l.add(pdp);
        var params = BFP.newBuilder().setProductDetailsParamsList(l).build();
        var act = getActivity();
        S({ ev: "activity", a: act ? String(act.getClass().getName()) : "null" });
        if (!act) { S({ ev: "no_activity" }); return; }
        L(null);
        var Handler = Java.use("android.os.Handler");
        var Looper = Java.use("android.os.Looper");
        var R = Java.registerClass({
            name: "rc.R" + Date.now(), implements: [Java.use("java.lang.Runnable")], methods: {
                run: function () {
                    try {
                        L(dexLoader);
                        var Activity = Java.use("android.app.Activity");
                        var r2 = clientRef.launchBillingFlow(Java.cast(act, Activity), params);
                        S({ ev: "mismatch_launched", code: r2.getResponseCode(),
                            msg: String(r2.getDebugMessage() || "") });
                    } catch (e) { S({ ev: "mismatch_err", m: String(e).slice(0, 200) }); }
                }
            }
        });
        Handler.$new(Looper.getMainLooper()).post(R.$new());
    } catch (e) { S({ ev: "mismatch_outer", m: String(e).slice(0, 200) }); }
}

var tries = 0;
var iv = setInterval(function () {
    try {
        L(null);
        var a = Java.use("android.app.ActivityThread").currentApplication();
        tries++;
        if (a || tries > 10) { clearInterval(iv); S({ ev: "boot_start", app: !!a, tries: tries }); boot(); }
    } catch (e) {
        tries++;
        if (tries > 10) { clearInterval(iv); try { boot(); } catch (e2) { S({ ev: "boot_fail", m: String(e2).slice(0, 160) }); } }
    }
}, 400);
