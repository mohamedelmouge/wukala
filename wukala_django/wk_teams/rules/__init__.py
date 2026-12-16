"""The rules a program's parts must follow (M132 auth, M134 the rest).

These are rules, not code: what has to be true of the password storage, the
session, the login, the logout, the access checks, the reset flow, the error
handling, and (M134) of file uploads, payments, APIs and reports - and how
each one is verified. There is nothing here to copy
into a project; the agents get the rules for the stage they are in and
implement them with their own structure for their own stack.

`checks.py` holds the mechanical half: pattern checks in staticgate that flag
a generated file which breaks a rule, so a rule is not only text in a prompt.

Used by the pipeline (design/build/review/qa) and by `wukala rules`.
"""
from __future__ import annotations

import functools
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from .vendored import COPY_TRIGGERS, EXTRACT_TRIGGERS, UI_TRIGGERS


@dataclass(frozen=True)
class Rule:
    id: str
    area: str
    text: str                      # what must be true
    why: str                       # what goes wrong when it is not
    verify: str                    # how a person or a test confirms it
    stages: Tuple[str, ...] = ("design", "build", "review", "qa")
    notes: Dict[str, str] = field(default_factory=dict)


ALL = ("design", "build", "review", "qa")
BUILD = ("build", "review")

RULES: Tuple[Rule, ...] = (
    Rule(
        "auth.password.hash", "Password",
        "Store only a slow, salted hash from the framework's own hasher "
        "(Argon2id, PBKDF2, bcrypt or scrypt). Never MD5, SHA-1, bare SHA-256, "
        "and never reversible encryption.",
        "a leaked database must not hand out working passwords",
        "the code has no hashlib.md5/sha1 on a password and every hash comes from the hasher API",
        BUILD,
        {
            "django": "set_password/check_password and PASSWORD_HASHERS with Argon2 first",
            "flask": "werkzeug generate_password_hash/check_password_hash, method scrypt or pbkdf2",
            "fastapi": "argon2 (passlib or argon2-cffi) or hashlib.scrypt with a per-user salt; store algorithm, salt and params beside the hash",
            "python": "argon2-cffi or hashlib.scrypt with a per-user salt",
        },
    ),
    Rule(
        "auth.password.never_plain", "Password",
        "The plain password exists only inside the request: never stored, "
        "logged, put in a session or cookie, put in a URL, or echoed back into "
        "a form.",
        "any copy of it outlives the request and leaks through logs or backups",
        "search the password variable in log calls, session/cookie writes and response bodies",
        BUILD,
    ),
    Rule(
        "auth.password.verify_api", "Password",
        "Compare only through the hasher's verify function (constant time). "
        "Never compare with == or != against a stored password field.",
        "a byte-by-byte comparison leaks the password through timing",
        "no comparison against a stored password attribute anywhere",
        BUILD,
    ),
    Rule(
        "auth.password.length", "Password",
        "Minimum 10 characters and no maximum below 128; accept spaces and any "
        "characters; no composition rules and no forced periodic rotation.",
        "composition rules push people into predictable patterns like Season2026!",
        "the validator rejects a 9-character password and accepts a 40-character passphrase",
        BUILD,
    ),
    Rule(
        "auth.password.rehash", "Password",
        "Rehash on successful login when the stored hash's algorithm or cost is "
        "outdated.",
        "old weak hashes stay weak forever because nobody logs in through them again",
        "the login path upgrades an outdated hash",
        BUILD,
    ),
    Rule(
        "auth.session.id", "Session",
        "Session identifiers come from a CSPRNG with at least 128 bits of "
        "entropy and carry no user data themselves.",
        "a guessable or readable id is a login without a password",
        "ids look random and are long; nothing decodable in the value",
        ALL,
    ),
    Rule(
        "auth.session.store", "Session",
        "Session state lives server-side (database or cache) or in a signed and "
        "encrypted cookie. The client must not be able to read or edit it.",
        "a client-editable session is a client-editable identity",
        "decode the cookie: no readable role or user id, and a tampered cookie is rejected",
        ("design", "build", "review"),
    ),
    Rule(
        "auth.session.cookie_flags", "Session",
        "The session cookie is HttpOnly, Secure, SameSite=Lax (Strict for "
        "admin), Path=/, with no Domain. Never SameSite=None without Secure.",
        "without HttpOnly a script reads it; without SameSite another site rides it",
        "the Set-Cookie header shows all three flags",
        ("design", "build", "review"),
        {
            "django": "SESSION_COOKIE_HTTPONLY, SESSION_COOKIE_SECURE, SESSION_COOKIE_SAMESITE in settings",
            "flask": "SESSION_COOKIE_HTTPONLY, SESSION_COOKIE_SECURE, SESSION_COOKIE_SAMESITE in app config",
            "fastapi": "set the cookie with httponly=True, secure=True, samesite='lax'",
        },
    ),
    Rule(
        "auth.session.rotate", "Session",
        "Issue a new session id on login and on any privilege change; the "
        "pre-login id stops working (session fixation).",
        "an id planted before login becomes the logged-in id",
        "the cookie value before and after login differ, and the old one is rejected",
        ("design", "build", "review"),
    ),
    Rule(
        "auth.session.timeouts", "Session",
        "An idle timeout (around 30 minutes) and an absolute lifetime (around "
        "12 hours). Expiry is enforced on the server when the session is read, "
        "not only by the cookie's Max-Age.",
        "a stolen cookie stays valid forever, and a client can keep its own copy alive",
        "an expired session row is refused even when the cookie is replayed",
        ("design", "build", "review"),
    ),
    Rule(
        "auth.session.minimal", "Session",
        "The session holds only what it needs: user id, CSRF token, flash "
        "data. No password, no trusted role list from the client, no tokens for "
        "other services.",
        "everything in there becomes a target and a stale copy of the truth",
        "list the session keys in the code; nothing sensitive among them",
        BUILD,
    ),
    Rule(
        "auth.login.single_response", "Login",
        "Unknown user and wrong password return the same status, the same "
        "message and comparable timing. The response never says which one was "
        "wrong.",
        "different answers tell an attacker which accounts exist",
        "both cases compared byte for byte, and the timings are close",
        ALL,
    ),
    Rule(
        "auth.login.throttle", "Login",
        "Limit failed attempts per account and per client address (for example "
        "5 in 15 minutes), server-side and persistent across restarts. The "
        "limit is checked before the password and does not reveal whether the "
        "account exists.",
        "unlimited guesses turn a weak password into a matter of time",
        "the sixth failed attempt is refused with 429 or a lockout",
        ("design", "build", "review"),
    ),
    Rule(
        "auth.login.post_only", "Login",
        "Credentials travel only in a POST body over HTTPS: never in the URL, "
        "the query string or a GET form.",
        "URLs land in logs, proxies and browser history",
        "the login route rejects GET with credentials and the URL never carries them",
        BUILD,
    ),
    Rule(
        "auth.login.csrf", "Login",
        "The login form carries a CSRF token tied to the pre-login session, and "
        "a POST without a valid token is rejected.",
        "another site can log the visitor into an account it controls",
        "a POST without the token returns 400/403",
        BUILD,
        {
            "django": "{% csrf_token %} in the form and CsrfViewMiddleware on",
            "flask": "a session-bound token compared with hmac.compare_digest on every POST",
            "fastapi": "a CSRF token cookie plus header double-submit, or a session-bound token checked before the body",
        },
    ),
    Rule(
        "auth.login.safe_next", "Login",
        "After success, redirect only to a fixed internal path or to a next "
        "value validated as a same-origin relative path. Never to a URL taken "
        "from the request without validation.",
        "an open redirect is a phishing page that starts on your own domain",
        "next=https://evil.example and next=//evil.example both land on the home page",
        BUILD,
    ),
    Rule(
        "auth.logout.invalidate", "Logout",
        "Logout invalidates the session on the server (delete or flush the "
        "record), not just clears the cookie. The old session id must be "
        "rejected afterwards.",
        "a cleared cookie on a live session is still a live session",
        "replay the old cookie after logout: it is refused",
        ALL,
    ),
    Rule(
        "auth.logout.post", "Logout",
        "Logout is a POST with a CSRF token (or an equivalent same-site check), "
        "so another site cannot sign the user out.",
        "a GET logout link can be fired from any page and from an image tag",
        "a GET on the logout route does nothing; a POST without the token is refused",
        BUILD,
    ),
    Rule(
        "auth.logout.password_change", "Logout",
        "Changing or resetting the password invalidates every other session of "
        "that user.",
        "the attacker who already had the account keeps it after the victim reacts",
        "after a password change the other sessions' cookies are refused",
        ("design", "build", "review"),
    ),
    Rule(
        "auth.access.default_deny", "Access",
        "Every route is private unless it is explicitly marked public. A route "
        "that forgets its check must fail closed.",
        "one forgotten decorator is one public endpoint",
        "list the routes: each one either has a check or is on the public list",
        ("design", "build", "review"),
        {
            "django": "LoginRequiredMiddleware or an explicit login_required on every view, with a written public allowlist",
            "flask": "a before_request hook that requires a session unless the endpoint is on the public list",
            "fastapi": "a dependency on the router by default, and public routes opted out one by one",
        },
    ),
    Rule(
        "auth.access.object_level", "Access",
        "Authorization checks ownership of the specific object, not only that "
        "someone is logged in. Another user's id in the URL returns 404.",
        "the most common real leak: change 12 to 13 in the address bar",
        "user B requesting user A's object gets 404",
        ("design", "build", "review"),
    ),
    Rule(
        "auth.access.server_side_roles", "Access",
        "Roles and permissions are read from the server-side session or the "
        "database on every request. Never from a hidden field, query "
        "parameter, header or cookie the client can edit.",
        "a hidden input is not hidden from the person holding the browser",
        "the role used for a decision comes from the session row or the user record",
        BUILD,
    ),
    Rule(
        "auth.access.no_leak", "Access",
        "A resource the user may not know exists returns 404, not 403, and the "
        "error text does not confirm it exists.",
        "403 on a private object confirms the object is there",
        "the response for a foreign object is the same as for a missing one",
        BUILD,
    ),
    Rule(
        "auth.reset.token", "Reset",
        "Reset and verification tokens come from secrets with at least 128 bits "
        "of entropy, are single-use, stored only as a hash, and expire in 10 to "
        "60 minutes.",
        "a short code or a stored plain token is a password reset for anyone who reads the table",
        "the token column holds a hash; a second use is refused; an old token is expired",
        ("design", "build", "review"),
    ),
    Rule(
        "auth.reset.no_enumeration", "Reset",
        "The reset request always answers the same thing ('if that address "
        "exists we sent a link'). It never confirms whether the account exists, "
        "and it carries the same throttle as login.",
        "the reset form is the easiest account-existence oracle",
        "a known and an unknown address get identical responses",
        ("design", "build", "review"),
    ),
    Rule(
        "auth.reset.invalidate", "Reset",
        "A used token, and every token issued before a password change, stops "
        "working immediately.",
        "an old link in an old mailbox still opens the account",
        "the second use of a token fails",
        BUILD,
    ),
    Rule(
        "auth.reset.no_password_in_email", "Reset",
        "Emails and messages carry a link or a token, never a password and "
        "never a hash.",
        "mail is stored, forwarded and indexed",
        "read the message template: no credential in it",
        BUILD,
    ),
    Rule(
        "auth.errors.no_secrets", "Errors",
        "Logs, error pages and returned tracebacks never contain passwords, "
        "session ids, tokens or hashes.",
        "one debug traceback in production is a credential dump",
        "force an error on the login route and read what comes back and what is logged",
        BUILD,
    ),
    Rule(
        "auth.errors.generic_to_user", "Errors",
        "The user sees a generic message with a correlation id; the details go "
        "to the server log.",
        "a precise error tells the attacker which half of the pair was right",
        "an induced failure shows a generic page and a detailed server log line",
        BUILD,
    ),
    Rule(
        "auth.tests.enumeration", "Tests",
        "A test proves that a wrong password and an unknown user get identical "
        "responses.",
        "the rule is only real if something fails when it breaks",
        "the test exists and asserts equality of status and body",
        ("qa",),
    ),
    Rule(
        "auth.tests.logout", "Tests",
        "A test proves the old session cookie is rejected after logout.",
        "logout bugs are invisible until the session is replayed",
        "the test replays the pre-logout cookie and expects a redirect or 401",
        ("qa",),
    ),
    Rule(
        "auth.tests.rotate", "Tests",
        "A test proves the session id changes on login.",
        "fixation is silent otherwise",
        "the test compares the cookie before and after login",
        ("qa",),
    ),
    Rule(
        "auth.tests.access", "Tests",
        "Tests prove a private page denies a logged-out request and that user B "
        "cannot reach user A's object.",
        "the two leaks that actually happen",
        "both tests exist and pass",
        ("qa",),
    ),
    Rule(
        "auth.tests.csrf", "Tests",
        "A test proves a POST without the CSRF token is rejected.",
        "a missing check is found by a test, not by a visitor",
        "the test posts without the token and expects 400/403",
        ("qa",),
    ),
    Rule(
        "auth.tests.throttle", "Tests",
        "A test proves the failed-attempt limit is enforced and that a "
        "successful login clears the counter.",
        "a throttle that never trips is decoration",
        "the test exceeds the limit and expects 429/lockout",
        ("qa",),
    ),
    # ---- M134: non-auth parts -------------------------------------------
    Rule(
        "files.upload.allowlist", "Uploads",
        "Accept only an explicit allowlist of extensions and content types; "
        "the client's filename and declared type are never trusted as proof.",
        "an uploaded .html or .svg becomes stored XSS and an executable becomes hosted malware",
        "a renamed evil file (a script as .jpg, or any .svg) is rejected while a real allowed file passes",
        ("build", "review", "qa"),
    ),
    Rule(
        "files.upload.size", "Uploads",
        "Enforce a maximum size per file and per request before the whole "
        "body is read into memory or disk.",
        "one endless upload can fill the disk or the RAM and take the site down",
        "a file over the limit is rejected with a clear error and nothing is stored",
        ("build", "review", "qa"),
    ),
    Rule(
        "files.upload.name", "Uploads",
        "Store every upload under a server-generated random name with the "
        "allowlisted extension; never build a path from the client's filename.",
        "../ segments and duplicate names overwrite other files or escape the uploads folder",
        "the stored path comes from a uuid plus the checked extension, and two uploads of one client name never collide",
        ("build", "review", "qa"),
    ),
    Rule(
        "files.upload.serve", "Uploads",
        "Serve uploads as data, never execute or import them: no shell, no "
        "eval, and responses carry X-Content-Type-Options: nosniff.",
        "an executed upload is a full server takeover",
        "requesting an uploaded script returns bytes or 404, never runs, and the response has nosniff",
        ("build", "review", "qa"),
    ),
    Rule(
        "pay.cards.never", "Payments",
        "Card numbers never touch this server: payment goes through the "
        "provider's hosted page or token (Stripe, Paymob, Fawry). Never "
        "store or log a card number or CVV.",
        "one log line with a card number makes the project a breach and a legal problem",
        "the codebase has no field, log line or table that holds a card number; the flow redirects to or tokenizes with the provider",
        ALL,
    ),
    Rule(
        "pay.amount.server", "Payments",
        "Amounts, currency and prices come from the server's own records "
        "(the cart, the price table), never from the client's request.",
        "a client that sets the price sets it to zero",
        "editing amount or price in the request changes nothing about what is charged",
        ("build", "review", "qa"),
    ),
    Rule(
        "pay.webhook.signature", "Payments",
        "Provider webhooks are verified against the provider's signature "
        "before anything in the database changes.",
        "an unverified webhook lets anyone mark orders paid for free",
        "a webhook with a wrong or missing signature is rejected and changes no state",
        ("build", "review", "qa"),
    ),
    Rule(
        "pay.idempotent", "Payments",
        "A retried payment or a replayed webhook cannot charge twice or "
        "grant twice: every money operation has an idempotency key or a "
        "unique constraint.",
        "providers retry webhooks and users double-click pay",
        "replaying the same webhook or submitting the same payment twice yields exactly one charge and one grant",
        ("build", "review", "qa"),
    ),
    Rule(
        "api.auth.every", "API",
        "Every endpoint that is not explicitly public requires "
        "authentication, and every object access checks that the object "
        "belongs to the caller.",
        "logged-in is not ownership; without object checks one user reads another's data by changing an id",
        "a protected endpoint answers 401/403 logged-out, and user A cannot fetch user B's object id",
        ALL,
    ),
    Rule(
        "api.validate.server", "API",
        "All input is validated and typed on the server with a "
        "serializer/form/schema, even when the client validates too.",
        "the client is attacker-controlled; anything unchecked reaches the database or a query",
        "a request with wrong types or unexpected fields is rejected with a 400-style error",
        ("build", "review", "qa"),
    ),
    Rule(
        "api.errors.safe", "API",
        "API errors have one stable shape and never leak stack traces, "
        "SQL, file paths or framework versions.",
        "an error page full of internals is a map for the next attack",
        "forcing an error returns the documented shape with no trace, query or path inside",
        ("build", "review", "qa"),
    ),
    Rule(
        "api.rate.limit", "API",
        "Login, reset, and any expensive or provider-calling endpoint is "
        "rate-limited per client.",
        "without a limit, brute force and scraping are free",
        "repeating the call past the limit gets 429 while normal use passes",
        ("build", "review", "qa"),
    ),
    Rule(
        "reports.scope", "Reports",
        "A report or export contains only data the requester is allowed to "
        "see: authorization filters the query, not just the parameters the "
        "user sent.",
        "an export endpoint that trusts a filter parameter dumps the whole table",
        "user A's export never contains user B's rows, whatever parameters are sent",
        ALL,
    ),
    Rule(
        "reports.pii", "Reports",
        "An export carries only the fields its purpose needs: never "
        "passwords, tokens, session ids or unrelated personal data.",
        "every extra field in a downloadable file is a leak waiting for a forwarded email",
        "the export's columns are listed in the design and contain no credential or token field",
        ALL,
    ),
    Rule(
        "reports.scale", "Reports",
        "Large reports paginate or stream instead of loading the whole "
        "result into memory.",
        "one big export can eat the server's RAM and take everything else down with it",
        "exporting a large dataset streams or pages while memory stays flat",
        ("build", "review"),
    ),
    Rule(
        "motion.pattern.reference", "Motion",
        "An interaction that needs motion (tap, drag, typing, loading, a "
        "transition) follows a known-good live example, and the build says "
        "which pattern it follows.",
        "an invented interaction hides what it does and what it is waiting for, "
        "so people use it wrong and read a slow screen as a stuck app",
        "the build log names the pattern behind each animated interaction, and "
        "the interaction behaves like that pattern",
        ("design", "build", "review"),
    ),
    Rule(
        "license.example.own", "Licensing",
        "Code, a component, an example or an asset taken from a third party "
        "keeps its own license: a project-wide license (MIT and the like) "
        "covers that project's own code only, never what it copied in.",
        "shipping a copied component under a license it was never released "
        "under is a claim the project cannot make",
        "the credits name each third-party source with its license, and every "
        "one of them is compatible with the project's license",
        ("build", "review"),
    ),
    Rule(
        "license.check_before_copy", "Licensing",
        "Before copying a snippet, a component, an icon, a font, an image or "
        "an example, read the source's license and its credits; if the license "
        "does not allow the use, do not copy it.",
        "a gallery or a library whose own code is permissive often ships "
        "examples and assets that are not, and the license gets read after the "
        "code is already in the build",
        "each copied item has its license recorded next to it, and anything "
        "not permitted was written for this project instead",
        ("build", "review"),
    ),
    Rule(
        "license.attribution.kept", "Licensing",
        "When a license asks for attribution (MIT, Apache NOTICE, CC-BY), the "
        "deliverable keeps the notice and the credit.",
        "dropping the notice breaks the license the project relies on, and the "
        "notice is the one part of a license that is meant to be visible",
        "the README or a CREDITS file names each source, its license and its link",
        ("build", "review"),
    ),
    Rule(
        "delivery.protection.opt_in", "Delivery protection",
        "Protecting a delivered build against automated reverse engineering "
        "(BLA: decoy code, opaque predicates, honey source maps) changes what "
        "the client receives: decoys make the delivered app harder for the "
        "client's own team to read, maintain and debug, and hardened code runs "
        "extra work on every call. So it is offered and never assumed: it runs "
        "on one named delivery only after the client's owner says yes for that "
        "delivery, and never on wukala's own repository.",
        "the delivered app gets harder for the client's own team to read, "
        "maintain and debug, and they never asked for that",
        "the delivery notes say who approved it and for which delivery, and no "
        "other delivery or repository was touched",
        ("review", "qa"),
    ),
    Rule(
        "delivery.protection.verify_before_ship", "Delivery protection",
        "Before a protected build is delivered, run `bla verify <protected> "
        "<original>` and the project's own test suite against the promoted "
        "build, and record the artifact size, the intensity and the startup "
        "cost before and after.",
        "hardened functions run extra code on every call and the artifact can "
        "grow many times over, so an unverified build ships slower, bigger, or "
        "broken",
        "the delivery notes carry the verify result, the test run and the "
        "size/time delta, and `bla harden . --restore` puts the originals back",
        ("qa",),
    ),
    Rule(
        "auth.password.argon2", "Password",
        "Hash with Argon2id (the framework's default hasher, or argon2-cffi) and "
        "keep bcrypt as the fallback when Argon2 is not available. A raw password "
        "is never stored, never logged, never compared with ==.",
        "Argon2id is the current memory-hard default; bcrypt is the acceptable "
        "fallback, and anything faster than those is a crackable dump",
        "the hasher is Argon2id or bcrypt with a per-user salt, and no code path "
        "stores or compares the plain password",
        ("design", "build", "review", "qa"),
        {
            "django": "PASSWORD_HASHERS puts Argon2PasswordHasher first, BCryptSHA256PasswordHasher second",
            "flask": "werkzeug generate_password_hash(method='argon2'), bcrypt as fallback",
            "fastapi": "argon2-cffi PasswordHasher; bcrypt only if argon2 cannot be installed",
            "python": "argon2-cffi PasswordHasher, bcrypt as the fallback",
        },
    ),
    Rule(
        "auth.login.verify_and_limit", "Login",
        "Credentials are checked against the user store with the hasher's own "
        "verify function, and login attempts are rate-limited (per account and "
        "per IP): a counter with a lockout or a backoff, not a comment.",
        "without a limit a leaked email list becomes a password-guessing service",
        "the login path calls the hasher's verify, and a limiter (attempts, "
        "lockout or throttle) guards it",
        ("design", "build", "review", "qa"),
    ),
    Rule(
        "auth.token.short_lived", "Session",
        "An access token lives 10-30 minutes and a refresh token rotates on every "
        "use. No long-lived access token, and no refresh token that can be "
        "replayed after rotation.",
        "a stolen long-lived token is a permanent key; a rotating refresh turns "
        "theft into a short window",
        "the access token's expiry is 10-30 minutes and the refresh path issues a "
        "new refresh token each time",
        ("design", "build", "review", "qa"),
    ),
    Rule(
        "auth.session.vs_jwt", "Session",
        "Choose deliberately: a server-side session can be revoked instantly "
        "(deleting it logs the user out now); a JWT stays valid until it expires "
        "unless you build a revocation strategy (a deny list, a token version, a "
        "short expiry plus rotation). Use sessions when immediate logout matters; "
        "use JWT only when stateless validation is genuinely needed and expiry, "
        "rotation and revocation are handled on purpose.",
        "a JWT with a long expiry and no revocation strategy cannot be logged out "
        "- the user presses logout and the token keeps working",
        "the design states which one was chosen and why, and a JWT choice names "
        "its expiry, rotation and revocation",
        ("design", "build", "review", "qa"),
        {
            "django": "the session framework is the default; a JWT needs a stated "
                      "revocation strategy",
            "flask": "server-side session by default; JWT only with expiry plus a "
                     "deny list or token version",
            "fastapi": "server-side session or a short JWT with refresh rotation "
                       "and a revocation list",
        },
    ),
    Rule(
        "ui.no_gradient_decor", "Dashboard",
        "No decorative gradients. A page, card or button is a flat colour or a "
        "single flat tint; a gradient is allowed only when it encodes data "
        "(a chart's scale), never as background decoration.",
        "a gradient applied to everything is the fastest way to look generated",
        "the page CSS has no linear-gradient/radial-gradient outside a chart",
        ("build", "review", "qa"),
        {
            "react": "flat background tokens in the theme; chart gradients only inside the chart component",
            "django": "flat colours in the stylesheet; no gradient on body, cards or buttons",
        },
    ),
    Rule(
        "ui.one_primary", "Dashboard",
        "One metric leads. In a row of metrics exactly one is visually dominant "
        "(largest type, the accent colour, or the only filled surface) and is "
        "marked data-primary in the markup; the rest are quieter and secondary.",
        "four equal cards tell the eye nothing leads, so nothing is read",
        "the markup marks exactly one data-primary metric and the CSS gives it the larger size",
        ("design", "build", "review", "qa"),
    ),
    Rule(
        "ui.quiet_surfaces", "Dashboard",
        "Surfaces are separated by 1px hairline borders and space, not by drop "
        "shadows. A box-shadow is only for something that genuinely floats "
        "above the page: a menu, a modal, a toast.",
        "a shadow on every panel flattens the page into mush and reads as a template",
        "no box-shadow on static panels; at most two shadowed, floating elements",
        ("design", "build", "review", "qa"),
    ),
    Rule(
        "ui.no_icon_tiles", "Dashboard",
        "No rows of coloured icon tiles as decoration. An icon appears only "
        "when it carries meaning the text beside it does not.",
        "a grid of coloured squares is decoration pretending to be information",
        "the page has no icon-tile grid; icons appear beside a label that needs one",
        ("design", "build", "review", "qa"),
    ),
    Rule(
        "ui.period_label", "Dashboard",
        "Every number shows the period it belongs to (last 7 days, this month, "
        "since launch), in the same view as the number - a label, not a tooltip.",
        "a figure without its window is not a fact, it is a guess",
        "each metrics block carries its period text next to the numbers",
        ("design", "build", "review", "qa"),
    ),
    Rule(
        "ui.tabular_numerals", "Dashboard",
        "Numeric columns and metrics use tabular, stable-width figures "
        "(font-variant-numeric: tabular-nums, or a monospaced numeric font), so "
        "values do not jump sideways as they change.",
        "proportional digits shift the whole row every time a number updates",
        "the stylesheet sets font-variant-numeric: tabular-nums on metric and table figures",
        ("design", "build", "review", "qa"),
    ),
    Rule(
        "ui.date_month_name", "Dashboard",
        "A date is written with the month's name (8 ديسمبر 2026, or 08 Dec) "
        "or in ISO order. Never a bare numeric pair like 12/08.",
        "12/08 is August to one reader and December to another, and the wrong "
        "reading is silent",
        "no numeric-only slash date appears in the rendered page",
        ("design", "build", "review", "qa"),
    ),
    Rule(
        "ui.empty_state_first_run", "Dashboard",
        "A screen with no data yet says what to do next, in one line, where "
        "the numbers would be. It never shows a wall of zeros, NaN%, Infinity "
        "or undefined.",
        "the first thing a new user sees decides whether they trust the numbers",
        "a fresh install shows a next-step line; no NaN/Infinity/undefined in the output",
        ("design", "build", "review", "qa"),
    ),
    Rule(
        "ui.kpi_abbreviate", "Dashboard",
        "A figure in a card is abbreviated with its unit (1.28 مليون) and "
        "carries no decimals; the exact value lives in the table or the "
        "detail view.",
        "1,284,950.75 in a card overflows the box and hides the number that matters",
        "metric markup carries no thousands-separated decimal literal",
        ("design", "build", "review", "qa"),
    ),
    Rule(
        "ui.delta_colour", "Dashboard",
        "A change indicator's colour follows its direction and whether that "
        "direction is good: a fall is never shown in the success colour, and "
        "the sign is part of the text, not only the colour.",
        "green on falling sales says the opposite of what happened",
        "no negative delta or down arrow is paired with a success/green style",
        ("design", "build", "review", "qa"),
    ),
    Rule(
        "ui.names_not_clipped", "Dashboard",
        "A person's or company's name is never cut mid-word with an ellipsis. "
        "Show the first and family name, and the full value in a title tooltip.",
        "«عبدالرحمن بن عبدالعزيز…» tells the reader nothing and looks careless",
        "no ellipsis rule on a name element without a title attribute",
        ("design", "build", "review", "qa"),
    ),
)

AUTH_RE = re.compile(
    r"(?i)log.?in|sign.?in|sign.?up|regist|authenticat|\bauth\b|password|user accounts?|"
    r"\baccounts?\b|\broles?\b|permission|"
    r"تسجيل (?:ال)?دخول|تسجيل خروج|حسابات (?:ال)?مستخدم|مستخدمين|باسورد|كلمة (?:ال)?(?:سر|مرور)|صلاحيات|اشتراك"
)

AREAS = tuple(dict.fromkeys(r.area for r in RULES))

@dataclass(frozen=True)
class Part:
    """One part of a program, the words that announce it in an idea, and the
    rules that belong to it. This is the map: the pipeline reads the idea,
    finds the parts, and loads only their rules - not all 35 every time."""

    id: str
    area: str
    title: str
    title_ar: str
    triggers: str = ""
    always: bool = False
    also: Tuple[str, ...] = ()   # areas this part drags in (login implies passwords)


PARTS: Tuple[Part, ...] = (
    Part(
        "accounts.password", "Password", "passwords", "الباسوردات",
        r"(?i)password|passwd|باسورد|كلمة (?:ال)?(?:سر|مرور)",
    ),
    Part(
        "accounts.session", "Session", "sessions and cookies", "الجلسات والكوكيز",
        r"(?i)session|log.?in|sign.?in|cookie|remember me|جلسة|تسجيل (?:ال)?دخول|يفضل فاتح",
    ),
    Part(
        "accounts.login", "Login", "login and signup", "تسجيل الدخول والاشتراك",
        r"(?i)log.?in|sign.?in|sign.?up|regist|authenticat|تسجيل (?:ال)?دخول|تسجيل حساب|اشتراك|دخول",
        also=("Password", "Access"),
    ),
    Part(
        "accounts.logout", "Logout", "logout", "الخروج",
        r"(?i)log.?out|sign.?out|تسجيل خروج|خروج|يخرج",
    ),
    Part(
        "accounts.access", "Access", "roles and permissions", "الصلاحيات والأدوار",
        r"(?i)role|permission|admin|owner|supervisor|صلاحيات|أدوار|ادوار|أدمن|مدير|مالك|مستخدمين|حسابات",
    ),
    Part(
        "accounts.reset", "Reset", "password reset", "استرجاع الباسورد",
        r"(?i)reset|forgot|recover|otp|verification code|magic link|نسيت|استرجاع|استعادة|كود تحقق",
    ),
    Part(
        "accounts.errors", "Errors", "error handling on auth paths", "رسائل الأخطاء",
        always=True,
    ),
    Part(
        "accounts.tests", "Tests", "the tests that prove the rules", "الاختبارات",
        always=True,
    ),
    Part(
        "files.upload", "Uploads", "file uploads", "رفع الملفات",
        r"(?i)upload|attach|مرفق|ملفات مرفوعة|رفع (?:ال)?(?:ملف|ملفات|صور|فيديو)",
    ),
    Part(
        "money.payments", "Payments", "payments", "الدفع",
        r"(?i)payment|checkout|\bpay\b|stripe|paypal|paymob|fawry|billing|invoice|دفع|فاتورة|فواتير|تحصيل",
    ),
    Part(
        "api.endpoints", "API", "the API", "الواجهة البرمجية",
        r"(?i)\bapi\b|\brest\b|endpoint|webhook|واجهة برمجية",
    ),
    Part(
        "reports.exports", "Reports", "reports and exports", "التقارير",
        r"(?i)report|analytics|export|تقرير|تقارير|إحصائ|احصائ",
    ),
    Part(
        "ui.motion", "Motion", "UI motion and interactions", "حركات الواجهة والتفاعل",
        r"(?i)animat|motion|transition|micro.?interaction|\btap\b|swipe|\bdrag\b|"
        r"skeleton|loading state|حرك|أنيميشن|انيميشن|انتقال|تفاعل|سحب",
        also=("Licensing",),
    ),
    Part(
        "ui.dashboard", "Dashboard", "the dashboard", "لوحة المعلومات",
        r"(?i)dashboard|metrics?|\bkpi\b|score ?card|stat ?card|"
        r"لوحة (?:تحكم|معلومات)|مؤشرات|إحصائ|احصائ",
    ),
    Part(
        "ui.frontend", "Frontend", "the front end", "الواجهة الأمامية",
        UI_TRIGGERS,
        # a page built for a person is a dashboard in this sense even when the
        # idea never says the word: the layout rules travel with it
        also=("Dashboard",),
    ),
    Part(
        "marketing.copy", "Marketing copy", "the landing copy", "نصوص صفحة الهبوط",
        COPY_TRIGGERS,
    ),
    Part(
        "design.extract", "Design extraction", "extracting a live site's design",
        "استخراج تصميم موقع موجود",
        EXTRACT_TRIGGERS,
    ),
    Part(
        "delivery.protection", "Delivery protection", "protecting a build",
        "حماية البيلد المسلّم",
        r"(?i)obfuscat|anti.?reverse|reverse.?engineer|code protection|"
        r"protect (?:the|my|our) (?:code|build|app|binary)|tamper.?proof|"
        r"activation key|product key|hardening|"
        r"حماية (?:ال)?كود|تشفير الكود|منع (?:ال)?نسخ|محمي(?:ة)? من النسخ|"
        r"مفتاح تنشيط|إخفاء الكود|"
        r"هندسة عكسية",
    ),
    Part(
        "assets.third_party", "Licensing", "third-party code and assets",
        "كود وأصول خارجية",
        r"(?i)copy|copied|snippet|template|boilerplate|ui kit|\blibrary\b|\bicon|\bfont|"
        r"stock (?:photo|image)|open.?source|licen[cs]e|credits|"
        r"نسخ|كوبي|قالب|مكتبة|أيقون|خطوط|مفتوح المصدر|رخصة|ترخيص",
    ),
)

PART_INDEX: Dict[str, Part] = {p.id: p for p in PARTS}


def parts_for(text: str) -> List[Part]:
    """Which parts of a program this text is about, in map order."""
    text = text or ""
    hit: List[Part] = []
    for part in PARTS:
        if part.always:
            continue
        if part.triggers and re.search(part.triggers, text):
            hit.append(part)
    accounts = [p for p in hit if p.id.startswith("accounts.")]
    if not accounts and needs_auth(text):
        # the text says "accounts" without naming a part: load the core three
        core = {"accounts.password", "accounts.session", "accounts.login"}
        accounts = [p for p in PARTS if p.id in core]
        hit.extend(accounts)
    if accounts:
        # the always-on parts (auth Errors and Tests) belong to accounts
        # only - an uploads-only idea does not pay for them (M134)
        hit.extend(p for p in PARTS if p.always)
    return hit


def rules_for(parts: List[Part], stage: str) -> List[Rule]:
    areas = {p.area for p in parts}
    for p in parts:
        areas.update(p.also)
    return [r for r in RULES if r.area in areas and stage in r.stages]


def map_text() -> str:
    """The map as text: each part, what announces it, and its rule ids."""
    lines = ["map: part -> rules (only the matched parts load)"]
    for part in PARTS:
        ids = [r.id for r in RULES if r.area == part.area]
        how = "always" if part.always else part.triggers
        lines.append(
            f"- {part.id} [{part.area}] ({part.title_ar}): {', '.join(ids) or '-'}"
        )
        lines.append(f"  when: {how}")
    from .vendored import REGISTRY

    if REGISTRY:
        lines.append("")
        lines.append("vendored skills: area -> skills (verbatim, upstream text)")
        for area in dict.fromkeys(v.area for v in REGISTRY):
            ids = [v.id for v in REGISTRY if v.area == area]
            lines.append(f"- {area}: {', '.join(ids)}")
    return "\n".join(lines)

_HEADER = {
    "design": (
        "PROJECT RULES - settle these in the design. They are requirements, not code: "
        "decide where each one lives, what is stored, what is denied by default, "
        "and how each one will be checked. The build and the review are judged against them."
    ),
    "build": (
        "PROJECT RULES - implement the loaded parts against these rules. "
        "They are rules, not code: build them your own way for this project, but every rule "
        "must hold and the verify line must be true when you are done."
    ),
    "review": (
        "PROJECT RULES - reject this change if any rule below is violated, and name the rule id "
        "in your verdict so the fix is aimed."
    ),
    "qa": (
        "PROJECT RULES - the deliverable must ship tests that prove each rule below. Write the "
        "tests for this project's own routes; a rule without a test counts as unproven."
    ),
}


def needs_auth(text: str) -> bool:
    """Does this idea/project touch accounts at all?"""
    return bool(AUTH_RE.search(text or ""))


def areas() -> List[str]:
    return list(AREAS)


def by_area(area: str) -> List[Rule]:
    want = (area or "").strip().lower()
    return [r for r in RULES if r.area.lower() == want or r.id == want]


def for_stage(stage: str) -> List[Rule]:
    return [r for r in RULES if stage in r.stages]


def _line(rule: Rule, stack: str, with_why: bool) -> str:
    out = f"- [{rule.id}] {rule.text}"
    if with_why:
        out += f" Why: {rule.why}."
    out += f" Verify: {rule.verify}."
    note = rule.notes.get((stack or "").strip().lower())
    if note:
        out += f" ({stack}: {note})"
    return out


def _vendored_block(stage: str, parts: List[Part], budget: Optional[int]) -> str:
    """The vendored front-end skills for this stage, or "" when none apply.

    A broken SOURCES.json or a missing file is reported in the prompt, never
    dropped: a rule that vanishes silently is worse than a loud one (M164)."""
    from .vendored import DEFAULT_BUDGET, block_for as vendor_block

    areas = [p.area for p in parts]
    try:
        return vendor_block(
            stage, areas, budget=DEFAULT_BUDGET if budget is None else budget
        )
    except (FileNotFoundError, ValueError) as exc:
        return f"VENDORED SKILLS: المحتوى المستعار مش متحمّل ({exc})"


@functools.lru_cache(maxsize=256)
def block_for(
    stack: str,
    idea: str,
    stage: str,
    with_why: bool = False,
    extra: str = "",
    vendor_budget: Optional[int] = None,
) -> str:
    """The rules message for a pipeline stage, or "" when the idea has no
    parts at all. Only the parts the idea names are loaded (see PARTS), so a
    login-only project does not pay for the reset and roles rules. The
    front-end parts also load the vendored skills for their area (M164)."""
    if stage not in _HEADER:
        return ""
    parts = parts_for((idea or "") + "\n" + (extra or ""))
    if not parts:
        return ""
    rules = rules_for(parts, stage)
    vendored = _vendored_block(stage, parts, vendor_budget)
    if not rules and not vendored:
        return ""
    lines: List[str] = [_HEADER[stage]]
    lines.append(
        "Loaded for: " + ", ".join(p.title for p in parts) + "."
    )
    if rules and stack and stack not in ("", "python") and not any(
        stack in r.notes for r in RULES
    ):
        lines.append(
            f"(No stack-specific notes for {stack} yet: follow the rules with that "
            "framework's own auth primitives, and say in the design which primitive "
            "covers each rule.)"
        )
    current = ""
    for rule in rules:
        if rule.area != current:
            current = rule.area
            lines.append("")
            lines.append(current + ":")
        lines.append(_line(rule, stack, with_why))
    if vendored:
        lines.append("")
        lines.append(vendored)
    return "\n".join(lines).strip()


def text_for(area: str = "", stack: str = "", with_why: bool = True) -> str:
    """Plain listing for the CLI: one area (or all), every rule with its why."""
    rules = by_area(area) if area else list(RULES)
    if not rules:
        return ""
    lines: List[str] = []
    current = ""
    for rule in rules:
        if rule.area != current:
            current = rule.area
            lines.append("")
            lines.append(f"## {current}")
        lines.append(_line(rule, stack, with_why))
        lines.append(f"  stages: {', '.join(rule.stages)}")
    return "\n".join(lines).strip()
