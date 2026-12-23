"""E19-S05 (D-89): the counter QR leaves the server as a drawing only, never as the UPI string it encodes."""

from clinic.payments.infra.qr import qr_svg

PAYLOAD = "upi://pay?pa=hospital@upi&pn=Hospital&am=800.00&tr=0193f6c2-7d1e-7000-8000-0000000000aa"


def test_the_qr_is_an_svg_document_without_the_upi_string() -> None:
    svg = qr_svg(PAYLOAD)

    assert svg.startswith("<svg")
    assert svg.rstrip().endswith("</svg>")
    assert 'xmlns="http://www.w3.org/2000/svg"' in svg
    assert "upi://" not in svg
    assert "hospital@upi" not in svg
    assert "<script" not in svg.lower()


def test_the_same_payload_draws_the_same_qr() -> None:
    assert qr_svg(PAYLOAD) == qr_svg(PAYLOAD)
