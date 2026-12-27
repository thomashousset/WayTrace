"""cloud_resource_ids: which resource, and the leaks among them."""
from __future__ import annotations

import pytest

from services.extractor import compute_highlights
from tests.category_cases import found, scan, values


def test_aws_resources_and_the_account_number():
    page = ('<script>fetch("https://a1b2c3d4e5.execute-api.eu-west-3.amazonaws.com/prod/users");</script>'
            '<img src="https://d1a2b3c4d5e6f7.cloudfront.net/x.png"><p>arn:aws:sns:eu-west-1:123456789012:alerts</p>')
    items = {i["value"]: i for i in found("cloud_resource_ids", page)}
    assert set(items) == {"aws_account:123456789012", "aws_apigateway:a1b2c3d4e5.execute-api.eu-west-3",
                          "aws_cloudfront:d1a2b3c4d5e6f7"}
    assert items["aws_apigateway:a1b2c3d4e5.execute-api.eu-west-3"]["region"] == "eu-west-3"


def test_other_clouds_and_a_tunnel():
    page = ("https://acme-api-prod.azurewebsites.net/v1 https://acme-staging.herokuapp.com/ "
            "https://f3a9-81-2-3-4.ngrok.io/hook https://europe-west1-acme-prod-123.cloudfunctions.net/sendMail")
    assert set(values("cloud_resource_ids", page)) == {
        "azure_app:acme-api-prod", "gcp_function:europe-west1-acme-prod-123", "heroku_app:acme-staging",
        "dev_tunnel:f3a9-81-2-3-4.ngrok.io"}


def test_an_account_number_and_a_tunnel_are_leaks():
    results = scan("<p>arn:aws:iam::210987654321:role/x https://acme-staging.herokuapp.com/ https://abcd.loca.lt/</p>")
    keys = {(h["key"], h["severity"]) for h in compute_highlights(results, "example.fr")}
    assert ("leak.cloud_resource_ids", "LEAK") in keys and ("pivot.cloud_resource_ids", "PIVOT") in keys
    results = scan("<p>arn:aws:iam::210987654321:role/x</p>")
    assert "leak.cloud_resource_ids" in {h["key"] for h in compute_highlights(results, "example.fr")}


def test_the_account_numbers_of_the_documentation_are_no_leak():
    results = scan("<p>arn:aws:iam::123456789012:role/x arn:aws:iam::111122223333:role/x "
                   "000000000000.dkr.ecr.us-east-1.amazonaws.com/x http://sqs.us-east-1.amazonaws.com/444455556666/q</p>")
    assert len(results["cloud_resource_ids"]) == 4
    assert "leak.cloud_resource_ids" not in {h["key"] for h in compute_highlights(results, "example.fr")}


@pytest.mark.parametrize("html", [
    "docs at azurewebsites.net and herokuapp.com; cloudfront.net is a CDN",
    "https://www.herokuapp.com/ https://docs.azurewebsites.net/",
    "<p>account 123456789012 at AWS</p>",
    "https://myapp.amazonaws.com.evil.example/",
    "<p>ngrok.io is a tunnel service</p>",
])
def test_vendor_pages_and_bare_suffixes_are_no_resource(html):
    assert values("cloud_resource_ids", html) == []
