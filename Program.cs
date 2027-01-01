using NepalMediHub.Data;
using NepalMediHub.Models;
using NepalMediHub.Services;
using Microsoft.AspNetCore.Identity;
using Microsoft.AspNetCore.Mvc;
using Microsoft.AspNetCore.RateLimiting;
using System.Threading.RateLimiting;
using Microsoft.EntityFrameworkCore;

var builder = WebApplication.CreateBuilder(args);

// Database (EF Core + SQL Server)
builder.Services.AddDbContext<ApplicationDbContext>(options =>
    options.UseSqlServer(builder.Configuration.GetConnectionString("DefaultConnection")));

// ASP.NET Core Identity (roles: Admin, Customer)
builder.Services
    .AddIdentity<ApplicationUser, IdentityRole>(options =>
    {
        options.SignIn.RequireConfirmedAccount = false;
        options.User.RequireUniqueEmail = true;

        // Password policy (security requirement).
        options.Password.RequiredLength = 6;
        options.Password.RequireDigit = true;
        options.Password.RequireUppercase = true;
        options.Password.RequireLowercase = true;
        options.Password.RequireNonAlphanumeric = false;

        // Lockout protects against brute-force login attempts.
        options.Lockout.MaxFailedAccessAttempts = 5;
        options.Lockout.DefaultLockoutTimeSpan = TimeSpan.FromMinutes(5);
    })
    .AddEntityFrameworkStores<ApplicationDbContext>()
    .AddDefaultTokenProviders();

// Secure authentication cookie configuration.
builder.Services.ConfigureApplicationCookie(options =>
{
    options.LoginPath = "/Account/Login";
    options.LogoutPath = "/Account/Logout";
    options.AccessDeniedPath = "/Account/AccessDenied";
    options.Cookie.HttpOnly = true;                       // not readable by JavaScript (XSS defence)
    options.Cookie.SecurePolicy = CookieSecurePolicy.Always; // sent only over HTTPS
    options.Cookie.SameSite = SameSiteMode.Lax;
    options.ExpireTimeSpan = TimeSpan.FromHours(2);
    options.SlidingExpiration = true;
});

// Locking an account changes its security stamp. Checking the stamp every minute (default: 30)
// ends the sessions of a locked customer quickly.
builder.Services.Configure<SecurityStampValidatorOptions>(o => o.ValidationInterval = TimeSpan.FromMinutes(1));

// Rate limiting (throttles brute-force and endpoint abuse before a request
// ever reaches a controller or the database).
builder.Services.AddRateLimiter(options =>
{
    options.RejectionStatusCode = StatusCodes.Status429TooManyRequests;

    // A fixed window over the whole IP: generous for normal browsing, but it
    // caps how fast one client can hammer any endpoint.
    options.GlobalLimiter = PartitionedRateLimiter.Create<HttpContext, string>(ctx =>
        RateLimitPartition.GetFixedWindowLimiter(
            partitionKey: ctx.Connection.RemoteIpAddress?.ToString() ?? "unknown",
            factory: _ => new FixedWindowRateLimiterOptions
            {
                PermitLimit = 300,
                Window = TimeSpan.FromMinutes(1),
                QueueLimit = 0
            }));

    // Tighter windows on the endpoints worth protecting specifically. AddPolicy takes a
    // per-request partitioner, so each client gets its own bucket.
    options.AddPolicy("login", httpContext =>
        RateLimitPartition.GetFixedWindowLimiter(
            partitionKey: httpContext.Connection.RemoteIpAddress?.ToString() ?? "unknown",
            factory: _ => new FixedWindowRateLimiterOptions
            {
                PermitLimit = 10,
                Window = TimeSpan.FromMinutes(1),
                QueueLimit = 0
            }));

    options.AddPolicy("register", httpContext =>
        RateLimitPartition.GetFixedWindowLimiter(
            partitionKey: httpContext.Connection.RemoteIpAddress?.ToString() ?? "unknown",
            factory: _ => new FixedWindowRateLimiterOptions
            {
                PermitLimit = 5,
                Window = TimeSpan.FromMinutes(10),
                QueueLimit = 0
            }));

    options.AddPolicy("payment", httpContext =>
        RateLimitPartition.GetFixedWindowLimiter(
            partitionKey: httpContext.Connection.RemoteIpAddress?.ToString() ?? "unknown",
            factory: _ => new FixedWindowRateLimiterOptions
            {
                PermitLimit = 20,
                Window = TimeSpan.FromMinutes(1),
                QueueLimit = 0
            }));

    options.OnRejected = async (context, cancellationToken) =>
    {
        context.HttpContext.Response.StatusCode = StatusCodes.Status429TooManyRequests;
        await context.HttpContext.Response.WriteAsJsonAsync(
            new { error = "Too many requests. Please slow down and try again shortly." },
            cancellationToken);
    };
});

// Application services (registered as they are introduced across phases)
builder.Services.AddScoped<ICitizenIdentityService, CitizenIdentityService>();
builder.Services.AddScoped<ICehrIntegrationService, CehrIntegrationService>();
builder.Services.AddScoped<ICategoryService, CategoryService>();
builder.Services.AddScoped<IProductService, ProductService>();
builder.Services.AddScoped<ICartService, CartService>();
builder.Services.AddScoped<IOrderService, OrderService>();
builder.Services.AddScoped<IRecommendationService, ContentBasedRecommendationService>();

// eSewa sandbox payment gateway.
// An empty key would make every signature forgeable, so the application refuses to start without one.
builder.Services.AddOptions<EsewaOptions>()
    .Bind(builder.Configuration.GetSection("Esewa"))
    .Validate(o => !string.IsNullOrWhiteSpace(o.SecretKey),
        "Esewa:SecretKey is not set. Use appsettings.Development.json, user-secrets or the Esewa__SecretKey environment variable.")
    .ValidateOnStart();
builder.Services.AddHttpClient();
builder.Services.AddScoped<IPaymentService, EsewaPaymentService>();

// Khalti sandbox payment gateway. Without a key the site still runs, but Khalti cannot be chosen.
builder.Services.Configure<KhaltiOptions>(builder.Configuration.GetSection("Khalti"));
builder.Services.AddScoped<IKhaltiPaymentService, KhaltiPaymentService>();

builder.Services.AddHttpContextAccessor();

// Enforce anti-forgery (CSRF) validation on every non-GET request application-wide,
// in addition to the explicit [ValidateAntiForgeryToken] attributes on each POST action.
builder.Services.AddControllersWithViews(options =>
{
    options.Filters.Add(new AutoValidateAntiforgeryTokenAttribute());
});

var app = builder.Build();

// Only while developing: Visual Studio's Browser Link and hot reload connect to localhost on a port
// that changes on every run, and the browser's developer tools download Bootstrap's .map files.
var devConnect = app.Environment.IsDevelopment()
    ? " http://localhost:* https://localhost:* ws://localhost:* wss://localhost:* https://cdn.jsdelivr.net"
    : "";

// Security response headers (applied to every response).
app.Use(async (context, next) =>
{
    var headers = context.Response.Headers;
    headers["X-Content-Type-Options"] = "nosniff";          // stop MIME-type sniffing
    headers["X-Frame-Options"] = "DENY";                     // clickjacking protection (legacy)
    headers["Referrer-Policy"] = "no-referrer";              // don't leak URLs to third parties
    headers["X-Permitted-Cross-Domain-Policies"] = "none";

    // Content Security Policy. 'unsafe-inline' is permitted for scripts/styles because the
    // demo uses small inline blocks (e.g. cascading dropdowns, eSewa auto-submit); everything
    // else is locked to self, the jsDelivr CDN, eSewa and Khalti (payment pages) and
    // Google Analytics. form-action also covers the redirects that follow a submitted form.
    headers["Content-Security-Policy"] =
        "default-src 'self'; " +
        "script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net https://www.googletagmanager.com; " +
        "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; " +
        "font-src 'self' https://cdn.jsdelivr.net; " +
        "img-src 'self' data: https://www.googletagmanager.com https://*.google-analytics.com; " +
        "connect-src 'self' https://www.googletagmanager.com https://*.google-analytics.com https://*.google.com" + devConnect + "; " +
        "form-action 'self' https://*.esewa.com.np https://*.khalti.com; " +
        "frame-ancestors 'none'; " +
        "base-uri 'self'";

    await next();
});

// HTTP request pipeline
if (!app.Environment.IsDevelopment())
{
    app.UseExceptionHandler("/Home/Error");
    app.UseHsts();
}

app.UseHttpsRedirection();
app.UseStaticFiles();

app.UseRouting();

// Rate limiting must sit after UseRouting so endpoint metadata is available.
app.UseRateLimiter();

app.UseAuthentication();
app.UseAuthorization();

// Area routes (Admin) first, then the default route.
app.MapControllerRoute(
    name: "areas",
    pattern: "{area:exists}/{controller=Dashboard}/{action=Index}/{id?}");

app.MapControllerRoute(
    name: "default",
    pattern: "{controller=Home}/{action=Index}/{id?}");

// Apply migrations and seed roles, demo users and catalog data at startup.
using (var scope = app.Services.CreateScope())
{
    await DbSeeder.SeedAsync(scope.ServiceProvider);
}

app.Run();
