namespace NepalMediHub.Services;

/// <summary>
/// Settings for the Khalti ePayment <b>sandbox</b>, read from the "Khalti" section.
/// Every team needs its own free test key (see docs/PAYMENT-SETUP.md), so none is shipped here.
/// Keep the key in user-secrets or the Khalti__SecretKey environment variable, never in source code.
/// </summary>
public class KhaltiOptions
{
    public string BaseUrl { get; set; } = "https://dev.khalti.com/api/v2/";
    public string SecretKey { get; set; } = string.Empty;

    /// <summary>Khalti is offered at checkout only when a key has been set.</summary>
    public bool IsConfigured => !string.IsNullOrWhiteSpace(SecretKey);
}
