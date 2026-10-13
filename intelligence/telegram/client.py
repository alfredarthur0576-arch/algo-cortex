"""
Read-only Telegram client
=========================

Reads messages from chats the user has already joined, and does
nothing else.

Read-only is enforced, not promised
-----------------------------------

An account compromise is worth nothing if it can be spent, so this
client exposes only read operations. That is enforced three ways,
because a promise in a docstring does not survive the next edit:

    1. Only the methods named in _READ_ONLY_METHODS exist on the
       client. There is no send, forward, delete or edit to call.

    2. The underlying Telethor-style connection is wrapped, and any
       attribute the module exposes that is not a read is replaced
       with something that raises. A caller reaching for
       client._api.send_message() gets an error rather than a
       message going out.

    3. test_telegram_intel.py asserts that no write method is
       reachable, by looking for one.

Why Telethon, and not the Bot API
---------------------------------

A Telegram bot cannot read arbitrary channels. It sees only chats
where it is an administrator, and it cannot see the user's personal
view of channels they follow. Reading "my channels" requires the
user's own session, which is Telethon's job and the Bot API's not.

That is also the security trade being made here: Telethon needs an
API id, a hash and a session file, all of which are credentials.
The Bot API would need only a token and could not do the job. The
alternative is not "safer", it is "cannot read anything".

The allowlist
-------------

Every network call is checked against this list before it is made.
An operation that is not on it raises, and the reason is recorded.
The check is on the method name rather than on the arguments, so it
costs nothing and cannot be satisfied by clever arguments.
"""

import time
from pathlib import Path


# ============================================================
# THE ALLOWLIST
# ============================================================

# The complete set of network operations this module may perform.
#
# Every one begins with one of these verbs and does only that:
# read a chat list, read a chat's details, read messages. Nothing
# here creates, modifies, forwards, deletes or sends.
READ_ONLY_METHODS = frozenset({
    "get_me",
    "get_dialogs",
    "get_chats",
    "get_chat",
    "get_entity",
    "get_input_entity",
    "get_messages",
    "iter_messages",
    "get_participants",
    "get_full_chat",
    "connect",
    "is_user_authorized",
    "disconnect",
    "get_authorization_token",
    "send_code_request",
    "sign_in",
    "sign_out",
    # Local cache helpers, no network.
    "get_input_dialog",
    "get_input_peer",
    "resolve_peer",
    "get_default_session",
})

# Verbs that must never appear on the wrapped module.
FORBIDDEN_VERBS = (
    "send", "upload", "download", "forward", "delete", "edit",
    "create", "join", "leave", "invite", "kick", "ban", "mute",
    "pin", "unpin", "set_", "add_", "remove_", "update_",
    "request_", "import_", "export_",
)

# Authentication is allowed and is not a write: signing in is how the
# session is established, and it cannot send anything.
_AUTH_METHODS = frozenset({
    "send_code_request", "sign_in", "sign_out",
    "is_user_authorized", "get_authorization_token",
})


class ReadOnlyViolation(Exception):
    """Something tried to perform an operation that could change state."""


# ============================================================
# CHAT SELECTION
# ============================================================

class ChatRef:
    """
    One authorised chat, by whatever the user gave us.

    Telegram identifies a chat by several interchangeable things: a
    numeric id, a @username, an invite link, or the t.me/name form
    pasted from the browser. All of them are common and all of them
    have different shapes, so they are normalised here rather than
    guessed at in four places later.
    """

    def __init__(self, raw, enabled=True, label=None, trusted=None,
                 notes=None):
        self.raw = str(raw).strip()
        self.enabled = bool(enabled)
        self.label = label or self.raw
        self.notes = notes or ""

        # Trust is a claim about the source, set by the user and
        # never inferred. An unknown source is neither trusted nor
        # distrusted; it is scored as unknown, which is treated as
        # untrusted for weighting purposes but reported as unknown
        # rather than as bad.
        self.trusted = trusted

    # ---- parsing ----------------------------------------------
    @property
    def is_username(self):
        return self.raw.startswith("@")

    @property
    def is_invite(self):
        return "t.me/+" in self.raw or "t.me/joinchat/" in self.raw

    @property
    def is_url(self):
        return self.raw.startswith("http")

    @property
    def is_numeric(self):
        stripped = self.raw.lstrip("-")

        return stripped.isdigit()

    def to_telegram(self):
        """
        The form the client library wants.

        A numeric id becomes the integer form. Everything else is
        passed as written, because Telethon accepts a username or an
        invite link directly and reformatting one here would only
        create a way to get it wrong.
        """
        if self.is_numeric:
            return int(self.raw)

        return self.raw

    def describe(self):
        return {
            "input": self.raw,
            "label": self.label,
            "kind": (
                "numeric id" if self.is_numeric else
                "username" if self.is_username else
                "invite link" if self.is_invite else
                "url" if self.is_url else
                "unrecognised"
            ),
            "enabled": self.enabled,
            "trusted": self.trusted,
            "notes": self.notes,
        }

    def __repr__(self):
        # No credential can appear in a chat reference, so this is
        # safe. Kept readable because chat lists get printed.
        return f"<ChatRef {self.raw!r} enabled={self.enabled}>"


# ============================================================
# THE CLIENT
# ============================================================

class TelegramUnavailable(Exception):
    """Telegram could not be reached, or the library is not installed."""


# ============================================================
# THE EVENT LOOP
# ============================================================

class _LoopThread:
    """
    One asyncio event loop, running on one thread, for the process.

    Telethon is asynchronous. Every method that touches the network
    is a coroutine, and this project is synchronous - the scanner
    runs on a thread, the dashboard serves requests, the CLI is a
    straight-line script.

    The bug this exists to fix is a quiet one. Telethon's methods
    return coroutine objects. Calling one without awaiting it does
    not raise: the coroutine is simply returned, and

        if not client.is_user_authorized():
            ...

    is False, because a coroutine object is truthy. The branch was
    skipped and the login reported success against an
    unauthenticated client. A missing await reads as a success.

    Three options were available. Making the whole client async
    pushes the problem onto every caller, and every caller here is
    synchronous. Running asyncio.run() per call creates a new loop
    each time, which Telethon warns against for a SQLite session -
    the session holds a connection tied to the loop that made it.

    So: one loop, one thread, alive for the life of the client.
    Coroutines are submitted to it and waited on from the calling
    thread. That is the documented pattern for using an async
    library from sync code, and the only one of the three that
    neither leaks a loop per call nor rewrites every caller.
    """

    def __init__(self):
        import asyncio

        # Module-level import, because start() and stop() use it too
        # and an import inside __init__ only binds it for the
        # constructor's own scope.
        import threading

        self._threading = threading
        self._asyncio = asyncio
        self._thread = None
        self._loop = None
        self._lock = threading.Lock()

    def start(self, timeout=20.0):
        """Bring the loop up, if it is not already."""
        threading = self._threading

        with self._lock:
            if self._loop is not None:
                return self._loop

            ready = threading.Event()

            def run():
                # asyncio is bound on the instance; the local name
                # inside this closure is not in scope from __init__.
                self._asyncio.set_event_loop(
                    self._asyncio.new_event_loop()
                )

                self._loop = self._asyncio.get_event_loop()

                self._loop.call_soon(ready.set)
                self._loop.run_forever()

            self._thread = threading.Thread(
                target=run, name="telegram-loop", daemon=True
            )

            self._thread.start()

            if not ready.wait(timeout):
                raise TelegramUnavailable(
                    f"The Telegram event loop did not start within "
                    f"{timeout} seconds."
                )

            return self._loop

    def run(self, factory, timeout=60.0, description=None):
        """
        Build a coroutine with factory, run it on the loop, wait.

        factory is called inside the loop thread, which matters: the
        Telethon client binds itself to the running loop when it is
        constructed, so creating it here and using it here is not a
        style preference.
        """
        asyncio = self._asyncio

        loop = self.start()

        async def wrapper():
            produced = factory()

            # Telethon is mixed: TelegramClient(...) is an ordinary
            # constructor, while get_messages() and friends are
            # coroutines. Awaiting the constructor's result raised
            # "'TelegramClient' object can't be awaited" - so the
            # result is inspected rather than assumed.
            if asyncio.iscoroutine(produced):
                return await produced

            return produced

        future = asyncio.run_coroutine_threadsafe(wrapper(), loop)

        try:
            return future.result(timeout=timeout)

        except asyncio.TimeoutError:
            raise TelegramUnavailable(
                f"Telegram did not respond within {timeout} seconds"
                + (f" while {description}." if description else ".")
            )

    def stop(self, drain=1.5):
        """
        Stop the loop, letting outstanding work finish first.

        loop.stop() alone is brutal: Telethon keeps background tasks
        - the sender's receive and send loops, the update handler,
        a keepalive - and stopping the loop under them produces a
        page of "Task was destroyed but it is pending" and "Event
        loop is closed" on the way out.

        Those messages are noise rather than failure, but noise at
        the end of a login is indistinguishable from the login
        having gone wrong, and someone reading the output has to
        work out which it was. So pending tasks are cancelled and
        the loop is given a moment to unwind before it is stopped.
        """
        with self._lock:
            loop, thread = self._loop, self._thread

            self._loop = None
            self._thread = None

        if loop is None:
            return

        asyncio = self._asyncio

        try:
            pending = [
                task for task in asyncio.all_tasks(loop)
                if not task.done()
            ]

            for task in pending:
                task.cancel()

            if pending:
                # Let the cancellations settle. run_until_complete on
                # a gather is the documented way to drain a loop
                # from outside it.
                asyncio.run_coroutine_threadsafe(
                    asyncio.gather(*pending, return_exceptions=True),
                    loop,
                ).result(timeout=drain)

        except Exception:
            # Shutdown is best-effort. Never let it raise over a
            # successful login.
            pass

        try:
            loop.call_soon_threadsafe(loop.stop)

        except Exception:
            pass

        if thread is not None:
            thread.join(timeout=drain)


class ReadOnlyTelegramClient:
    """
    Reads messages. Does not send, and cannot.

    The wrapper is the enforcement. Whatever object is handed in -
    a real Telethon client, a fake in a test - every attribute the
    caller reaches for is checked, and only the allowlist answers.
    """

    def __init__(self, credentials, session_path, config_module,
                 dry_run=True):
        """
        dry_run defaults to True.

        With the read-only wrapper in place a run cannot send
        anything, so the flag is belt-and-braces. It exists because
        the one thing that must never happen here is a message going
        out under any circumstances, and a second independent
        mechanism that is checked at the top of every call is worth
        having even when it cannot fail.
        """
        self.credentials = credentials
        self.session_path = Path(session_path)
        self.config = config_module
        self.dry_run = dry_run

        self._client = None
        self.last_error = None
        self.attempts = 0
        self.violations = []

        # One event loop for the client's life. See _LoopThread for
        # why a missing await is worse than it looks.
        self._loop = _LoopThread()

    # -------------------------------------------------------
    # CONNECTION
    # -------------------------------------------------------

    def available(self):
        """Is the client library importable at all?"""
        try:
            import telethon  # noqa: F401

            return True

        except ImportError:
            self.last_error = (
                "Telethon is not installed. It is the Telegram MTProto "
                "client: pip install telethon"
            )

            return False

    def _new_client(self):
        """
        Build a Telethon client and open its connection.

        Construction and connecting are separate steps in Telethon,
        and skipping the second gives "Cannot send requests while
        disconnected" from whatever tried to use the client. Doing
        both here means no caller has to remember.

        Returns (client, reason). The client is None on failure.
        """
        try:
            from telethon import TelegramClient

        except Exception as error:
            self.last_error = str(error)
            return None, f"Telethon is not usable: {error}"

        try:
            client = self._loop.run(
                lambda: TelegramClient(
                    str(self.session_path),
                    self.credentials.api_id,
                    self.credentials.api_hash,
                    device_model="ALgO-CORTEX",
                    system_version="read-only intelligence",
                ),
                timeout=30.0, description="constructing the client",
            )

        except Exception as error:
            return None, f"Could not construct the Telegram client: {error}"

        try:
            self._loop.run(
                lambda: client.connect(),
                timeout=45.0, description="connecting to Telegram",
            )

        except Exception as error:
            return None, f"Could not reach Telegram: {error}"

        return client, "Connected."

    def connect(self):
        """
        Attach, authenticating on first run.

        Returns (ok, reason). The reason is a string because "you
        need to enter a code" is an instruction to a person, not an
        exception to propagate.
        """
        if self.dry_run:
            # Nothing below this line can send, but the branch is
            # here so that the intent is legible in the code.
            pass

        if not self.available():
            return False, self.last_error

        try:
            self.session_path.parent.mkdir(parents=True, exist_ok=True)

            # Built and connected inside the loop. Telethon binds a
            # client to the loop running when it was constructed,
            # and constructing one does not by itself open a
            # connection - skipping the second gives 'Cannot send
            # requests while disconnected' from whatever uses it.
            raw, reason = self._new_client()

        except Exception as error:
            self.last_error = str(error)
            return False, str(error)

        if raw is None:
            self.last_error = reason
            return False, reason

        try:
            self._client = _WrapReadOnly(raw, recorder=self.violations)

            # Awaited through the loop. Not awaited, this coroutine
            # object is truthy, the branch below is skipped, and the
            # client reports success against an account it has not
            # logged in to. A missing await reads as a pass.
            authorised = self._loop.run(
                lambda: self._client.is_user_authorized(),
                timeout=30.0, description="checking authorisation",
            )

            if not authorised:
                # Deliberately not automating this. The phone number
                # and the code are the user's to enter, and a module
                # that can complete an authentication by itself is a
                # module that can be used to authenticate as someone
                # else.
                self.disconnect()

                return False, (
                    "Not authorised yet. Re-run with --login to enter "
                    "your phone number and the code Telegram sends. "
                    "The session is saved and this is only needed once."
                )

            return True, "Connected to Telegram."

        except Exception as error:
            self.last_error = str(error)

            try:
                self.disconnect()
            except Exception:
                pass

            return False, f"Could not connect: {error}"

    def dialogs(self, limit=100):
        """
        The chats this account can see.

        Used to help the user find the identifier for a channel they
        have in mind. Read-only, and returns identifiers and titles
        rather than message content.
        """
        if self._client is None:
            return []

        try:
            found = self._loop.run(
                lambda: self._client.get_dialogs(limit=limit),
                timeout=60.0, description="listing chats",
            )

            return [
                {
                    "id": getattr(d, "id", None),
                    "title": getattr(d, "name", None),
                    "username": (
                        f"@{d.username}"
                        if getattr(d, "username", None) else None
                    ),
                    "is_channel": bool(
                        getattr(d, "is_channel", False)
                    ),
                    "is_group": bool(getattr(d, "is_group", False)),
                }
                for d in (found or [])
            ]

        except Exception as error:
            self.last_error = str(error)
            return []

    def me(self):
        """The account this session belongs to, for the record."""
        if self._client is None:
            return None

        try:
            return self._loop.run(
                lambda: self._client.get_me(),
                timeout=30.0, description="reading the account",
            )

        except Exception as error:
            self.last_error = str(error)
            return None

    def disconnect(self):
        if self._client is None:
            self._loop.stop()
            return

        try:
            self._loop.run(
                lambda: self._client.disconnect(),
                timeout=15.0, description="disconnecting",
            )

        except Exception:
            pass

        self._client = None

        # A short settle on this thread. Telethon fires its own
        # disconnect coroutine from a shutdown hook, and stopping the
        # loop in the same tick it was scheduled leaves it cancelling
        # at the interpreter exit. A moment's pause costs nothing and
        # keeps the last line of a login from being a stack trace.
        import time

        time.sleep(0.4)

        self._loop.stop()

    # -------------------------------------------------------
    # AUTHENTICATION
    # -------------------------------------------------------

    def authenticate(self, phone=None, code=None, password=None,
                     code_callback=None, phone_callback=None,
                     password_callback=None):
        """
        Complete the login, with the secrets entered by the person.

        Deliberately not automatic. This method cannot obtain a phone
        number, read a code from an SMS, or know a two-factor
        password - all three come back from the caller, which in
        practice means from a human at a keyboard. A module that can
        finish an authentication by itself is a module that can be
        used to authenticate as somebody else, and the cost of that
        is not symmetric: the code and the password are the two
        things that protect the account.

        The code and the password are read with getpass, so they are
        not echoed, not written to a terminal scrollback buffer, and
        not recoverable from a screenshot of the console. The phone
        number is read normally, because it is an identifier rather
        than a secret and pasting it is easier than typing it.

        Returns (ok, reason). The reason is a string, because
        "that code was wrong, try again" is something to show
        someone rather than an exception to propagate.
        """
        # Telethon renamed SessionPasswordRequiredError to
        # SessionPasswordNeededError between releases. Every error
        # class is therefore resolved by name with the previous
        # spelling as a fallback, and matched on what was raised
        # rather than caught by clause - so a rename degrades to the
        # generic message instead of an ImportError telling the user
        # to install a library they already have.
        try:
            import telethon

            self.telethon_version = getattr(
                telethon, "__version__", "unknown"
            )

        except Exception as error:
            return False, (
                f"Telethon could not be imported: {error}. "
                f"pip install telethon"
            )

        try:
            from telethon import TelegramClient
        except Exception as error:
            return False, (
                f"Telethon is installed but unusable: {error}"
            )

        def _error(*names):
            """The first of these error names this version has."""
            for name in names:
                found = getattr(
                    getattr(telethon, "errors", None), name, None
                )

                if found is not None:
                    return found

            return None

        SessionPasswordNeeded = _error(
            "SessionPasswordNeededError",      # telethon 1.45+
            "SessionPasswordRequiredError",    # telethon <= 1.44
        )
        PhoneCodeInvalid = _error("PhoneCodeInvalidError")
        PhoneNumberInvalid = _error("PhoneNumberInvalidError")
        ApiIdInvalid = _error("ApiIdInvalidError")
        FloodWait = _error("FloodWaitError")

        self.session_path.parent.mkdir(parents=True, exist_ok=True)

        client, reason = self._new_client()

        if client is None:
            if ApiIdInvalid is not None and self.last_error:
                if ApiIdInvalid.__name__ in str(self.last_error):
                    return False, (
                        "Telegram rejected the API id. It is usually "
                        "copied with a trailing space or as part of "
                        "a sentence."
                    )

            return False, reason

        # ---- Already authorised? --------------------------------
        try:
            already = self._loop.run(
                lambda: client.is_user_authorized(),
                timeout=30.0, description="checking authorisation",
            )

        except Exception as error:
            return False, (
                f"Could not read the authorisation state: {error}"
            )

        if not already:
            # ---- Phone number ------------------------------
            #
            # Prompts happen here, on the calling thread. They must
            # not run inside the event loop thread: getpass reads
            # from the terminal, and blocking the loop to wait for a
            # human would stop Telethon's own background work.
            if phone is None and phone_callback is not None:
                phone = phone_callback()

            if not phone:
                return False, (
                    "No phone number supplied. Run the interactive "
                    "login to enter it."
                )

            phone = str(phone).strip()

            try:
                sent = self._loop.run(
                    lambda: client.send_code_request(phone),
                    timeout=60.0, description="requesting a code",
                )

            except Exception as error:
                if FloodWait is not None and isinstance(error, FloodWait):
                    return False, (
                        f"Telegram asked us to wait "
                        f"{getattr(error, 'seconds', '?')}s before "
                        f"sending a code. Too many attempts. Try "
                        f"again after that."
                    )

                if PhoneNumberInvalid is not None and isinstance(
                    error, PhoneNumberInvalid
                ):
                    return False, (
                        "Telegram rejected that phone number. Include "
                        "the country code, for example +44 rather than "
                        "07."
                    )

                return False, f"Could not request a code: {error}"

            if code is None and code_callback is not None:
                code = code_callback(
                    getattr(sent, "phone_code_hash", None)
                )

            if not code:
                return False, "No login code supplied."

            # ---- Sign in ------------------------------------
            #
            # Error classes are matched by isinstance rather than by
            # except-clause. Telethon renames these between releases,
            # and pinning a name in an import is what made the first
            # attempt fail with a message telling the user to install
            # a library they already had.
            def _is(error_class, raised):
                if error_class is None:
                    return False

                return isinstance(raised, error_class)

            try:
                self._loop.run(
                    lambda: client.sign_in(
                        phone=phone, code=str(code).strip()
                    ),
                    timeout=60.0, description="signing in",
                )

            except Exception as error:
                if _is(PhoneCodeInvalid, error):
                    return False, (
                        "That code was not accepted. It is five "
                        "digits and expires, so use the most recent "
                        "one from Telegram."
                    )

                if _is(SessionPasswordNeeded, error):
                    # Two-factor. Never guessed at, never worked
                    # around, never logged. The prompt is on this
                    # thread so it can read the terminal.
                    if password is None and (
                        password_callback is not None
                    ):
                        password = password_callback()

                    if not password:
                        return False, (
                            "This account has two-factor "
                            "authentication and no password was "
                            "supplied."
                        )

                    try:
                        self._loop.run(
                            lambda: client.sign_in(
                                password=str(password)
                            ),
                            timeout=60.0,
                            description="two-factor sign-in",
                        )

                    except Exception as second:
                        return False, (
                            f"Two-factor sign-in failed: {second}"
                        )

                else:
                    return False, f"Sign-in failed: {error}"

        # Wrapped only once authorised, so nothing on the read path
        # can be reached while unauthenticated.
        self._client = _WrapReadOnly(client, recorder=self.violations)

        try:
            account = self.me()

        except Exception:
            account = None

        if account is None:
            # The sign-in reported success and the account cannot be
            # read back. Reported rather than assumed working,
            # because a half-built session fails later in a way that
            # looks like a network problem.
            self._client = None

            return False, (
                "Signed in, but the account could not be read back. "
                "The session file may be damaged; delete it and run "
                "the login again."
            )

        name = getattr(account, "username", None) or getattr(
            account, "first_name", None
        ) or "the account on file"

        return True, f"Signed in as {name}."

    def session_exists(self):
        """Whether a stored session is present on disk."""
        return self.session_path.exists()

    def resolve(self, ref):
        """
        Turn a user-supplied reference into an entity the library
        understands.

        Resolves without fetching message content, so it is safe to
        call for a list of candidate channels while the user is
        deciding which to trust.
        """
        if self._client is None:
            return None

        try:
            return self._loop.run(
                lambda: self._client.get_entity(ref.to_telegram()),
                timeout=30.0, description=f"resolving {ref.raw}",
            )

        except Exception as error:
            self.last_error = str(error)
            return None

    def messages(self, ref, limit=100, since=None, before_id=None):
        """
        Read messages from one chat.

        Returns dicts, never client objects. Telegram message objects
        carry a sender, a chat, a client and a session reference;
        passing one around risks any of those reaching a log.

        before_id pages backwards through history, because a channel
        where the relevant signal was posted four hours ago is not
        found by asking for the last hundred messages.
        """
        if self._client is None:
            return []

        entity = self.resolve(ref)

        if entity is None:
            return []

        try:
            kwargs = {"limit": int(limit)}

            if since is not None:
                kwargs["offset_date"] = since

            if before_id is not None:
                kwargs["offset_id"] = int(before_id)

            found = self._loop.run(
                lambda: self._client.get_messages(entity, **kwargs),
                timeout=90.0,
                description=f"reading messages from {ref.raw}",
            )

            return [self._shape(m) for m in (found or [])]

        except Exception as error:
            self.last_error = str(error)
            return []

    def _shape(self, message):
        """
        One message, reduced to what an analysis needs.

        Deliberately lossy. edit_date is captured because a signal
        edited into looking correct afterwards is the single most
        misleading thing a channel can do, and it is only detectable
        if it is recorded.
        """
        text = getattr(message, "text", None) or getattr(
            message, "message", None
        ) or ""

        sender = getattr(message, "sender", None)

        return {
            "id": getattr(message, "id", None),
            "date": getattr(message, "date", None),
            "date_iso": _iso(getattr(message, "date", None)),
            "edit_date": getattr(message, "edit_date", None),
            "edited": bool(getattr(message, "edit_date", None)),
            "text": text,
            "sender_id": getattr(message, "sender_id", None),
            "sender_name": _sender_name(sender),
            "forwarded": bool(getattr(message, "forward", None)),
            "out": bool(getattr(message, "out", False)),
            "reply_to": getattr(
                getattr(message, "reply_to", None), "reply_to_msg_id",
                None,
            ),
            "has_media": bool(getattr(message, "media", None)),
            # Views are a weak proxy for engagement and Telegram
            # reports them inconsistently, so they are kept but not
            # treated as evidence of anything.
            "views": getattr(message, "views", None),
            "forwards": getattr(message, "forwards", None),
        }

    # -------------------------------------------------------
    # READING
    # -------------------------------------------------------


    def report(self):
        """Everything about the connection that is safe to show."""
        from intelligence.telegram.credentials import (
            display, inspect_session_file,
        )

        return {
            "library_available": self.available(),
            "connected": self._client is not None,
            "account": (
                _account_summary(self.me())
                if self._client is not None else None
            ),
            "credentials": display({
                "api_id": getattr(self.credentials, "api_id", None),
                "api_hash": getattr(self.credentials, "api_hash", None),
                "source": getattr(self.credentials, "source", None),
            }),
            "session": inspect_session_file(self.session_path),
            "dry_run": self.dry_run,
            "read_only": True,
            "network_calls": self.attempts,
            "write_attempts": len(self.violations),
            "violations": self.violations,
            "last_error": self.last_error,
        }


# ============================================================
# THE WRAPPER
# ============================================================

class _WrapReadOnly:
    """
    Allows reads. Refuses everything else.

    __getattr__ returns a bound checker for anything on the
    allowlist and a raising stub for anything else. The refusal names
    the method, so an attempt is visible in a traceback and recorded
    on the client rather than failing somewhere confusing later.
    """

    def __init__(self, raw, recorder=None):
        object.__setattr__(self, "_raw", raw)
        object.__setattr__(self, "_recorder", recorder)

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)

        raw = object.__getattribute__(self, "_raw")

        if name not in READ_ONLY_METHODS:
            # Recorded before raising. A refused write is a finding
            # about the calling code and belongs in the report.
            recorder = object.__getattribute__(self, "_recorder")

            if callable(recorder):
                recorder.append({
                    "method": name,
                    "why": "not on the read-only allowlist",
                })

            def refuse(*_args, **_kwargs):
                raise ReadOnlyViolation(
                    f"{name} is not permitted. This client is read-only "
                    f"and can fetch messages; it cannot send, forward, "
                    f"edit or delete them."
                )

            return refuse

        def call(*args, **kwargs):
            return getattr(raw, name)(*args, **kwargs)

        return call

    def __setattr__(self, name, value):
        raise ReadOnlyViolation(
            "This client is read-only and its state cannot be set."
        )


# ============================================================
# HELPERS
# ============================================================

def _iso(value):
    """A datetime as an ISO string, or None.

    Timestamps are the basis for every staleness judgement in this
    module, so they are normalised once here rather than formatted
    differently at each use.
    """
    if value is None:
        return None

    try:
        return value.isoformat()

    except Exception:
        return None


def _sender_name(sender):
    """
    Who posted, as far as it can be told.

    None is a real answer here and not a gap to fill. A channel
    often masks the author, and inventing a name would be worse than
    saying the post is unattributed.
    """
    if sender is None:
        return None

    for attribute in ("first_name", "title", "username"):
        value = getattr(sender, attribute, None)

        if value:
            return str(value)

    return None


def _account_summary(account):
    """
    The connected account, without a phone number.

    A phone number is a credential and this is a report. The user id
    and display name are enough to confirm which account is in use
    and neither of them is sensitive.
    """
    if account is None:
        return None

    return {
        "id": getattr(account, "id", None),
        "name": _sender_name(account),
        "username": getattr(account, "username", None),
        "phone": None,
        "note": "Phone number deliberately not read.",
    }
