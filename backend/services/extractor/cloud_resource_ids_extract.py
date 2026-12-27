"""cloud_resource_ids: which cloud resource, not only which cloud.

``hosting`` says "AWS" or "Azure". Here is the resource: an API Gateway
(``a1b2c3d4e5.execute-api.eu-west-3.amazonaws.com``, a stable id and the
region of the data), a CloudFront distribution, an AWS account number (in an
ARN, an ECR or SQS address), an Azure app, a GCP project (Cloud Functions,
Cloud Run, App Engine), a Heroku app, a Cloudflare worker, and a developer's
tunnel (ngrok, localtunnel...) left in a published page. An account number
and a tunnel are leaks; the rest leads. Each pattern is anchored on the
provider's suffix, guarded on the left so a host is not cut, and a few
reserved names (www, docs, status...) are no customer's resource.
"""
from __future__ import annotations

import re

from .helpers import first_group, update_entity
from .registry import KEY, CategorySpec, Rule

_L = r"(?<![A-Za-z0-9.\-])"
# service -> (provider, patterns)
TABLE: dict[str, tuple[re.Pattern, ...]] = {
    "aws_account": (
        re.compile(r"\barn:aws[a-z\-]{0,20}:[a-z0-9\-]{0,40}:[a-z0-9\-]{0,30}:(\d{12}):"),
        re.compile(r"\b(\d{12})\.dkr\.ecr\.[a-z0-9\-]{4,30}\.amazonaws\.com"),
        re.compile(r"\bsqs\.[a-z0-9\-]{4,30}\.amazonaws\.com/(\d{12})/"),
    ),
    "aws_apigateway": (re.compile(_L + r"([a-z0-9]{10}\.execute-api\.[a-z0-9\-]{4,30})\.amazonaws\.com"),),
    "aws_appsync": (re.compile(_L + r"([a-z0-9]{26})\.appsync-api\.[a-z0-9\-]{4,30}\.amazonaws\.com"),),
    "aws_lambda_url": (re.compile(_L + r"([a-z0-9]{32})\.lambda-url\.[a-z0-9\-]{4,30}\.on\.aws"),),
    "aws_cloudfront": (re.compile(_L + r"(d[a-z0-9]{12,14})\.cloudfront\.net\b"),),
    "aws_elb": (re.compile(_L + r"([A-Za-z0-9\-]{1,64}-\d{6,12})\.[a-z0-9\-]{4,30}\.elb\.amazonaws\.com"),),
    "azure_app": (re.compile(_L + r"([a-z0-9][a-z0-9\-]{1,59})\.(?:scm\.)?azurewebsites\.net\b"),),
    "azure_service": (re.compile(
        _L + r"([a-z0-9][a-z0-9\-]{1,59}\.(?:azure-api\.net|azureedge\.net|azurefd\.net|database\.windows\.net"
        r"|vault\.azure\.net|servicebus\.windows\.net|azurecr\.io|search\.windows\.net))\b"),),
    "gcp_function": (re.compile(
        r"\b((?:us|europe|asia|australia|northamerica|southamerica|me|africa)-[a-z]{3,12}\d-[a-z0-9\-]{6,30})"
        r"\.cloudfunctions\.net"),),
    "gcp_run": (re.compile(_L + r"([a-z0-9][a-z0-9\-]{1,62}-[a-z0-9]{10}-[a-z]{2})\.a\.run\.app\b"),),
    "gcp_appspot": (re.compile(_L + r"([a-z][a-z0-9\-]{5,29})\.appspot\.com\b"),),
    "heroku_app": (re.compile(_L + r"([a-z][a-z0-9\-]{2,40})\.herokuapp\.com\b"),),
    "cloudflare_worker": (re.compile(_L + r"([a-z0-9\-]{1,63}\.[a-z0-9\-]{1,63})\.workers\.dev\b"),),
    "dev_tunnel": (re.compile(
        _L + r"([a-z0-9\-]{4,40}\.(?:ngrok\.io|ngrok-free\.app|ngrok\.app|loca\.lt|serveo\.net|trycloudflare\.com))\b"),),
}
_PROVIDER = {"aws": "aws", "azure": "azure", "gcp": "gcp", "heroku": "heroku", "cloudflare": "cloudflare",
             "dev": "tunnel"}
_RESERVED = frozenset({"www", "docs", "status", "dashboard", "devcenter", "help", "blog", "api", "app", "login",
                       "portal", "console", "support"})
_LEAKS = frozenset({"aws_account", "dev_tunnel"})
# The account numbers of Amazon's documentation, and the zeros of LocalStack:
# in every tutorial, and nobody's.
_DOC_ACCOUNTS = frozenset({"123456789012", "111122223333", "444455556666", "000000000000"})


def extract_cloud_resource_ids(ctx) -> None:
    store = ctx.accum["cloud_resource_ids"]
    for service, patterns in TABLE.items():
        for pattern in patterns:
            for m in pattern.finditer(ctx.raw_text):
                ident = first_group(m).lower()
                if ident.split(".", 1)[0] in _RESERVED:
                    continue
                info = {"value": f"{service}:{ident}", "provider": _PROVIDER[service.split("_", 1)[0]],
                        "service": service, "resource_id": ident}
                if service == "aws_apigateway":
                    info["region"] = ident.rsplit(".", 1)[-1]
                update_entity(store, info["value"], ctx.month, info)


CATEGORY = CategorySpec(
    name="cloud_resource_ids", level="LEAK", group="tech",
    label={"en": "Cloud resources", "fr": "Ressources cloud"},
    description={
        "en": "Identifiers of cloud resources (API Gateway, CloudFront, AWS account numbers, Azure apps, GCP "
              "projects, Heroku apps, Cloudflare workers) and developers' tunnels (ngrok, localtunnel) left in pages.",
        "fr": "Identifiants de ressources cloud (API Gateway, CloudFront, numéros de compte AWS, applications Azure, "
              "projets GCP, applications Heroku, workers Cloudflare) et tunnels de développeurs (ngrok, "
              "localtunnel) laissés dans les pages.",
    },
    fields=(("value", KEY), ("provider", ""), ("service", ""), ("resource_id", "")),
    value=("value",),
    extract=extract_cloud_resource_ids,
    rules=(
        Rule("LEAK", "{count} AWS account number(s) or developer tunnel(s)",
             "An account number scopes every AWS resource of the owner; a tunnel pointed at a developer's "
             "machine", where=lambda item: item.get("service") in _LEAKS and item.get("resource_id") not in _DOC_ACCOUNTS,
             key="leak.cloud_resource_ids"),
        Rule("PIVOT", "{count} cloud resource identifier(s)",
             "The exact resource and its region; the same id on another site is the same account",
             where=lambda item: item.get("service") not in _LEAKS, key="pivot.cloud_resource_ids"),
    ),
    other_fields="`region`",
)
