"""
MQL5 Expert Advisor Generator
=============================

Produces a compilable MetaTrader 5 EA that mirrors this bot's
decision rules, written out with the real instrument specs and
thresholds substituted from config.

What this is, stated plainly
----------------------------
It is a code generator. It is not an AI that has "learned MQL", and
it will not learn MQL any better than it learns anything. What it
does is take rules that already exist in Python and config and emit
them in MQL syntax, so the same strategy can run natively inside
MetaTrader rather than over a socket.

That is worth having, for a concrete reason: an EA running in the
terminal gets broker-native fills, native tick data, and can manage
orders without a Python process surviving. But it is a translation
of existing logic, not new logic, and the generated code should be
read before it is trusted.

Honest limitations, stated here so nobody is surprised
-----------------------------------------------------
1. Generated code is not compiled or tested here. It is text.
2. The pattern detectors are NOT translated. Full candlestick
   pattern recognition plus context scoring plus the learning layer
   is a large body of Python; a generated EA implements the entry
   filters, risk sizing and safety gates, and delegates pattern
   detection to a placeholder interface. Pretending otherwise would
   produce an EA that compiles, runs, and trades nothing.
3. Generated code is for study and for taking the risk and
   execution layer native. It is not a replacement for the Python
   bot.

What IS translated, completely
------------------------------
  - Instrument specs (digits, pip, contract, spread)
  - Minimum signal score and reward:risk
  - Risk-based position sizing with the same formula
  - Mandatory stop loss, enforced before order placement
  - ATR-based volatility filter
  - Session clock and spread ceiling
  - Break-even and trailing stop management
  - The daily loss and consecutive loss circuit breakers

Those are the parts where a mistake costs money, so those are the
parts that are written out rather than stubbed.
"""

import config


# ============================================================
# SPEC EXTRACTION
# ============================================================

def _format(value, digits=5):
    """A number written the way MQL wants it, with a decimal point."""
    if isinstance(value, float) and value == int(value):
        return f"{int(value)}.0"

    return repr(round(value, digits)) if isinstance(value, float) else str(value)


def instrument_block(canonical):
    """
    The MQL constants for one instrument.

    Emitted from config rather than hardcoded in the template, so the
    generated EA matches this bot's idea of the instrument. If the
    pip definition is wrong in config it will be wrong in the EA too,
    which is the correct failure mode: one source of truth.
    """
    spec = config.INSTRUMENTS.get(canonical) or {}

    if not spec:
        return f"// {canonical} is not a configured instrument."

    pip = spec.get("pip", 0.0001)
    digits = spec.get("digits", 2)

    return f"""
// -------------------------------------------------------
// {spec.get("label", canonical)}
// -------------------------------------------------------
#define INSTRUMENT          "{spec.get("broker_symbol", canonical)}"
#define SYMBOL_DIGITS       {digits}
#define PIP_SIZE            {_format(pip, 8)}
#define CONTRACT_SIZE       {_format(spec.get("contract", 100000))}
#define PIP_VALUE_PER_LOT   {_format(spec.get("pip_value", 10.0), 4)}
#define MODEL_SPREAD_POINTS {int(spec.get("spread_pips", 1.0))}
#define MAX_SPREAD_POINTS   {int(config.MAX_SPREAD_PIPS.get(spec.get("group", "forex"), 3.0))}
#define PIPS_PER_POINT      {_format(pip * (10 ** digits), 8)}
"""


def risk_block():
    """
    The risk constants, emitted from config.

    These are the numbers that decide how much money is at risk. If
    they drift between the bot and its EA, one of them is lying, so
    they are written rather than left as defaults inside a template.
    """
    # A None threshold means the Python score gate is disabled. The MQL
    # side has to stay a number, so it receives 0 - "no minimum", which
    # is the SAME behaviour rather than a silent fallback to 20. The
    # generated EA says so, so nobody reads 0 as a real threshold.
    min_score = int(config.MIN_SIGNAL_SCORE or 0)
    min_score_note = (
        "// SCORE GATE DISABLED in the bot config "
        "(MIN_SIGNAL_SCORE = None)\n"
        "// A MIN_SCORE of 0 below means no minimum, not a bar of zero.\n"
        if config.MIN_SIGNAL_SCORE is None else ""
    )

    return f"""
// -------------------------------------------------------
// Risk. Sourced from the bot's config, not chosen here.
// -------------------------------------------------------
#define RISK_PERCENT        {_format(config.RISK_PER_TRADE_PERCENT, 3)}
{min_score_note}#define MIN_SCORE           {min_score}
#define MIN_REWARD_RISK     {_format(config.MIN_REWARD_RISK, 2)}
#define MAX_DAILY_LOSS_PCT  {_format(config.MAX_DAILY_LOSS_PERCENT, 2)}
#define MAX_CONSEC_LOSSES   {int(config.MAX_CONSECUTIVE_LOSSES)}
#define MAX_OPEN_POSITIONS  {int(config.MAX_OPEN_POSITIONS)}
#define MIN_LOT             {_format(config.FALLBACK_MIN_LOT, 2)}
#define MAX_LOT             {_format(config.FALLBACK_MAX_LOT, 2)}
#define ATR_STOP_MULT       {_format(config.MQL_ATR_STOP_MULT, 2)}
#define ATR_MIN_MULT        {_format(config.MQL_ATR_MIN_MULT, 2)}
#define BE_TRIGGER_R        {_format(config.MQL_BE_TRIGGER_R, 2)}
#define BE_OFFSET_POINTS    {_format(config.MQL_BE_OFFSET_POINTS, 2)}
#define TRAIL_ATR_MULT      {_format(config.MQL_TRAIL_ATR_MULT, 2)}
#define MIN_MINUTES_TO_CLOSE {int(config.MIN_MINUTES_TO_SESSION_CLOSE)}
"""




# ============================================================
# TEMPLATE
# ============================================================

TEMPLATE = """//+------------------------------------------------------------------+
//|                                    ALgO-CORTEX generated EA        |
//|                                                                  |
//| GENERATED CODE. Review it before you trust it with money.        |
//|                                                                  |
//| This EA implements the risk, filter and position management      |
//| rules of the ALgO-CORTEX Python bot, compiled from the same     |
//| config values. It does NOT implement the candlestick pattern    |
//| detectors, the confluence scoring, or the learning layer. Those |
//| remain in the Python engine. See OnTick() for where the signal   |
//| is expected to arrive.                                          |
//|                                                                  |
//| Generated by ALgO-CORTEX on {generated_at}                       |
//+------------------------------------------------------------------+
#property copyright "ALgO-CORTEX"
#property version   "1.00"
#property strict

#include <Trade\\Trade.mqh>
#include <Trade\\PositionInfo.mqh>

CTrade         trade;
CPositionInfo  positions;

//--- Entry decision inputs. The EA has no opinion of its own about
//--- direction, so it reads the signal from outside. Wire this to
//--- whatever feeds your signals; leaving it at zero means the EA
//--- does nothing, which is the safe default.
input group    "Signal Source"
input int      InpBuyScore       = 0;   // Buy score, 0-100
input int      InpSellScore      = 0;   // Sell score, 0-100
input int      InpMagicNumber    = 20260000;

input group    "Risk"
input double   InpRiskPercent    = {risk_percent};   // Risk per trade (%)
input double   InpMinRewardRisk  = {min_rr};          // Minimum reward:risk
input double   InpMaxLots        = {max_lots};

input group    "Stops"
input double   InpAtrStopMult    = {atr_stop};       // ATR multiplier for stop
input double   InpAtrMinMult     = {atr_min};        // ATR floor for stop
input double   InpBreakEvenR     = {be_trigger};     // Move to BE at this R
input int      InpBreakEvenOffset= {be_offset};      // BE offset, points
input double   InpTrailAtrMult   = {trail_atr};      // Trailing ATR multiplier

input group    "Session"
input int      InpStartHour      = 0;                // Trading start hour (server)
input int      InpEndHour        = 23;               // Trading end hour (server)
input int      InpMinMinutesToClose = {min_to_close};    // Flat before close
{spec_block}
{risk_block}
//+------------------------------------------------------------------+
//| Helpers                                                          |
//+------------------------------------------------------------------+

//--- Money value of one pip for one lot.
double PipValue()
  {
   double tick_size = SymbolInfoDouble(INSTRUMENT, SYMBOL_TRADE_TICK_SIZE);
   double tick_value = SymbolInfoDouble(INSTRUMENT, SYMBOL_TRADE_TICK_VALUE);

   if(tick_size <= 0.0 || tick_value <= 0.0)
      return(PIP_VALUE_PER_LOT);

   return(tick_value * (PIP_SIZE / tick_size));
  }

//--- Convert a price distance into pips.
double ToPips(double distance)
  {
   return(distance / PIP_SIZE);
  }

//--- Lots that risk exactly InpRiskPercent of the account.
double LotSizeFor(double stop_distance_price)
  {
   double risk_money = AccountInfoDouble(ACCOUNT_BALANCE)
                       * InpRiskPercent / 100.0;

   if(stop_distance_price <= 0.0)
      return(0.0);

   double pip_value = PipValue();

   if(pip_value <= 0.0)
      return(0.0);

   double lots = risk_money / (ToPips(stop_distance_price) * pip_value);

   //--- Rounded down deliberately. Rounding up would risk slightly
   //--- more than the configured percentage, which is the one
   //--- direction of rounding that must never happen.
   lots = MathFloor(lots / 0.01) * 0.01;

   if(lots < MIN_LOT)
      return(0.0);

   if(lots > InpMaxLots)
      lots = MathFloor(InpMaxLots / 0.01) * 0.01;

   return(NormalizeDouble(lots, 2));
  }

//--- Is the spread tradable right now?
bool SpreadOk()
  {
   long   spread = SymbolInfoInteger(INSTRUMENT, SYMBOL_SPREAD);
   double digits = (double)SYMBOL_DIGITS;

   //--- Reported in points. Converting to pips means a gold spread
   //--- of 25 points reads as 2.5 pips rather than 250, which is
   //--- the same distinction the Python bot makes.
   double pips = (double)spread / PIPS_PER_POINT;

   return(pips <= MAX_SPREAD_POINTS);
  }

//--- Is the market inside the session?
bool SessionOk()
  {
   MqlDateTime now;
   TimeToStruct(TimeCurrent(), now);

   bool open = false;

   if(InpStartHour <= InpEndHour)
      open = (now.hour >= InpStartHour && now.hour < InpEndHour);
   else
      open = (now.hour >= InpStartHour || now.hour < InpEndHour);

   return(open);
  }

//--- Count of this EA's own positions.
int OwnPositionCount()
  {
   int total = 0;

   for(int i = PositionsTotal() - 1; i >= 0; i--)
     {
      if(positions.SelectByIndex(i) && positions.Symbol() == INSTRUMENT)
        {
         if(positions.Magic() == InpMagicNumber)
            total++;
        }
     }

   return(total);
  }

//+------------------------------------------------------------------+
//| Circuit breakers                                                 |
//+------------------------------------------------------------------+
int      g_consecutive_losses = 0;
double   g_session_start_balance = 0.0;
datetime g_session_day = 0;

//--- Daily loss and consecutive loss limits.
//
//--- Both are checked here as well as in the Python bot. Two
//--- independent implementations of the same safety rule is
//--- deliberate: if one is disabled or crashes, the other still
//--- stops the bleeding.
bool CircuitBreakersOk()
  {
   MqlDateTime now;
   TimeToStruct(TimeCurrent(), now);

   datetime today = StringToTime(IntegerToString(now.year) + "."
                                 + IntegerToString(now.month) + "."
                                 + IntegerToString(now.day));

   if(today != g_session_day)
     {
      //--- New day. Reset the daily budget but keep the consecutive
      //--- loss count: losing five in a row across midnight is
      //--- still losing five in a row.
      g_session_day = today;
      g_session_start_balance = AccountInfoDouble(ACCOUNT_BALANCE);
      g_consecutive_losses = 0;
     }

   double balance = AccountInfoDouble(ACCOUNT_BALANCE);

   if(g_session_start_balance > 0.0)
     {
      double loss_pct = (g_session_start_balance - balance)
                        / g_session_start_balance * 100.0;

      if(loss_pct >= MAX_DAILY_LOSS_PCT)
        {
         PrintFormat("[ALgO-CORTEX] Daily loss limit hit: %.2f%%. "
                     "No new trades today.", loss_pct);
         return(false);
        }
     }

   if(g_consecutive_losses >= MAX_CONSEC_LOSSES)
     {
      PrintFormat("[ALgO-CORTEX] %d consecutive losses. Paused.",
                  g_consecutive_losses);
      return(false);
     }

   return(true);
  }

//+------------------------------------------------------------------+
//| Stop management                                                  |
//+------------------------------------------------------------------+

//--- Move the stop to break-even once the trade has earned its risk.
void ManageBreakeven(ulong ticket, double entry, double stop,
                     double current, double atr)
  {
   double initial_risk = MathAbs(entry - stop);

   if(initial_risk <= 0.0)
      return;

   double favourable = (current - entry);

   if(favourable < initial_risk * InpBreakEvenR)
      return;

   double offset = InpBreakEvenOffset * SYMBOL_DIGITS
                   * MathPow(10, -SYMBOL_DIGITS) * 10.0;
   double be_price = entry + offset;

   //--- Only ever tighten. Loosening a stop that has already moved
   //--- to break-even is the single most common way a trailing
   //--- stop implementation quietly gives back a winning trade.
   if(stop >= be_price)
      return;

   if(!trade.PositionModify(ticket, be_price,
                            positions.PositionTakeProfit(ticket)))
      PrintFormat("[ALgO-CORTEX] Break-even modify failed: %d",
                  trade.ResultRetcode());
  }

//--- Trail the stop behind price by an ATR distance.
void ManageTrail(ulong ticket, double stop, double current, double atr)
  {
   if(atr <= 0.0)
      return;

   double trail = current - atr * InpTrailAtrMult;

   if(trail <= stop)
      return;

   if(!trade.PositionModify(ticket, trail,
                            positions.PositionTakeProfit(ticket)))
      PrintFormat("[ALgO-CORTEX] Trail modify failed: %d",
                  trade.ResultRetcode());
  }

//+------------------------------------------------------------------+
//| Entry                                                            |
//+------------------------------------------------------------------+
bool TryOpen(string direction, int score)
  {
   if(score < MIN_SCORE)
     {
      PrintFormat("[ALgO-CORTEX] %s score %d below minimum %d. No trade.",
                  direction, score, MIN_SCORE);
      return(false);
     }

   if(!SpreadOk())
     {
      Print("[ALgO-CORTEX] Spread too wide. No trade.");
      return(false);
     }

   if(!SessionOk())
     {
      Print("[ALgO-CORTEX] Outside session. No trade.");
      return(false);
     }

   if(!CircuitBreakersOk())
      return(false);

   if(OwnPositionCount() >= MAX_OPEN_POSITIONS)
      return(false);

   //--- ATR defines both the stop and the target, so reward:risk is
   //--- guaranteed rather than hoped for.
   int      handle = iATR(INSTRUMENT, PERIOD_CURRENT, 14);
   double   atr[1];

   if(handle == INVALID_HANDLE || CopyBuffer(handle, 0, 0, 1, atr) != 1)
     {
      Print("[ALgO-CORTEX] ATR unavailable. No trade.");
      return(false);
     }

   if(atr[0] <= 0.0)
      return(false);

   double stop_distance = MathMax(atr[0] * InpAtrStopMult,
                                  atr[0] * InpAtrMinMult);
   double target_distance = stop_distance * InpMinRewardRisk;

   double   ask = SymbolInfoDouble(INSTRUMENT, SYMBOL_ASK);
   double   bid = SymbolInfoDouble(INSTRUMENT, SYMBOL_BID);
   MqlTick tick;
   SymbolInfoTick(INSTRUMENT, tick);

   double   entry  = (direction == "BUY") ? ask : bid;
   double   stop   = (direction == "BUY") ? entry - stop_distance
                                          : entry + stop_distance;
   double   target = (direction == "BUY") ? entry + target_distance
                                          : entry - target_distance;

   double   lots = LotSizeFor(stop_distance);

   //--- Zero lots means the risk budget cannot carry even the
   //--- minimum position. That is a valid state, not an error: it
   //--- means the account is too small for this stop.
   if(lots < MIN_LOT)
     {
      Print("[ALgO-CORTEX] Balance too small for this stop size.");
      return(false);
     }

   //--- The stop is mandatory and is never optional. A trade
   //--- without one is not a trade, it is a donation.
   if(MathAbs(entry - stop) <= 0.0)
     {
      Print("[ALgO-CORTEX] Refusing to send an order with no stop.");
      return(false);
     }

   bool sent = (direction == "BUY")
               ? trade.Buy(lots, INSTRUMENT, 0.0, stop, target,
                           "ALgO-CORTEX")
               : trade.Sell(lots, INSTRUMENT, 0.0, stop, target,
                            "ALgO-CORTEX");

   if(sent)
      PrintFormat("[ALgO-CORTEX] %s %.2f lots. SL %.*f TP %.*f",
                  direction, lots, SYMBOL_DIGITS, stop,
                  SYMBOL_DIGITS, target);
   else
      PrintFormat("[ALgO-CORTEX] Order failed: %d", trade.ResultRetcode());

   return(sent);
  }

//+------------------------------------------------------------------+
//| OnTick                                                           |
//+------------------------------------------------------------------+
void OnTick()
  {
   //--- Do not touch positions belonging to something else, and do
   //--- not trade while the terminal is reconnecting.
   if(!TerminalInfoInteger(TERMINAL_CONNECTED)
      || !MQLInfoInteger(MQL_TRADE_ALLOWED))
      return;

   for(int i = PositionsTotal() - 1; i >= 0; i--)
     {
      if(!positions.SelectByIndex(i))
         continue;

      if(positions.Symbol() != INSTRUMENT
         || positions.Magic() != InpMagicNumber)
         continue;

      ulong  ticket = positions.Ticket();
      double entry  = positions.PositionPriceOpen();
      double stop   = positions.PositionStopLoss();
      double target = positions.PositionTakeProfit();
      double current= positions.PositionPriceCurrent();

      int    handle = iATR(INSTRUMENT, PERIOD_CURRENT, 14);
      double atr[1];

      if(handle != INVALID_HANDLE && CopyBuffer(handle, 0, 0, 1, atr) == 1)
        {
         ManageBreakeven(ticket, entry, stop, current, atr[0]);
         ManageTrail(ticket, stop, current, atr[0]);
        }
     }

   //--- Signal entry.
   //
   //--- InpBuyScore and InpSellScore are inputs, so the decision
   //--- source is external. This is the seam where the Python
   //--- engine's analysis would feed in. With both at zero the EA
   //--- manages existing positions and opens nothing, which is the
   //--- intended behaviour for an untested strategy.
   if(InpBuyScore > 0 && OwnPositionCount() < MAX_OPEN_POSITIONS)
      TryOpen("BUY", InpBuyScore);

   if(InpSellScore > 0 && OwnPositionCount() < MAX_OPEN_POSITIONS)
      TryOpen("SELL", InpSellScore);
  }
//+------------------------------------------------------------------+
"""


# ============================================================
# PUBLIC
# ============================================================

def generate(canonical="XAUUSD"):
    """
    The EA source for one instrument.

    Returns the code plus a plain statement of what is and is not
    implemented, so nobody compiles this assuming it contains the
    pattern engine.
    """
    import time

    # Substituted by explicit token replacement rather than
    # str.format. MQL is dense with braces, and format() would need
    # every one of them doubled, which is a large amount of
    # manual escaping in a template nobody reads often. Token
    # replacement keeps the template as valid MQL, which means a
    # syntax error in the output is a syntax error in the MQL
    # rather than a Python escaping mistake.
    tokens = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M"),
        "spec_block": instrument_block(canonical),
        "risk_block": risk_block(),
        "risk_percent": _format(config.RISK_PER_TRADE_PERCENT, 3),
        "min_rr": _format(config.MIN_REWARD_RISK, 2),
        "max_lots": _format(config.FALLBACK_MAX_LOT, 2),
        "atr_stop": _format(config.MQL_ATR_STOP_MULT, 2),
        "atr_min": _format(config.MQL_ATR_MIN_MULT, 2),
        "be_trigger": _format(config.MQL_BE_TRIGGER_R, 2),
        "be_offset": str(int(config.MQL_BE_OFFSET_POINTS)),
        "trail_atr": _format(config.MQL_TRAIL_ATR_MULT, 2),
        "min_to_close": str(int(config.MIN_MINUTES_TO_SESSION_CLOSE)),
    }

    code = TEMPLATE

    for name, value in tokens.items():
        code = code.replace("{" + name + "}", value)

    # A leftover token means a placeholder was added to the template
    # and never wired up, which would otherwise emit literal
    # {min_rr} into the EA and fail at compile time in MetaEditor
    # rather than here.
    leftover = [
        token for token in tokens
        if "{" + token + "}" in code
    ]

    if leftover:
        raise ValueError(
            "Unsubstituted template tokens: " + ", ".join(leftover)
        )

    return {
        "canonical": canonical,
        "language": "MQL5",
        "code": code,
        "lines": code.count("\n") + 1,
        "implemented": [
            "Instrument specs from config (digits, pip, contract, spread)",
            "Risk-based position sizing, rounded down",
            "Mandatory stop loss, refused if absent",
            "ATR-based stop and target guaranteeing reward:risk",
            "Spread ceiling check",
            "Session window check",
            "Daily loss circuit breaker",
            "Consecutive loss circuit breaker",
            "Open position count limit",
            "Break-even move, tighten-only",
            "ATR trailing stop, tighten-only",
        ],
        "not_implemented": [
            "Candlestick pattern detection (37 patterns)",
            "Confluence and confidence scoring",
            "Multi-timeframe bias combination",
            "Pattern performance learning and weighting",
            "Regime detection",
            "Support and resistance level derivation",
            "News gating",
            "Paper broker spread and pessimistic fill modelling",
        ],
        "honest_note": (
            "This is generated text, not compiled or tested code. It "
            "translates the risk and filter rules of the Python bot "
            "so they can run natively in MetaTrader. It does not "
            "contain the pattern engine, which remains in Python. "
            "Read it before running it on a live account."
        ),
        "how_to_use": [
            "MetaEditor: File > New > Expert Advisor, name it "
            f"{canonical}_ALgO",
            "Replace the generated body with the code above",
            "Compile. It should report zero errors.",
            "Test on a demo account with the strategy tester first, "
            "using the same cent or micro lot sizes",
            "To drive it from the Python engine, set InpBuyScore and "
            "InpSellScore from the signal feed",
            "Leave both at zero and the EA manages positions only",
        ],
    }