// Google One 订阅状态本地伪造
// 注入 com.google.android.apps.subscriptions.red
// 让 BillingClient 认为 g1.30tb 已购买
Java.perform(function () {
    var TAG = "G1FAKE";
    function log(m) { send({ ev: "log", m: String(m) }); }

    var PKG = "com.google.android.apps.subscriptions.red";
    var PRODUCT = "g1.30tb";
    var JSON = '{"orderId":"GPA.0000-0000-0000-00000","packageName":"' + PKG +
        '","productId":"' + PRODUCT + '","purchaseTime":' + Date.now() +
        ',"purchaseState":0,"purchaseToken":"fake-ultra-token","acknowledged":true,"autoRenewing":true}';

    var Purchase = Java.use("com.android.billingclient.api.Purchase");
    var ArrayList = Java.use("java.util.ArrayList");
    var BillingResult = Java.use("com.android.billingclient.api.BillingResult");
    var okResult = BillingResult.newBuilder().setResponseCode(0).build();

    var fake = null;
    try {
        fake = Purchase.$new(JSON, "fake-signature");
        log("Purchase 构造成功");
    } catch (e) {
        log("Purchase 构造失败: " + e);
    }

    try {
        Purchase.getPurchaseState.overload().implementation = function () { return 1; };
        log("hook getPurchaseState -> 1");
    } catch (e) { log("getPurchaseState: " + e); }

    try {
        Purchase.getProducts.overload().implementation = function () {
            var l = ArrayList.$new(); l.add(PRODUCT); return l;
        };
        log("hook getProducts");
    } catch (e) { log("getProducts: " + e); }

    try {
        Purchase.getPurchaseToken.overload().implementation = function () {
            return "fake-ultra-token";
        };
        log("hook getPurchaseToken");
    } catch (e) { log("getPurchaseToken: " + e); }

    try {
        Purchase.isAcknowledged.overload().implementation = function () { return true; };
        log("hook isAcknowledged");
    } catch (e) { log("isAcknowledged: " + e); }

    var BillingClient = Java.use("com.android.billingclient.api.BillingClient");
    var n = 0;
    BillingClient.queryPurchasesAsync.overloads.forEach(function (ov) {
        ov.implementation = function () {
            var args = Array.prototype.slice.call(arguments);
            var listener = args[args.length - 1];
            var list = ArrayList.$new();
            if (fake) list.add(fake);
            log("queryPurchasesAsync 拦截，返回 " + (fake ? 1 : 0) + " 条");
            try {
                listener.onQueryPurchasesResponse(okResult, list);
            } catch (e) {
                log("回调异常: " + e);
            }
        };
        n++;
    });
    log("queryPurchasesAsync 重载数=" + n);

    // launchBillingFlow 直接回成功，不弹收银台
    try {
        BillingClient.launchBillingFlow.overloads.forEach(function (ov) {
            ov.implementation = function () {
                log("launchBillingFlow 被拦截，直接返回 OK");
                return okResult;
            };
        });
        log("hook launchBillingFlow");
    } catch (e) { log("launchBillingFlow: " + e); }

    log("初始化完成");
});
