#!/usr/bin/env python3
"""wf_statement: extract or redact a Wells Fargo personal checking statement PDF."""
from __future__ import annotations

import argparse
import csv
import pathlib
import re
import sys
from collections import defaultdict

# ---- regex patterns -------------------------------------------------------

DATE_RE = re.compile(r"^\s*(\d{1,2}/\d{1,2})\s+(.*)$")
AMOUNT_RE = re.compile(r"-?\$?\d{1,3}(?:,\d{3})*\.\d{2}")
CHECK_RE = re.compile(r"^\d{3,6}$")
ACCOUNT_NUMBER_RE = re.compile(r"Account\s+number:\s*(\d[\d\s-]{6,})")
STATEMENT_PERIOD_RE = re.compile(
    r"(\w+\s+\d{1,2},\s*\d{4})\s*-\s*(\w+\s+\d{1,2},\s*\d{4})"
)

SSN_RE = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
PHONE_RE = re.compile(
    r"(?:\b1[-.\s]?)?(?:\(\d{3}\)\s?|\d{3}[-.\s])\d{3}[-.\s]\d{4}\b"
)
ACCT_LABEL_RE = re.compile(r"Account\s+number:\s*([\d\s-]{6,})")
LONG_DIGITS_RE = re.compile(r"\b\d{10,}\b")

SKIP_SUBSTRINGS = (
    "Ending daily balance summary",
    "Summary of checks written",
    "Monthly service fee summary",
    "IMPORTANT ACCOUNT INFORMATION",
)

WF_NUMBER_DIGITS = {
    "18008693557", "8008693557",
    "18002255935", "8002255935",
}


# ---- CLI -----------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="wf_statement",
        description=(
            "Process a Wells Fargo personal checking statement PDF: "
            "extract transactions to CSV, or redact PII to a sanitized PDF."
        ),
    )
    parser.add_argument("--debug", action="store_true",
                        help="re-raise tracebacks on failure")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_csv = sub.add_parser("csv", help="extract transactions to CSV")
    p_csv.add_argument("input", type=pathlib.Path,
                       help="input statement PDF")
    p_csv.add_argument("-o", "--output", type=pathlib.Path,
                       help="output CSV path (default: <stem>.csv)")

    p_red = sub.add_parser("redact", help="redact PII into a sanitized PDF")
    p_red.add_argument("input", type=pathlib.Path,
                       help="input statement PDF")
    p_red.add_argument("-o", "--output", type=pathlib.Path,
                       help="output PDF path (default: <stem>.redacted.pdf)")
    p_red.add_argument(
        "--keep-wf-numbers",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="skip redaction of Wells Fargo customer service phone numbers "
             "(default: on)",
    )
    p_red.add_argument(
        "--address-rect",
        nargs=4,
        type=float,
        metavar=("X0", "Y0", "X1", "Y1"),
        default=(36.0, 90.0, 290.0, 200.0),
        help="page-1 mailing address rectangle in PDF points "
             "(default: 36 90 290 200)",
    )

    args = parser.parse_args(argv)

    if not args.input.is_file():
        parser.error(f"input file not found: {args.input}")

    try:
        if args.cmd == "csv":
            out = args.output or args.input.with_suffix(".csv")
            return run_csv(args.input, out)
        if args.cmd == "redact":
            out = (args.output
                   or args.input.with_name(args.input.stem + ".redacted.pdf"))
            return run_redact(
                args.input, out,
                keep_wf_numbers=args.keep_wf_numbers,
                address_rect=tuple(args.address_rect),
            )
    except Exception as e:
        if args.debug:
            raise
        print(f"error: {e}", file=sys.stderr)
        return 1

    return 0


# ---- CSV mode -------------------------------------------------------------


def run_csv(input_path: pathlib.Path, output_path: pathlib.Path) -> int:
    import pdfplumber

    rows: list[dict] = []
    account_number: str | None = None
    statement_period: tuple[str, str] | None = None
    state = "PRE"
    current_row: dict | None = None
    any_text = False

    with pdfplumber.open(str(input_path)) as pdf:
        for page in pdf.pages:
            page_text = page.extract_text() or ""
            if page_text.strip():
                any_text = True

            if account_number is None:
                m = ACCOUNT_NUMBER_RE.search(page_text)
                if m:
                    account_number = re.sub(r"\s+", " ", m.group(1)).strip()
            if statement_period is None:
                m = STATEMENT_PERIOD_RE.search(page_text)
                if m:
                    statement_period = (m.group(1).strip(),
                                        m.group(2).strip())

            words = page.extract_words(use_text_flow=True) or []
            words_by_top: dict[int, list[dict]] = defaultdict(list)
            for w in words:
                words_by_top[round(w["top"])].append(w)

            col_x: dict[str, float] | None = None

            for raw_line in page_text.splitlines():
                stripped = raw_line.strip()
                if not stripped:
                    continue

                if _is_header(stripped):
                    col_x = _capture_columns(words)
                    state = "ACTIVITY"
                    current_row = None
                    continue

                if state == "ACTIVITY":
                    if _is_skip(stripped):
                        state = "SKIP"
                        current_row = None
                        continue
                    row = _try_parse_row(stripped, words_by_top, col_x)
                    if row is not None:
                        rows.append(row)
                        current_row = row
                    elif current_row is not None:
                        current_row["Description"] = (
                            current_row["Description"] + " " + stripped
                        ).strip()

    if not any_text:
        print("scanned PDF, OCR not supported", file=sys.stderr)
        return 2

    with output_path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=[
            "Date", "Check Number", "Description",
            "Deposits/Credits", "Withdrawals/Debits", "Ending Daily Balance",
        ])
        writer.writeheader()
        for r in rows:
            writer.writerow(r)

    if account_number:
        print(f"Account number: {account_number}", file=sys.stderr)
    if statement_period:
        print(
            f"Statement period: {statement_period[0]} - {statement_period[1]}",
            file=sys.stderr,
        )
    if not rows:
        print("warning: no transactions parsed; wrote header-only CSV",
              file=sys.stderr)
    else:
        print(f"wrote {len(rows)} transactions to {output_path}",
              file=sys.stderr)
    return 0


def _is_header(stripped: str) -> bool:
    return (
        "Description" in stripped
        and ("Deposits" in stripped or "Credits" in stripped)
        and ("Withdrawals" in stripped or "Debits" in stripped)
    )


def _is_skip(stripped: str) -> bool:
    if stripped.startswith("Totals"):
        return True
    return any(t in stripped for t in SKIP_SUBSTRINGS)


def _capture_columns(words: list[dict]) -> dict[str, float] | None:
    """Find x0 of column header tokens. Headers may span two visual lines."""
    targets = {
        "deposits": ("Deposits", "Deposits/", "Credits"),
        "withdrawals": ("Withdrawals", "Withdrawals/", "Debits"),
        "balance": ("Ending", "Balance"),
    }
    col_x: dict[str, float] = {}
    for w in words:
        text = w["text"].strip()
        for col, names in targets.items():
            if col in col_x:
                continue
            if text in names:
                col_x[col] = w["x0"]
    return col_x or None


def _try_parse_row(line, words_by_top, col_x):
    m = DATE_RE.match(line)
    if not m:
        return None
    date = m.group(1)
    rest = m.group(2).strip()
    if not rest:
        return None

    line_words = _find_row_words(date, words_by_top)

    amounts = list(AMOUNT_RE.finditer(rest))
    desc_end = amounts[0].start() if amounts else len(rest)
    body = rest[:desc_end].strip()

    check_no = ""
    if body:
        first = body.split(maxsplit=1)
        if first and CHECK_RE.match(first[0]):
            check_no = first[0]
            body = first[1] if len(first) > 1 else ""

    deposits = ""
    withdrawals = ""
    balance = ""

    if amounts:
        balance = _normalize_amount(amounts[-1].group(0))
        for am in amounts[:-1]:
            text = am.group(0)
            value = _normalize_amount(text)
            x0 = _amount_x0(text, line_words)
            col = _classify_amount(x0, col_x)
            if col == "deposits":
                deposits = value
            elif col == "withdrawals":
                withdrawals = value
            elif text.lstrip().startswith("-"):
                withdrawals = value
            else:
                # Without column data, assume withdrawal (most common)
                withdrawals = value

    return {
        "Date": date,
        "Check Number": check_no,
        "Description": body,
        "Deposits/Credits": deposits,
        "Withdrawals/Debits": withdrawals,
        "Ending Daily Balance": balance,
    }


def _normalize_amount(text: str) -> str:
    return text.replace("$", "").replace(",", "").strip()


def _find_row_words(date: str, words_by_top) -> list[dict]:
    for ws in words_by_top.values():
        for w in ws:
            if w["text"].strip() == date:
                return ws
    return []


def _amount_x0(text: str, line_words: list[dict]) -> float | None:
    target = text.strip()
    for w in line_words:
        if w["text"].strip() == target:
            return w["x0"]
    return None


def _classify_amount(x0, col_x):
    if x0 is None or not col_x:
        return None
    name, _ = min(col_x.items(), key=lambda kv: abs(x0 - kv[1]))
    if name == "balance":
        # The balance column is reserved for the running balance (last amount),
        # not the txn amount. If a non-final amount classifies here, fall back.
        return None
    return name


# ---- redact mode ----------------------------------------------------------


def run_redact(input_path, output_path, *, keep_wf_numbers, address_rect):
    import fitz

    doc = fitz.open(str(input_path))
    try:
        for page_num, page in enumerate(doc):
            rects = []
            words = page.get_text("words")
            groups: dict[tuple[int, int], list] = defaultdict(list)
            for w in words:
                x0, y0, x1, y1, text, block, line, wno = w
                groups[(block, line)].append((wno, x0, y0, x1, y1, text))

            for ws in groups.values():
                ws.sort(key=lambda w: w[0])
                line_str_parts: list[str] = []
                spans: list[tuple[int, int, fitz.Rect]] = []
                cursor = 0
                for _, x0, y0, x1, y1, text in ws:
                    if line_str_parts:
                        line_str_parts.append(" ")
                        cursor += 1
                    start = cursor
                    line_str_parts.append(text)
                    cursor += len(text)
                    spans.append((start, cursor, fitz.Rect(x0, y0, x1, y1)))
                line_str = "".join(line_str_parts)

                for m in SSN_RE.finditer(line_str):
                    r = _span_rect(m.span(), spans)
                    if r:
                        rects.append(r)
                for m in PHONE_RE.finditer(line_str):
                    digits = re.sub(r"\D", "", m.group(0))
                    if keep_wf_numbers and digits in WF_NUMBER_DIGITS:
                        continue
                    r = _span_rect(m.span(), spans)
                    if r:
                        rects.append(r)
                for m in ACCT_LABEL_RE.finditer(line_str):
                    r = _span_rect(m.span(1), spans)
                    if r:
                        rects.append(r)
                for m in LONG_DIGITS_RE.finditer(line_str):
                    r = _span_rect(m.span(), spans)
                    if r:
                        rects.append(r)

            if page_num == 0:
                rects.append(fitz.Rect(*address_rect))

            for r in rects:
                page.add_redact_annot(r, fill=(0, 0, 0))
            page.apply_redactions()

        doc.save(str(output_path), garbage=4, deflate=True, clean=True)
    finally:
        doc.close()

    print(f"wrote redacted PDF to {output_path}", file=sys.stderr)
    return 0


def _span_rect(span, spans):
    """Map a (start, end) char span to a unioned, padded rect from word spans."""
    import fitz
    s, e = span
    rect = None
    for ws_start, ws_end, ws_rect in spans:
        if ws_start < e and ws_end > s:
            rect = ws_rect if rect is None else rect | ws_rect
    if rect is None:
        return None
    return fitz.Rect(rect.x0 - 1, rect.y0 - 1, rect.x1 + 1, rect.y1 + 1)


if __name__ == "__main__":
    sys.exit(main())
