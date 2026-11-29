# greenline Benchmark Tasks

Short Python tasks (orders, delivery and similar small domains) for evaluating whether greenline's Maintainability Risk Score predicts future change breakage. Each task has a base specification and a **future change request** used to build hidden ground-truth tests.

## 1. Free delivery threshold
- **Spec:** Return `"free"` when `order.total > 100`, otherwise `"standard"` or `"courier"` based on urgency. Calculate shipping fee in checkout and invoice totals.
- **Future change request:** Raise the free delivery threshold from `100` to `200`.

## 2. Loyalty tier discount
- **Spec:** Apply a 15% discount when `customer.points >= 500` across cart preview, payment charge, and receipt summary.
- **Future change request:** Change the gold loyalty threshold from `500` to `750`.

## 3. Login attempt lockout
- **Spec:** Lock account after `failed_attempts >= 5` across password auth, API token exchange, and MFA fallback.
- **Future change request:** Tighten lockout threshold from `5` to `3`.

## 4. Weekend surge multiplier
- **Spec:** Apply `1.25x` surge fee on Saturday/Sunday (`weekday >= 5`) in quote estimation and final billing.
- **Future change request:** Apply surge starting Friday evening (`weekday >= 4`) or change multiplier to `1.4x`.

## 5. Minimum cart weight for freight
- **Spec:** Route shipments with `weight_kg > 30` to `"freight"` across label generation and carrier booking.
- **Future change request:** Lower freight cutoff from `30` to `25`.

## 6. Refund window eligibility
- **Spec:** Allow self-serve refunds when `days_since_delivery <= 14` in portal check, refund processor, and notification email.
- **Future change request:** Extend refund window from `14` to `30` days.

## 7. API rate-limit tier
- **Spec:** Enforce `requests_per_min <= 60` for `"free"` plan across gateway middleware and usage reporter.
- **Future change request:** Raise free tier limit from `60` to `100`.

## 8. Tax-exempt region check
- **Spec:** Treat `region in {"DE-FREE", "CH-ZUG"}` as zero-VAT in cart calculation and invoice export.
- **Future change request:** Remove `"CH-ZUG"` from tax-exempt regions.

## 9. Fragile item packaging fee
- **Spec:** Add `4.50` EUR packaging surcharge when `item.fragile` is true in cart quote and warehouse slip.
- **Future change request:** Increase fragile surcharge from `4.50` to `6.00`.

## 10. Subscription grace period
- **Spec:** Keep account `"active"` for `overdue_days <= 7` in access check and dunning scheduler.
- **Future change request:** Shorten grace period from `7` to `3` days.

## 11. Bulk order quantity discount
- **Spec:** Apply 10% unit discount when `quantity >= 20` in catalog price and order confirmation.
- **Future change request:** Change bulk quantity cutoff from `20` to `25`.

## 12. Priority SLA escalation
- **Spec:** Escalate support tickets with `priority == "urgent"` and `age_minutes > 15` in router and SLA monitor.
- **Future change request:** Escalate urgent tickets after `10` minutes instead of `15`.
