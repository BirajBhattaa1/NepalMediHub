# Exam-day demo guide

## Before the exam day

1. **Khalti key.** On the computer you will use, run `dotnet user-secrets set "Khalti:SecretKey" "YOUR_TEST_KEY"` in the project folder. Steps to get the key are in `docs/PAYMENT-SETUP.md`. eSewa needs no key.
2. **Google Analytics, at least two days early.** Realtime shows visits within minutes, but the normal reports can take a day or two to fill.
   1. Open https://analytics.google.com and choose Admin, Create, Property.
   2. In Data streams, add a Web stream and copy the Measurement ID. It starts with `G-`.
   3. Run `dotnet user-secrets set "Analytics:GoogleMeasurementId" "G-YOUR_ID"`.
   4. Restart the site and open several shop pages. Admin pages are not counted.
   5. In Google Analytics open Reports, Realtime. Turn off any ad blocker if nothing appears.
3. **One real sandbox payment with eSewa and one with Khalti.** Take a screenshot of each payment page, the log and the order. If a sandbox is down on exam day, show these.

## Where the log is

- **Visual Studio:** choose the `https` profile and press F5. The black window that opens is the log.
- **PowerShell:** run this in the project folder. It also saves the log in a file.

  ```powershell
  dotnet run --launch-profile https | Tee-Object payment-log.txt
  ```

A successful payment looks like this:

```text
PAYMENT START: order 3, Khalti, Rs. 450.00, payment id ...
PAYMENT CHECK: order 3, Khalti says Completed
PAYMENT OK: order 3, Khalti, Rs. 450.00, reference ...
```

eSewa shows PAYMENT START and PAYMENT OK. There are two more places with proof:

- **Admin page:** Orders, open the order, and show the payment status and transaction reference.
- **Database:** in Visual Studio open View, SQL Server Object Explorer, `(localdb)\MSSQLLocalDB`, Databases, `NepalMediHubDb`, Tables. Right-click `dbo.Payments` and choose View Data.

## The six demo items

Start the site and open https://localhost:7080. Use a normal window for the customer and a private window for the administrator.

| Login | Email | Password |
|---|---|---|
| Customer | customer@nepalmedihub.local | Customer@123 |
| Administrator | admin@nepalmedihub.local | Admin@123 |

### 1. Shop from home page to checkout

1. Sign in as the customer. Open Categories, Diagnostic Devices, Digital Thermometer.
2. Add it to the cart, open the cart and go to checkout.
3. Fill in the address, choose Cash on Delivery and place the order.

**Show:** the "Thank you" page with an order number.

### 2. Administrator adds a product and sees the order

1. In the private window, sign in as the administrator. Open Products and add a product with a name, SKU, price, stock and category.
2. In the customer window, search for that product.
3. In the administrator window, open Orders.

**Show:** the new product in the shop, and the customer's order in the list.

### 3. One sandbox payment, with the log

1. As the customer, order a cheap product such as Paracetamol. Choose eSewa or Khalti.
2. Pay with the test login from `docs/PAYMENT-SETUP.md`.
3. Open the log window.

**Show:** "Payment received", the PAYMENT OK line, and the same reference on the administrator's order page.

### 4. Analytics with real hits

1. Open Google Analytics, Reports, Realtime.
2. Open two or three shop pages in the other window.

**Show:** the active user and the page views. Never use made-up numbers.

### 5. Recommendations change

1. Open Digital Thermometer and scroll to "You may also like". It shows medical devices.
2. Open Paracetamol 500mg. It shows other medicines.
3. The cart page also has "Recommended for you", based on the first product in that customer's cart.

**Say:** "It is content-based. It picks products from the same category first, then the same product type."

### 6. Wrong password and attacks are blocked

| Try this | Result to show |
|---|---|
| Sign in with a wrong password once | "Invalid login attempt." Five wrong tries lock the account for five minutes, so stop at one or two |
| Search for `' OR '1'='1` | 0 products found, no database error |
| Search for `<script>alert(1)</script>` | The text is shown as plain text and no alert box opens |
| While signed in, open `/Payment/Success?data=abc` | "The payment response could not be read." No order is marked as paid. A warning in the log is normal |

**Say:** "Entity Framework sends the search text as a parameter, so it cannot change the SQL. Razor encodes the text, so the browser does not run it."

## What has been tested already

| Item | Result | What you still need to do |
|---|---|---|
| 1. Shop flow | Worked in Chrome | Run once on your computer |
| 2. Administrator | Worked in Chrome | Run once on your computer |
| 3. Payment and log | Worked with **simulated** eSewa and Khalti servers | Make one real sandbox payment with each |
| 4. Analytics | The site sends visits, checked with a **simulated** Google script | Add your own ID and check Realtime |
| 5. Recommendations | Worked in Chrome | Run once on your computer |
| 6. Login and attacks | Worked in Chrome | Run once on your computer |
