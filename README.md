# wf_statement

A single-file Python CLI for processing Wells Fargo personal checking
statement PDFs. Two modes:

- `csv` — extract the transaction history into a spreadsheet-friendly CSV.
- `redact` — produce a sanitized PDF with PII (account number, name/address,
  phones, SSNs) **truly removed** from the underlying text stream, not just
  visually covered.

## Install

```sh
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## Usage

```sh
# Extract transactions to CSV (default output: <stem>.csv next to input)
python wf_statement.py csv path/to/statement.pdf
python wf_statement.py csv path/to/statement.pdf -o /tmp/out.csv

# Redact PII (default output: <stem>.redacted.pdf next to input)
python wf_statement.py redact path/to/statement.pdf
python wf_statement.py redact path/to/statement.pdf -o /tmp/redacted.pdf

# Override the address rectangle (PDF points: x0 y0 x1 y1) on page 1
python wf_statement.py redact statement.pdf --address-rect 36 90 290 200

# Also redact Wells Fargo customer service numbers
python wf_statement.py redact statement.pdf --no-keep-wf-numbers

# Show full tracebacks instead of one-line errors
python wf_statement.py csv statement.pdf --debug
```

CSV columns (exact order):

```
Date,Check Number,Description,Deposits/Credits,Withdrawals/Debits,Ending Daily Balance
```

## Caveats

- Tested only on the **personal checking** layout. Business, savings, and
  older statement formats may parse incorrectly or not at all.
- The mailing-address redaction uses a **fixed rectangle heuristic** on
  page 1 (default `36 90 290 200`). Always visually verify the redacted PDF
  before sharing. Use `--address-rect` if the layout shifts.
- The CSV `Date` column is kept as `M/D` (no year). Statement periods that
  cross a year boundary (Dec → Jan) make automated year inference ambiguous;
  add the year manually in your spreadsheet if needed.
- Scanned (image-only) statements are not supported. OCR is out of scope.
- **Don't commit sample PDFs or output CSVs.** `.gitignore` enforces this.

## Verification

After redacting, confirm PII is actually gone (not just covered):

```sh
pdftotext /tmp/redacted.pdf - | grep -i "<original account #>"
# should return nothing
```

Try select-copy from a redacted region in a PDF viewer — clipboard should
be empty.
