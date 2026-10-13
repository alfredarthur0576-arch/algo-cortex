"""
Telegram credentials
====================

Where an API id and hash come from, and what must never happen to
them.

Why this is its own module
--------------------------

Credentials are the one thing in this project that can be leaked,
and the failure is permanent rather than recoverable: an API hash is
revocable but a leaked one has already been used. It is separated
out so that the rule - never read a credential into a log, a report,
a database or an exception message - has one place to live and one
place to be tested.

What is required
----------------

Telegram's MTProto API needs two values:

    API_ID        an integer, from my.telegram.org
    API_HASH      a 32-character string, from the same page

They are credentials. Telegram's Bot API token is a different thing
and is not used here: a bot cannot read arbitrary channels, and this
module needs to read the user's own view of chats they have already
joined.

How they are supplied
---------------------

Environment variables, in this order:

    1. the process environment
    2. a .env file in the project root, read directly rather than
       through a library, so that what is parsed is visible
    3. a credentials file at the path in config

.env is already in .gitignore. The credentials file is outside the
project directory for the same reason - a file you cannot accidentally
commit is better than a file you must remember not to commit.

What is never done
------------------

Never logged, never printed, never written to the database, never
included in a report, never placed in an exception message, and
never returned by a repr. display() below is what every log and
report path calls, and it returns a presence flag rather than a
value.

The session file is the real secret
----------------------------------

A Telegram session authorises that account. It is written to disk by
the client library, so it is checked for permissions here and its
location is reported without its contents. A session file that is
world-readable is a session file that will be read by something
else.
"""

import os
import stat
from pathlib import Path


# The value returned instead of a credential, everywhere.
REDACTED = "<set, not shown>"


class CredentialsMissing(Exception):
    """
    No usable credential was found.

    Carries instructions rather than only a complaint, because the
    person who hit this needs to know what to do next and an
    exception message is where they will look.
    """

    def __init__(self, reason):
        super().__init__(reason)

        self.reason = reason

    def setup_instructions(self):
        return (
            "Telegram API credentials are required to read messages.\n"
            "\n"
            "1. Open https://my.telegram.org and sign in.\n"
            "2. Go to API development tools and create an application.\n"
            "   Any name will do; it is a label, not a product.\n"
            "3. Copy the API ID (a number) and API HASH (32 chars).\n"
            "\n"
            "Then either:\n"
            "\n"
            "  a) set environment variables for this shell:\n"
            "       $env:TELEGRAM_API_ID = '1234567'\n"
            "       $env:TELEGRAM_API_HASH = '0123456789abcdef...'\n"
            "\n"
            "  b) or create a .env file in the project root containing:\n"
            "       TELEGRAM_API_ID=1234567\n"
            "       TELEGRAM_API_HASH=0123456789abcdef...\n"
            "\n"
            "  c) or write them to the file named by\n"
            "     config.TELEGRAM_CREDENTIALS_FILE.\n"
            "\n"
            ".env is already in .gitignore. The credentials file lives\n"
            "outside the project directory so it cannot be committed by\n"
            "accident.\n"
            "\n"
            "The session is stored separately and is the more sensitive\n"
            "of the two. It is created once, on first run, and authorises\n"
            "this account until revoked.\n"
            "\n" + self.reason
        )


def _parse_env_file(path):
    """
    Read KEY=VALUE pairs from a .env file.

    Deliberately not using python-dotenv. This parser is twelve
    lines, and its whole behaviour is visible: no interpolation, no
    variable expansion, no exotic quoting rules that might turn a
    hash containing a backslash into something else.

    Returns {} for a missing file, which is not an error - the
    caller may find the values in the environment instead.
    """
    values = {}

    try:
        if not path.exists():
            return values

        for raw in path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()

            if not line or line.startswith("#"):
                continue

            if line.lower().startswith("export "):
                line = line[7:].strip()

            if "=" not in line:
                continue

            key, _, value = line.partition("=")

            key = key.strip()
            value = value.strip()

            # Strip matched quotes. A hash is alphanumeric so this
            # rarely matters, but a pasted value often arrives with
            # them and a stray quote would fail authentication with
            # a message that does not mention quoting.
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]

            if key:
                values[key] = value

    except Exception:
        return {}

    return values


def load(api_id_name="TELEGRAM_API_ID", api_hash_name="TELEGRAM_API_HASH",
         credentials_file=None, env_file=None):
    """
    The API id and hash, or a refusal saying what is missing.

    Returns a dict holding api_id, api_hash and a source label. The
    source is safe to log - it says where the value came from, not
    what it was.
    """
    api_id = os.environ.get(api_id_name) or None
    api_hash = os.environ.get(api_hash_name) or None
    source = "environment" if api_id and api_hash else None

    if not (api_id and api_hash):
        project_env = Path(env_file) if env_file else None

        if project_env is None:
            project_env = Path(__file__).resolve().parents[2] / ".env"

        from_file = _parse_env_file(project_env)

        file_id = from_file.get(api_id_name)
        file_hash = from_file.get(api_hash_name)

        if file_id and file_hash:
            api_id, api_hash = file_id, file_hash
            source = f"{project_env}"

    if not (api_id and api_hash):
        # A credentials file, which is the third place and the one
        # outside the project.
        path = (
            Path(credentials_file)
            if credentials_file else None
        )

        if path is not None and path.exists():
            try:
                lines = [
                    line.strip() for line
                    in path.read_text(encoding="utf-8").splitlines()
                    if line.strip() and not line.strip().startswith("#")
                ]

                if len(lines) >= 2:
                    api_id = api_id or lines[0]
                    api_hash = api_hash or lines[1]
                    source = str(path)

            except Exception:
                pass

    if not (api_id and api_hash):
        raise CredentialsMissing(
            f"Neither {api_id_name} nor {api_hash_name} was found."
        )

    try:
        api_id = int(str(api_id).strip())

    except (TypeError, ValueError):
        raise CredentialsMissing(
            f"{api_id_name} is not an integer. Telegram issues it as a "
            f"number, and a value that will not convert to one is a "
            f"copy-paste error rather than a credential."
        )

    api_hash = str(api_hash).strip()

    if len(api_hash) != 32:
        # Worth saying. Telegram's hash is always 32 characters, and a
        # truncated paste produces an authentication error that does
        # not mention length.
        raise CredentialsMissing(
            f"{api_hash_name} is {len(api_hash)} characters; Telegram "
            f"issues 32. This is almost always a partial copy-paste."
        )

    return {
        "api_id": api_id,
        "api_hash": api_hash,
        "source": source,
    }


# ============================================================
# DISPLAY
# ============================================================

def display(credentials):
    """
    A credential dict that is safe to print, log or put in a report.

    This is the only supported way to show that credentials exist.
    Any other path risks a caller logging the dict directly, so the
    credential values are moved out and replaced, and the returned
    object carries only what can be shown.
    """
    if not credentials:
        return {"api_id": None, "api_hash": None, "source": None}

    return {
        "api_id": REDACTED,
        "api_hash": REDACTED,
        "api_id_present": bool(credentials.get("api_id")),
        "api_hash_present": bool(credentials.get("api_hash")),
        "source": credentials.get("source"),
    }


def safe_credentials_repr():
    """
    What a missing or broken credential object prints as.

    Defined on the class so that an accidental repr() in a traceback
    or a debugger transcript shows this instead of the value.
    """
    return (
        f"<TelegramCredentials "
        f"api_id={REDACTED} api_hash={REDACTED}>"
    )


class TelegramCredentials:
    """
    Holds the credential pair and refuses to be printed.

    Wrapping rather than passing a dict around, because the failure
    this prevents is a dict reaching a logger, and a wrapper with no
    __str__ has nowhere for a value to leak to.
    """

    __slots__ = ("api_id", "api_hash", "source")

    def __init__(self, api_id, api_hash, source=None):
        self.api_id = api_id
        self.api_hash = api_hash
        self.source = source

    def __repr__(self):
        return safe_credentials_repr()

    __str__ = __repr__


# ============================================================
# SESSION FILE
# ============================================================

def inspect_session_file(path):
    """
    Report on a session file without reading its contents.

    A Telegram session authorises the account. It is created by the
    client library, so this does not create it - it reports whether
    one exists and whether it is readable by anyone other than the
    owner, which on Windows is the only permission question there is.
    """
    target = Path(path)

    report = {
        "path": str(target),
        "exists": False,
        "permissions": None,
        "world_readable": None,
        "note": None,
    }

    if not target.exists():
        report["note"] = (
            "No session file yet. It is created on first successful "
            "authentication and authorises this account until revoked."
        )

        return report

    report["exists"] = True

    try:
        mode = target.stat().st_mode

        report["permissions"] = oct(stat.S_IMODE(mode))

        # On Windows this is always effectively false, because the
        # ACL model is not expressed in the POSIX bits. Reported
        # honestly rather than as a false assurance.
        report["world_readable"] = bool(
            mode & (stat.S_IRGRP | stat.S_IROTH)
        )

        if target.stat().st_size == 0:
            report["note"] = (
                "The session file exists but is empty, which usually "
                "means a previous run was interrupted during "
                "authentication. Delete it and run again."
            )

    except Exception as error:
        report["note"] = f"Could not stat the file: {error}"

    return report
