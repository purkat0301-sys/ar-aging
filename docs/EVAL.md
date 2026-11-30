# What was measured

Run on 2026-11-29 with `eval/run_eval.py`. Random ledgers are generated (1 to 40 invoices, up to 7 customers whose names include case variants, spreadsheet wildcards `*` `?` `~`, accents and Cyrillic; 1 to 3 currencies; credit notes; partial payments, some dated after the report date; bucket edges from `[30,60,90]` to `[1,2,3]`; age counted from the due or the issue date).
Nothing is labelled by hand: the expected values come from two other engines and from a consistency property. Only counts are printed.

## 1. LibreOffice recalculates the workbook (LibreOffice Calc 25.2.3)

The workbook is written **without cached values**, so LibreOffice has to calculate every formula (open amount, days, bucket label, and the customer-by-bucket `SUMPRODUCT` table). Each cell is compared with the Python result.

```
workbooks: 500 (seed 21); cells compared: 49228
workbooks with any cell different: 0   cells different: 0
```

## 2. SQLite recomputes the buckets from the raw rows

The same invoices and payments are loaded into an in-memory SQLite database and the bucket totals are computed with SQL (`julianday`, a correlated sub-select for payments up to the report date, a `CASE` for the bucket), in integer cents. The per-customer, per-currency, per-bucket totals must be identical.

```
ledgers: 20000 (seed 21); ledgers where the bucket totals differ from SQLite: 0
```

## 3. The same ledger in three CSV dialects

The ledger is written as ISO dates with commas, as `dd.mm.yyyy` dates with semicolons and decimal commas and different column names, and as tab-separated with a third set of column names. All three must give the same report.

```
ledgers: 1000 (seed 21); ledgers where the three dialects give different reports: 0
```

## 4. Oldest-first allocation of unapplied cash (added in 0.2.0)

Each random ledger gets up to six payments with a customer but no invoice number (random dates around the as-of date, ASCII names sometimes in capitals). The tool loads them and runs `--allocate oldest`. Independently, SQLite computes for every open invoice the running total of earlier open invoices of the same customer and currency (`sum(...) over (partition by customer, currency order by due, issue, invoice)`), and allocates `max(0, min(open, pool - running_total))`, where the pool is the customer's unapplied cash dated up to the as-of date. Every invoice's open amount and every customer's left-over cash must match in integer cents.

```
ledgers: 20000 (seed 31), 16201 with cash allocated; ledgers where open amounts or remaining unapplied cash differ from SQLite: 0
```

Seeds 1, 2 and 7 were used during development (0 differences once a name-folding mismatch in the harness itself was fixed: SQLite's `lower()` only folds ASCII letters). Seed 31 was run once for the number above. Sensitivity: ordering by issue date instead of due date was flagged in 192 of 1,000 ledgers, and allowing cash onto invoices issued after the as-of date in 34 of 1,000. Both changes were reverted. The two engines share the rule "oldest due date first, ties by issue date then invoice number", so this checks the arithmetic and filtering, not whether that rule matches your company's practice.

## Does the harness detect a wrong rule?

As a sensitivity check, one boundary in the code was changed on purpose (`days <= edge` became `days < edge`) and sections 2 and 1 were re-run. The change was then reverted.

```
ledgers: 1000 (seed 21); ledgers where the bucket totals differ from SQLite: 133
workbooks: 100 (seed 21); cells compared: 9242
workbooks with any cell different: 11   cells different: 36
```

## Caveats

- No disagreement was found by any of these checks, so they found no bugs in the aging rules; the one bug found while testing (a reminder file name starting with dots) came from a unit test. Zero disagreements is what a correct implementation gives, and also what you get when the generator and the code share the same misunderstanding.
- The bucket rule is the common convention (days past the due date; 1 to the first edge, and so on; not yet due is `Current`). Some companies count from the invoice date, month-end cut-offs, or business days. `--by issue` covers one variant; the rest is not implemented.
- The loader (CSV parsing, aliases, dates, decimal commas) is checked by the dialect test and the unit tests, not by an external oracle.
- Seeds used: 1 for development; 21 and 22 for the numbers above. No batch was used to fix a rule, because none disagreed.
