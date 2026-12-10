"""URL and domain normalization.
This is the entry point of the whole system: training, the stream workers and the API all use this module to turn any input 
(a full URL or a bare domain, with or without "www", with or without a path) into the same representation.

Design decision: the unit of analysis is the hostname without "www". The cheme, port, path, query and fragment are dropped 
because in PhiUSIIL every legitimate URL is written as https://www.domain, so those parts become a shortcut that has nothing 
to do with phishing.
"""

from __future__ import annotations
import ipaddress
import re
from dataclasses import asdict, dataclass
from functools import lru_cache
from urllib.parse import urlsplit

import tldextract

# Prefixes that say nothing about the site: www, www2, www3...
_WWW_PREFIX = re.compile(r"^www\d*\.")

#A scheme such as "http://", "https://" or "ftp://".
_SCHEME = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.\-]*://")


@lru_cache(maxsize=1)
def _extractor() -> tldextract.TLDExtract:
    """Splits a hostname into subdomain, domain and public suffix.

    suffix_list_urls=() uses the Public Suffix List snapshot bundled with the library instead of downloading it: results 
    are reproducible and no network is needed. include_psl_private_domains=True treats "x.github.io" as its own registrable domain.
    """
    return tldextract.TLDExtract(
        suffix_list_urls=(),
        cache_dir=None,
        include_psl_private_domains=True,
    )


@dataclass(frozen=True)
class NormalizedURL:
    """Normalized representation of a URL or domain."""

    hostname: str            #no "www", lowercase, no port, no trailing dot
    registrable_domain: str  #the part someone registers, e.g. "banco.com.ar"
    subdomain: str           #what is left on the left, e.g. "login"
    suffix: str              #public suffix, e.g. "com.ar" or "github.io"
    is_ip: bool              #True when the host is an IP address

    def to_dict(self) -> dict:
        return asdict(self)


def _hostname_from(raw: str) -> str:
    """Extracts the hostname from a full URL or a bare domain."""

    text = raw.strip()
    if not text:
        raise ValueError("empty input")
    
    if not _SCHEME.match(text):
        # Without a scheme urlsplit treats everything as a path: add a dummy one.
        text = "http://" + text.lstrip("/")
    try:
        host = urlsplit(text).hostname  #already drops user, password and port
    except ValueError as exc:
        raise ValueError(f"invalid URL: {raw!r}") from exc
    
    if not host:
        raise ValueError(f"no hostname found in {raw!r}")
    host = host.strip(".").lower()
    try:
        # Internationalized domains (accents, ñ) to their ASCII form ("xn--...").
        host = host.encode("idna").decode("ascii")
    except UnicodeError:
        pass
    
    return host


_IPV4_CHARS = frozenset("0123456789.")


def _is_ip(host: str) -> bool:
    # Fast path: an IPv4 address has only digits and dots and an IPv6 one always has ':'.
    # Ordinary hostnames have letters: skip the parse (and the exception it raises).
    if ":" not in host and not _IPV4_CHARS.issuperset(host):
        return False
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False


def normalize(raw: str) -> NormalizedURL:
    """Turns a URL or a domain into its normalized form.

    >>> normalize("https://www.MercadoLibre.com.ar/ofertas?x=1").hostname 'mercadolibre.com.ar'
    """
    host = _hostname_from(raw)
    if _is_ip(host):
        return NormalizedURL(host, host, "", "", True)

    host = _WWW_PREFIX.sub("", host)
    parts = _extractor()(host)

    if parts.domain and parts.suffix:
        registrable = f"{parts.domain}.{parts.suffix}"
    else:
        #Unknown suffix or a name without dots: keep the whole hostname.
        registrable = host

    return NormalizedURL(host, registrable, parts.subdomain, parts.suffix, False)
