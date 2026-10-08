import sys

import pytest

from services.windows_dpapi import SecretProtectionError, WindowsDpapiProtector


@pytest.mark.skipif(sys.platform != "win32", reason="Windows DPAPI is only available on Windows")
def test_windows_dpapi_round_trip_does_not_embed_plaintext():
    protector = WindowsDpapiProtector()
    plaintext = "dummy-api-key-for-dpapi-test"

    ciphertext = protector.protect(plaintext)

    assert plaintext not in ciphertext
    assert protector.unprotect(ciphertext) == plaintext


def test_windows_dpapi_rejects_invalid_base64_without_echoing_value():
    protector = WindowsDpapiProtector()
    invalid = "not valid base64!"

    with pytest.raises(SecretProtectionError) as exc_info:
        protector.unprotect(invalid)

    assert invalid not in str(exc_info.value)
