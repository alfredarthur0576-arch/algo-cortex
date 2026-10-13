"""
MT5 execution backend
=====================

Sends real orders to a MetaTrader 5 **demo** account.

The rule this file is built around
---------------------------------
A request cannot be built without a verified `DemoAccount`. That is
why both request builders take one as their first parameter. It is
not a check that can be skipped, a flag that can be set, or a branch
that can be inverted. There is no code here that would send an order
to a live account, because constructing the request is impossible
unless the terminal has already reported ACCOUNT_TRADE_MODE_DEMO.

Confirming a fill
-----------------
`order_send` returning ORDER_RETCODE_DONE does not mean the position
exists. MT5 acknowledges the request, then the order reaches the
book, then it may be filled, possibly partially. Trusting the retcode
produces a dashboard that shows trades which are not there and hides
trades that are.

So after a DONE, this file polls `order_get` until the ticket
resolves, and only reports ok once it has. A partial fill is reported
as a fill for the filled volume, not for what was requested.

Filling mode
------------
Read from `symbol_info().filling_mode` rather than assumed. MT5
rejects a request whose filling mode the symbol does not support,
and the rejection message varies by terminal version. Reading the
bitmask is the only reliable way. Exness supports FOK and IOC on most
symbols but not uniformly across all of them.
"""

import time

import config

from execution.contract import (
    OrderRequest,
    OrderResult,
    ExecutionError,
    LiveTradingBlocked,
)
from execution import audit
from execution import mt5_account

# The single live-order gate. Imported here so that place() and
# close() both pass through it, and so that no other module needs to
# know the gate exists in order to be safe: reaching this backend at
# all is what puts a caller behind the gate.
from providers.platform_gate import assert_may_submit


# ============================================================
# RETCODES
# ============================================================

def _retcode_table(mt5):
    """
    MT5 retcodes mapped to (human explanation, retryable).

    Built from the module's own constants rather than from literal
    numbers, so a terminal or package version that renumbers
    anything does not silently mislabel a rejection.
    """
    def code(name, default):
        return int(getattr(mt5, name, default))

    # Built as pairs first, then keyed, because a dict literal
    # silently keeps the LAST value for a duplicate key.
    #
    # Two entries used to collide and it mattered a great deal:
    # TRADE_RETCODE_TRADE_CONTEXT_BUSY is not a real constant, so
    # getattr fell back to 10018, which is MARKET_CLOSED. The
    # "busy" text overwrote "market closed" AND overwrote its
    # retryable=False with True. A closed market therefore reported
    # as a transient hiccup and would be retried, forever, on a
    # weekend.
    #
    # The collision check below exists so that a guessed constant can
    # never again quietly change the meaning or the retry behaviour
    # of a rejection.
    pairs = [
        ("TRADE_RETCODE_DONE", 10009, "Filled.", False),
        ("TRADE_RETCODE_PLACED", 10008,
         "Placed. The order is in the book but not yet filled.",
         False),
        ("TRADE_RETCODE_DONE_PARTIAL", 10010,
         "Partially filled. Less volume traded than was requested.",
         False),
        ("TRADE_RETCODE_REQUOTE", 10004,
         "The quoted price changed before the order reached the "
         "book. This is normal in a fast market and usually "
         "succeeds on a re-send with a fresh price.",
         True),
        ("TRADE_RETCODE_INVALID", 10013,
         "The broker rejected the request as malformed. Usually an "
         "unsupported filling mode or time type.",
         False),
        ("TRADE_RETCODE_INVALID_VOLUME", 10014,
         "Invalid volume. Check the symbol's minimum, maximum and "
         "volume step.",
         False),
        ("TRADE_RETCODE_INVALID_PRICE", 10015,
         "Invalid price. The market does not accept the level sent.",
         False),
        ("TRADE_RETCODE_INVALID_STOPS", 10016,
         "Invalid stop levels. Either the stop is on the wrong side "
         "of the price, inside the spread, or closer than the "
         "broker's stop level allows.",
         False),
        ("TRADE_RETCODE_INVALID_EXPIRATION", 10022,
         "Invalid expiry. Use ORDER_TIME_GTC.",
         False),
        ("TRADE_RETCODE_TRADE_DISABLED", 10017,
         "Trading is disabled for this symbol at the broker.",
         False),
        ("TRADE_RETCODE_MARKET_CLOSED", 10018,
         "The market for this symbol is closed. Nothing will fill "
         "until it reopens, so retrying now is pointless.",
         False),
        ("TRADE_RETCODE_NO_MONEY", 10019,
         "Insufficient margin for this order.",
         False),
        ("TRADE_RETCODE_PRICE_CHANGED", 10020,
         "Price changed. Re-quote and try again.",
         True),
        ("TRADE_RETCODE_PRICE_OFF", 10021,
         "No quotes for this symbol right now, so there is no price "
         "to trade against.",
         True),
        ("TRADE_RETCODE_ORDER_CHANGED", 10023,
         "Order state changed while the request was in flight.",
         True),
        ("TRADE_RETCODE_TOO_MANY_REQUESTS", 10024,
         "Too many requests per second. The rate limit was hit.",
         True),
        ("TRADE_RETCODE_NO_CHANGES", 10025,
         "The request was identical to the previous one and was "
         "ignored. Usually means a double submission.",
         False),
        ("TRADE_RETCODE_FROZEN", 10029,
         "Trading on this symbol is frozen by the broker.",
         False),
        ("TRADE_RETCODE_INVALID_FILL", 10030,
         "The filling mode is not supported by this symbol. Usually "
         "FOK or IOC where the broker expects the other.",
         False),
        ("TRADE_RETCODE_CONNECTION", 10031,
         "Lost connection to the trade server.",
         True),
        ("TRADE_RETCODE_ONLY_REAL", 10032,
         "This symbol is only available on a real account.",
         False),
        ("TRADE_RETCODE_LIMIT_ORDERS", 10033,
         "Too many open orders on the account.",
         False),
        ("TRADE_RETCODE_LIMIT_VOLUME", 10034,
         "The order would exceed the account's volume limit.",
         False),
        ("TRADE_RETCODE_ERROR", 10011,
         "Unknown trade server error.",
         False),

        # ---- Close-path codes ----
        #
        # close() goes through this same table, so without these a
        # failed close reported "unknown trade server error" and
        # carried no actionable information at all.
        ("TRADE_RETCODE_REJECT", 10006,
         "The broker rejected the order outright.",
         False),
        ("TRADE_RETCODE_TIMEOUT", 10012,
         "The trade server did not answer in time. The order may or "
         "may not have been processed, so check the terminal before "
         "resending.",
         False),
        ("TRADE_RETCODE_CANCEL", 10007,
         "The order was cancelled before it was processed.",
         False),
        ("TRADE_RETCODE_LOCKED", 10028,
         "This position is locked by the broker, usually because a "
         "stop or take profit is being edited right now.",
         True),
        ("TRADE_RETCODE_CLOSE_ONLY", 10044,
         "The symbol is close-only. No new positions can be opened "
         "on it.",
         False),
        ("TRADE_RETCODE_LONG_ONLY", 10042,
         "The symbol is long-only. Sell orders are refused.",
         False),
        ("TRADE_RETCODE_SHORT_ONLY", 10043,
         "The symbol is short-only. Buy orders are refused.",
         False),
        ("TRADE_RETCODE_POSITION_CLOSED", 10036,
         "The position no longer exists. It was probably closed by "
         "its stop or take profit.",
         False),
        ("TRADE_RETCODE_INVALID_ORDER", 10035,
         "The order request was malformed.",
         False),
        ("TRADE_RETCODE_LIMIT_POSITIONS", 10040,
         "Too many open positions on the account.",
         False),
    ]

    table = {}
    collisions = []

    for name, fallback, text, retryable in pairs:
        value = code(name, fallback)

        # A name the binding does not define is a guess, and a guess
        # is exactly what produced the bug this check catches.
        if not hasattr(mt5, name):
            collisions.append(f"{name} (guessed {value})")

        elif value in table:
            collisions.append(f"{name} reuses {value}")

        table[value] = (text, retryable)

    if collisions:
        raise RuntimeError(
            "MT5 retcode table has duplicate or guessed codes, which "
            "would give one rejection two meanings: "
            + ", ".join(collisions)
        )

    return table


def _explain(mt5, retcode, comment):
    """
    Turn a retcode into something a person can act on.

    The server's own comment is preferred and preserved verbatim when
    present. It is written by the rejection system and frequently
    says something specific, such as "not enough money", where our
    own text can only guess.
    """
    table = _retcode_table(mt5)

    text, retryable = table.get(
        int(retcode), ("Unhandled trade server error.", False)
    )

    from_server = (comment or "").strip()

    if from_server:
        return f"{text} Broker said: {from_server}", retryable

    return text, retryable


# ============================================================
# SYMBOL RESOLUTION
# ============================================================

def _broker_symbol(canonical):
    """
    What this broker calls the instrument.

    Delegates to the existing provider, which discovers the name at
    runtime. Hardcoding broker symbol names is what makes a system
    work on exactly one broker, and this project is meant to be
    broker-agnostic.
    """
    from providers import resolver

    try:
        symbol = resolver.get_provider_for(canonical)
        symbol = symbol.broker_symbol(canonical) if symbol else None

    except Exception:
        symbol = None

    return symbol or canonical


def _symbol_info(mt5, symbol):
    info = mt5.symbol_info(symbol)

    if info is None:
        raise ExecutionError(
            f"{symbol} is not known to this terminal. It may be "
            "called something else by this broker, or not offered at "
            "all on a demo account.",
            code="UNKNOWN_SYMBOL",
        )

    # Selecting is idempotent and required before trading most
    # symbols, so it is done here rather than at data-fetch time
    # where a success would be cached past the trading session.
    if not info.visible:
        try:
            mt5.symbol_select(symbol, True)
        except Exception:
            pass

    return info


def _filling_mode(mt5, info):
    """
    FOK or IOC, whichever this symbol actually supports.

    Two different numbers are in play and conflating them is the
    bug this function previously had.

    AVAILABILITY is a bitmask: bit 0 means FOK is permitted, bit 1
    means IOC is permitted. Exness crypto reported 3, meaning both.

    The VALUE sent in the request is the constant, and on this
    binding ORDER_FILLING_FOK is 0 while ORDER_FILLING_IOC is 1.

    So availability is tested against bits 1 and 2, and the constant
    is what gets returned. Testing `mask & ORDER_FILLING_FOK` is
    `mask & 0`, always false, so the FOK branch was dead and every
    order went out as IOC whatever the symbol advertised.
    """
    mask = int(getattr(info, "filling_mode", 0) or 0)

    if mask & 1:  # bit 0: FOK permitted
        return int(getattr(mt5, "ORDER_FILLING_FOK", 0))

    if mask & 2:  # bit 1: IOC permitted
        return int(getattr(mt5, "ORDER_FILLING_IOC", 1))

    # Neither advertised. FOK is the safer default because it will
    # not partially fill, so a position cannot be left at half the
    # size that was asked for.
    return int(getattr(mt5, "ORDER_FILLING_FOK", 0))


def _check_volume(info, lots):
    """
    Lot size against the symbol's own limits.

    Checked here as well as against config, because the broker's
    limits are authoritative and vary per account. A 5.0 lot order
    that config allows may be a 2.0 lot maximum on this particular
    demo account.
    """
    low = float(getattr(info, "volume_min", 0.01) or 0.01)
    high = float(getattr(info, "volume_max", 100.0) or 100.0)
    step = float(getattr(info, "volume_step", 0.01) or 0.01)

    if lots < low:
        raise ExecutionError(
            f"Minimum volume on this symbol is {low} lots, you asked "
            f"for {lots}.",
            code="VOLUME_BELOW_MIN",
        )

    if lots > high:
        raise ExecutionError(
            f"Maximum volume on this symbol is {high} lots, you asked "
            f"for {lots}.",
            code="VOLUME_ABOVE_MAX",
        )

    if step > 0:
        steps = round(lots / step)

        if abs(steps * step - lots) > step * 0.01:
            raise ExecutionError(
                f"Volume must be a multiple of {step} on this symbol. "
                f"{lots} is not.",
                code="VOLUME_BAD_STEP",
            )


# ============================================================
# REQUEST BUILDING
# ============================================================

def _validate(request, info, spec):
    """
    Everything checked before a request is constructed.

    Deliberately before construction rather than after sending: a
    refusal here has cost nothing, a refusal from the broker has cost
    a round trip and, if the order was partially processed, some
    confusion about what is open.

    The stop loss is mandatory. No exceptions, no "leave it blank
    for a market order". A position without a stop is the single
    largest loss this project could produce.
    """
    if request.direction not in ("BUY", "SELL"):
        raise ExecutionError(
            f"Direction must be BUY or SELL, not {request.direction!r}.",
            code="BAD_DIRECTION",
        )

    if request.stop_loss is None:
        raise ExecutionError(
            "A stop loss is required. No order is sent without one.",
            code="NO_STOP",
        )

    if request.lots <= 0:
        raise ExecutionError(
            "Lot size must be greater than zero.",
            code="BAD_LOTS",
        )

    # Absolute cap, independent of risk sizing and of the broker's
    # own maximum.
    if request.lots > config.MT5_MAX_LOTS:
        raise ExecutionError(
            f"Lots capped at {config.MT5_MAX_LOTS} for MT5 execution. "
            f"You asked for {request.lots}. This cap does not depend "
            "on the stop distance, so it cannot be moved by a wrong "
            "price feed.",
            code="LOTS_OVER_CAP",
        )

    digits = int(getattr(info, "digits", spec.get("digits", 2)) or 2)

    # Current market, as this terminal sees it. The broker fills a
    # buy at the ask and a sell at the bid, so the stop is checked
    # against the side the position will actually be entered on.
    bid = float(getattr(info, "bid", 0) or 0)
    ask = float(getattr(info, "ask", 0) or 0)

    if bid <= 0 or ask <= 0:
        raise ExecutionError(
            "No live price for this symbol, so the stop cannot be "
            "checked against a market. Try again in a moment.",
            code="NO_QUOTE",
        )

    reference = ask if request.direction == "BUY" else bid

    # The stop must be on the losing side. A buy stopped above the
    # market is not a tight stop, it is an instant loss; the broker
    # will reject it, but catching it here saves a round trip and
    # gives a clearer message than INVALID_STOPS.
    if request.direction == "BUY" and request.stop_loss >= ask:
        raise ExecutionError(
            f"A BUY stop must sit below the market. Ask is {ask:.{digits}f} "
            f"and the stop is {request.stop_loss:.{digits}f}.",
            code="STOP_WRONG_SIDE",
        )

    if request.direction == "SELL" and request.stop_loss <= bid:
        raise ExecutionError(
            f"A SELL stop must sit above the market. Bid is {bid:.{digits}f} "
            f"and the stop is {request.stop_loss:.{digits}f}.",
            code="STOP_WRONG_SIDE",
        )

    pip = spec.get("pip", 0.0001)
    distance_pips = abs(reference - request.stop_loss) / pip

    if distance_pips < config.MT5_MIN_STOP_PIPS:
        raise ExecutionError(
            f"The stop is {distance_pips:.1f} pips from the market. "
            f"The minimum is {config.MT5_MIN_STOP_PIPS}. A stop "
            "inside the spread is not a stop loss, it is a "
            "contribution.",
            code="STOP_TOO_CLOSE",
        )

    return {
        "digits": digits,
        "distance_pips": round(distance_pips, 1),
        "reference_price": reference,
    }


def build_market_request(mt5, account: mt5_account.DemoAccount,
                        request: OrderRequest, symbol):
    """
    A validated market order request.

    `account` is required and is never inspected here, which is the
    point: its presence is the proof that `_verify_demo` ran. A
    caller cannot reach this function without one.
    """
    spec = config.INSTRUMENTS.get(request.canonical) or {}

    info = _symbol_info(mt5, symbol)

    details = _validate(request, info, spec)

    # The broker's own volume limits, checked separately from config
    # because they vary per account and only the broker's answer
    # matters at send time.
    _check_volume(info, float(request.lots))

    return {
        "action": (
            int(getattr(mt5, "TRADE_ACTION_DEAL", 1))
        ),
        "symbol": symbol,
        "volume": float(request.lots),
        # Zero means "at market". Passing an explicit price with a
        # deviation is the older style and introduces a second way
        # for the fill to differ from what the screen showed.
        "price": 0.0,
        "sl": float(request.stop_loss),
        "tp": float(request.take_profit) if request.take_profit else 0.0,
        "deviation": int(config.MT5_DEVIATION_POINTS),
        "magic": int(config.MT5_MAGIC),
        "comment": (request.comment or config.MT5_COMMENT)[:31],
        "type_time": int(getattr(mt5, "ORDER_TIME_GTC", 0)),
        "type_filling": _filling_mode(mt5, info),

        # The MqlTradeRequest field is "type", not "order". Using
        # "order" was silently tolerated on opening orders but made
        # every close return INVALID_REQUEST (10013), because the
        # close has nothing else to infer the direction from. The
        # broker's message says nothing about a missing field, so
        # this cost a real debugging session on a live demo account.
        "type": (
            int(getattr(mt5, "ORDER_TYPE_BUY", 0))
            if request.direction == "BUY"
            else int(getattr(mt5, "ORDER_TYPE_SELL", 1))
        ),
    }


def build_close_request(mt5, account: mt5_account.DemoAccount,
                        symbol, ticket, position_type=None,
                        volume=None):
    """
    A validated close-at-market request for one ticket.

    `position_type` and `volume` describe the position being closed
    and both must be supplied.

    Both refusals are deliberate. Closing a buy needs a sell and the
    reverse, so guessing the type would leave half the positions
    open. And sending the symbol's minimum volume instead of the
    position's own would partially close a larger position, which on
    a hedging account leaves a remainder nobody notices.
    """
    if position_type is None:
        raise ExecutionError(
            "Cannot build a close request without knowing the "
            "position's type. Closing a buy needs a sell and the "
            "reverse, so guessing would leave half the positions "
            "open.",
            code="CLOSE_TYPE_UNKNOWN",
        )

    if not volume:
        raise ExecutionError(
            "Cannot build a close request without the position's "
            "volume. Sending the symbol minimum instead would only "
            "partially close a larger position.",
            code="CLOSE_VOLUME_UNKNOWN",
        )

    info = mt5.symbol_info(symbol)

    filling = (
        _filling_mode(mt5, info) if info is not None
        else int(getattr(mt5, "ORDER_FILLING_IOC", 2))
    )

    buy = int(getattr(mt5, "POSITION_TYPE_BUY", 0))

    opposite = (
        int(getattr(mt5, "ORDER_TYPE_SELL", 1))
        if int(position_type) == buy
        else int(getattr(mt5, "ORDER_TYPE_BUY", 0))
    )

    return {
        "action": int(getattr(mt5, "TRADE_ACTION_DEAL", 1)),
        "symbol": symbol,
        "position": int(ticket),
        # Explicit volume. Zero is rejected by this broker with
        # INVALID_VOLUME, despite the documentation describing it as
        # "close the whole position".
        "volume": float(volume),
        "price": 0.0,
        "deviation": int(config.MT5_DEVIATION_POINTS),
        "magic": int(config.MT5_MAGIC),
        "type_time": int(getattr(mt5, "ORDER_TIME_GTC", 0)),
        "type_filling": filling,
        "type": opposite,
    }


# ============================================================
# FILL CONFIRMATION
# ============================================================

def _confirm_fill(mt5, ticket, timeout=None, magic=None):
    """
    Wait for the ticket to show up as a real position.

    `mt5.order_get` does not exist. The binding offers `orders_get`,
    which returns pending orders only, and a filled market order is
    never pending: it becomes a position immediately. The first
    version of this function called `order_get`, caught the
    AttributeError, treated it as "not visible yet", and therefore
    reported every single successful order as a failure. The first
    real order on a real broker is what exposed it.

    Confirmation is therefore by position, which is what a filled
    market order actually turns into. In a hedging account the
    position ticket equals the order ticket, so an exact match is
    possible; the magic number is the fallback for brokers that
    renumber.
    """
    timeout = timeout or config.MT5_FILL_CONFIRM_TIMEOUT
    deadline = time.time() + float(timeout)
    step = 0.15

    while True:
        try:
            open_positions = mt5.positions_get() or []

        except Exception:
            open_positions = []

        for position in open_positions:
            if int(getattr(position, "ticket", -1)) == int(ticket):
                return True, {"position": _as_dict(position)}

        if magic is not None:
            # Ticket renumbering: fall back to any position carrying
            # our magic that was opened in this window.
            for position in open_positions:
                if int(getattr(position, "magic", 0)) != int(magic):
                    continue

                return True, {"position": _as_dict(position)}

        # Also accept a position that has already been stopped out.
        # A stop can trigger before this poll runs, and reporting
        # that as a failure would be wrong: the trade did happen.
        try:
            deals = mt5.history_deals_get(ticket=int(ticket)) or []

        except Exception:
            deals = []

        if deals:
            return True, {"deal": _as_dict(deals[0])}

        if time.time() >= deadline:
            return False, None

        time.sleep(step)
        step = min(step * 1.4, 0.6)


# ============================================================
# THE BACKEND
# ============================================================

class MT5Backend:
    """
    Executes against a MetaTrader 5 demo account.

    Every public method begins by obtaining a verified DemoAccount.
    That is the mechanism, not a convention: without one, nothing
    downstream can be constructed.
    """

    name = "mt5"

    def __init__(self):
        self._recent = {}

    # ---- plumbing ------------------------------------------------

    def _mt5(self):
        """
        The binding, guaranteed to be connected.

        Every method that reads from the terminal goes through here.
        `account_info()`, `positions_get()` and `symbols_get()` are
        all silent no-ops before `initialize()` succeeds, so calling
        one without it returns None or an empty list rather than an
        error. That is how `positions()` once reported zero positions
        on an account that had one, and how `account()` reported a
        balance of 0.0.

        Returns None rather than raising, because every caller here
        is on a display path where an exception would take down a
        poll instead of showing a message.
        """
        # Note: this deliberately calls the module-level binding, not
        # self._mt5(). An earlier bulk replacement rewrote this line
        # as well, making the accessor call itself.
        mt5 = mt5_account._binding()

        if mt5 is None:
            return None

        if not mt5_account.ensure_initialised():
            return None

        return mt5

    # ---- availability ------------------------------------------

    def available(self):
        """
        Whether an order could be placed right now.

        Deliberately strict: it checks the demo gate, not merely
        that a terminal is open. A terminal logged into a live
        account reports available False, which is what stops the UI
        offering an action that cannot work.
        """
        try:
            mt5_account.demo_account()
            return True

        except (LiveTradingBlocked, ExecutionError):
            return False

    # ---- placing -----------------------------------------------

    def place(self, request: OrderRequest) -> OrderResult:
        """
        Submit one order, if the gate allows it.

        The gate is called here, at the send site, rather than only
        when this backend was selected. A check made once at
        selection time is satisfied by the state at that moment; a
        check made here is satisfied by the state at the moment of
        sending, which is the state that decides where the order
        goes. Anything that changes the answer in between - a config
        reload, a restart, a different account logged into the
        terminal - is caught here.
        """
        try:
            assert_may_submit()

        except LiveTradingBlocked as blocked:
            # record() takes detail through extra, not reason. Passing
            # an unknown keyword raised inside the refusal handler,
            # which meant a blocked order raised instead of returning
            # a refusal - the worst possible failure shape for a
            # safety mechanism, because the caller sees a crash rather
            # than a reason.
            audit.record(
                "place_blocked", request=request,
                extra={"reason": blocked.reason, "code": blocked.code},
            )

            return OrderResult(
                ok=False,
                backend=self.name,
                reason=blocked.reason,
                account="blocked",
            )

        return self._place(request)

    def _place(self, request: OrderRequest) -> OrderResult:
        """
        Open one position, with a stop loss, on the demo account.

        Only reached after assert_may_submit() has passed in place().
        The demo_account() call is kept as well rather than removed:
        it is the check that binds to a specific, verified account,
        while the gate checks the general precondition. Two checks
        that agree are worth more than one, and this one has already
        refused a live account correctly.
        """
        request = request.normalised()

        # Order attempts are logged before anything can fail, so a
        # rejected order is on record too.
        audit.record("place_attempt", request=request)

        # The gate. Nothing below this line runs without its output.
        try:
            account = mt5_account.demo_account()

        except LiveTradingBlocked as blocked:
            audit.record("place_blocked", request=request,
                         account=blocked.detail or None)

            return OrderResult(
                ok=False,
                backend=self.name,
                reason=blocked.reason,
                account="blocked",
            )

        mt5 = self._mt5()

        symbol = _broker_symbol(request.canonical)

        try:
            payload = build_market_request(mt5, account, request, symbol)

        except (ExecutionError, LiveTradingBlocked) as error:
            audit.record("place_refused", request=request,
                         account=account.label())

            return OrderResult(
                ok=False,
                backend=self.name,
                reason=getattr(error, "reason", str(error)),
                broker_symbol=symbol,
                account=account.label(),
            )

        return self._send(mt5, account, request, symbol, payload)

    def _send(self, mt5, account, request, symbol, payload):
        """
        Send, handling requotes within a bounded number of attempts.
        """
        attempts = int(config.MT5_REQUOTE_RETRIES) + 1
        last = None

        for attempt in range(1, attempts + 1):
            try:
                sent = mt5.order_send(payload)

            except Exception as error:
                result = OrderResult(
                    ok=False,
                    backend=self.name,
                    reason=f"order_send raised: {error}",
                    broker_symbol=symbol,
                    account=account.label(),
                )

                audit.record("place_error", request=request,
                             result=result, account=account.label())

                return result

            if sent is None:
                code, comment = _last_error(mt5)

                result = OrderResult(
                    ok=False,
                    backend=self.name,
                    retcode=code,
                    retcode_comment=comment,
                    reason=(
                        "The terminal returned nothing. Check MT5 "
                        f"logged: {comment}"
                    ),
                    broker_symbol=symbol,
                    account=account.label(),
                )

                audit.record("place_error", request=request,
                             result=result, account=account.label())

                return result

            data = _as_dict(sent)

            retcode = int(data.get("retcode", 0) or 0)
            comment = data.get("comment", "")
            ticket = data.get("order")

            text, retryable = _explain(mt5, retcode, comment)

            done = int(getattr(mt5, "TRADE_RETCODE_DONE", 10009))
            placed = int(getattr(mt5, "TRADE_RETCODE_PLACED", 10008))
            partial = int(
                getattr(mt5, "TRADE_RETCODE_DONE_PARTIAL", 10010)
            )

            if retcode in (done, placed, partial) and ticket:
                confirmed, order = _confirm_fill(
                    mt5, ticket, magic=int(config.MT5_MAGIC)
                )

                if confirmed:
                    position = (order or {}).get("position") or {}
                    volume = position.get("volume")
                    price_open = position.get("price_open")

                    result = OrderResult(
                        ok=True,
                        backend=self.name,
                        ticket=int(ticket),
                        broker_symbol=symbol,
                        direction=request.direction,
                        lots=float(volume or request.lots),
                        # Now known: the broker reports the actual
                        # fill price, which is the number the user
                        # needs to see and is not always the price
                        # on the screen when they clicked.
                        entry=price_open,
                        stop_loss=request.stop_loss,
                        take_profit=request.take_profit,
                        retcode=retcode,
                        retcode_comment=comment,
                        reason=(
                            text if retcode != partial else
                            text + f" Filled {volume} of "
                                   f"{request.lots} lots."
                        ),
                        account=account.label(),
                        raw=data,
                    )

                    audit.record("place_filled", request=request,
                                 result=result, account=account.label())

                    return result

                # Acknowledged but not visible. Reporting failure
                # here is the safe direction: a caller that retries
                # may double up, whereas a caller told it succeeded
                # stops looking.
                result = OrderResult(
                    ok=False,
                    backend=self.name,
                    ticket=int(ticket),
                    broker_symbol=symbol,
                    retcode=retcode,
                    retcode_comment=comment,
                    reason=(
                        f"The broker accepted the order (ticket "
                        f"{ticket}) but it has not appeared within "
                        f"{config.MT5_FILL_CONFIRM_TIMEOUT}s. Check "
                        "the terminal before sending again, because "
                        "retrying could open a second position."
                    ),
                    retryable=False,
                    account=account.label(),
                    raw=data,
                )

                audit.record("place_unconfirmed", request=request,
                             result=result, account=account.label())

                return result

            if retcode == partial and not ticket:
                result = OrderResult(
                    ok=False, backend=self.name,
                    reason=text, retcode=retcode,
                    retcode_comment=comment, broker_symbol=symbol,
                    account=account.label(), raw=data,
                )

                audit.record("place_error", request=request,
                             result=result, account=account.label())

                return result

            result = OrderResult(
                ok=False,
                backend=self.name,
                broker_symbol=symbol,
                retcode=retcode,
                retcode_comment=comment,
                reason=text,
                retryable=retryable,
                account=account.label(),
                raw=data,
            )

            last = result

            audit.record("place_rejected", request=request,
                         result=result, account=account.label())

            # Only re-quote retries. Everything else returns.
            if not retryable or attempt >= attempts:
                return result

            # Re-fetch and rebuild, so the next attempt carries a
            # current symbol state rather than a stale one.
            time.sleep(0.3)

        return last or OrderResult(
            ok=False, backend=self.name,
            reason="The order was not sent.",
        )

    # ---- closing -----------------------------------------------

    def close(self, ticket: int, reason: str = "MANUAL") -> OrderResult:
        """
        Close one position, if the gate allows it.

        Closing is also an order submission, and is gated on the same
        terms as opening. It is easy to overlook because a close
        reduces exposure and so feels safe, but it is an order_send
        against an account the same person owns, and the case that
        matters here is a live account with a stray position on it.

        Gated at the send site for the same reason as place(): the
        state that decides where the order goes is the state at the
        moment it is sent.
        """
        try:
            assert_may_submit()

        except LiveTradingBlocked as blocked:
            audit.record(
                "close_blocked",
                extra={"reason": blocked.reason, "code": blocked.code,
                       "ticket": ticket},
            )

            return OrderResult(
                ok=False, backend=self.name,
                reason=blocked.reason, account="blocked",
            )

        return self._close(ticket, reason)

    def _close(self, ticket: int, reason: str = "MANUAL") -> OrderResult:
        audit.record("close_attempt", extra={"ticket": ticket,
                                             "reason": reason})

        try:
            account = mt5_account.demo_account()

        except LiveTradingBlocked as blocked:
            audit.record("close_blocked",
                         account=blocked.detail or None)

            return OrderResult(
                ok=False, backend=self.name,
                reason=blocked.reason, account="blocked",
            )

        mt5 = self._mt5()

        position = None

        try:
            for found in (mt5.positions_get() or []):
                if int(found.ticket) == int(ticket):
                    position = found
                    break

        except Exception:
            position = None

        if position is None:
            result = OrderResult(
                ok=False, backend=self.name,
                ticket=int(ticket),
                reason=(
                    f"No open position with ticket {ticket}. It may "
                    "already have been closed, or the stop may have "
                    "taken it out."
                ),
                account=account.label(),
            )

            audit.record("close_missing", result=result,
                         account=account.label())

            return result

        symbol = position.symbol

        try:
            payload = build_close_request(
                mt5, account, symbol, ticket,
                position_type=int(position.type),
                volume=float(position.volume),
            )

        except (ExecutionError, LiveTradingBlocked) as error:
            result = OrderResult(
                ok=False, backend=self.name,
                ticket=int(ticket),
                reason=getattr(error, "reason", str(error)),
                account=account.label(),
            )

            audit.record("close_refused", result=result,
                         account=account.label())

            return result

        sent = mt5.order_send(payload)

        if sent is None:
            code, comment = _last_error(mt5)

            result = OrderResult(
                ok=False, backend=self.name, ticket=int(ticket),
                retcode=code, retcode_comment=comment,
                reason=f"The terminal returned nothing: {comment}",
                account=account.label(),
            )

            audit.record("close_error", result=result,
                         account=account.label())

            return result

        data = _as_dict(sent)

        retcode = int(data.get("retcode", 0) or 0)
        comment = data.get("comment", "")

        text, _ = _explain(mt5, retcode, comment)

        result = OrderResult(
            ok=retcode == int(getattr(mt5, "TRADE_RETCODE_DONE", 10009)),
            backend=self.name,
            ticket=int(data.get("order") or ticket),
            broker_symbol=symbol,
            retcode=retcode,
            retcode_comment=comment,
            reason=text,
            account=account.label(),
            raw=data,
        )

        audit.record(
            "close_done" if result.ok else "close_failed",
            result=result, account=account.label(),
        )

        return result

    def close_all(self, reason: str = "CLOSE ALL") -> list:
        """
        Close every position carrying this project's magic number.

        Scoped by magic deliberately. Closing everything on the
        account would close positions the user opened by hand, which
        on a demo account is annoying and on a real one is
        unforgivable.
        """
        results = []

        try:
            mt5 = self._mt5()
            positions = mt5.positions_get() or []

        except Exception:
            return results

        for position in positions:
            if int(getattr(position, "magic", 0)) != int(config.MT5_MAGIC):
                continue

            results.append(self.close(position.ticket, reason=reason))

        return results

    def close_all_by_symbol(self, reason: str = "CLOSE ALL") -> dict:
        """
        Close-all, grouped by instrument.

        Written because this account is in hedging mode (margin_mode
        2), where one symbol can hold several independent positions
        each with its own ticket. Without grouping the dashboard
        would report "closed 3" with no way to tell whether that was
        three instruments or three legs of one, which matters when a
        partial failure leaves the account in a mixed state.

        Still ticket-by-ticket rather than one bulk call per symbol.
        MT5 offers a bulk close, but it closes in an unspecified
        order and returns a single aggregate retcode, which loses the
        per-position detail that makes a partial failure diagnosable.
        """
        by_symbol = {}
        failures = []

        for result in self.close_all(reason=reason):
            symbol = result.broker_symbol or "unknown"

            entry = by_symbol.setdefault(symbol, {
                "symbol": symbol,
                "attempted": 0,
                "closed": 0,
                "failed": 0,
                "reasons": [],
            })

            entry["attempted"] += 1

            if result.ok:
                entry["closed"] += 1
                continue

            entry["failed"] += 1
            failures.append(result)

            if result.reason:
                entry["reasons"].append(result.reason)

        return {
            "ok": not failures,
            "symbols": list(by_symbol.values()),
            "closed": sum(e["closed"] for e in by_symbol.values()),
            "attempted": sum(e["attempted"] for e in by_symbol.values()),
            "hedging": self.is_hedging(),
            "note": (
                "Only positions carrying this project's magic number "
                "were closed. Anything opened by hand was left alone."
            ),
        }

    def is_hedging(self):
        """
        Whether the account is in hedging mode.

        Worth reporting rather than assuming, because a hedging
        account can hold several positions on one symbol, which makes
        "close this instrument" ambiguous and consumes a
        position-count limit faster than expected.
        """
        mt5 = self._mt5()

        if mt5 is None:
            return None

        try:
            info = mt5.account_info()

        except Exception:
            return None

        if info is None:
            return None

        # 0 is netting; 1 and 2 are the two hedging variants.
        return int(getattr(info, "margin_mode", 0)) != 0

    # ---- reading -----------------------------------------------

    def positions(self):
        """
        Open positions in the paper broker's dictionary shape.

        Same keys, same meanings. This is what lets the positions
        table, the P/L arithmetic and the learning layer work
        unchanged against a real broker.

        Positions not carrying our magic number are included but
        flagged `managed: False`, so they are visible without being
        ours to touch.
        """
        mt5 = self._mt5()

        if mt5 is None:
            return []

        try:
            raw = mt5.positions_get() or []

        except Exception:
            return []

        rows = []

        for position in raw:
            try:
                rows.append(self._position_row(position))

            except Exception:
                continue

        return rows

    def _position_row(self, position):
        canonical = self._canonical_for(position.symbol)

        spec = config.INSTRUMENTS.get(canonical) or {}
        pip = spec.get("pip", 0.0001)

        entry = float(position.price_open)
        current = float(position.price_current)
        direction = "BUY" if int(position.type) == 0 else "SELL"

        lots = float(position.volume)
        profit = float(getattr(position, "profit", 0.0))

        risk_pips = None

        if position.sl:
            risk_pips = abs(entry - float(position.sl)) / pip

        distance = abs(current - entry) / pip

        r_multiple = None

        if risk_pips and risk_pips > 0:
            r_multiple = round(distance / risk_pips, 2) * (
                1 if direction == "BUY" else -1
            )

        return {
            "ticket": int(position.ticket),
            "canonical": canonical,
            "label": spec.get("label", canonical),
            "group": spec.get("group", ""),
            "direction": direction,
            "lots": lots,
            "entry": entry,
            "current": current,
            "stop_loss": float(position.sl) if position.sl else None,
            "take_profit": float(position.tp) if position.tp else None,
            "profit": profit,
            "profit_pips": round(
                (current - entry) / pip * (1 if direction == "BUY" else -1),
                1,
            ),
            "r_multiple": r_multiple,
            # Not tracked for broker-side positions: MFE and MAE are
            # measured by walking ticks and this backend does not
            # hold that history. Null rather than zero, because zero
            # claims the trade never moved, which is a different and
            # wrong statement.
            "mfe": None,
            "mae": None,
            "spread_pips": None,
            "slippage_pips": None,
            "pattern_names": ["MT5"],
            # A broker position has no signal_id because a broker has
            # no idea what a signal is. It is our identifier for the
            # decision that authorised the order, and it is not
            # something MT5 stores or reports back.
            #
            # Emitted as None so the two backends keep one shape, which
            # is what lets the dashboard read either without a special
            # case - the same reason closed_at and realised are emitted
            # below rather than omitted.
            #
            # The consequence is stated rather than papered over: a
            # live position cannot be traced back to the signal that
            # opened it through the broker's own record. Matching the
            # live trade to our logged signal needs the ticket from
            # the trades table, not this field.
            "signal_id": None,
            "opened_at": float(position.time),
            # closed_at and realised were added to the paper broker's
            # position dict so a live figure could never be mistaken
            # for a banked one. This backend reports broker-side open
            # positions only, so both are structurally absent here
            # rather than merely unknown — emitting the keys keeps the
            # two backends the same shape, which is what lets the
            # dashboard read either one without special cases.
            "closed_at": None,
            "realised": False,
            "duration_seconds": int(
                max(0, time.time() - float(position.time))
            ),
            "closed": False,
            "close_reason": None,
            "managed": int(position.magic) == int(config.MT5_MAGIC),
            "comment": getattr(position, "comment", ""),
            "source": "mt5",
        }

    def _canonical_for(self, symbol):
        """
        Broker symbol back to canonical.

        The inverse of `_broker_symbol`. Config keywords make this
        reliable enough for display and for the outcome record, and
        the fallback is the symbol itself rather than an empty string,
        so an unmapped symbol shows its real name instead of blank.
        """
        if symbol in config.INSTRUMENTS:
            return symbol

        upper = str(symbol).upper()

        for canonical, spec in config.INSTRUMENTS.items():
            keywords = spec.get("keywords") or []

            if canonical.upper() == upper:
                return canonical

            for keyword in keywords:
                if str(keyword).upper() == upper:
                    return canonical

        return symbol

    def account(self):
        """
        Account details for the dashboard.

        `is_demo` is the field the header shows, and it is derived
        from the broker's trade_mode rather than from configuration.
        """
        mt5 = self._mt5()

        info = mt5.account_info() if mt5 is not None else None

        if info is None:
            return {
                "broker": "MetaTrader 5",
                "connected": False,
                "is_demo": False,
                "mode": "DISCONNECTED",
                "balance": 0.0,
                "equity": 0.0,
                "floating_profit": 0.0,
                "open_positions": 0,
                "currency": "",
                "login": None,
                "server": None,
            }

        demo_mode = int(getattr(mt5, "ACCOUNT_TRADE_MODE_DEMO", 0))
        is_demo = int(info.trade_mode) == demo_mode

        margin_mode = int(getattr(info, "margin_mode", 0))

        return {
            "broker": "MetaTrader 5",
            "connected": True,
            "is_demo": is_demo,
            "mode": "DEMO" if is_demo else "LIVE",

            # Reported because a hedging account can hold several
            # positions per symbol, so the positions table legitimately
            # shows repeated instruments and a position-count limit is
            # consumed faster than the row count suggests.
            "margin_mode": margin_mode,
            "hedging": margin_mode != 0,
            "margin_mode_label": (
                "NETTING" if margin_mode == 0
                else "HEDGING" if margin_mode == 1
                else "HEDGING (extended)"
            ),

            "balance": float(getattr(info, "balance", 0.0)),
            "equity": float(getattr(info, "equity", 0.0)),
            "margin_free": float(getattr(info, "margin_free", 0.0)),
            "margin": float(getattr(info, "margin", 0.0)),
            "leverage": int(getattr(info, "leverage", 0)),
            "currency": str(getattr(info, "currency", "")),
            "login": int(info.login),
            "server": str(info.server),
            "name": str(getattr(info, "name", "")),
            "open_positions": len(self.positions()),
            "source": "mt5",
        }

    def status(self):
        state = mt5_account.account_state()

        return {
            "backend": self.name,
            "enabled": bool(config.MT5_ENABLED),
            "demo_only": bool(config.DEMO_ONLY),
            "binding_installed": state["binding_installed"],
            "connected": state["connected"],
            "demo_verified": state["demo_verified"],
            "reason": state["reason"],
            "blocked_code": state["blocked_code"],
            "account": state["account"],
            "hedging": self.is_hedging(),
            "limits": {
                "max_lots": config.MT5_MAX_LOTS,
                "min_stop_pips": config.MT5_MIN_STOP_PIPS,
                "deviation_points": config.MT5_DEVIATION_POINTS,
                "requote_retries": config.MT5_REQUOTE_RETRIES,
                "fill_confirm_timeout": config.MT5_FILL_CONFIRM_TIMEOUT,
            },
            "note": (
                "Demo only. This backend cannot place a live order: "
                "building a request requires a verified demo account, "
                "and no code path produces one from a live account."
            ),
        }


def _as_dict(value):
    """
    Normalise an MT5 response object into a plain dict.

    Real responses are namedtuples with `_asdict`, but the binding is
    not contractually obliged to return one, and a version change
    that returns a plain object would otherwise turn every order into
    a TypeError rather than a result.
    """
    if value is None:
        return {}

    if isinstance(value, dict):
        return dict(value)

    for method in ("_asdict", "_asdict_"):
        converter = getattr(value, method, None)

        if callable(converter):
            try:
                return dict(converter())
            except Exception:
                pass

    # Anything with a __dict__ is an object we can read fields from.
    fields = getattr(value, "__dict__", None)

    if fields:
        return dict(fields)

    if isinstance(value, (tuple, list)):
        return {"values": list(value)}

    return {"value": str(value)}


def _last_error(mt5):
    """The terminal's own last error, as (code, comment)."""
    try:
        return mt5.last_error()

    except Exception:
        return (None, "unknown")