using NepalMediHub.Models;
using NepalMediHub.Services;
using Microsoft.Extensions.Options;
using Microsoft.AspNetCore.Authorization;
using Microsoft.AspNetCore.Identity;
using Microsoft.AspNetCore.Mvc;
using Microsoft.AspNetCore.RateLimiting;

namespace NepalMediHub.Controllers;

/// <summary>
/// Drives the eSewa and Khalti sandbox payment flows:
///   Pay      → eSewa: builds a signed form and auto-POSTs the browser to eSewa
///              Khalti: asks Khalti for a payment page and redirects the browser to it
///   Success  → eSewa redirects here; we verify the signed response and mark the order paid
///   Failure  → eSewa redirects here when the user cancels or payment fails
///   KhaltiReturn → Khalti redirects here; we ask Khalti for the real status
///
/// Only sandbox test payments are handled — no real funds move.
/// </summary>
[Authorize]
public class PaymentController : Controller
{
    private readonly IOrderService _orders;
    private readonly IPaymentService _payment;
    private readonly EsewaOptions _esewa;
    private readonly IKhaltiPaymentService _khalti;
    private readonly UserManager<ApplicationUser> _userManager;
    private readonly ILogger<PaymentController> _logger;

    public PaymentController(
        IOrderService orders,
        IPaymentService payment,
        IOptions<EsewaOptions> esewa,
        IKhaltiPaymentService khalti,
        UserManager<ApplicationUser> userManager,
        ILogger<PaymentController> logger)
    {
        _orders = orders;
        _payment = payment;
        _esewa = esewa.Value;
        _khalti = khalti;
        _userManager = userManager;
        _logger = logger;
    }

    private string UserId => _userManager.GetUserId(User)!;

    /// <summary>Sends the customer to the payment page of the gateway chosen at checkout.</summary>
    [HttpGet]
    [EnableRateLimiting("payment")]
    public async Task<IActionResult> Pay(int orderId)
    {
        // Ownership check — a user can only pay for their own order.
        var order = await _orders.GetForUserAsync(UserId, orderId);
        if (order is null) return NotFound();

        if (order.PaymentStatus == PaymentStatus.Successful)
            return RedirectToAction("Confirmation", "Orders", new { id = order.OrderId });

        // Only an order that is still waiting for payment may be sent to the gateway.
        if (order.OrderStatus != OrderStatus.Pending || order.PaymentStatus != PaymentStatus.Pending)
        {
            TempData["Error"] = "This order can no longer be paid online.";
            return RedirectToAction("Details", "Orders", new { id = order.OrderId });
        }

        if (order.Payment?.Method == "Khalti")
            return await PayWithKhaltiAsync(order);

        if (order.Payment?.Method != "eSewa")
        {
            TempData["Error"] = "This order is not set up for online payment.";
            return RedirectToAction("Details", "Orders", new { id = order.OrderId });
        }

        // The customer may have paid last time without coming back to this site. Check before asking again.
        if (order.Payment.Attempt > 0)
        {
            var lastUuid = _orders.EsewaUuid(order.Payment, order.Payment.Attempt);
            if (await _payment.GetStatusAsync(lastUuid, order.Payment.Amount) == "COMPLETE")
                return await FinishPaidAsync(order, lastUuid);
        }

        var transactionUuid = await _orders.NextEsewaUuidAsync(order.Payment);
        var successUrl = Url.Action(nameof(Success), "Payment", null, Request.Scheme)!;
        var failureUrl = Url.Action(nameof(Failure), "Payment", new { id = order.OrderId }, Request.Scheme)!;

        _logger.LogInformation("PAYMENT START: order {OrderId}, eSewa, Rs. {Amount}, transaction {Uuid}",
            order.OrderId, order.Payment.Amount, transactionUuid);

        var form = _payment.BuildForm(order, transactionUuid, successUrl, failureUrl);
        return View(form);
    }

    /// <summary>eSewa success callback. Verifies the signed payload before crediting the order.</summary>
    [HttpGet]
    [AllowAnonymous]
    public async Task<IActionResult> Success(string? data)
    {
        var result = await _payment.VerifyAsync(data ?? string.Empty);

        if (!result.SignatureValid || string.IsNullOrEmpty(result.TransactionUuid))
        {
            TempData["Error"] = result.Error ?? "We could not verify your payment.";
            return RedirectToAction("Index", "Orders");
        }

        var order = await _orders.GetByTransactionUuidAsync(result.TransactionUuid);
        if (order is null)
        {
            _logger.LogWarning("Verified eSewa payment for unknown transaction {Uuid}.", result.TransactionUuid);
            TempData["Error"] = "We verified the payment but could not match it to an order.";
            return RedirectToAction("Index", "Orders");
        }

        // A valid signature is not enough: the payload must also describe this exact order.
        if (result.TotalAmount != order.Payment!.Amount ||
            !string.Equals(result.ProductCode, _esewa.ProductCode, StringComparison.Ordinal))
        {
            _logger.LogWarning("eSewa callback for order {OrderId} does not match its amount or product code.", order.OrderId);
            TempData["Error"] = "The payment details do not match this order, so it was not marked as paid.";
            return RedirectToAction("Details", "Orders", new { id = order.OrderId });
        }

        if (result.IsComplete)
            return await FinishPaidAsync(order, result.TransactionCode);

        // Only a final "not paid" answer fails the payment. PENDING, AMBIGUOUS and any refund
        // status leave the order unchanged so that nothing is cancelled by mistake.
        if (result.Status?.ToUpperInvariant() is "CANCELED" or "NOT_FOUND")
        {
            await _orders.MarkPaymentFailedAsync(order.OrderId);
            TempData["Error"] = "The payment was not completed, so the order was cancelled and its items returned to stock.";
        }
        else
        {
            TempData["Error"] = $"The payment is not complete yet (status: {result.Status}).";
        }

        return RedirectToAction("Details", "Orders", new { id = order.OrderId });
    }

    /// <summary>
    /// Khalti sends the customer back here. The status in the address is ignored, because anyone could
    /// type it. We ask Khalti's server instead, using the payment id that we stored for the order.
    /// </summary>
    [HttpGet]
    [AllowAnonymous]
    [EnableRateLimiting("payment")]
    public async Task<IActionResult> KhaltiReturn(string? pidx)
    {
        var order = string.IsNullOrEmpty(pidx) ? null : await _orders.GetByKhaltiPidxAsync(pidx);
        if (order is null)
        {
            TempData["Error"] = "We could not match this Khalti payment to an order.";
            return RedirectToAction("Index", "Orders");
        }

        if (order.PaymentStatus == PaymentStatus.Successful)
            return RedirectToAction("Confirmation", "Orders", new { id = order.OrderId });

        var payment = await _khalti.LookupAsync(pidx!);
        _logger.LogInformation("PAYMENT CHECK: order {OrderId}, Khalti says {Status}",
            order.OrderId, payment?.Status ?? "nothing (no answer)");

        if (payment?.Status == "Completed")
            return await FinishKhaltiAsync(order, payment);

        if (payment?.Status is "User canceled" or "Expired")
            return RedirectToAction(nameof(Failure), new { id = order.OrderId });

        TempData["Error"] = payment is null
            ? "We could not check the payment with Khalti. If you have paid, open this order and choose Complete payment to check again. You will not be charged twice."
            : $"Khalti has not completed this payment yet (status: {payment.Status}).";
        return RedirectToAction("Details", "Orders", new { id = order.OrderId });
    }

    private async Task<IActionResult> PayWithKhaltiAsync(Order order)
    {
        var payment = order.Payment!;

        // An order has one open Khalti link at a time, so it cannot be paid twice by mistake.
        if (payment.KhaltiPidx is not null)
        {
            var last = await _khalti.LookupAsync(payment.KhaltiPidx);
            switch (last?.Status)
            {
                case "Completed":
                    return await FinishKhaltiAsync(order, last);
                case "Initiated":
                    return Redirect(payment.KhaltiUrl!);
                case "User canceled" or "Expired" or "Not found":
                    break;   // That link is finished, so a new one is needed.
                default:
                    TempData["Error"] = last is null
                        ? "Khalti could not be reached. Please try again in a few minutes."
                        : $"Khalti is still working on your payment (status: {last.Status}). Please check again later.";
                    return RedirectToAction("Details", "Orders", new { id = order.OrderId });
            }
        }

        var returnUrl = Url.Action(nameof(KhaltiReturn), "Payment", null, Request.Scheme)!;
        var websiteUrl = Url.Action("Index", "Home", null, Request.Scheme)!;
        var start = await _khalti.StartAsync(order, returnUrl, websiteUrl);

        if (start.PaymentUrl is null)
        {
            TempData["Error"] = start.Error;
            return RedirectToAction("Details", "Orders", new { id = order.OrderId });
        }

        _logger.LogInformation("PAYMENT START: order {OrderId}, Khalti, Rs. {Amount}, payment id {Pidx}",
            order.OrderId, payment.Amount, start.Pidx);

        // If a second click stored its link first, start again and use that one.
        return await _orders.SaveKhaltiLinkAsync(payment, start.Pidx!, start.PaymentUrl)
            ? Redirect(start.PaymentUrl)
            : RedirectToAction(nameof(Pay), new { orderId = order.OrderId });
    }

    private async Task<IActionResult> FinishKhaltiAsync(Order order, KhaltiLookup payment)
    {
        if (payment.TotalAmount == KhaltiPaymentService.ToPaisa(order.Payment!.Amount))
            return await FinishPaidAsync(order, payment.TransactionId);

        _logger.LogWarning("Khalti amount for order {OrderId} does not match the order total.", order.OrderId);
        TempData["Error"] = "The payment details do not match this order, so it was not marked as paid.";
        return RedirectToAction("Details", "Orders", new { id = order.OrderId });
    }

    /// <summary>Marks the order paid. Used by both gateways after the payment has been verified.</summary>
    private async Task<IActionResult> FinishPaidAsync(Order order, string? reference)
    {
        // Returns false for a repeated callback; the order is already paid, so nothing changes.
        var firstTime = await _orders.MarkPaidAsync(order.OrderId, reference);
        if (firstTime)
            _logger.LogInformation("PAYMENT OK: order {OrderId}, {Method}, Rs. {Amount}, reference {Reference}",
                order.OrderId, order.Payment!.Method, order.Payment.Amount, reference);

        if (order.OrderStatus == OrderStatus.Cancelled)
        {
            if (firstTime)
                _logger.LogWarning("Order {OrderId} was paid after it was cancelled; a manual refund is needed.", order.OrderId);
            TempData["Error"] = "Your payment was received, but this order had already been cancelled. Please contact the shop.";
            return RedirectToAction("Details", "Orders", new { id = order.OrderId });
        }

        TempData["Success"] = "Payment successful. Thank you!";
        return RedirectToAction("Confirmation", "Orders", new { id = order.OrderId });
    }

    /// <summary>Failure/cancel page for both gateways. We do not mutate state here (payment stays pending).</summary>
    [HttpGet]
    [AllowAnonymous]
    public IActionResult Failure(int? id)
    {
        // We intentionally avoid changing order state on an unauthenticated, unverified
        // failure callback. The order remains pending so the customer can retry.
        // The number only builds the "try again" link; Pay checks who owns the order.
        return View(id);
    }
}
