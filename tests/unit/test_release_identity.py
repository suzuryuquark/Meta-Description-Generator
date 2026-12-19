import re
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]

# Flutter stores client_storage under %APPDATA%\<CompanyName>\<ProductName>.
# v1.5.2 used these values; changing them makes upgrades lose all settings.
STORAGE_COMPANY_NAME = "suzuryuquark"
STORAGE_PRODUCT_NAME = "Meta Description Generator"
DISPLAY_NAME = "AI Meta Description Generator"


def _spec_value(source: str, name: str) -> str:
    match = re.search(rf'^\s*{name}="([^"]*)",$', source, re.MULTILINE)
    assert match, name
    return match.group(1)


def _ps_value(source: str, name: str) -> str:
    match = re.search(rf"^\${name} = '([^']*)'$", source, re.MULTILINE)
    assert match, name
    return match.group(1)


def test_release_spec_keeps_v152_settings_directory() -> None:
    source = (PROJECT_ROOT / "packaging" / "windows_release.spec").read_text(encoding="utf-8")

    assert _spec_value(source, "company_name") == STORAGE_COMPANY_NAME
    assert _spec_value(source, "product_name") == STORAGE_PRODUCT_NAME
    assert _spec_value(source, "file_description") == DISPLAY_NAME


def test_release_build_verifies_settings_directory_identity() -> None:
    source = (PROJECT_ROOT / "scripts" / "build_release.ps1").read_text(encoding="utf-8")

    assert _ps_value(source, "expectedCompanyName") == STORAGE_COMPANY_NAME
    assert _ps_value(source, "expectedProductName") == STORAGE_PRODUCT_NAME
    assert _ps_value(source, "expectedDisplayName") == DISPLAY_NAME
    assert "'--product-name', $expectedProductName" in source
    assert "'--company-name', $expectedCompanyName" in source
    assert "$versionInfo.ProductName -ne $expectedProductName" in source
    assert "$versionInfo.CompanyName -ne $expectedCompanyName" in source
