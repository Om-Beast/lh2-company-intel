from app.util import company_key, normalize_domain, normalize_url


def test_normalize_domain_variants():
    assert normalize_domain("https://www.Razorpay.com/careers") == "razorpay.com"
    assert normalize_domain("razorpay.com") == "razorpay.com"
    assert normalize_domain("  http://razorpay.com/  ") == "razorpay.com"
    assert normalize_domain("") is None
    assert normalize_domain("not a url") is None
    assert normalize_domain("https://www.linkedin.com/company/razorpay") is None


def test_company_key_prefers_domain_and_falls_back_to_name():
    assert company_key("Razorpay", "https://razorpay.com") == "razorpay.com"
    assert company_key("Razorpay Software Pvt Ltd", "www.razorpay.com") == "razorpay.com"
    assert company_key("Some New Startup", None) == "name:some-new-startup"


def test_normalize_url():
    assert normalize_url("acme.in/about") == "https://acme.in"
    assert normalize_url(None) is None
