# How to set up and test eSewa and Khalti (sandbox)

No real money moves in either sandbox.

## 1. eSewa

Nothing to set up. The public test key is already in `appsettings.Development.json`.

| Test login | Value |
|---|---|
| eSewa ID | 9806800001 to 9806800005 |
| Password | Nepal@123 |
| Token / OTP | 123456 |

Guide: https://developer.esewa.com.np/pages/Epay-V2

## 2. Khalti

Each team needs its own free test key.

1. Open the sandbox sign-up page linked in https://docs.khalti.com/getting-started and create a
   **test merchant** account. The login OTP in the sandbox is `987654`.
2. In the merchant dashboard, copy the **live secret key**. In the sandbox this name still means a test key.
3. In the project folder, run this once on each computer:

   ```powershell
   dotnet user-secrets set "Khalti:SecretKey" "PASTE_YOUR_KEY_HERE"
   ```

   The key is saved outside the project. Do not write it in `appsettings.json` or send it to GitHub.
4. Start the site again. Until the key is set, Khalti is shown at checkout but cannot be chosen.

| Test login | Value |
|---|---|
| Khalti ID | 9800000000 to 9800000005 |
| MPIN | 1111 |
| OTP | 987654 |

Guide: https://docs.khalti.com/khalti-epayment/

## 3. Start the site

```powershell
dotnet run --launch-profile https
```

Open https://localhost:7080. The database gets its three new payment columns automatically.

## 4. Test by hand

Do these once with eSewa and once with Khalti, and take a screenshot of each result.

| Step | Expected result |
|---|---|
| Place an order and pay | Order is Confirmed, payment is Successful, a reference is shown |
| Place an order and cancel on the payment page | "Payment was not completed". The order is still Pending |
| Press **Try again** and pay | Order is Confirmed |

## 5. If something goes wrong

| What you see | What to do |
|---|---|
| The eSewa or Khalti page does not open at all | Open the same page in another browser or on another network. If it still fails, the sandbox is down, so try later |
| "Khalti did not accept the shop's test key" | Copy the key again. Use the key from the sandbox dashboard, not from the real Khalti dashboard |
| Khalti says the amount is too high | Test with a cheaper product. Khalti's guide says some test accounts have a limit of Rs. 200 |
| "We could not check the payment" | Open the order and press **Complete payment**. It checks first and does not charge again |

The terminal window shows Khalti's full answer when a payment cannot start.

## 6. How it works

- **eSewa:** the site signs the order and sends the browser to eSewa. eSewa sends back a signed answer,
  and the site checks the signature, the amount and the product code. Every try gets a new
  transaction id, because eSewa does not accept the same id twice.
- **Khalti:** the server asks Khalti for a payment page and sends the browser there. When the customer
  comes back, the server asks Khalti for the real status. The status in the web address is not trusted.

Code: `Controllers/PaymentController.cs`, `Services/EsewaPaymentService.cs`, `Services/KhaltiPaymentService.cs`.
