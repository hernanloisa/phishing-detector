"""Lexical features of a normalized hostname: the input of the model.

Everything is computed from the name alone (first layer: the page is never visited). Training and the API both call this module, so the model sees the
same features in both places.

Design decisions (docs/tfi/02-modelo.md):
  - The input is a normalized hostname (core.urls), never the raw URL, so the URL format shortcut cannot come back.
  - The suffix enters only as its last label, the public TLD: "x.web.app" gives "app" and "x.firebaseapp.com" gives "com". The model judges the
    name the user picked, not the hosting platform, so it cannot learn "on Firebase -> phishing" from the suffix alone (shared hosting bias).
    For the same reason the length features leave the suffix out.
  - A brand is only suspicious outside its own domain: "paypal.com" is fine, but "paypal.com.verify-account.xyz" (brand in the subdomain) and
    "paypal-secure-login.com" (brand inside another domain) are not.
"""

from __future__ import annotations

import math
import re
from collections import Counter

import pandas as pd

from core.urls import NormalizedURL, normalize

# Brands frequently impersonated in phishing. A short, fixed list: it is versioned with the code, so every model version records which list it used.
# Long forms on purpose ("bancomacro", not "macro"): matching is by substring, and short words would also match ordinary names.
BRANDS = (
    # Global
    "paypal", "apple", "icloud", "microsoft", "office365", "outlook", "google",
    "gmail", "amazon", "netflix", "facebook", "instagram", "whatsapp", "linkedin",
    "dropbox", "docusign", "adobe", "chase", "wellsfargo", "bankofamerica", "dhl",
    "fedex", "usps", "coinbase", "binance", "metamask", "steam",
    # Argentina: banks
    "galicia", "santander", "bbva", "bancomacro", "banconacion", "bancoprovincia",
    "cuentadni", "bancociudad", "supervielle", "credicoop", "hsbc", "icbc",
    # Argentina: wallets, government, shipping
    "mercadolibre", "mercadopago", "naranjax", "uala", "brubank", "personalpay",
    "afip", "anses", "correoargentino", "andreani",
)
# A brand is on its own domain when the domain label is exactly the brand (paypal.com, google.com.ar, afip.gob.ar) or one of these official labels.
# Anything else that contains the brand is someone else's domain: paypal-secure-login.com, galicia-seguridad.xyz (combosquatting).
OFFICIAL_LABELS = {
    "google": ("googleapis", "googleusercontent", "googlevideo", "googlesyndication",
               "googletagmanager"),
    "microsoft": ("microsoftonline",),
    "outlook": ("live", "office", "office365", "microsoft"),
    "office365": ("office", "microsoft"),
    "amazon": ("amazonaws", "amazonvideo"),
    "adobe": ("adobelogin",),
    "dropbox": ("dropboxapi", "dropboxusercontent"),
    "steam": ("steampowered", "steamcommunity", "steamstatic"),
    "galicia": ("bancogalicia",),
    "bancomacro": ("macro",),
    "banconacion": ("bna",),
    "credicoop": ("bancocredicoop",),
    "cuentadni": ("bancoprovincia",),
}
# Words common in phishing hostnames. Legitimate sites use them too (login.example.com), which is why they are counts and not verdicts.
SUSPICIOUS_WORDS = (
    "login", "signin", "verify", "verification", "secure", "account", "update",
    "confirm", "support", "billing", "wallet", "auth", "recover", "unlock",
)

NUMERIC_FEATURES = [
    "name_length",
    "domain_label_length",
    "subdomain_length",
    "n_subdomains",
    "n_hyphens",
    "n_digits",
    "digit_ratio",
    "max_digit_run",
    "domain_label_entropy",
    "vowel_ratio",
    "n_suspicious_words",
    "brand_in_name",
    "brand_not_registrable",
    "is_ip",
    "is_punycode",
]
CATEGORICAL_FEATURES = ["tld"]
FEATURE_COLUMNS = NUMERIC_FEATURES + CATEGORICAL_FEATURES

_DIGIT_RUN = re.compile(r"\d+")

def entropy(text: str) -> float:
    """Shannon entropy in bits per character: high for random-looking strings."""
    if not text:
        return 0.0

    frequencies = Counter(text)
    total_chars = len(text)

    # Shannon entropy: -Σ p_i * log2(p_i)
    # where p_i = frequency_i / total_chars
    return -sum(
        (count / total_chars) * math.log2(count / total_chars)
        for count in frequencies.values()
    )


def _domain_label(normalizedURL: NormalizedURL) -> str:
    """"verify-account" for verify-account.xyz, "banco" for banco.com.ar."""
    if normalizedURL.is_ip or not normalizedURL.suffix:
        return normalizedURL.registrable_domain
    return normalizedURL.registrable_domain[: -(len(normalizedURL.suffix) + 1)]


def _own_domain(brand: str, label: str) -> bool:
    return label == brand or label in OFFICIAL_LABELS.get(brand, ())


def extract(normalizedURL: NormalizedURL) -> dict:
    """Features of one normalized hostname."""
    host = normalizedURL.hostname
    label = _domain_label(normalizedURL)

    # The name without its suffix: "login.paypal.com.verify-account" for login.paypal.com.verify-account.xyz.
    name = host[: -(len(normalizedURL.suffix) + 1)] if normalizedURL.suffix and not normalizedURL.is_ip else host
    letters = [char for char in name if char.isalpha()]
    n_digits = sum(char.isdigit() for char in name)
    brands_in_name = [brand for brand in BRANDS if brand in host]

    return {
        "name_length": len(name),
        "domain_label_length": len(label),
        "subdomain_length": len(normalizedURL.subdomain),
        "n_subdomains": len(normalizedURL.subdomain.split(".")) if normalizedURL.subdomain else 0,
        "n_hyphens": host.count("-"),
        "n_digits": n_digits,
        "digit_ratio": round(n_digits / len(name), 4) if name else 0.0,
        "max_digit_run": max((len(digit_run) for digit_run in _DIGIT_RUN.findall(name)), default=0),
        "domain_label_entropy": round(entropy(label), 4),
        "vowel_ratio": (
            round(sum(char in "aeiou" for char in letters) / len(letters), 4) if letters else 0.0
        ),
        "n_suspicious_words": sum(w in host for w in SUSPICIOUS_WORDS),
        "brand_in_name": int(bool(brands_in_name)),
        "brand_not_registrable": int(any(not _own_domain(brand, label) for brand in brands_in_name)),
        "is_ip": int(normalizedURL.is_ip),
        "is_punycode": int("xn--" in host),
        "tld": "ip" if normalizedURL.is_ip else (normalizedURL.suffix.rsplit(".", 1)[-1] if normalizedURL.suffix else "none"),
    }


def extract_one(raw: str) -> dict:
    """Features straight from a URL or domain (what the API receives)."""
    return extract(normalize(raw))


def _text(value) -> str:
    """Empty cells come back from CSV files as NaN: treat them as ""."""
    return value if isinstance(value, str) else ""


def extract_frame(dataframe: pd.DataFrame) -> pd.DataFrame:
    """Features for a dataset with the columns written by core.dataset."""
    rows = [
        extract(NormalizedURL(hostname, registrable_domain, _text(subdomain), _text(suffix), bool(ip)))
        for hostname, registrable_domain, subdomain, suffix, ip in zip(dataframe["hostname"], dataframe["registrable_domain"], dataframe["subdomain"],
                                  dataframe["suffix"], dataframe["is_ip"])
    ]
    return pd.DataFrame(rows, columns=FEATURE_COLUMNS, index=dataframe.index)
