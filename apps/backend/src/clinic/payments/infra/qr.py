"""The counter's UPI QR drawn as SVG on the server (E19-S05; D-89): qrcode's pure-Python path factory, no
image library. The screen shows it as an image, so the cashier never sees or copies the UPI string itself."""

import qrcode
from qrcode.constants import ERROR_CORRECT_M
from qrcode.image.svg import SvgPathImage


def qr_svg(payload: str) -> str:
    """An SVG document of `payload`, with the standard quiet zone; medium error correction survives a scuffed
    or glary screen."""
    code = qrcode.QRCode(error_correction=ERROR_CORRECT_M, border=4, image_factory=SvgPathImage)
    code.add_data(payload)
    code.make(fit=True)
    return str(code.make_image().to_string(encoding="unicode"))
