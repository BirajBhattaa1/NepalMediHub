using System.Net;
using System.Net.Http.Json;
using System.Text.Json;
using Microsoft.Extensions.Options;
using NepalMediHub.Models;

namespace NepalMediHub.Services;

/// <summary>A new Khalti payment link, or an error message when Khalti did not create one.</summary>
public record KhaltiStart(string? Pidx, string? PaymentUrl, string? Error);

/// <summary>Khalti's own answer about a payment. The amount is in paisa (Rs. 1 = 100 paisa).</summary>
public record KhaltiLookup(string Status, long TotalAmount, string? TransactionId);

public interface IKhaltiPaymentService
{
    /// <summary>Asks Khalti for a payment page for this order.</summary>
    Task<KhaltiStart> StartAsync(Order order, string returnUrl, string websiteUrl);

    /// <summary>Asks Khalti for the real status of a payment. Returns null if there is no usable answer.</summary>
    Task<KhaltiLookup?> LookupAsync(string pidx);
}

/// <summary>
/// Khalti ePayment sandbox, following https://docs.khalti.com/khalti-epayment/
///   1. StartAsync  : POST epayment/initiate/ gives a payment id (pidx) and a payment page address.
///   2. The customer pays on Khalti's page and is sent back to our return address.
///   3. LookupAsync : POST epayment/lookup/ gives the real status. Only this answer is trusted,
///                    because anyone can type a return address with status=Completed.
/// </summary>
public class KhaltiPaymentService : IKhaltiPaymentService
{
    private readonly KhaltiOptions _options;
    private readonly IHttpClientFactory _httpClientFactory;
    private readonly ILogger<KhaltiPaymentService> _logger;

    public KhaltiPaymentService(
        IOptions<KhaltiOptions> options,
        IHttpClientFactory httpClientFactory,
        ILogger<KhaltiPaymentService> logger)
    {
        _options = options.Value;
        _httpClientFactory = httpClientFactory;
        _logger = logger;
    }

    /// <summary>Khalti works in paisa: Rs. 1,350.00 is sent as 135000.</summary>
    public static long ToPaisa(decimal rupees) => (long)Math.Round(rupees * 100m, MidpointRounding.AwayFromZero);

    public async Task<KhaltiStart> StartAsync(Order order, string returnUrl, string websiteUrl)
    {
        var (code, body) = await PostAsync("epayment/initiate/", new
        {
            return_url = returnUrl,
            website_url = websiteUrl,
            amount = ToPaisa(order.Payment!.Amount),
            purchase_order_id = order.Payment.TransactionUuid,
            purchase_order_name = $"Nepal MediHub order {order.OrderId}"
        });

        var pidx = Text(body, "pidx");
        var url = Text(body, "payment_url");
        if (code == HttpStatusCode.OK && pidx is not null && url is not null)
            return new KhaltiStart(pidx, url, null);

        // The full answer goes to the log, so that a setup mistake is easy to find.
        _logger.LogWarning("Khalti did not start a payment for order {OrderId}: HTTP {Code} {Body}",
            order.OrderId, (int?)code, body?.GetRawText());

        return new KhaltiStart(null, null, code switch
        {
            null => "Khalti could not be reached. Please try again in a few minutes.",
            HttpStatusCode.Unauthorized => "Khalti did not accept the shop's test key. Please contact the shop.",
            _ => "Khalti could not start this payment. Please try again."
        });
    }

    public async Task<KhaltiLookup?> LookupAsync(string pidx)
    {
        // Expired and cancelled payments come back as HTTP 400 with a normal body, so read the body first.
        var (code, body) = await PostAsync("epayment/lookup/", new { pidx });

        if (code == HttpStatusCode.NotFound)
            return new KhaltiLookup("Not found", 0, null);

        var status = Text(body, "status");
        if (status is null || Text(body, "pidx") != pidx)
        {
            _logger.LogWarning("Khalti lookup gave no usable answer: HTTP {Code} {Body}", (int?)code, body?.GetRawText());
            return null;
        }

        var amount = body!.Value.TryGetProperty("total_amount", out var a) && a.TryGetInt64(out var paisa) ? paisa : 0;
        return new KhaltiLookup(status, amount, Text(body, "transaction_id"));
    }

    private async Task<(HttpStatusCode? Code, JsonElement? Body)> PostAsync(string path, object data)
    {
        try
        {
            var client = _httpClientFactory.CreateClient();
            client.Timeout = TimeSpan.FromSeconds(15);

            using var request = new HttpRequestMessage(HttpMethod.Post, _options.BaseUrl.TrimEnd('/') + "/" + path)
            {
                Content = JsonContent.Create(data)
            };
            request.Headers.TryAddWithoutValidation("Authorization", "Key " + _options.SecretKey.Trim());

            using var response = await client.SendAsync(request);
            var text = await response.Content.ReadAsStringAsync();

            try { return (response.StatusCode, JsonSerializer.Deserialize<JsonElement>(text)); }
            catch (JsonException) { return (response.StatusCode, null); }
        }
        catch (Exception ex) when (ex is HttpRequestException or TaskCanceledException)
        {
            _logger.LogWarning(ex, "Khalti could not be reached.");
            return (null, null);
        }
    }

    private static string? Text(JsonElement? body, string name) =>
        body is { ValueKind: JsonValueKind.Object } b && b.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.String
            ? v.GetString()
            : null;
}
