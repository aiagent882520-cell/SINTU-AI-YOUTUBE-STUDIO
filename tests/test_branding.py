from pathlib import Path

from PIL import Image


ROOT = Path(__file__).resolve().parents[1]


def test_sintu_brand_assets_are_installed_in_app():
    static = ROOT / "app" / "static"
    official_logo = static / "brand" / "sintu_logo_official.png"
    icon_192 = static / "icons" / "icon-192.png"
    icon_512 = static / "icons" / "icon-512.png"
    dashboard = (static / "dashboard.html").read_text(encoding="utf-8")
    login = (static / "login.html").read_text(encoding="utf-8")

    assert official_logo.is_file()
    assert icon_192.is_file()
    assert icon_512.is_file()
    with Image.open(official_logo) as image:
        assert image.format == "PNG"
        assert image.width > 0 and image.height > 0
    with Image.open(icon_192) as image:
        assert image.format == "PNG"
        assert image.size == (192, 192)
    with Image.open(icon_512) as image:
        assert image.format == "PNG"
        assert image.size == (512, 512)

    assert "SINTU AI YOUTUBE STUDIO" in login
    assert "/static/brand/sintu_logo_official.png" in login
    assert "/static/icons/icon-192.png" in dashboard
    assert "/static/icons/favicon.ico" in dashboard
