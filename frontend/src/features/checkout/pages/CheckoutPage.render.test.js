import assert from "node:assert/strict";
import { after, before, test } from "node:test";
import { readFile } from "node:fs/promises";
import React from "react";
import { renderToString } from "react-dom/server";
import { MemoryRouter } from "react-router-dom";
import { createServer } from "vite";

const h = React.createElement;
let vite;
let CheckoutPage;
let AuthContext;
let CartContext;
let checkoutSource;
let checkoutUtilsSource;
let parseWalletContributionPaise;
let isActiveCheckoutIntent;
let decimalToPaise;

before(async () => {
    vite = await createServer({
        configFile: "vite.config.js",
        server: { middlewareMode: true, hmr: false },
        appType: "custom",
    });
    [
        { default: CheckoutPage },
        { AuthContext },
        { CartContext },
        { decimalToPaise, parseWalletContributionPaise, isActiveCheckoutIntent },
        checkoutSource,
        checkoutUtilsSource,
    ] = await Promise.all([
        vite.ssrLoadModule("/src/features/checkout/pages/CheckoutPage.jsx"),
        vite.ssrLoadModule("/src/context/AuthContext.jsx"),
        vite.ssrLoadModule("/src/context/CartContext.js"),
        vite.ssrLoadModule("/src/utils/checkout.js"),
        readFile(new URL("./CheckoutPage.jsx", import.meta.url), "utf8"),
        readFile(new URL("../../../utils/checkout.js", import.meta.url), "utf8"),
    ]);
});

after(async () => { await vite?.close(); });

test("checkout renders cart items, address section, payment choices, and server-total summary", () => {
    const cartProvider = h(CartContext.Provider, {
        value: {
            cart: {
                items: [{
                    id: 5,
                    product: { name: "Oak chair", availability: "in_stock", images: [] },
                    unit_price: "9950.00",
                    quantity: 1,
                    item_subtotal: "9950.00",
                }],
                total: "9950.00",
            },
            loading: false,
            error: "",
            refreshCart() {},
        },
    }, h(CheckoutPage));
    const authProvider = h(AuthContext.Provider, {
        value: { isAuthenticated: true, user: { role: "customer" } },
    }, cartProvider);
    const markup = renderToString(h(MemoryRouter, null, authProvider));

    assert.match(markup, /Checkout/);
    assert.match(markup, /Delivery address/);
    assert.match(markup, /Oak chair/);
    assert.match(markup, /Cash on Delivery/);
    assert.match(markup, /Razorpay Online Payment/);
    assert.match(markup, /Payment is verified before your Order is created and stock is committed/);
    assert.match(markup, /Payment summary/);
    assert.match(markup, /Estimated Razorpay payable/);
});

test("Razorpay checkout shows Wallet balances separately and explains active holds", () => {
    assert.match(checkoutSource, /getWalletSummary\(\)/);
    assert.match(checkoutSource, /Total balance/);
    assert.match(checkoutSource, /Available balance/);
    assert.match(checkoutSource, /Available balance accounts for active checkout holds/);
    assert.match(checkoutSource, /Retry Wallet balance/);
    assert.match(checkoutSource, /Wallet contribution.*optional/);
    assert.match(checkoutSource, /Estimated Razorpay payable/);
    assert.match(checkoutSource, /Final prices and Wallet availability are validated by the server/);
});

test("full Wallet payment is available only when the available balance covers the estimated total", () => {
    assert.match(checkoutSource, /walletCanCoverCheckout\(walletSummary\.available_balance, totalPaise\)/);
    assert.match(checkoutSource, /value="wallet"/);
    assert.match(checkoutSource, /disabled=\{!walletOnlyEligible \|\| hasActiveIntent \|\| recoveryStatus === "checking" \|\| recoveryStatus === "blocked"\}/);
    assert.match(checkoutSource, /Available Wallet balance covers/);
    assert.match(checkoutSource, /paymentMethod !== "wallet" \|\| walletOnlyEligible/);
});

test("Wallet-only checkout sends the full estimated amount through the existing idempotent checkout service", () => {
    assert.match(checkoutSource, /paymentMethod === "wallet" && totalPaise !== null/);
    assert.match(checkoutSource, /checkoutRequest\.walletAmountInclusive = \(totalPaise \/ 100\)\.toFixed\(2\)/);
    assert.match(checkoutSource, /paymentMethod === "razorpay"\s*\? await createCheckoutIntent\(checkoutRequest\)\s*:\s*await createCheckoutOrder\(checkoutRequest\)/);
    assert.match(checkoutSource, /if \(paymentMethod === "wallet"\)\s*\{[\s\S]*?Razorpay was not started/);
    const walletBranch = checkoutSource.slice(
        checkoutSource.indexOf('if (paymentMethod === "wallet") {', checkoutSource.indexOf("const handleSubmit")),
        checkoutSource.indexOf("return runIntentRazorpayCheckout(response.intent)"),
    );
    assert.doesNotMatch(walletBranch, /runIntentRazorpayCheckout/);
    assert.match(checkoutSource, /outcome\.type === "order" && isValidCheckoutOrderId\(outcome\.order\?\.id\)/);
    assert.match(checkoutSource, /navigate\(`\/orders\/\$\{outcome\.order\.id\}`/);
    assert.match(checkoutSource, /Estimates only\. Final prices and Wallet availability are validated by the server/);
});

test("Wallet contribution input rejects malformed, negative, excessive, and full-total values", () => {
    assert.deepEqual(parseWalletContributionPaise(""), { amountPaise: 0, error: "" });
    assert.deepEqual(parseWalletContributionPaise("12.3"), { amountPaise: 1230, error: "" });
    for (const value of ["-1.00", "1.234", "1,000.00", "NaN"]) {
        assert.notEqual(parseWalletContributionPaise(value).error, "");
    }
    assert.match(checkoutSource, /checkoutWalletContributionError\(\{/);
    assert.match(checkoutSource, /contributionPaise: walletContribution\.amountPaise/);
});

test("a positive Wallet contribution is sent with Razorpay or COD while zero preserves the old payload", () => {
    assert.match(checkoutSource, /\["razorpay", "cod"\]\.includes\(paymentMethod\) && walletContribution\.amountPaise > 0/);
    assert.match(checkoutSource, /checkoutRequest\.walletAmountInclusive = \(walletContribution\.amountPaise \/ 100\)\.toFixed\(2\)/);
    assert.match(checkoutSource, /paymentMethod === "razorpay"\s*\? await createCheckoutIntent\(checkoutRequest\)/);
    assert.match(checkoutSource, /createCheckoutOrder\(checkoutRequest\)/);
    assert.match(checkoutSource, /paymentMethod === "cod" && !walletContributionError/);
    assert.match(checkoutSource, /Estimated COD payable after Wallet/);
});

test("changing contribution continues to use the checkout service fingerprint safeguards", () => {
    assert.match(checkoutSource, /walletAmountInclusive/);
    assert.match(checkoutSource, /createCheckoutIntent\(checkoutRequest\)/);
});

test("active Intent locks payment-method selection and blocks COD submission", () => {
    assert.equal(isActiveCheckoutIntent({ id: 42, status: "active" }), true);
    assert.equal(isActiveCheckoutIntent({ id: 42, status: "expired" }), false);
    assert.equal(isActiveCheckoutIntent(null), false);
    assert.match(checkoutSource, /disabled=\{hasActiveIntent \|\| recoveryStatus === "checking" \|\| recoveryStatus === "blocked"\}/);
    assert.match(checkoutSource, /disabled=\{hasActiveIntent \|\| recoveryStatus === "checking" \|\| recoveryStatus === "blocked"\}/);
    assert.match(checkoutSource, /if \(!hasActiveIntent && codEligible\) setPaymentMethod\("cod"\)/);
    assert.match(checkoutSource, /if \(!hasActiveIntent\) setPaymentMethod\("razorpay"\)/);
    assert.match(checkoutSource, /hasActiveIntent && paymentMethod === "cod"/);
    const submitHandler = checkoutSource.slice(
        checkoutSource.indexOf("const handleSubmit"),
        checkoutSource.indexOf("const handleBackToCheckout"),
    );
    assert.ok(
        submitHandler.indexOf("hasActiveIntent && paymentMethod === \"cod\"")
        < submitHandler.indexOf("createCheckoutOrder(checkoutRequest)"),
    );
    assert.match(checkoutSource, /Cancel the active Razorpay checkout using Back to Checkout before changing payment methods/);
    assert.match(checkoutSource, /explicitly cancel this checkout using Back to Checkout first/);
});

test("only confirmed Back to Checkout cancellation unlocks method selection", () => {
    const cancellationHandler = checkoutSource.slice(
        checkoutSource.indexOf("const handleBackToCheckout"),
        checkoutSource.indexOf("if (!cartLoading"),
    );
    assert.match(cancellationHandler, /response\?\.success === true/);
    assert.match(cancellationHandler, /response\.intent\?\.status === "expired"/);
    const failureBranch = cancellationHandler.indexOf("if (!cancellationConfirmed)");
    const clearIntent = cancellationHandler.indexOf("setActiveIntent(null)");
    assert.ok(failureBranch >= 0 && clearIntent > failureBranch);
    assert.match(cancellationHandler, /catch \{/);
    assert.match(cancellationHandler, /We could not confirm that checkout was cancelled/);
    assert.doesNotMatch(cancellationHandler, /createCheckoutOrder/);
    assert.doesNotMatch(cancellationHandler, /catch \{[\s\S]*?setActiveIntent\(null\)/);
    assert.match(checkoutSource, /setActiveIntent\(null\);[\s\S]*?setCancelMessage\("Checkout was cancelled/);
    assert.match(checkoutSource, /setRecoveryStatus\("none"\)/);
});

test("reload recovery restores the exact saved request via read-only GET before enabling checkout", () => {
    assert.match(checkoutSource, /getPersistedCheckoutAttempt\(\)/);
    assert.match(checkoutSource, /getCheckoutAttemptStatus\(savedAttempt\.idempotencyKey\)/);
    assert.doesNotMatch(checkoutSource, /resumeCheckoutIntent\(/);
    assert.match(checkoutSource, /setSelectedAddressId\(String\(savedAttempt\.request\.deliveryAddressId\)\)/);
    assert.match(checkoutSource, /setPaymentMethod\(savedAttempt\.request\.paymentMethod\)/);
    assert.match(checkoutSource, /setWalletContributionInput\(savedAttempt\.request\.walletAmountInclusive \|\| ""\)/);
    assert.match(checkoutSource, /recoveryStatus !== "checking"/);
    assert.match(checkoutSource, /Checking your saved checkout before allowing a new attempt/);
});

test("recovery outcomes handle all seven server states and keep unresolved attempts locked and retryable", () => {
    for (const state of [
        "order_created",
        "wallet_credited",
        "active_intent",
        "not_found",
        "expired",
        "stock_unavailable",
        "reconciliation_required",
    ]) {
        assert.match(checkoutSource, new RegExp(`response\\.state === "${state}"`));
    }
    assert.match(checkoutSource, /response\.intent\?\.status !== "active"/);
    assert.match(checkoutSource, /isValidCheckoutOrderId\(response\.order\?\.id\)/);
    assert.match(checkoutSource, /Retry checkout recovery/);
    assert.match(checkoutSource, /isCheckoutAttemptScopeCurrent\(savedAttempt\)/);
    assert.match(checkoutSource, /let active = true/);
    assert.match(checkoutSource, /return \(\) => \{ active = false; \}/);
});

test("active_intent recovery persists intentId and restores Back to Checkout cancellation", () => {
    const activeStart = checkoutSource.indexOf('if (response.state === "active_intent")');
    const clearStart = checkoutSource.indexOf('response.state === "not_found"', activeStart);
    assert.ok(activeStart >= 0 && clearStart > activeStart);
    const activeBlock = checkoutSource.slice(activeStart, clearStart);

    assert.match(activeBlock, /persistRecoveredCheckoutIntentId\(\s*savedAttempt\.idempotencyKey,\s*intentId/);
    assert.match(activeBlock, /if \(!intentIdPersisted\)/);
    assert.match(activeBlock, /setActiveIntent\(response\.intent\)/);
    assert.match(activeBlock, /setRecoveryStatus\("active"\)/);
    assert.match(checkoutSource, /cancelCheckoutIntent\(activeIntent\.id\)/);
});

test("unexpected responses and HTTP or network errors keep recovery blocked with sanitized messages", () => {
    assert.match(checkoutSource, /if \(response\?\.success !== true \|\| typeof response\.state !== "string"\)/);
    assert.match(checkoutSource, /const checkoutRecoveryErrorMessage = \(error\) =>/);
    assert.match(checkoutSource, /Unable to reach the server to verify your saved checkout/);
    assert.match(checkoutSource, /Your session expired while checking your saved checkout/);
    assert.match(checkoutSource, /Access to check your saved checkout was denied/);
    assert.match(checkoutSource, /The server encountered an error while checking your saved checkout/);
    assert.match(checkoutSource, /setRecoveryMessage\(checkoutRecoveryErrorMessage\(error\)\)/);
    assert.doesNotMatch(checkoutSource, /recoveryStatus === "blocked"[\s\S]{0,260}clearPersistedCheckoutAttempt/);
});

test("safe terminal recovery states clear only the matching saved attempt", () => {
    const terminalStart = checkoutSource.indexOf('response.state === "not_found"');
    const reconStart = checkoutSource.indexOf('if (response.state === "reconciliation_required")', terminalStart);
    assert.ok(terminalStart >= 0 && reconStart > terminalStart);
    const terminalBlock = checkoutSource.slice(terminalStart, reconStart);

    assert.match(terminalBlock, /clearPersistedCheckoutAttempt\(savedAttempt\.idempotencyKey\)/);
    assert.match(terminalBlock, /if \(!cleared && latestAttempt\?\.idempotencyKey === savedAttempt\.idempotencyKey\)/);
    assert.match(terminalBlock, /setRecoveryStatus\("none"\)/);
    assert.match(terminalBlock, /Your previous checkout attempt was not created/);
    assert.match(terminalBlock, /The saved checkout was already cancelled/);
    assert.match(terminalBlock, /Stock was unavailable before payment completed/);
});

test("Razorpay checkout uses Intent routes and navigates only after an Order is confirmed", () => {
    assert.match(checkoutSource, /createRazorpayOrderForIntent\(intent\.id\)/);
    assert.match(checkoutSource, /verifyRazorpayIntentPayment\(intent\.id, paymentDetails\)/);
    assert.match(checkoutSource, /outcome\.type === "order" && isValidCheckoutOrderId\(outcome\.order\?\.id\)/);
    assert.match(checkoutSource, /state: \{ orderCreated: true \}/);
    assert.doesNotMatch(checkoutSource, /startPayment:/);
    assert.match(checkoutSource, /createCheckoutIntent\(checkoutRequest\)/);
    assert.match(checkoutSource, /cancelCheckoutIntent\(activeIntent\.id\)/);
});

test("Back to Checkout cancels only an active Intent after a matching expired response", () => {
    assert.match(checkoutUtilsSource, /export function isActiveCheckoutIntent\(intent\)\s*\{\s*return intent\?\.status === "active";\s*\}/);
    assert.match(checkoutSource, /isActiveCheckoutIntent\(activeIntent\)/);
    assert.match(checkoutSource, /"Back to Checkout"/);
    assert.match(checkoutSource, /response\?\.success === true/);
    assert.match(checkoutSource, /String\(response\.intent\?\.id\) === String\(activeIntent\.id\)/);
    assert.match(checkoutSource, /response\.intent\?\.status === "expired"/);
    assert.match(checkoutSource, /setActiveIntent\(null\)/);
    assert.match(checkoutSource, /Your saved attempt was kept; retry cancellation or resume this checkout/);
});

test("Back to Checkout prevents duplicate cancellation and keeps modal dismissal separate", () => {
    assert.match(checkoutSource, /cancellationLock\.current/);
    assert.match(checkoutSource, /disabled=\{cancellingIntent \|\| submitting\}/);
    const paymentFlow = checkoutSource.slice(0, checkoutSource.indexOf("export default function CheckoutPage"));
    const dismissal = paymentFlow.slice(paymentFlow.indexOf("onDismiss:"), paymentFlow.indexOf("checkoutWindow.on"));
    assert.match(dismissal, /type: "dismissed"/);
    assert.doesNotMatch(dismissal, /cancelCheckoutIntent/);
    assert.match(paymentFlow, /Your checkout Intent remains active/);
});

test("non-Order payment outcomes remain on Checkout and explain compensation or reconciliation", () => {
    assert.match(checkoutSource, /disposition === "wallet_credited"/);
    assert.match(checkoutSource, /disposition === "reconciliation_required"/);
    assert.match(checkoutSource, /type: "wallet-compensation"/);
    assert.match(checkoutSource, /type: "reconciliation"/);
    assert.match(checkoutSource, /Your checkout Intent remains active/);
});

test("verified terminal outcomes remove Back to Checkout while unresolved outcomes retain recovery state", () => {
    const walletStart = checkoutSource.indexOf('result?.success && result.disposition === "wallet_credited"');
    const reconciliationStart = checkoutSource.indexOf('result?.success && result.disposition === "reconciliation_required"');
    const inventoryStart = checkoutSource.indexOf('result?.success && result.disposition === "inventory_committed"');
    const componentStart = checkoutSource.indexOf("export default function CheckoutPage");
    const submitHandlerEnd = checkoutSource.indexOf("const handleBackToCheckout");
    assert.ok(walletStart >= 0 && reconciliationStart > walletStart);
    assert.match(checkoutSource.slice(walletStart, reconciliationStart), /intentTerminal: true/);
    assert.ok(inventoryStart > reconciliationStart);
    assert.match(checkoutSource.slice(inventoryStart, inventoryStart + 420), /type: "pending",[\s\S]*intentTerminal: true/);
    assert.match(checkoutSource.slice(reconciliationStart, inventoryStart), /type: "reconciliation"/);
    assert.doesNotMatch(checkoutSource.slice(reconciliationStart, inventoryStart), /intentTerminal/);
    assert.match(checkoutSource.slice(componentStart, submitHandlerEnd), /if \(outcome\.intentTerminal\) setActiveIntent\(null\)/);
    assert.match(checkoutUtilsSource, /export function isActiveCheckoutIntent\(intent\)\s*\{\s*return intent\?\.status === "active";\s*\}/);
    assert.match(checkoutSource, /isActiveCheckoutIntent\(activeIntent\)/);
});

test("replayed Wallet compensation is displayed without starting payment or navigating to an Order", () => {
    const compensationBranch = checkoutSource.indexOf(
        'response?.success && response.disposition === "wallet_credited"',
    );
    const paymentStart = checkoutSource.indexOf("return runIntentRazorpayCheckout(response.intent)");

    assert.ok(compensationBranch >= 0);
    assert.ok(paymentStart > compensationBranch);
    assert.match(checkoutSource, /Your captured payment was credited to your Wallet\. No Order was created\./);
    assert.match(checkoutSource, /outcome\.type === "order" && isValidCheckoutOrderId\(outcome\.order\?\.id\)/);
    assert.doesNotMatch(checkoutSource, /navigate\([^\n]*response\.intent/);
});

test("hasIntentSnapshot checks all 10 serializer fields and accepts zero monetary values and empty coupon code", () => {
    assert.equal(decimalToPaise(0), 0);
    assert.equal(decimalToPaise("0"), 0);
    assert.equal(decimalToPaise("0.00"), 0);
    assert.equal(decimalToPaise(null), null);
    assert.equal(decimalToPaise(undefined), null);
    assert.equal(decimalToPaise(""), null);
    assert.equal(decimalToPaise("-1.00"), null);

    const snapshotStart = checkoutSource.indexOf("const hasIntentSnapshot = Boolean(");
    const snapshotEnd = checkoutSource.indexOf("const hasIncompleteActiveIntent =", snapshotStart);
    assert.ok(snapshotStart >= 0 && snapshotEnd > snapshotStart);
    const snapshotBlock = checkoutSource.slice(snapshotStart, snapshotEnd);

    assert.match(snapshotBlock, /hasActiveIntent/);
    assert.match(snapshotBlock, /Number\.isSafeInteger\(activeIntent\?\.id\)\s*&&\s*activeIntent\.id > 0/);
    for (const stringField of ["status", "payment_method", "currency"]) {
        assert.match(
            snapshotBlock,
            new RegExp(`typeof activeIntent\\?\\.${stringField} === "string"\\s*&&\\s*activeIntent\\.${stringField}\\.trim\\(\\) !== ""`),
        );
    }
    assert.match(snapshotBlock, /typeof activeIntent\?\.coupon_code_snapshot === "string"/);
    assert.doesNotMatch(snapshotBlock, /coupon_code_snapshot\.trim\(\)/);
    for (const moneyField of [
        "items_subtotal_inclusive",
        "coupon_discount_inclusive",
        "shipping_amount_inclusive",
        "wallet_amount_inclusive",
        "razorpay_amount_inclusive",
    ]) {
        assert.match(
            snapshotBlock,
            new RegExp(`decimalToPaise\\(activeIntent\\?\\.${moneyField}\\) !== null`),
        );
    }
    assert.match(checkoutSource, /const hasIncompleteActiveIntent = hasActiveIntent && !hasIntentSnapshot;/);
});

test("incomplete active intent hides fresh item rows, Payment summary amounts, and Wallet totalPaise", () => {
    const orderSummaryStart = checkoutSource.indexOf('aria-labelledby="checkout-items-title"');
    const orderSummaryEnd = checkoutSource.indexOf('aria-labelledby="checkout-payment-title"', orderSummaryStart);
    assert.ok(orderSummaryStart >= 0 && orderSummaryEnd > orderSummaryStart);
    const orderSummaryBlock = checkoutSource.slice(orderSummaryStart, orderSummaryEnd);

    assert.ok(orderSummaryBlock.indexOf("hasIntentSnapshot ?") < orderSummaryBlock.indexOf("items.map("));
    assert.ok(orderSummaryBlock.indexOf("hasIncompleteActiveIntent ?") < orderSummaryBlock.indexOf("items.map("));
    assert.match(orderSummaryBlock, /locked item snapshot was not included in this recovery response/);
    assert.match(orderSummaryBlock, /Current cart or Buy Now items and prices are hidden/);

    const paymentSummaryStart = checkoutSource.indexOf('aria-label="Payable summary"');
    const paymentSummaryEnd = checkoutSource.indexOf("{shippingError &&", paymentSummaryStart);
    assert.ok(paymentSummaryStart >= 0 && paymentSummaryEnd > paymentSummaryStart);
    const paymentSummaryBlock = checkoutSource.slice(paymentSummaryStart, paymentSummaryEnd);
    const incompleteBranchStart = paymentSummaryBlock.indexOf("hasIncompleteActiveIntent ? (");
    const incompleteBranchEnd = paymentSummaryBlock.indexOf(") : (", incompleteBranchStart);
    assert.ok(incompleteBranchStart >= 0 && incompleteBranchEnd > incompleteBranchStart);
    const incompleteBranch = paymentSummaryBlock.slice(incompleteBranchStart, incompleteBranchEnd);

    assert.match(incompleteBranch, /needs recovery or cancellation before starting another checkout/);
    assert.match(incompleteBranch, /current cart prices are not shown here/);
    assert.doesNotMatch(incompleteBranch, /formatPrice\(/);
    assert.doesNotMatch(incompleteBranch, /summaryOriginalSubtotal|summaryCoupon|summaryShipping|totalPaise|razorpay_amount_inclusive|wallet_amount_inclusive/);

    const walletOptionStart = checkoutSource.indexOf("<strong>Pay fully with Wallet</strong>");
    const walletOptionEnd = checkoutSource.indexOf("</small></span>", walletOptionStart);
    assert.ok(walletOptionStart >= 0 && walletOptionEnd > walletOptionStart);
    const walletOptionBlock = checkoutSource.slice(walletOptionStart, walletOptionEnd);
    assert.ok(
        walletOptionBlock.indexOf("hasIncompleteActiveIntent")
        < walletOptionBlock.indexOf("formatPrice(totalPaise / 100)"),
    );
    assert.match(walletOptionBlock, /Cancel the active checkout using Back to Checkout to review verified totals and Wallet eligibility/);
});

test("incomplete active intent disables submit, requires cancellation first, and keeps Back to Checkout active", () => {
    const canSubmitStart = checkoutSource.indexOf("const canSubmit = Boolean(");
    const canSubmitEnd = checkoutSource.indexOf("const handleSubmit =", canSubmitStart);
    assert.ok(canSubmitStart >= 0 && canSubmitEnd > canSubmitStart);
    const canSubmitBlock = checkoutSource.slice(canSubmitStart, canSubmitEnd);
    assert.match(canSubmitBlock, /&&\s*!hasIncompleteActiveIntent/);

    const submitButtonStart = checkoutSource.indexOf('className="customer-checkout-submit"');
    const trustCopyStart = checkoutSource.indexOf('className="customer-checkout-trust-copy"', submitButtonStart);
    assert.ok(submitButtonStart >= 0 && trustCopyStart > submitButtonStart);
    const controlsBlock = checkoutSource.slice(submitButtonStart, trustCopyStart);

    assert.match(controlsBlock, /disabled=\{!canSubmit\}/);
    assert.match(controlsBlock, /hasIncompleteActiveIntent\s*\?\s*"Cancel active checkout first"/);

    const incompleteNoticeStart = controlsBlock.indexOf("hasIncompleteActiveIntent");
    const activeNoticeBranch = controlsBlock.slice(
        controlsBlock.indexOf("{hasActiveIntent && ("),
        controlsBlock.indexOf("onClick={handleBackToCheckout}"),
    );
    assert.ok(incompleteNoticeStart >= 0);
    assert.match(activeNoticeBranch, /locked pricing snapshot is unavailable\. Cancel this checkout using Back to Checkout before starting a new checkout\./);
    assert.doesNotMatch(
        activeNoticeBranch.slice(
            activeNoticeBranch.indexOf("hasIncompleteActiveIntent"),
            activeNoticeBranch.indexOf(": "),
        ),
        /Click Retry payment/,
    );
    assert.match(controlsBlock, /onClick=\{handleBackToCheckout\}\s+disabled=\{cancellingIntent \|\| submitting\}/);
    assert.match(controlsBlock, /"Back to Checkout"/);
});

test("Buy Now error and empty-items state preserves Back to Checkout when an active intent exists", () => {
    const buyNowGuardStart = checkoutSource.indexOf("isBuyNowMode && (buyNowError || buyNowItems.length === 0)");
    const cartLoadingStart = checkoutSource.indexOf("!isBuyNowMode && cartLoading && !cart", buyNowGuardStart);
    assert.ok(buyNowGuardStart >= 0 && cartLoadingStart > buyNowGuardStart);
    const buyNowGuardBlock = checkoutSource.slice(buyNowGuardStart, cartLoadingStart);

    assert.match(buyNowGuardBlock, /\{hasActiveIntent && \(/);
    assert.match(buyNowGuardBlock, /Checkout Intent #\{activeIntent\.id\} is still active/);
    assert.match(buyNowGuardBlock, /onClick=\{handleBackToCheckout\}/);
    assert.match(buyNowGuardBlock, /disabled=\{cancellingIntent \|\| submitting\}/);
    assert.match(buyNowGuardBlock, /"Back to Checkout"/);
    assert.match(buyNowGuardBlock, /\{submitError &&/);
    assert.match(buyNowGuardBlock, /\{cancelMessage &&/);
    assert.match(buyNowGuardBlock, /<Link to="\/shop">Return to Shop<\/Link>/);
});

test("complete active intent labels items_subtotal_inclusive as discounted product subtotal", () => {
    assert.match(
        checkoutSource,
        /hasIntentSnapshot \? "Discounted product subtotal \(after product & offer discounts\)" : "Product subtotal \(GST-inclusive\)"/,
    );

    const cartProvider = h(CartContext.Provider, {
        value: {
            cart: {
                items: [{
                    id: 5,
                    product: { name: "Oak chair", availability: "in_stock", images: [] },
                    unit_price: "9950.00",
                    quantity: 1,
                    item_subtotal: "9950.00",
                }],
                total: "9950.00",
            },
            loading: false,
            error: "",
            refreshCart() {},
        },
    }, h(CheckoutPage));
    const authProvider = h(AuthContext.Provider, {
        value: { isAuthenticated: true, user: { role: "customer" } },
    }, cartProvider);
    const markup = renderToString(h(MemoryRouter, null, authProvider));
    assert.match(markup, /Product subtotal \(GST-inclusive\)/);
    assert.doesNotMatch(markup, /Discounted product subtotal \(after product &amp; offer discounts\)/);
});

test("complete-intent grand total uses activeIntent.payment_method and incomplete intent gates COD notice", () => {
    const payableSummaryStart = checkoutSource.indexOf('aria-label="Payable summary"');
    assert.ok(payableSummaryStart >= 0);
    const grandTotalStart = checkoutSource.indexOf("{hasIntentSnapshot ? (", payableSummaryStart);
    const grandTotalEnd = checkoutSource.indexOf(') : paymentMethod === "razorpay" ? (', grandTotalStart);
    assert.ok(grandTotalStart >= 0 && grandTotalEnd > grandTotalStart);
    const grandTotalBlock = checkoutSource.slice(grandTotalStart, grandTotalEnd);

    assert.match(grandTotalBlock, /activeIntent\.payment_method === "wallet" \? "Amount payable from Wallet" : "Estimated Razorpay payable"/);
    assert.match(grandTotalBlock, /activeIntent\.payment_method === "wallet" \? activeIntent\.wallet_amount_inclusive : activeIntent\.razorpay_amount_inclusive/);
    assert.doesNotMatch(grandTotalBlock, /paymentMethod === "wallet"/);

    assert.match(
        checkoutSource,
        /\{!hasIncompleteActiveIntent && paymentMethod === "cod" && !codEligible &&/,
    );
});

test("Buy Now error state renders Retry checkout recovery when recovery is blocked without an active intent", () => {
    const buyNowGuardStart = checkoutSource.indexOf("isBuyNowMode && (buyNowError || buyNowItems.length === 0)");
    const cartLoadingStart = checkoutSource.indexOf("!isBuyNowMode && cartLoading && !cart", buyNowGuardStart);
    assert.ok(buyNowGuardStart >= 0 && cartLoadingStart > buyNowGuardStart);
    const buyNowGuardBlock = checkoutSource.slice(buyNowGuardStart, cartLoadingStart);

    assert.match(buyNowGuardBlock, /\{!hasActiveIntent && recoveryStatus === "blocked" && \(/);
    assert.match(buyNowGuardBlock, /<p>\{recoveryMessage\}<\/p>/);
    assert.match(buyNowGuardBlock, /setRecoveryRetryKey\(\(value\) => value \+ 1\)/);
    assert.match(buyNowGuardBlock, />Retry checkout recovery<\/button>/);
    assert.match(buyNowGuardBlock, /\{hasActiveIntent && \(/);
    assert.match(buyNowGuardBlock, /<Link to="\/shop">Return to Shop<\/Link>/);
});

test("manual coupon preview resolving after a subtotal change avoids stale writes and re-previews", () => {
    assert.match(checkoutSource, /couponContextKeyRef\.current = autoPreviewContextKey;/);

    const applyStart = checkoutSource.indexOf("const handleApplyCoupon = async (code) => {");
    const applyEnd = checkoutSource.indexOf("const handleRemoveCoupon =", applyStart);
    assert.ok(applyStart >= 0 && applyEnd > applyStart);
    const applyBlock = checkoutSource.slice(applyStart, applyEnd);

    assert.match(applyBlock, /const requestContextKey = autoPreviewContextKey;/);
    assert.match(applyBlock, /const requestSubtotal = subtotal;/);
    assert.match(applyBlock, /const normalizedCode = response\.coupon\.code\.trim\(\)\.toUpperCase\(\);/);
    assert.match(applyBlock, /const isContextCurrent = couponContextKeyRef\.current === requestContextKey;/);
    assert.match(applyBlock, /persistCouponCode\(normalizedCode\);/);
    assert.ok(applyBlock.indexOf("if (!isContextCurrent)") < applyBlock.indexOf("setAppliedCoupon("));
    assert.ok(applyBlock.indexOf("if (!isContextCurrent)") < applyBlock.indexOf("resolvedAutoPreviewKeyRef.current = resolvedKey"));
    assert.match(applyBlock, /if \(!isContextCurrent\)\s*\{[\s\S]*?return true;/);

    const autoEffectStart = checkoutSource.indexOf("if (!autoPreviewRequestKey || !savedCouponCode)");
    const autoEffectEnd = checkoutSource.indexOf("const handleApplyCoupon =", autoEffectStart);
    assert.ok(autoEffectStart >= 0 && autoEffectEnd > autoEffectStart);
    const autoEffectBlock = checkoutSource.slice(autoEffectStart, autoEffectEnd);
    assert.match(autoEffectBlock, /\},\s*\[[\s\S]*autoPreviewContextKey,[\s\S]*autoPreviewRequestKey,[\s\S]*savedCouponCode,[\s\S]*subtotal,[\s\S]*\]\);/);
});

test("couponContextKey captures product identity, quantity, and discount breakdown for same-subtotal refreshes", () => {
    const keyStart = checkoutSource.indexOf("const couponContextKey = useMemo(() => {");
    const keyEnd = checkoutSource.indexOf("const canAutoPreviewCoupon =", keyStart);
    assert.ok(keyStart >= 0 && keyEnd > keyStart);
    const keyBlock = checkoutSource.slice(keyStart, keyEnd);

    assert.match(keyBlock, /buy-now:\$\{buyNowProductId\}:\$\{buyNowQuantity\}:\$\{subtotal \?\? ""\}/);
    assert.match(keyBlock, /item\?\.product\?\.id \?\? item\?\.product_id \?\? `missing:\$\{item\?\.id \?\? ""\}`/);
    assert.match(keyBlock, /String\(item\?\.quantity \?\? ""\)/);
    assert.match(keyBlock, /\.sort\(\)\s*\.join\(","\)/);
    assert.match(keyBlock, /String\(cartOriginalSubtotal\)/);
    assert.match(keyBlock, /String\(cartProductDiscountTotal\)/);
    assert.match(keyBlock, /String\(cartOfferDiscountTotal\)/);
    assert.match(keyBlock, /String\(subtotal \?\? ""\)/);

    const validStart = checkoutSource.indexOf("const validAppliedCoupon =");
    const validEnd = checkoutSource.indexOf("const summaryCoupon =", validStart);
    assert.ok(validStart >= 0 && validEnd > validStart);
    assert.match(checkoutSource.slice(validStart, validEnd), /appliedCoupon\.contextKey === couponContextKey/);
});

test("saved coupon state stays synchronized across save, remove, recovery, and submit paths", () => {
    assert.match(checkoutSource, /const \[savedCouponCode, setSavedCouponCode\] = useState\(\(\) => getSavedCouponCode\(\)\);/);
    assert.doesNotMatch(checkoutSource, /const hasSavedCoupon =/);

    const persistStart = checkoutSource.indexOf("const persistCouponCode = useCallback(");
    const removeStart = checkoutSource.indexOf("const removeSavedCouponCode = useCallback(");
    const removeEnd = checkoutSource.indexOf("useEffect(() => {", removeStart);
    assert.ok(persistStart >= 0 && removeStart > persistStart && removeEnd > removeStart);
    const persistBlock = checkoutSource.slice(persistStart, removeStart);
    const removeBlock = checkoutSource.slice(removeStart, removeEnd);

    assert.match(persistBlock, /saveCouponCode\(normalized\);/);
    assert.match(persistBlock, /setSavedCouponCode\(normalized\);/);
    assert.match(removeBlock, /clearSavedCouponCode\(\);/);
    assert.match(removeBlock, /setSavedCouponCode\(""\);/);
    assert.match(removeBlock, /resolvedAutoPreviewKeyRef\.current = "";/);
    assert.match(removeBlock, /setAutoCouponResolvedKey\(""\);/);

    const renderSection = checkoutSource.slice(
        checkoutSource.indexOf("const canAutoPreviewCoupon ="),
        checkoutSource.indexOf("const handleApplyCoupon ="),
    );
    assert.doesNotMatch(renderSection, /getSavedCouponCode\(/);

    const removeHandlerStart = checkoutSource.indexOf("const handleRemoveCoupon =");
    const removeHandlerEnd = checkoutSource.indexOf("const validAppliedCoupon =", removeHandlerStart);
    assert.match(checkoutSource.slice(removeHandlerStart, removeHandlerEnd), /removeSavedCouponCode\(\);/);

    const backStart = checkoutSource.indexOf("const handleBackToCheckout =");
    const backEnd = checkoutSource.indexOf("if (!isBuyNowMode && !cartLoading", backStart);
    assert.match(checkoutSource.slice(backStart, backEnd), /persistCouponCode\(couponToKeep\);/);
});

test("successful manual coupon apply marks the preview key resolved to prevent duplicate auto-preview", () => {
    const applyStart = checkoutSource.indexOf("const handleApplyCoupon = async (code) => {");
    const applyEnd = checkoutSource.indexOf("const handleRemoveCoupon =", applyStart);
    const applyBlock = checkoutSource.slice(applyStart, applyEnd);

    assert.match(applyBlock, /const resolvedKey = `\$\{requestContextKey\}::\$\{normalizedCode\}`;/);
    assert.match(applyBlock, /resolvedAutoPreviewKeyRef\.current = resolvedKey;/);
    assert.match(applyBlock, /setAutoCouponResolvedKey\(resolvedKey\);/);

    const autoEffectStart = checkoutSource.indexOf("if (!autoPreviewRequestKey || !savedCouponCode)");
    const autoEffectEnd = checkoutSource.indexOf("previewCoupon(savedCouponCode", autoEffectStart);
    assert.ok(autoEffectStart >= 0 && autoEffectEnd > autoEffectStart);
    assert.match(
        checkoutSource.slice(autoEffectStart, autoEffectEnd),
        /if \(resolvedAutoPreviewKeyRef\.current === autoPreviewRequestKey\)\s*\{\s*return undefined;\s*\}/,
    );
});

test("failed and aborted coupon previews clear applying state cleanly", () => {
    const autoEffectStart = checkoutSource.indexOf("if (!autoPreviewRequestKey || !savedCouponCode)");
    const autoEffectEnd = checkoutSource.indexOf("const handleApplyCoupon =", autoEffectStart);
    const autoEffectBlock = checkoutSource.slice(autoEffectStart, autoEffectEnd);

    assert.match(autoEffectBlock, /requestError\?\.name === "CanceledError"/);
    assert.match(autoEffectBlock, /requestError\?\.code === "ERR_CANCELED"/);
    assert.match(autoEffectBlock, /removeSavedCouponCode\(\);/);
    assert.match(autoEffectBlock, /setCouponError\(couponErrorMessage\(requestError\)\);/);
    assert.match(autoEffectBlock, /\.finally\(\(\) => \{\s*if \(active\)\s*\{\s*resolvedAutoPreviewKeyRef\.current = autoPreviewRequestKey;\s*setAutoCouponResolvedKey\(autoPreviewRequestKey\);\s*\}\s*\}\);/);
    assert.match(autoEffectBlock, /active = false;\s*controller\.abort\(\);/);

    const applyStart = checkoutSource.indexOf("const handleApplyCoupon = async (code) => {");
    const applyEnd = checkoutSource.indexOf("const handleRemoveCoupon =", applyStart);
    assert.match(checkoutSource.slice(applyStart, applyEnd), /finally\s*\{\s*setManualCouponApplying\(false\);\s*\}/);

    const cartProvider = h(CartContext.Provider, {
        value: {
            cart: {
                items: [{
                    id: 5,
                    product: { id: 10, name: "Oak chair", availability: "in_stock", images: [] },
                    unit_price: "5000.00",
                    quantity: 1,
                    item_subtotal: "5000.00",
                }],
                original_subtotal: "5000.00",
                product_discount_total: "0.00",
                offer_discount_total: "0.00",
                total: "5000.00",
            },
            loading: false,
            error: "",
            refreshCart() {},
        },
    }, h(CheckoutPage));
    const authProvider = h(AuthContext.Provider, {
        value: { isAuthenticated: true, user: { role: "customer" } },
    }, cartProvider);
    const markup = renderToString(h(MemoryRouter, null, authProvider));
    assert.match(markup, /Apply coupon/);
    assert.doesNotMatch(markup, /Applying…/);
});

