using NepalMediHub.Data;
using NepalMediHub.Models;
using NepalMediHub.ViewModels;
using Microsoft.EntityFrameworkCore;

namespace NepalMediHub.Services;

/// <summary>
/// EF Core implementation of the order lifecycle. All queries are LINQ-to-Entities
/// (parameterized by EF Core — safe from SQL injection). Order totals are recomputed
/// from the live product price at placement time so the client cannot tamper with them.
/// </summary>
public class OrderService : IOrderService
{
    private readonly ApplicationDbContext _db;

    public OrderService(ApplicationDbContext db) => _db = db;

    /// <summary>Flat NPR 100 delivery fee for the demo. Kept simple deliberately.</summary>
    public decimal DeliveryCharge => 100m;

    public async Task<OrderResult> CreateFromCartAsync(string userId, CheckoutViewModel delivery, string paymentMethod)
    {
        // Load the cart with items and their products.
        var cart = await _db.Carts
            .Include(c => c.Items)
                .ThenInclude(i => i.Product)
            .FirstOrDefaultAsync(c => c.UserId == userId);

        var items = cart?.Items
            .Where(i => i.Product != null && i.Product.IsActive)
            .ToList() ?? new List<CartItem>();

        if (items.Count == 0)
            return OrderResult.Fail("Your cart is empty.");

        // Re-validate quantity and stock server-side before committing the order.
        foreach (var item in items)
        {
            if (item.Quantity < 1)
                return OrderResult.Fail($"The quantity of \"{item.Product!.Name}\" is not valid. Please update your cart.");

            if (item.Quantity > item.Product!.StockQuantity)
                return OrderResult.Fail(
                    $"Not enough stock for \"{item.Product.Name}\" (only {item.Product.StockQuantity} left). Please update your cart.");
        }

        var method = NormalizeMethod(paymentMethod);

        var transactionUuid = GenerateTransactionUuid();

        // Compute totals from live prices — never from anything the client submitted.
        var subtotal = items.Sum(i => i.Product!.Price * i.Quantity);
        var total = subtotal + DeliveryCharge;

        var order = new Order
        {
            UserId = userId,
            OrderDate = DateTime.UtcNow,
            TotalAmount = total,
            OrderStatus = OrderStatus.Pending,
            PaymentStatus = PaymentStatus.Pending,
            // Delivery snapshot (Nepal-focused address fields).
            FullName = delivery.FullName,
            Phone = delivery.Phone,
            Email = delivery.Email,
            AddressLine = delivery.AddressLine,
            Province = delivery.Province,
            District = delivery.District,
            Municipality = delivery.Municipality,
            Ward = delivery.Ward,
            PostalCode = delivery.PostalCode
        };

        foreach (var item in items)
        {
            // Snapshot name + unit price so the order is stable even if the product changes later.
            order.Items.Add(new OrderItem
            {
                ProductId = item.ProductId,
                ProductName = item.Product!.Name,
                UnitPrice = item.Product.Price,
                Quantity = item.Quantity
            });
        }

        order.Payment = new Payment
        {
            Amount = total,
            Method = method,
            PaymentStatus = PaymentStatus.Pending,
            TransactionUuid = transactionUuid,
            CreatedAt = DateTime.UtcNow
        };

        // Cash on Delivery is confirmed immediately (paid in person on delivery).
        // eSewa and Khalti stay Pending until the sandbox payment is verified.
        if (method == "Cash on Delivery")
            order.OrderStatus = OrderStatus.Confirmed;

        _db.Orders.Add(order);

        // Empty the cart now that its contents have become an order.
        _db.CartItems.RemoveRange(cart!.Items);

        // Stock, order, payment row and cart are saved together or not at all.
        await using var tx = await _db.Database.BeginTransactionAsync();

        // Reserve stock with a conditional UPDATE: the database only subtracts when enough is
        // left, so two simultaneous orders cannot both take the last unit. Rows are always
        // locked in ProductId order, which avoids deadlocks between overlapping orders.
        foreach (var item in items.OrderBy(i => i.ProductId))
        {
            var reserved = await _db.Products
                .Where(p => p.ProductId == item.ProductId && p.StockQuantity >= item.Quantity)
                .ExecuteUpdateAsync(u => u.SetProperty(p => p.StockQuantity, p => p.StockQuantity - item.Quantity));

            if (reserved == 0)
                return OrderResult.Fail($"\"{item.Product!.Name}\" has just sold out or is low in stock. Please update your cart.");
        }

        try
        {
            await _db.SaveChangesAsync();
        }
        catch (DbUpdateConcurrencyException)
        {
            // The same cart was already checked out by a parallel request (e.g. a double click).
            // Leaving without committing rolls the stock reservation back.
            return OrderResult.Fail("This cart has already been checked out. Please see My orders.");
        }

        await tx.CommitAsync();
        return OrderResult.Ok(order.OrderId);
    }

    public async Task<IReadOnlyList<Order>> GetForUserAsync(string userId)
        => await _db.Orders
            .Include(o => o.Payment)
            .Where(o => o.UserId == userId)
            .OrderByDescending(o => o.OrderDate)
            .ToListAsync();

    public async Task<Order?> GetForUserAsync(string userId, int orderId)
        => await _db.Orders
            .Include(o => o.Items)
                .ThenInclude(i => i.Product)
            .Include(o => o.Payment)
            .FirstOrDefaultAsync(o => o.OrderId == orderId && o.UserId == userId);

    public async Task<Order?> GetByTransactionUuidAsync(string transactionUuid)
    {
        // Remove the attempt number: "CEHR-date-code-2" belongs to the order "CEHR-date-code".
        var orderPart = string.Join('-', transactionUuid.Split('-').Take(3));

        return await _db.Orders
            .Include(o => o.Payment)
            .FirstOrDefaultAsync(o => o.Payment != null && o.Payment.TransactionUuid == orderPart);
    }

    public async Task<string> NextEsewaUuidAsync(Payment payment)
    {
        // The transaction keeps the row locked, so two clicks at once get two different numbers.
        await using var tx = await _db.Database.BeginTransactionAsync();

        await _db.Payments
            .Where(p => p.PaymentId == payment.PaymentId)
            .ExecuteUpdateAsync(u => u.SetProperty(p => p.Attempt, p => p.Attempt + 1));

        var attempt = await _db.Payments
            .Where(p => p.PaymentId == payment.PaymentId)
            .Select(p => p.Attempt)
            .FirstAsync();

        await tx.CommitAsync();
        return EsewaUuid(payment, attempt);
    }

    public string EsewaUuid(Payment payment, int attempt) => $"{payment.TransactionUuid}-{attempt}";

    public async Task<Order?> GetByKhaltiPidxAsync(string pidx)
        => await _db.Orders
            .Include(o => o.Payment)
            .FirstOrDefaultAsync(o => o.Payment != null && o.Payment.KhaltiPidx == pidx);

    public async Task<bool> SaveKhaltiLinkAsync(Payment payment, string pidx, string url)
        // The condition on the old value means that two clicks at once cannot replace each other's link.
        => await _db.Payments
            .Where(p => p.PaymentId == payment.PaymentId && p.KhaltiPidx == payment.KhaltiPidx)
            .ExecuteUpdateAsync(u => u
                .SetProperty(p => p.KhaltiPidx, pidx)
                .SetProperty(p => p.KhaltiUrl, url)) == 1;

    public async Task<bool> MarkPaidAsync(int orderId, string? gatewayRef)
    {
        await using var tx = await _db.Database.BeginTransactionAsync();

        // Only an unpaid payment can become Successful. A repeated or parallel callback
        // matches no row, so the first reference and verification time are kept.
        var now = DateTime.UtcNow;
        var changed = await _db.Payments
            .Where(p => p.OrderId == orderId && p.PaymentStatus != PaymentStatus.Successful)
            .ExecuteUpdateAsync(u => u
                .SetProperty(p => p.PaymentStatus, PaymentStatus.Successful)
                .SetProperty(p => p.GatewayRef, gatewayRef)
                .SetProperty(p => p.VerifiedAt, now));

        if (changed == 0) return false;

        await _db.Orders
            .Where(o => o.OrderId == orderId)
            .ExecuteUpdateAsync(u => u.SetProperty(o => o.PaymentStatus, PaymentStatus.Successful));

        // A cancelled order stays cancelled: its stock has already been returned.
        await _db.Orders
            .Where(o => o.OrderId == orderId && o.OrderStatus == OrderStatus.Pending)
            .ExecuteUpdateAsync(u => u.SetProperty(o => o.OrderStatus, OrderStatus.Confirmed));

        await tx.CommitAsync();
        return true;
    }

    public async Task<bool> MarkPaymentFailedAsync(int orderId)
    {
        await using var tx = await _db.Database.BeginTransactionAsync();

        // Only a Pending payment can fail, so a late callback cannot undo a successful one.
        var changed = await _db.Payments
            .Where(p => p.OrderId == orderId && p.PaymentStatus == PaymentStatus.Pending)
            .ExecuteUpdateAsync(u => u.SetProperty(p => p.PaymentStatus, PaymentStatus.Failed));

        if (changed == 0) return false;

        await _db.Orders
            .Where(o => o.OrderId == orderId)
            .ExecuteUpdateAsync(u => u.SetProperty(o => o.PaymentStatus, PaymentStatus.Failed));

        // The order can no longer be paid, so release the stock it was holding.
        await CancelAndRestockAsync(orderId, OrderStatus.Pending);

        await tx.CommitAsync();
        return true;
    }

    public async Task<IReadOnlyList<Order>> GetAllAsync()
        => await _db.Orders
            .Include(o => o.User)
            .Include(o => o.Payment)
            .OrderByDescending(o => o.OrderDate)
            .ToListAsync();

    public async Task<Order?> GetByIdAsync(int orderId)
        => await _db.Orders
            .Include(o => o.Items)
            .Include(o => o.Payment)
            .Include(o => o.User)
            .FirstOrDefaultAsync(o => o.OrderId == orderId);

    public async Task<bool> UpdateStatusAsync(int orderId, OrderStatus status)
    {
        var current = await _db.Orders
            .Where(o => o.OrderId == orderId)
            .Select(o => (OrderStatus?)o.OrderStatus)
            .FirstOrDefaultAsync();

        // Cancelled is final: the stock has been returned, so the order cannot be reopened.
        if (current is null || current == OrderStatus.Cancelled) return false;
        if (current == status) return true;

        if (status == OrderStatus.Cancelled)
        {
            // Goods that have left the shop are not back in stock.
            if (current is OrderStatus.Shipped or OrderStatus.Delivered) return false;

            await using var tx = await _db.Database.BeginTransactionAsync();
            if (!await CancelAndRestockAsync(orderId, current.Value)) return false;
            await tx.CommitAsync();
            return true;
        }

        return await _db.Orders
            .Where(o => o.OrderId == orderId && o.OrderStatus == current)
            .ExecuteUpdateAsync(u => u.SetProperty(o => o.OrderStatus, status)) == 1;
    }

    public async Task<(bool success, string? error)> CancelOrderAsync(string userId, int orderId)
    {
        await using var tx = await _db.Database.BeginTransactionAsync();

        var order = await _db.Orders
            .Where(o => o.OrderId == orderId && o.UserId == userId)
            .Select(o => new { o.OrderStatus, o.PaymentStatus })
            .FirstOrDefaultAsync();

        if (order is null)
            return (false, "Order not found.");

        if (order.OrderStatus is not (OrderStatus.Pending or OrderStatus.Confirmed or OrderStatus.Processing))
            return (false, "This order can no longer be cancelled.");

        // There is no refund process in this system, so a paid order needs the administrator.
        if (order.PaymentStatus == PaymentStatus.Successful)
            return (false, "This order is already paid. Please contact the shop to cancel it.");

        if (!await CancelAndRestockAsync(orderId, order.OrderStatus))
            return (false, "The order has just changed. Please check its status and try again.");

        await tx.CommitAsync();
        return (true, null);
    }

    /// <summary>
    /// Cancels the order and returns its items to stock. Runs inside the caller's transaction.
    /// The status is part of the WHERE clause, so parallel cancellations restore stock only once.
    /// </summary>
    private async Task<bool> CancelAndRestockAsync(int orderId, OrderStatus expected)
    {
        var cancelled = await _db.Orders
            .Where(o => o.OrderId == orderId && o.OrderStatus == expected)
            .ExecuteUpdateAsync(u => u.SetProperty(o => o.OrderStatus, OrderStatus.Cancelled));

        if (cancelled == 0) return false;

        var items = await _db.OrderItems
            .Where(i => i.OrderId == orderId)
            .OrderBy(i => i.ProductId)
            .Select(i => new { i.ProductId, i.Quantity })
            .ToListAsync();

        foreach (var item in items)
        {
            await _db.Products
                .Where(p => p.ProductId == item.ProductId)
                .ExecuteUpdateAsync(u => u.SetProperty(p => p.StockQuantity, p => p.StockQuantity + item.Quantity));
        }

        return true;
    }

    private static string NormalizeMethod(string? method)
        => method?.ToLowerInvariant() switch
        {
            "cod" => "Cash on Delivery",
            "khalti" => "Khalti",
            _ => "eSewa"
        };

    private static string GenerateTransactionUuid()
        => $"CEHR-{DateTime.UtcNow:yyyyMMddHHmmss}-{Guid.NewGuid().ToString("N")[..8]}";
}
