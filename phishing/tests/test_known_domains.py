"""Tests for the list of known registrable domains."""

from analysis.known_domains import known_domains


def test_known_domains_keeps_registrable_domains_only():
    names = ["host.aws.dev", "aws.dev", "www.bancogalicia.com.ar", "1.2.3.4", "no es un dominio"]
    assert known_domains(names) == {"aws.dev", "bancogalicia.com.ar"}
