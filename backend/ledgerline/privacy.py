"""What leaves Meridian (AP_POLICY section 5, set by the Data Protection Officer).

s5.1 "Vendor bank account numbers must not be sent to external LLM providers. Masking all but the last four digits
is acceptable." Before a document goes to the provider, every account-like number (9 to 18 digits, optionally
grouped by spaces or hyphens) is replaced by X's and its last four digits. The model extracts the masked form;
code restores the real number locally, from the mapping, to compare it with the vendor master.
"""
from __future__ import annotations

import re

# 9-18 digits, optionally grouped by single spaces ("5020 0012 3456 78"). Not part of a word (GSTIN, IFSC, hash), not
# attached to an identifier by "-" or "/" (invoice numbers such as CN-2026-04417 or NPL/2627/0377: the B6 live run
# showed hyphen-grouping masked dev_014's invoice number), and not the integer part of an amount ("141600000.00").
_ACCOUNT_LIKE = re.compile(r"(?<![\w/-])(?<!\d[.,])\d(?: ?\d){8,17}(?![\w/-])(?![.,]\d)")
_MASK_CHARS = re.compile(r"[^0-9X]")


def _masked(digits: str) -> str:
    return "X" * (len(digits) - 4) + digits[-4:]


def mask_accounts(text: str) -> tuple[str, dict[str, str]]:
    """Text with account-like numbers masked, and {masked form: real digits}."""
    mapping: dict[str, str] = {}

    def substitute(match: re.Match) -> str:
        digits = re.sub(r"\D", "", match.group(0))
        mapping[_masked(digits)] = digits
        return _masked(digits)

    return _ACCOUNT_LIKE.sub(substitute, text), mapping


def unmask_account(value, mapping: dict[str, str]):
    """The real account for a masked value the model returned ("XXXXXXXXXX9999", "**********9999", "9999").
    Returns the value unchanged when it can't be matched to exactly one masked account; grounding then refuses it
    (it isn't printed in the document), so an unrecognised value goes to review instead of passing silently."""
    if value is None or not mapping:
        return value
    key = _MASK_CHARS.sub("", str(value).upper().replace("*", "X"))
    if key in mapping:
        return mapping[key]
    last4 = re.sub(r"\D", "", key)[-4:]
    if len(last4) == 4 and key.replace("X", "") == last4:
        matches = [real for masked, real in mapping.items() if masked.endswith(last4)]
        if len(matches) == 1:
            return matches[0]
    return value
