# greenline Demo Repository (Orders & Delivery)

This directory contains the story for the 3-minute `greenline` demo:
- `base/` — initial orders & delivery codebase on `main`.
- `patch_a/` — clean patch: centralizes the free-delivery rule (`> 100 €`) in `dispatch/rules.py` with boundary tests.
- `patch_b/` — "green CI lies" patch: passes `pytest`, but duplicates `order.total > 100` in 3 files (`shipping.py`, `pricing.py`, `invoice.py`), omits boundary tests at `100`, includes an empty smoke test, and leaves a complex invoice branch uncovered.

To materialize a standalone git repo with `main`, `patch-a`, and `patch-b` branches:

```bash
python demo-repo/init_demo_repo.py /tmp/greenline-demo
greenline compare patch-a patch-b --repo /tmp/greenline-demo --base main
```
