import pytest

from bruhblock.core.authcheck import dmarc_passed

PASS = ("mx.google.com; dkim=pass header.i=@shop.com; spf=pass smtp.mailfrom=bounce.shop.com; "
        "dmarc=pass (p=REJECT sp=REJECT dis=NONE) header.from=shop.com")


@pytest.mark.parametrize("header, sender, ok", [
    (PASS, "deals@shop.com", True),
    (PASS.upper().replace("MX.GOOGLE.COM", "mx.google.com"), "deals@shop.com", True),
    (PASS.replace("dmarc=pass", "dmarc=fail"), "deals@shop.com", False),
    (PASS.replace("dmarc=pass", "dmarc=bestguesspass"), "deals@shop.com", False),
    (PASS, "deals@news.shop.com", True),  # Gmail reports the parent (organizational) domain
    (PASS.replace("header.from=shop.com", "header.from=news.shop.com"), "deals@shop.com", False),
    (PASS, "deals@evil.com", False),
    (PASS, "deals@notshop.com", False),
    (PASS.replace("header.from=shop.com", "header.from=com"), "deals@shop.com", False),
    (PASS.replace("header.from=shop.com", "header.from=co.uk"), "deals@shop.co.uk", False),
    # forwarded mail: the ARC comment says pass, Gmail's own verdict is what counts
    ("mx.google.com; arc=pass (i=1 dmarc=pass fromdomain=shop.com); dmarc=fail (p=NONE) header.from=shop.com",
     "deals@shop.com", False),
    ("mx.google.com; arc=pass (i=1 dmarc=pass fromdomain=offers.shop.com); spf=pass smtp.mailfrom=x@fwd.example; "
     "dmarc=pass (p=QUARANTINE sp=QUARANTINE dis=NONE) header.from=shop.com", "deals@offers.shop.com", True),
    (PASS.replace(" header.from=shop.com", ""), "deals@shop.com", False),  # no domain given
    ("", "deals@shop.com", False),  # untrusted header stored as ''
    ("relay.example; " + PASS[len("mx.google.com; "):], "deals@shop.com", False),  # not Gmail's
    ("mx.google.com; dkim=pass header.i=@shop.com", "deals@shop.com", False),  # no DMARC result
    ("mx.google.com;\r\n       dmarc=pass (p=NONE) header.from=shop.com", "deals@shop.com", True),
    # a comment can't smuggle in a verdict
    ("mx.google.com; dmarc=fail (dmarc=pass header.from=shop.com) header.from=shop.com", "deals@shop.com", False),
])
def test_dmarc_passed(header, sender, ok):
    assert dmarc_passed(header, sender) is ok
