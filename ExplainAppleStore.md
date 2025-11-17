# 🍏 Apple Subscriptions & Webhook Setup Guide (Frontend Developers)

This guide explains step-by-step how to set up Apple subscription credentials, generate API keys, configure `.env` variables, and work with webhooks.

---

## 1️⃣ Create an Apple Developer Account

1. Go to [Apple Developer](https://developer.apple.com/) and enroll in the **Apple Developer Program** (\$99/year).
2. Use the same Apple ID that will manage apps in **App Store Connect**.

---

## 2️⃣ App Store Connect Setup

1. Sign in to [App Store Connect](https://appstoreconnect.apple.com/).
2. Go to **Users and Access → Keys → API Keys**.
3. Create a new **App Store Connect API Key**:

   * Give it a name (e.g., `WebhookKey`).
   * Choose **Access → App Manager** role.
   * Download the `.p8` private key file (you will only see it once).

---

## 3️⃣ Get Required Credentials

From the API key page, you need:

* **Key ID** → e.g., `AB12CD34EF`
* **Issuer ID** → long UUID like `57246542-96fe-1a63-e053-0824d011072a`
* **Private Key (.p8)** → copy contents into your `.env`
* (Optional) **Shared Secret** → if using **legacy receipt validation**

---

## 4️⃣ Configure `.env`

```env
# ==============================
# APPLE SUBSCRIPTIONS SETTINGS
# ==============================

# API Key Credentials
APPLE_KEY_ID=AB12CD34EF
APPLE_ISSUER_ID=57246542-96fe-1a63-e053-0824d011072a
APPLE_PRIVATE_KEY="-----BEGIN PRIVATE KEY-----\nMIGT...==\n-----END PRIVATE KEY-----"  

# (Optional for legacy validation)
APPLE_SHARED_SECRET=your-app-specific-shared-secret  

# Subscription Products
APPLE_SUBSCRIPTION_IDS=com.myapp.premium.monthly,com.myapp.premium.yearly

# Webhook URLs
APPLE_WEBHOOK_SANDBOX=https://yourdomain.com/webhooks/apple/sandbox/
APPLE_WEBHOOK_PRODUCTION=https://yourdomain.com/webhooks/apple/production/
```

---

## 5️⃣ Configure Products in App Store Connect

1. Go to **My Apps → Your App → In-App Purchases**.
2. Add subscription products:

   * Example: `com.myapp.premium.monthly`
   * Example: `com.myapp.premium.yearly`
3. Set pricing and duration (monthly, yearly, etc.).

---

## 6️⃣ Webhook Setup

* Apple sends **Server-to-Server Notifications (S2S)** for subscription lifecycle events.
* Examples of events:

  * `DID_RENEW` → Subscription successfully renewed.
  * `DID_FAIL_TO_RENEW` → Renewal payment failed.
  * `DID_EXPIRE` → Subscription expired.
  * `DID_CHANGE_RENEWAL_STATUS` → User changed auto-renew.

👉 You must create API endpoints:

* **Sandbox URL** (testing)
* **Production URL** (live app)

---

## 7️⃣ Testing with Sandbox

* Use **TestFlight** or Sandbox Apple IDs.
* Subscribe in the sandbox app → Apple triggers webhook to your `APPLE_WEBHOOK_SANDBOX`.
* Subscription cycles are **accelerated** in sandbox (e.g., 1 month ≈ 5 minutes).

---

## 8️⃣ Example Payload (Webhook Notification v2)

```json
{
  "notificationType": "DID_RENEW",
  "subtype": "",
  "data": {
    "appAppleId": 1234567890,
    "bundleId": "com.myapp.ios",
    "originalTransactionId": "1000000123456789",
    "productId": "com.myapp.premium.monthly",
    "signedTransactionInfo": "...",
    "signedRenewalInfo": "..."
  }
}
```

---

## 9️⃣ Frontend Developer Checklist

* [ ] Have Apple Developer Account 
* [ ] App listed in App Store Connect 
* [ ] Subscription products configured 
* [ ] API Key (Key ID, Issuer ID, Private Key) 
* [ ] `.env` configured 
* [ ] Webhook endpoints set 
* [ ] Sandbox tested 

---


 Now you’re ready to integrate Apple subscriptions & webhooks with your backend!
