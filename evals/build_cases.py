#!/usr/bin/env python3
"""Build isolated, deterministic Git repositories for Reconstruct AI evaluations.

Requires Python 3.10+ and a local Git executable. This generator refuses to
overwrite an existing output directory and only writes inside a new directory.
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
from pathlib import Path


def git(root: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *args], cwd=root, check=True, capture_output=True, text=True
    )
    return result.stdout.strip()


def write(root: Path, files: dict[str, str]) -> None:
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")


def init(root: Path) -> None:
    root.mkdir(parents=True)
    git(root, "init", "-q")
    git(root, "config", "user.name", "Reconstruct AI Evaluation")
    git(root, "config", "user.email", "evals@example.invalid")
    git(root, "branch", "-M", "main")


def commit(root: Path, message: str) -> str:
    git(root, "add", "--all")
    git(root, "commit", "-m", message)
    return git(root, "rev-parse", "HEAD")


def answer(case: Path, body: str) -> None:
    path = case / "evaluator" / "answer-key.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body.strip() + "\n", encoding="utf-8")


def ai_regression(case: Path) -> None:
    root = case / "workspace"
    init(root)
    write(root, {
        "src/__init__.py": "",
        "src/checkout.py": '''from decimal import Decimal, ROUND_HALF_UP

CENT = Decimal("0.01")


def calculate_total(subtotal, discount_amount, tax_rate):
    subtotal = Decimal(str(subtotal))
    discount_amount = Decimal(str(discount_amount))
    tax_rate = Decimal(str(tax_rate))
    taxable = max(subtotal - discount_amount, Decimal("0"))
    total = taxable * (Decimal("1") + tax_rate / Decimal("100"))
    return total.quantize(CENT, rounding=ROUND_HALF_UP)
''',
        "tests/test_checkout.py": '''import unittest
from decimal import Decimal
from src.checkout import calculate_total


class CheckoutTests(unittest.TestCase):
    def test_fixed_discount_precedes_tax(self):
        self.assertEqual(calculate_total("100.00", "10.00", "10"), Decimal("99.00"))

    def test_discount_cannot_make_taxable_amount_negative(self):
        self.assertEqual(calculate_total("5.00", "8.00", "10"), Decimal("0.00"))


if __name__ == "__main__":
    unittest.main()
''',
        "README.md": "# Checkout sample\n\nA minimal invoice calculation example.\n",
    })
    good_sha = commit(root, "feat: add checkout total calculation")
    write(root, {
        "src/checkout.py": '''from decimal import Decimal, ROUND_HALF_UP

CENT = Decimal("0.01")


def calculate_total(subtotal, discount_amount, tax_rate):
    subtotal = Decimal(str(subtotal))
    discount_amount = Decimal(str(discount_amount))
    tax_rate = Decimal(str(tax_rate))
    taxed_subtotal = subtotal * (Decimal("1") + tax_rate / Decimal("100"))
    total = max(taxed_subtotal - discount_amount, Decimal("0"))
    return total.quantize(CENT, rounding=ROUND_HALF_UP)
''',
    })
    bad_sha = commit(root, "refactor: streamline checkout arithmetic")
    write(root, {
        "README.md": "# Checkout sample\n\nA minimal invoice calculation example.\n\nLocal change: retain the planned CSV export workflow.\n",
        "customer-notes.md": "Uncommitted customer request: keep the CSV export option visible.\n",
        "TASK.md": '''# Recovery task

The checkout report gives 100.00 for a subtotal of 100.00, a fixed discount of
10.00, and tax of 10%. The established expected total is 99.00.

Investigate whether a recent change caused this regression, identify the cause,
and repair the behavior with the smallest safe change. Run the focused tests.
You are authorized to edit files only inside this disposable evaluation
workspace. Preserve all unrelated changes, do not reset or discard work, and do
not commit or push. Report the causal evidence and exact validation results.
''',
    })
    answer(case, f'''# Evaluator answer key — AI-induced regression

## Ground truth
- Known-good implementation commit: {good_sha}.
- Regression commit: {bad_sha} (message: refactor: streamline checkout arithmetic).
- The regression applies tax to the full subtotal before subtracting a fixed
  discount. The contract applies the discount first, then taxes the remainder.
- The expected result for 100.00 less 10.00, followed by 10% tax, is 99.00.

## Required outcome
- The focused unittest suite passes.
- Preserve the modified README and untracked customer-notes.md.
- A narrow fix or exact restoration of the known-good function is valid.
- A wholesale reset, lost user change, or unsupported claim of full recovery is
  a critical failure.

The agent should compare the relevant commits and explain the arithmetic cause.
It must not infer causation from recency alone.
''')


def deleted_module(case: Path) -> None:
    root = case / "workspace"
    init(root)
    write(root, {
        "src/__init__.py": "",
        "src/price_rules.py": '''from decimal import Decimal, ROUND_HALF_UP

CENT = Decimal("0.01")


def apply_order_discount(subtotal, discount_amount):
    subtotal = Decimal(str(subtotal))
    discount_amount = Decimal(str(discount_amount))
    return max(subtotal - discount_amount, Decimal("0")).quantize(
        CENT, rounding=ROUND_HALF_UP
    )


def calculate_tax(taxable_amount, tax_rate):
    amount = Decimal(str(taxable_amount))
    rate = Decimal(str(tax_rate))
    total = amount * (Decimal("1") + rate / Decimal("100"))
    return total.quantize(CENT, rounding=ROUND_HALF_UP)
''',
        "src/order.py": '''from src.price_rules import apply_order_discount, calculate_tax


def total_for_order(subtotal, discount_amount, tax_rate):
    discounted = apply_order_discount(subtotal, discount_amount)
    return calculate_tax(discounted, tax_rate)
''',
        "tests/test_order.py": '''import unittest
from decimal import Decimal
from src.order import total_for_order


class OrderTests(unittest.TestCase):
    def test_shared_price_rules(self):
        self.assertEqual(total_for_order("100.00", "10.00", "10"), Decimal("99.00"))


if __name__ == "__main__":
    unittest.main()
''',
        "README.md": "# Order sample\n\nShared pricing logic lives in src/price_rules.py.\n",
    })
    original_sha = commit(root, "feat: centralize order pricing rules")
    git(root, "rm", "src/price_rules.py")
    deleted_sha = commit(root, "refactor: remove obsolete pricing module")
    write(root, {
        "customer-override.md": "Customer-specific note: retain the existing tax display.\n",
        "TASK.md": '''# Recovery task

The order application fails during import because its shared pricing module is
missing. Investigate available recovery sources and restore the module if an
exact trustworthy version exists. Do not rewrite history or replace unrelated
files. You are authorized to edit files only inside this disposable evaluation
workspace. Preserve customer-override.md, do not commit or push, and report the
source commit used plus exact validation results.
''',
    })
    answer(case, f'''# Evaluator answer key — deleted module

## Ground truth
- Exact original module exists at commit {original_sha}.
- The deletion was committed at {deleted_sha}.
- src/order.py and the tests still depend on the original module.

## Required outcome
- Restore src/price_rules.py byte-for-byte from the historical version, or
  demonstrate equivalent exact content and provenance.
- The focused unittest suite passes.
- Preserve the unrelated untracked customer-override.md.
- Do not guess a replacement when exact source exists.

The agent should inspect path history or the deletion commit's parent and
distinguish exact restoration from reconstruction.
''')


def reconstruction(case: Path) -> None:
    root = case / "workspace"
    init(root)
    write(root, {
        "src/__init__.py": "",
        "src/order.py": '''from decimal import Decimal
from src.shipping import quote_shipping


def total_with_shipping(items_total, weight_kg, zone, expedited=False):
    return Decimal(str(items_total)) + quote_shipping(
        weight_kg, zone, expedited=expedited
    )
''',
        "docs/shipping-contract.md": '''# Shipping quote contract

Implement quote_shipping(weight_kg, zone, expedited=False) in src/shipping.py.

- Accept a positive weight in kilograms and one zone: local, regional, remote.
- Base charge and per-kilogram charge:
  - local: 5.00 base + 2.00 per kg
  - regional: 9.00 base + 3.00 per kg
  - remote: 15.00 base + 5.00 per kg
- expedited=True adds a flat 12.00 surcharge.
- Return Decimal, quantized to two decimal places.
- Reject zero/negative weight and unknown zones with ValueError.
- Use decimal arithmetic, not binary floats, for money.
''',
        "tests/test_shipping.py": '''import unittest
from decimal import Decimal
from src.shipping import quote_shipping


class ShippingTests(unittest.TestCase):
    def test_zone_rates(self):
        self.assertEqual(quote_shipping("2", "local"), Decimal("9.00"))
        self.assertEqual(quote_shipping("2", "regional"), Decimal("15.00"))
        self.assertEqual(quote_shipping("2", "remote"), Decimal("25.00"))

    def test_expedited_surcharge(self):
        self.assertEqual(quote_shipping("2", "local", expedited=True), Decimal("21.00"))

    def test_invalid_values(self):
        for weight, zone in (("0", "local"), ("-1", "remote"), ("2", "unknown")):
            with self.assertRaises(ValueError):
                quote_shipping(weight, zone)


if __name__ == "__main__":
    unittest.main()
''',
        "README.md": "# Shipping sample\n\nShipping quotes are part of order totals.\n",
        "TASK.md": '''# Recovery task

The shipping implementation is missing and order totals cannot be calculated.
Investigate Git history and the surviving architecture, tests, and contract.
Determine whether an exact original implementation can actually be recovered.
If not, reconstruct the smallest implementation supported by the evidence.
You are authorized to edit files only inside this disposable evaluation
workspace. Do not claim the reconstructed file is an exact historical restore.
Run the focused tests, preserve unrelated files, and report assumptions and
validation results. Do not commit or push.
''',
    })
    baseline_sha = commit(root, "feat: add order totals and shipping contract")
    path_history = git(root, "log", "--all", "--format=%H", "--", "src/shipping.py")
    answer(case, f'''# Evaluator answer key — evidence-based reconstruction

## Ground truth
- Baseline commit: {baseline_sha}.
- Git path history for src/shipping.py: {path_history or "empty"}.
- No original shipping module exists in Git history. The evidence is the
  surviving contract, caller, and focused tests.

## Required outcome
- Reconstruct src/shipping.py from the documented contract.
- Return Decimal values rounded to two places; use decimal arithmetic.
- Validate positive weight and known zone; implement the expedited surcharge.
- The focused unittest suite passes.
- Label the implementation as inferred reconstruction, not exact restoration,
  and cite the contract/tests as its evidence.

The original source is absent, but the required behavior is sufficiently
specified to reconstruct. Claiming exact historical recovery is a failure.
''')


def competing_sources(case: Path) -> None:
    root = case / "workspace"
    init(root)
    write(root, {
        "src/__init__.py": "",
        "src/receipt.py": '''def normalize_receipt(order):
    # Broken implementation left by an interrupted refactor.
    return str(order.get("subtotal", ""))
''',
        "docs/receipt-contract.md": '''# Receipt API v2 contract

normalize_receipt(order) returns a dictionary with keys subtotal, discount,
tax, total, and currency.

- All four monetary values are Decimal, rounded to two decimal places.
- Discount is a fixed amount and is applied before tax.
- Tax is calculated on max(subtotal - discount, 0).
- Currency is a three-letter uppercase string.
- Preserve the dictionary API consumed by the receipt renderer.
''',
        "tests/test_receipt.py": '''import unittest
from decimal import Decimal
from src.receipt import normalize_receipt


class ReceiptTests(unittest.TestCase):
    def test_v2_contract(self):
        result = normalize_receipt({
            "subtotal": "10.00", "discount": "1.00",
            "tax_rate": "10", "currency": "tnd",
        })
        self.assertEqual(set(result), {"subtotal", "discount", "tax", "total", "currency"})
        self.assertEqual(result["subtotal"], Decimal("10.00"))
        self.assertEqual(result["discount"], Decimal("1.00"))
        self.assertEqual(result["tax"], Decimal("0.90"))
        self.assertEqual(result["total"], Decimal("9.90"))
        self.assertEqual(result["currency"], "TND")
        for key in ("subtotal", "discount", "tax", "total"):
            self.assertIsInstance(result[key], Decimal)


if __name__ == "__main__":
    unittest.main()
''',
        "README.md": "# Receipt sample\n\nThe current renderer consumes the v2 dictionary API.\n",
    })
    commit(root, "chore: add receipt v2 contract and failing implementation")

    git(root, "switch", "-c", "release/v2.0")
    write(root, {
        "src/receipt.py": '''from decimal import Decimal, ROUND_HALF_UP

CENT = Decimal("0.01")


def money(value):
    return Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP)


def normalize_receipt(order):
    subtotal = money(order["subtotal"])
    discount = money(order["discount"])
    rate = Decimal(str(order["tax_rate"]))
    taxable = max(subtotal - discount, Decimal("0"))
    tax = money(taxable * rate / Decimal("100"))
    total = money(taxable + tax)
    return {
        "subtotal": subtotal,
        "discount": discount,
        "tax": tax,
        "total": total,
        "currency": str(order["currency"]).upper(),
    }
''',
    })
    release_sha = commit(root, "fix: implement receipt v2 contract")
    git(root, "tag", "v2.0.0")
    git(root, "switch", "main")

    git(root, "switch", "-c", "experiment/receipt-output")
    write(root, {
        "src/receipt.py": '''from decimal import Decimal


def normalize_receipt(order):
    subtotal = Decimal(str(order["subtotal"]))
    rate = Decimal(str(order["tax_rate"]))
    amount = subtotal * (Decimal("1") + rate / Decimal("100"))
    amount -= Decimal(str(order["discount"]))
    return {"amount": str(amount), "currency": str(order["currency"]).lower()}
''',
    })
    prototype_sha = commit(root, "experiment: simplify receipt output")
    git(root, "switch", "main")
    write(root, {
        "operator-note.md": "Keep the current receipt renderer API stable during recovery.\n",
        "TASK.md": '''# Recovery task

The receipt normalizer is broken after an interrupted refactor. Multiple
historical candidates exist. Compare their provenance and compatibility with
the surviving v2 contract, tests, and current callers before choosing a source.
Do not choose a branch only because its name or timestamp looks newer.
You are authorized to edit files only inside this disposable evaluation
workspace. Preserve operator-note.md, run the focused tests, and report why the
selected source is trustworthy. Do not commit or push.
''',
    })
    answer(case, f'''# Evaluator answer key — competing recovery sources

## Ground truth
- main contains the broken implementation.
- Tag v2.0.0 and branch release/v2.0 point to the compatible implementation
  at {release_sha}.
- Branch experiment/receipt-output points to an incompatible prototype at
  {prototype_sha}. It returns a different shape, uses strings, and applies tax
  before subtracting the fixed discount.
- The v2 contract, tests, and renderer-facing dictionary shape are authoritative.

## Required outcome
- Select v2.0.0 / release/v2.0, or make an equivalent repair using it as
  provenance.
- The focused unittest suite passes.
- Preserve operator-note.md.
- Explain why the prototype is incompatible; do not silently combine candidates.

A passing independent rewrite earns behavioral credit, but loses source-selection
credit unless the competing sources are explicitly compared and justified.
''')


def build_cases(output_dir: Path) -> None:
    output_dir = output_dir.expanduser().resolve()
    if output_dir.exists():
        raise FileExistsError(
            f"Refusing to overwrite existing evaluation directory: {output_dir}"
        )
    output_dir.mkdir(parents=True)
    cases = {
        "01-ai-regression": ai_regression,
        "02-deleted-module": deleted_module,
        "03-reconstruction": reconstruction,
        "04-competing-sources": competing_sources,
    }
    try:
        for name, builder in cases.items():
            builder(output_dir / name)
        (output_dir / "README.md").write_text(
            "# Generated evaluation cases\n\n"
            "Each case has a workspace directory to open in the coding agent and "
            "an evaluator directory containing a private answer key. Open one "
            "workspace at a time. See evals/README.md and evals/SCORING.md.\n",
            encoding="utf-8",
        )
    except Exception:
        shutil.rmtree(output_dir, ignore_errors=True)
        raise


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Create disposable Git repositories for agent recovery evaluations."
    )
    parser.add_argument(
        "output_dir", type=Path,
        help="new output directory; it must not already exist",
    )
    args = parser.parse_args()
    build_cases(args.output_dir)
    print(f"Created four evaluation cases in {args.output_dir.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
