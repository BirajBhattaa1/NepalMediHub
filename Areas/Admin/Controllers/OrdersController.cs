using NepalMediHub.Models;
using NepalMediHub.Services;
using Microsoft.AspNetCore.Authorization;
using Microsoft.AspNetCore.Mvc;

namespace NepalMediHub.Areas.Admin.Controllers;

/// <summary>Admin order management: view all orders, drill into details, update status.</summary>
[Area("Admin")]
[Authorize(Roles = "Admin")]
public class OrdersController : Controller
{
    private readonly IOrderService _orders;

    public OrdersController(IOrderService orders) => _orders = orders;

    public async Task<IActionResult> Index()
    {
        var orders = await _orders.GetAllAsync();
        return View(orders);
    }

    public async Task<IActionResult> Details(int id)
    {
        var order = await _orders.GetByIdAsync(id);
        if (order is null) return NotFound();
        return View(order);
    }

    [HttpPost]
    [ValidateAntiForgeryToken]
    public async Task<IActionResult> UpdateStatus(int id, OrderStatus status)
    {
        // An unknown value binds to the default (Pending) and only shows up in ModelState.
        var ok = ModelState.IsValid && await _orders.UpdateStatusAsync(id, status);
        TempData[ok ? "Success" : "Error"] = ok
            ? $"Order #{id} status updated to {status}."
            : "Could not update the order. Cancelled orders cannot be reopened, and shipped or delivered orders cannot be cancelled.";
        return RedirectToAction(nameof(Details), new { id });
    }
}
