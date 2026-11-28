"""Publish/revoke an owner-approved Automotive load range using authenticated HTTP.

No database password, SQL, model call, warehouse write or automatic retry. The
operator must verify continuous all-region coverage BEFORE using approve.
"""

import argparse
import getpass
import json
from http.cookiejar import CookieJar
from urllib import error, request

from chat_acceptance import NoRedirect, validate_url


def run(args):
    base = validate_url(args.base_url)
    jar = CookieJar()
    opener = request.build_opener(request.HTTPCookieProcessor(jar), NoRedirect())

    def call(method, path, body=None):
        csrf = next((c.value for c in jar if c.name == "nql_csrf"), "")
        req = request.Request(
            base + path, method=method,
            data=json.dumps(body).encode() if body is not None else None,
            headers={"Content-Type": "application/json", "X-Industry": "automotive",
                     args.csrf_header: csrf},
        )
        with opener.open(req, timeout=30) as response:
            return json.load(response)

    call("POST", "/api/v1/auth/login", {
        "username": args.username,
        "password": getpass.getpass("Application login password (not saved): "),
    })
    method = {"status": "GET", "approve": "PUT", "revoke": "DELETE"}[args.command]
    body = None
    if args.command == "approve":
        body = {
            "start": args.start, "endExclusive": args.end_exclusive,
            "evidenceRef": args.evidence_ref, "validForHours": args.hours,
            "confirmAllRegions": True,
        }
    result = call(method, "/api/v1/admin/chat/load-completeness", body)
    certificate = result.get("certificate") or {}
    print(json.dumps({
        "active": result["active"],
        **{k: certificate[k] for k in (
            "start", "end_exclusive", "revision", "expires_at", "revoked"
        ) if k in certificate},
    }, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("status", "approve", "revoke"))
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--username", required=True)
    parser.add_argument("--start")
    parser.add_argument("--end-exclusive")
    parser.add_argument("--evidence-ref")
    parser.add_argument("--hours", type=int, default=24)
    parser.add_argument("--confirm-all-regions", action="store_true")
    parser.add_argument("--csrf-header", default="X-CSRF-Token")
    args = parser.parse_args()
    if args.command == "approve" and not all((
        args.start, args.end_exclusive, args.evidence_ref, args.confirm_all_regions,
    )):
        parser.error("Approval needs a verified range, evidence reference and --confirm-all-regions.")
    if not 1 <= args.hours <= 168:
        parser.error("Use an approval lifetime between 1 and 168 hours.")
    try:
        run(args)
    except error.HTTPError as exc:
        parser.exit(1, f"API rejected the request (HTTP {exc.code}). Check login/admin permissions, CSRF, dates and evidence. No approval was assumed.\n")
    except (error.URLError, OSError, ValueError, KeyError):
        parser.exit(1, "Request could not complete. Check API availability, URL and inputs. No automatic retry or approval was performed.\n")


if __name__ == "__main__":
    main()
