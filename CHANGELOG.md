# Changelog

Dates are Asia/Shanghai.

## [0.2.0] - 2026-11-30
- Unapplied payments: a payments row with no invoice number (or an unknown one) but a `customer` column becomes unapplied cash for that customer. Its currency comes from a `currency` column, or from the customer's only invoice currency; if the customer has several, the row is skipped with a warning.
- The summary adds `unapplied` (negative) and `net` columns, and JSON adds `unapplied`, `net` and an `unapplied_payments` list, only when there is unapplied cash.
- `--allocate oldest` applies each customer's unapplied cash to their open invoices, oldest due date first (same currency, issued by the as-of date, credit notes untouched); `--detail` shows an `allocated` column.
- `--reminders` warns on stderr when a customer still has unapplied cash.
- Payments dated after `--as-of` are now skipped before matching, for both kinds of payment.
- New eval section: SQLite window functions recompute the allocation; 0 of 20,000 random ledgers differed (docs/EVAL.md section 4).

## [0.1.0] - 2026-11-29
- Aging per customer and currency as of any date, from an invoice CSV and a payments CSV; credit notes, partial payments, custom buckets, age from due or issue date.
- Markdown, CSV, JSON and Excel output (live formulas, one input cell); `--detail` listing.
- Reminder drafts per customer from a replaceable template.
- Checked against LibreOffice, SQLite and three CSV dialects in docs/EVAL.md.
